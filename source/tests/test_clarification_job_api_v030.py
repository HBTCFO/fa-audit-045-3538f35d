from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import foodagent_local_backend.jobs as jobs_module
from foodagent_local_backend.app import create_app
from foodagent_local_backend.models import JobStage, JobStatus, utc_now
from foodagent_local_backend.pipeline import BrowserReadiness
from foodagent_local_backend.storage import LocalFileStore
from kuper_browser_catalog.clarification_models import (
    InternalClarificationOption,
    InternalClarificationRequest,
    UserVariantDecision,
)

from conftest import FakeRunner


def _payload(
    client_request_id: str = "request-clarification-000001",
) -> dict:
    return {
        "clientRequestId": client_request_id,
        "lines": [
            {
                "lineId": f"line-{index}",
                "text": f"кофе {index}",
                "requestedPackages": 1,
            }
            for index in range(1, 4)
        ]
    }


def _request(
    *,
    question: str = "Какой вариант вам нужен?",
    private_prefix: str = "private",
) -> InternalClarificationRequest:
    return InternalClarificationRequest(
        line_id="line-1",
        question=question,
        options=(
            InternalClarificationOption(
                label="Первый вариант",
                decision=UserVariantDecision(
                    allowed_group_ids=(f"{private_prefix}-group-a",)
                ),
            ),
            InternalClarificationOption(
                label="Второй вариант",
                decision=UserVariantDecision(
                    allowed_group_ids=(f"{private_prefix}-group-b",)
                ),
            ),
            InternalClarificationOption(
                label="Неважно — выберите выгоднее",
                decision=UserVariantDecision(choose_best=True),
            ),
        ),
    )


class ClarifyingRunner:
    def __init__(
        self,
        plan_fixture: dict,
        requests: tuple[InternalClarificationRequest, ...],
    ) -> None:
        self.delegate = FakeRunner(plan_fixture)
        self.requests = requests
        self.decisions: list[UserVariantDecision] = []
        self.started = threading.Event()
        self.finished = threading.Event()

    def inspect_browser(self) -> BrowserReadiness:
        return BrowserReadiness(True, True)

    def run(
        self,
        lines,
        *,
        progress,
        cancel_event,
        clarification_callback=None,
    ):
        self.started.set()
        try:
            if clarification_callback is None:
                raise AssertionError("clarification callback is required")
            for request in self.requests:
                self.decisions.append(clarification_callback(request))
            return self.delegate.run(
                lines,
                progress=progress,
                cancel_event=cancel_event,
            )
        finally:
            self.finished.set()


def _wait_for_status(
    client: TestClient,
    job_id: str,
    expected: str,
    *,
    timeout: float = 3.0,
) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/plan-jobs/{job_id}")
        assert response.status_code == 200
        last = response.json()
        if last["status"] == expected:
            return last
        time.sleep(0.005)
    raise AssertionError(
        f"job did not reach {expected}; last state was {last}"
    )


def _answer(
    client: TestClient,
    job_id: str,
    action: dict,
    option_index: int = 0,
):
    return client.post(
        (
            f"/api/v1/plan-jobs/{job_id}/user-actions/"
            f"{action['actionId']}"
        ),
        json={"optionId": action["options"][option_index]["optionId"]},
    )


