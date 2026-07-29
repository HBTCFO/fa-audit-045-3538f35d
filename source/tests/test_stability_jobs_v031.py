from __future__ import annotations

import copy
import json
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from typing import Callable

import pytest
from fastapi.testclient import TestClient

from foodagent_local_backend.app import create_app
from foodagent_local_backend.jobs import JobManager, _validate_plan_lines
from foodagent_local_backend.models import (
    PlanJobCreateRequest,
    ShoppingLineInput,
)
from foodagent_local_backend.storage import LocalFileStore

from conftest import FakeRunner, wait_for_terminal
from test_clarification_job_api_v030 import (
    ClarifyingRunner,
    _answer,
    _request as clarification_request,
    _wait_for_status,
)


def _lines_payload() -> list[dict]:
    return [
        {
            "lineId": f"line-{index}",
            "text": f"кофе {index}",
            "requestedPackages": 1,
        }
        for index in range(1, 4)
    ]


def _payload(client_request_id: str) -> dict:
    return {
        "clientRequestId": client_request_id,
        "lines": _lines_payload(),
    }


def _request_model(client_request_id: str) -> PlanJobCreateRequest:
    payload: dict = {"lines": _lines_payload()}
    # Keeps the transactional regressions executable against the copied 0.3.0
    # model before clientRequestId is added.
    if "client_request_id" in PlanJobCreateRequest.model_fields:
        payload["clientRequestId"] = client_request_id
    return PlanJobCreateRequest.model_validate(payload)


class ImmediateExecutor:
    """Deterministic executor that also exercises submit/cleanup races."""

    def submit(self, fn: Callable, *args) -> Future:
        future: Future = Future()
        try:
            future.set_result(fn(*args))
        except BaseException as exc:
            future.set_exception(exc)
        return future

    def shutdown(self, *, wait: bool, cancel_futures: bool) -> None:
        del wait, cancel_futures


class FailFirstSubmitExecutor(ImmediateExecutor):
    def __init__(self) -> None:
        self.submit_count = 0

    def submit(self, fn: Callable, *args) -> Future:
        self.submit_count += 1
        if self.submit_count == 1:
            raise RuntimeError("synthetic submit failure")
        return super().submit(fn, *args)


class FailSecondSaveStore(LocalFileStore):
    """Fails the first worker transition after the queued record is durable."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.save_count = 0

    def save_job(self, record: dict) -> None:
        self.save_count += 1
        if self.save_count == 2:
            raise OSError("synthetic first worker update failure")
        super().save_job(record)


class FailNextSaveStore(LocalFileStore):
    """Inject one transient persistence failure at an explicit test boundary."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.fail_next_save = False

    def save_job(self, record: dict) -> None:
        if self.fail_next_save:
            self.fail_next_save = False
            raise OSError("synthetic answer persistence failure")
        super().save_job(record)


def _assert_runtime_empty(manager: JobManager) -> None:
    assert manager._events == {}
    assert manager._futures == {}
    assert manager._pending_actions == {}


def test_submit_failure_leaves_terminal_tombstone_and_allows_next_create(
    tmp_path: Path,
    plan_fixture,
) -> None:
    store = LocalFileStore(tmp_path)
    executor = FailFirstSubmitExecutor()
    runner = FakeRunner(plan_fixture)
    manager = JobManager(
        store=store,
        runner=runner,
        executor=executor,  # type: ignore[arg-type]
    )

    with pytest.raises(RuntimeError, match="submit failure"):
        manager.create(_request_model("request-" + "1" * 24))

    records = store.list_jobs()
    assert len(records) == 1
    assert records[0]["status"] == "failed"
    assert records[0]["errorCode"] == "internal_error"
    assert manager.is_active() is False
    _assert_runtime_empty(manager)

    created = manager.create(_request_model("request-" + "2" * 24))
    stored = store.load_job(created.job_id)
    assert stored is not None
    assert stored["status"] == "succeeded"
    assert runner.run_count == 1
    assert manager.is_active() is False
    _assert_runtime_empty(manager)
    manager.shutdown()


def test_first_worker_update_failure_becomes_terminal_and_cleans_runtime(
    tmp_path: Path,
    plan_fixture,
) -> None:
    store = FailSecondSaveStore(tmp_path)
    runner = FakeRunner(plan_fixture)
    manager = JobManager(
        store=store,
        runner=runner,
        executor=ImmediateExecutor(),  # type: ignore[arg-type]
    )

    first = manager.create(_request_model("request-" + "3" * 24))
    failed = store.load_job(first.job_id)
    assert failed is not None
    assert failed["status"] == "failed"
    assert failed["errorCode"] == "internal_error"
    assert manager.is_active() is False
    _assert_runtime_empty(manager)

    second = manager.create(_request_model("request-" + "4" * 24))
    succeeded = store.load_job(second.job_id)
    assert succeeded is not None
    assert succeeded["status"] == "succeeded"
    assert runner.run_count == 1
    _assert_runtime_empty(manager)
    manager.shutdown()


