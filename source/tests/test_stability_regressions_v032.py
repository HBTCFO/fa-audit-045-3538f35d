from __future__ import annotations

from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from typing import Callable

import pytest

from foodagent_local_backend.jobs import JobManager
from foodagent_local_backend.storage import LocalFileStore
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.clarification_models import (
    SzmzhQueryState,
    parse_szmzh_query_state,
)
from kuper_browser_catalog.matcher_models import MilkFatSubstitute
from kuper_browser_catalog.trusted_attributes import (
    SAFETY_STOP_CODE,
    requires_manual_safety_check,
)

from conftest import FakeRunner
from test_blockers_v023 import (
    MILK_FIXTURE,
    _milk_szmzh_fixture,
    _pipeline_result,
    _recommend_without_proposal,
)
from test_stability_jobs_v031 import _request_model


@pytest.mark.parametrize(
    "query",
    (
        "врач\tзапретил молоко",
        "врач\u200bзапретил молоко",
        "мне нельзя молоко по\tздоровью",
        "молоко запретил врач",
        "молоко запретила врач",
        "молоко запрещено врачом",
    ),
)
def test_medical_separator_and_reverse_order_stops_before_pipeline(
    query: str,
) -> None:
    fixture = replace(
        MILK_FIXTURE,
        key="medical-separator-v032",
        original_query=query,
    )

    result, catalog, provider = _pipeline_result(fixture)

    assert requires_manual_safety_check(query) is True
    assert catalog.call_count == 0
    assert provider.call_count == 0
    assert result.api_call_count == 0
    assert result.ai_call_count == 0
    assert result.basket.unresolved_lines[0].reason == SAFETY_STOP_CODE


@pytest.mark.parametrize(
    "query",
    (
        "безлактозное молоко",
        "печенье без арахиса",
        "безглютеновый хлеб",
        "детское молоко с 6 месяцев",
    ),
)
def test_ordinary_product_phrases_remain_allowed_v032(query: str) -> None:
    assert requires_manual_safety_check(query) is False


@pytest.mark.parametrize(
    "name",
    (
        "Молоко содержит растительный заменитель молочного жира 1 л",
        "Молоко CЗМЖ 1 л",
        (
            "Молоко содержит растительный пищевой заменитель "
            "натурального молочного жира 1 л"
        ),
    ),
)
def test_catalog_substitute_adversarial_forms_require_consent(
    name: str,
) -> None:
    signals = CandidateSignalExtractor().extract(name)
    fixture = _milk_szmzh_fixture("молоко 2,5%")
    fixture = replace(
        fixture,
        items=(
            fixture.items[0],
            replace(fixture.items[1], name=name),
        ),
    )

    result = _recommend_without_proposal(fixture)
    alternatives = (
        *result.economically_useful_substitutions,
        *result.other_acceptable_substitutions,
    )

    assert signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS
    assert result.recommended is not None
    assert result.recommended.offer_id == fixture.items[0].offer_id
    candidate = next(
        value
        for value in alternatives
        if value.offer_id == fixture.items[1].offer_id
    )
    assert candidate.consent_required is True
    assert candidate.material_differences


@pytest.mark.parametrize(
    "query",
    (
        "не разрешён СЗМЖ",
        "не разрешен СЗМЖ",
        "исключить СЗМЖ",
        "не брать СЗМЖ",
        "СЗМЖ не нужен",
        "СЗМЖ\tне\u00a0нужен",
        "СЗМЖ\u200bне нужен",
        "СЗМЖ исключить",
        "СЗМЖ не брать",
        "не\u200bразрешён\u00a0СЗМЖ",
    ),
)
def test_szmzh_negation_never_falls_back_to_required(query: str) -> None:
    assert parse_szmzh_query_state(query) == SzmzhQueryState.FORBIDDEN


class _FailFirstSubmitExecutor:
    def __init__(self) -> None:
        self.calls = 0

    def submit(self, fn: Callable, *args) -> Future:
        del fn, args
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("synthetic submit failure")
        future: Future = Future()
        future.set_result(None)
        return future

    def shutdown(self, *, wait: bool, cancel_futures: bool) -> None:
        del wait, cancel_futures


class _RollbackFaultStore(LocalFileStore):
    """Reproduces simultaneous legacy delete and fallback-save failures."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.fail_next_save = False
        self.delete_calls = 0

    def delete_job(self, job_id: str) -> None:
        del job_id
        self.delete_calls += 1
        self.fail_next_save = True
        raise OSError("synthetic delete failure")

    def save_job(self, record: dict) -> None:
        if self.fail_next_save:
            self.fail_next_save = False
            raise OSError("synthetic fallback save failure")
        super().save_job(record)


class _FailActivationStore(LocalFileStore):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.save_calls = 0

    def save_job(self, record: dict) -> None:
        self.save_calls += 1
        if self.save_calls == 2:
            raise OSError("synthetic queued activation failure")
        super().save_job(record)


class _PendingThenImmediateExecutor:
    def __init__(self) -> None:
        self.calls = 0

    def submit(self, fn: Callable, *args) -> Future:
        self.calls += 1
        future: Future = Future()
        if self.calls == 1:
            return future
        try:
            future.set_result(fn(*args))
        except BaseException as error:
            future.set_exception(error)
        return future

    def shutdown(self, *, wait: bool, cancel_futures: bool) -> None:
        del wait, cancel_futures


def test_combined_submit_delete_and_fallback_failure_leaves_no_active_job(
    tmp_path: Path,
    plan_fixture: dict,
) -> None:
    store = _RollbackFaultStore(tmp_path / "data")
    executor = _FailFirstSubmitExecutor()
    manager = JobManager(
        store=store,
        runner=FakeRunner(plan_fixture),
        executor=executor,  # type: ignore[arg-type]
    )

    with pytest.raises(RuntimeError, match="submit failure"):
        manager.create(_request_model("request-v032-" + "1" * 20))

    assert manager.is_active() is False
    records = store.list_jobs()
    assert all(record["status"] != "queued" for record in records)
    assert not tuple(store.jobs_dir.glob(".*.tmp"))

    # A different logical request must not be blocked by a phantom job.
    created = manager.create(_request_model("request-v032-" + "2" * 20))
    assert created.job_id
    assert manager.is_active() is False
    manager.shutdown()


def test_queued_activation_failure_cancels_pending_worker_and_allows_next_job(
    tmp_path: Path,
    plan_fixture: dict,
) -> None:
    store = _FailActivationStore(tmp_path / "data")
    executor = _PendingThenImmediateExecutor()
    runner = FakeRunner(plan_fixture)
    manager = JobManager(
        store=store,
        runner=runner,
        executor=executor,  # type: ignore[arg-type]
    )

    with pytest.raises(OSError, match="activation failure"):
        manager.create(_request_model("request-v032-" + "3" * 20))

    assert manager.is_active() is False
    assert manager._events == {}
    assert manager._futures == {}
    assert all(
        record["status"] != "queued"
        for record in store.list_jobs()
    )
    assert not tuple(store.jobs_dir.glob(".*.tmp"))

    created = manager.create(_request_model("request-v032-" + "4" * 20))
    assert created.status.value == "succeeded"
    assert runner.run_count == 1
    manager.shutdown()