def test_public_action_wait_answer_and_idempotent_receipt_are_safe(
    config,
    plan_fixture,
) -> None:
    request = _request(private_prefix="never-persist-this")
    runner = ClarifyingRunner(plan_fixture, (request,))
    app = create_app(config, runner=runner)

    with TestClient(app) as client:
        created = client.post("/api/v1/plan-jobs", json=_payload())
        job_id = created.json()["jobId"]
        waiting = _wait_for_status(
            client,
            job_id,
            JobStatus.AWAITING_CLARIFICATION.value,
        )

        assert waiting["stage"] == "waiting_for_clarification"
        assert waiting["stateCode"] == "waiting_for_clarification"
        action = waiting["userAction"]
        assert set(action) == {
            "actionId",
            "type",
            "lineId",
            "question",
            "options",
            "expiresAt",
        }
        assert action["type"] == "choose_product_variant"
        assert action["lineId"] == "line-1"
        assert all(
            set(option) == {"optionId", "label"}
            for option in action["options"]
        )

        job_path = (
            app.state.job_manager.store.jobs_dir / f"{job_id}.json"
        )
        on_disk = job_path.read_text(encoding="utf-8")
        assert "never-persist-this" not in on_disk
        assert "allowed_group_ids" not in on_disk
        assert "choose_best" not in on_disk

        invalid = client.post(
            (
                f"/api/v1/plan-jobs/{job_id}/user-actions/"
                f"{action['actionId']}"
            ),
            json={
                "optionId": action["options"][0]["optionId"],
                "unexpected": True,
            },
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "internal_error"

        answered = _answer(client, job_id, action)
        assert answered.status_code == 200
        assert answered.json()["status"] == "running"
        assert answered.json()["userAction"] is None

        duplicate = _answer(client, job_id, action)
        assert duplicate.status_code == 200
        assert "traceback" not in duplicate.text.lower()

        conflict = _answer(client, job_id, action, 1)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "clarification_conflict"

        finished = _wait_for_status(
            client,
            job_id,
            JobStatus.SUCCEEDED.value,
        )
        assert finished["userAction"] is None
        assert runner.decisions == [request.options[0].decision]


def test_sequential_actions_keep_same_job_active(
    config,
    plan_fixture,
) -> None:
    first_request = _request(private_prefix="first")
    second_request = _request(
        question="Какой второй вариант вам нужен?",
        private_prefix="second",
    )
    runner = ClarifyingRunner(
        plan_fixture,
        (first_request, second_request),
    )

    with TestClient(create_app(config, runner=runner)) as client:
        created = client.post("/api/v1/plan-jobs", json=_payload()).json()
        job_id = created["jobId"]
        first = _wait_for_status(
            client,
            job_id,
            JobStatus.AWAITING_CLARIFICATION.value,
        )["userAction"]

        blocked = client.post(
            "/api/v1/plan-jobs",
            json=_payload("request-clarification-blocked-02"),
        )
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "job_in_progress"

        assert _answer(client, job_id, first, 1).status_code == 200
        second = _wait_for_status(
            client,
            job_id,
            JobStatus.AWAITING_CLARIFICATION.value,
        )["userAction"]
        assert second["actionId"] != first["actionId"]

        old_receipt = _answer(client, job_id, first, 1)
        assert old_receipt.status_code == 200
        assert old_receipt.json()["userAction"]["actionId"] == (
            second["actionId"]
        )

        assert _answer(client, job_id, second, 2).status_code == 200
        _wait_for_status(client, job_id, JobStatus.SUCCEEDED.value)
        assert runner.decisions == [
            first_request.options[1].decision,
            second_request.options[2].decision,
        ]


def test_unknown_answer_conflicts_and_cancel_wakes_waiter(
    config,
    plan_fixture,
) -> None:
    runner = ClarifyingRunner(plan_fixture, (_request(),))
    with TestClient(create_app(config, runner=runner)) as client:
        job_id = client.post(
            "/api/v1/plan-jobs",
            json=_payload(),
        ).json()["jobId"]
        action = _wait_for_status(
            client,
            job_id,
            JobStatus.AWAITING_CLARIFICATION.value,
        )["userAction"]

        unknown_action = client.post(
            (
                f"/api/v1/plan-jobs/{job_id}/user-actions/"
                f"action-{'f' * 24}"
            ),
            json={"optionId": action["options"][0]["optionId"]},
        )
        assert unknown_action.status_code == 409
        assert unknown_action.json()["error"]["code"] == (
            "clarification_conflict"
        )

        unknown_option = client.post(
            (
                f"/api/v1/plan-jobs/{job_id}/user-actions/"
                f"{action['actionId']}"
            ),
            json={"optionId": f"option-{'f' * 24}"},
        )
        assert unknown_option.status_code == 409

        cancelled = client.post(
            f"/api/v1/plan-jobs/{job_id}/cancel"
        )
        assert cancelled.status_code == 202
        finished = _wait_for_status(
            client,
            job_id,
            JobStatus.CANCELLED.value,
        )
        assert finished["userAction"] is None
        assert runner.finished.wait(1)


def test_expiration_fails_job_and_late_answer_is_safe_conflict(
    config,
    plan_fixture,
) -> None:
    runner = ClarifyingRunner(plan_fixture, (_request(),))
    app = create_app(config, runner=runner)
    app.state.job_manager.clarification_timeout_seconds = 0.15

    with TestClient(app) as client:
        job_id = client.post(
            "/api/v1/plan-jobs",
            json=_payload(),
        ).json()["jobId"]
        action = _wait_for_status(
            client,
            job_id,
            JobStatus.AWAITING_CLARIFICATION.value,
        )["userAction"]
        failed = _wait_for_status(
            client,
            job_id,
            JobStatus.FAILED.value,
        )
        assert failed["stateCode"] == "clarification_expired"
        assert failed["errorCode"] == "clarification_expired"
        assert failed["userAction"] is None

        late = _answer(client, job_id, action)
        assert late.status_code == 409
        assert late.json()["error"]["code"] == "clarification_expired"
        assert "traceback" not in late.text.lower()


def test_restart_expires_waiting_job_and_clears_public_action(
    tmp_path: Path,
) -> None:
    store = LocalFileStore(tmp_path)
    job_id = "job-" + "7" * 24
    store.save_job(
        {
            "jobId": job_id,
            "status": JobStatus.AWAITING_CLARIFICATION.value,
            "stage": JobStage.WAITING_FOR_CLARIFICATION.value,
            "processedLines": 0,
            "totalLines": 1,
            "stateCode": "waiting_for_clarification",
            "planId": None,
            "errorCode": None,
            "createdAt": utc_now(),
            "startedAt": utc_now(),
            "completedAt": None,
            "request": _payload(),
            "userAction": {
                "actionId": "action-" + "8" * 24,
                "type": "choose_product_variant",
                "lineId": "line-1",
                "question": "Какой вариант вам нужен?",
                "options": [
                    {
                        "optionId": "option-" + "9" * 24,
                        "label": "Первый вариант",
                    },
                    {
                        "optionId": "option-" + "a" * 24,
                        "label": "Второй вариант",
                    },
                ],
                "expiresAt": "2099-01-01T00:00:00Z",
            },
        }
    )

    recovered = LocalFileStore(tmp_path).load_job(job_id)
    assert recovered is not None
    assert recovered["status"] == "failed"
    assert recovered["stage"] == "completed"
    assert recovered["stateCode"] == "clarification_expired"
    assert recovered["errorCode"] == "clarification_expired"
    assert recovered["userAction"] is None


def test_shutdown_expires_a_job_waiting_on_the_condition(
    config,
    plan_fixture,
) -> None:
    runner = ClarifyingRunner(plan_fixture, (_request(),))
    app = create_app(config, runner=runner)
    job_id: str
    with TestClient(app) as client:
        job_id = client.post(
            "/api/v1/plan-jobs",
            json=_payload(),
        ).json()["jobId"]
        _wait_for_status(
            client,
            job_id,
            JobStatus.AWAITING_CLARIFICATION.value,
        )

    assert runner.finished.wait(1)
    record = app.state.job_manager.store.load_job(job_id)
    assert record is not None
    assert record["status"] == "failed"
    assert record["stateCode"] == "clarification_expired"
    assert record["errorCode"] == "clarification_expired"
    assert record["userAction"] is None
    serialized = json.dumps(record, ensure_ascii=False).lower()
    assert "traceback" not in serialized


def test_unknown_action_for_missing_job_is_safe_conflict(
    config,
) -> None:
    with TestClient(create_app(config, runner=FakeRunner({}))) as client:
        response = client.post(
            (
                f"/api/v1/plan-jobs/job-{'1' * 24}/user-actions/"
                f"action-{'2' * 24}"
            ),
            json={"optionId": f"option-{'3' * 24}"},
        )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "clarification_conflict"


def test_cancel_during_plan_validation_cannot_be_overwritten_by_success(
    config,
    plan_fixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    validation_started = threading.Event()
    release_validation = threading.Event()
    original_validate = jobs_module.validate_pwa_plan_v11

    def blocking_validate(plan):
        validation_started.set()
        assert release_validation.wait(1)
        return original_validate(plan)

    monkeypatch.setattr(
        jobs_module,
        "validate_pwa_plan_v11",
        blocking_validate,
    )
    app = create_app(config, runner=FakeRunner(plan_fixture))
    with TestClient(app) as client:
        job_id = client.post(
            "/api/v1/plan-jobs",
            json=_payload(),
        ).json()["jobId"]
        assert validation_started.wait(1)

        cancelled = client.post(f"/api/v1/plan-jobs/{job_id}/cancel")
        assert cancelled.status_code == 202
        release_validation.set()
        finished = _wait_for_status(
            client,
            job_id,
            JobStatus.CANCELLED.value,
        )

    assert finished["planId"] is None
    assert not list(app.state.job_manager.store.plans_dir.glob("*.json"))