@pytest.mark.parametrize(
    "bad_id",
    [
        None,
        "",
        "short",
        "request with spaces 123",
        "request.with.dots.12345",
        "я" * 20,
        "x" * 121,
        12345678901234567890,
    ],
)
def test_client_request_id_is_required_strict_and_opaque(
    config,
    plan_fixture,
    bad_id,
) -> None:
    runner = FakeRunner(plan_fixture)
    app = create_app(config, runner=runner)
    payload = {"lines": _lines_payload()}
    if bad_id is not None:
        payload["clientRequestId"] = bad_id

    with TestClient(app) as client:
        response = client.post("/api/v1/plan-jobs", json=payload)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "internal_error"
    assert runner.run_count == 0


def test_client_request_dedupe_precedes_active_check_and_never_echoes_id(
    config,
    plan_fixture,
) -> None:
    runner = FakeRunner(plan_fixture, block=True)
    app = create_app(config, runner=runner)
    original = _payload("request-" + "5" * 24)

    with TestClient(app) as client:
        first = client.post("/api/v1/plan-jobs", json=original)
        assert first.status_code == 202
        first_body = first.json()
        assert set(first_body) == {"jobId", "status"}
        assert runner.started.wait(1)

        duplicate = client.post("/api/v1/plan-jobs", json=original)
        assert duplicate.status_code == 202
        assert duplicate.json()["jobId"] == first_body["jobId"]
        assert runner.run_count == 1

        changed = copy.deepcopy(original)
        changed["lines"][0]["text"] += " "
        conflict = client.post("/api/v1/plan-jobs", json=changed)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "request_conflict"

        other = client.post(
            "/api/v1/plan-jobs",
            json=_payload("request-" + "6" * 24),
        )
        assert other.status_code == 409
        assert other.json()["error"]["code"] == "job_in_progress"

        record = app.state.job_manager.store.load_job(first_body["jobId"])
        assert record is not None
        assert record["clientRequestId"] == original["clientRequestId"]
        assert record["request"] == {"lines": original["lines"]}
        serialized_response = first.text + duplicate.text
        assert original["clientRequestId"] not in serialized_response

        current = client.get(
            f"/api/v1/plan-jobs/{first_body['jobId']}"
        ).json()
        assert current["serverTime"].endswith("Z")
        datetime.fromisoformat(
            current["serverTime"].removesuffix("Z") + "+00:00"
        )
        assert original["clientRequestId"] not in json.dumps(current)

        runner.release.set()
        wait_for_terminal(client, first_body["jobId"])
        terminal_duplicate = client.post(
            "/api/v1/plan-jobs",
            json=original,
        )
        assert terminal_duplicate.status_code == 202
        assert terminal_duplicate.json()["jobId"] == first_body["jobId"]
        assert runner.run_count == 1


def test_client_request_dedupe_survives_backend_restart(
    config,
    plan_fixture,
) -> None:
    payload = _payload("request-" + "7" * 24)
    first_runner = FakeRunner(plan_fixture)
    with TestClient(create_app(config, runner=first_runner)) as client:
        first = client.post("/api/v1/plan-jobs", json=payload)
        job_id = first.json()["jobId"]
        assert wait_for_terminal(client, job_id)["status"] == "succeeded"
    assert first_runner.run_count == 1

    restarted_runner = FakeRunner(plan_fixture)
    with TestClient(create_app(config, runner=restarted_runner)) as client:
        duplicate = client.post("/api/v1/plan-jobs", json=payload)
        assert duplicate.status_code == 202
        assert duplicate.json()["jobId"] == job_id
        assert restarted_runner.run_count == 0

        changed = copy.deepcopy(payload)
        changed["lines"].reverse()
        conflict = client.post("/api/v1/plan-jobs", json=changed)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "request_conflict"
        assert restarted_runner.run_count == 0


def test_answer_receipts_are_bounded_lru_across_new_jobs(
    config,
    plan_fixture,
) -> None:
    runner = ClarifyingRunner(
        plan_fixture,
        (clarification_request(),),
    )
    app = create_app(config, runner=runner)
    app.state.job_manager.answer_receipt_limit = 2
    answered: list[tuple[str, dict]] = []

    with TestClient(app) as client:
        for index in range(2):
            created = client.post(
                "/api/v1/plan-jobs",
                json=_payload(f"request-lru-{index:020d}"),
            )
            job_id = created.json()["jobId"]
            action = _wait_for_status(
                client,
                job_id,
                "awaiting_clarification",
            )["userAction"]
            assert _answer(client, job_id, action).status_code == 200
            assert wait_for_terminal(client, job_id)["status"] == "succeeded"
            answered.append((job_id, action))

        # Read makes the first receipt most recently used.
        assert _answer(client, *answered[0]).status_code == 200

        created = client.post(
            "/api/v1/plan-jobs",
            json=_payload("request-lru-" + "9" * 20),
        )
        third_job = created.json()["jobId"]
        third_action = _wait_for_status(
            client,
            third_job,
            "awaiting_clarification",
        )["userAction"]
        assert _answer(client, third_job, third_action).status_code == 200
        assert wait_for_terminal(client, third_job)["status"] == "succeeded"

        assert len(app.state.job_manager._answer_receipts) == 2
        assert _answer(client, *answered[0]).status_code == 200
        evicted = _answer(client, *answered[1])
        assert evicted.status_code == 409
        assert evicted.json()["error"]["code"] == "clarification_conflict"


def test_answer_persistence_failure_does_not_accept_in_memory_only(
    config,
    plan_fixture,
) -> None:
    store = FailNextSaveStore(config.data_dir)
    request = clarification_request()
    runner = ClarifyingRunner(plan_fixture, (request,))
    app = create_app(config, runner=runner, store=store)

    with TestClient(app, raise_server_exceptions=False) as client:
        created = client.post(
            "/api/v1/plan-jobs",
            json=_payload("request-answer-save-failure-01"),
        )
        job_id = created.json()["jobId"]
        waiting = _wait_for_status(
            client,
            job_id,
            "awaiting_clarification",
        )
        action = waiting["userAction"]
        action_id = action["actionId"]

        store.fail_next_save = True
        failed = _answer(client, job_id, action)

        assert failed.status_code == 500
        assert failed.json()["error"]["code"] == "internal_error"
        assert action_id not in app.state.job_manager._answer_receipts
        pending = app.state.job_manager._pending_actions[job_id]
        assert pending.selected_option_id is None
        persisted = store.load_job(job_id)
        assert persisted is not None
        assert persisted["status"] == "awaiting_clarification"
        assert persisted["userAction"]["actionId"] == action_id

        retry = _answer(client, job_id, action)

        assert retry.status_code == 200
        assert retry.json()["status"] == "running"
        assert retry.json()["userAction"] is None
        assert wait_for_terminal(client, job_id)["status"] == "succeeded"
        assert runner.decisions == [request.options[0].decision]


def _request_lines() -> tuple[ShoppingLineInput, ...]:
    return (
        ShoppingLineInput(
            lineId="line-consent",
            text="молоко без СЗМЖ",
            requestedPackages=2,
        ),
        ShoppingLineInput(
            lineId="line-selected",
            text="хлеб",
            requestedPackages=1,
        ),
    )


def _linked_plan() -> dict:
    return {
        "items": [
            {
                "lineId": "line-selected",
                "originalText": "хлеб",
                "requestedPackages": 1,
            }
        ],
        "unresolvedLines": [
            {
                "lineId": "line-consent",
                "originalText": "молоко без СЗМЖ",
                "requestedPackages": 2,
                "reason": "material_difference_requires_consent",
            }
        ],
        "consentRequiredLines": [
            {
                "lineId": "line-consent",
                "originalText": "молоко без СЗМЖ",
                "requestedPackages": 2,
            }
        ],
    }


def test_plan_request_linkage_accepts_exact_consent_unresolved_pair() -> None:
    _validate_plan_lines(_linked_plan(), _request_lines())


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate_consent",
        "unknown_consent",
        "changed_text",
        "changed_packages",
        "wrong_unresolved_reason",
        "missing_consent",
    ],
)
def test_plan_request_linkage_rejects_invalid_consent_pairs(
    mutation: str,
) -> None:
    plan = _linked_plan()
    if mutation == "duplicate_consent":
        plan["consentRequiredLines"].append(
            copy.deepcopy(plan["consentRequiredLines"][0])
        )
    elif mutation == "unknown_consent":
        plan["consentRequiredLines"][0]["lineId"] = "line-unknown"
    elif mutation == "changed_text":
        plan["consentRequiredLines"][0]["originalText"] += "!"
    elif mutation == "changed_packages":
        plan["consentRequiredLines"][0]["requestedPackages"] = 1
    elif mutation == "wrong_unresolved_reason":
        plan["unresolvedLines"][0]["reason"] = "no_suitable_product"
    elif mutation == "missing_consent":
        plan["consentRequiredLines"] = []

    with pytest.raises(ValueError):
        _validate_plan_lines(plan, _request_lines())
