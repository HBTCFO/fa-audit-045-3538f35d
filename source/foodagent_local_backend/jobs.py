from __future__ import annotations

import json
import secrets
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Condition, Event, RLock
from time import monotonic
from typing import Any

from kuper_browser_catalog.clarification_models import (
    ClarificationCancelledError,
    ClarificationExpiredError,
    InternalClarificationRequest,
    UserVariantDecision,
)

from .diagnostics import CreateJobDiagnostics
from .errors import (
    ClarificationConflictError,
    JobInProgressError,
    PipelineCancelled,
    RequestConflictError,
    SafeBackendError,
)
from .models import (
    JobStage,
    JobStatus,
    JobView,
    PlanJobCreateRequest,
    ShoppingLineInput,
    UserActionOptionView,
    UserActionView,
    utc_now,
)
from .pipeline import (
    BrowserReadiness,
    ClarificationCallback,
    PipelineRunner,
)
from .plan_contract import validate_pwa_plan_v11
from .storage import LocalFileStore


ACTIVE_STATUSES = {
    JobStatus.QUEUED.value,
    JobStatus.RUNNING.value,
    JobStatus.AWAITING_CLARIFICATION.value,
}
TERMINAL_STATUSES = {
    JobStatus.NEEDS_USER_ACTION.value,
    JobStatus.SUCCEEDED.value,
    JobStatus.FAILED.value,
    JobStatus.CANCELLED.value,
}
DEFAULT_CLARIFICATION_TIMEOUT_SECONDS = 15 * 60.0
DEFAULT_ANSWER_RECEIPT_LIMIT = 256


@dataclass
class _PendingClarification:
    action_id: str
    option_decisions: dict[str, UserVariantDecision]
    deadline: float
    resume_stage: str
    selected_option_id: str | None = None


@dataclass(frozen=True)
class _AnswerReceipt:
    job_id: str
    option_id: str


def _validate_plan_lines(
    plan: dict[str, Any],
    lines: tuple[ShoppingLineInput, ...],
) -> None:
    expected = {
        line.line_id: (line.text, line.requested_packages) for line in lines
    }
    received: dict[str, tuple[object, object]] = {}
    consent_unresolved_ids: set[str] = set()
    for group_name in ("items", "unresolvedLines"):
        group = plan.get(group_name)
        if not isinstance(group, list):
            raise ValueError("invalid plan line group")
        for row in group:
            if not isinstance(row, dict):
                raise ValueError("invalid plan line")
            line_id = row.get("lineId")
            if not isinstance(line_id, str) or line_id in received:
                raise ValueError("invalid or duplicate plan lineId")
            received[line_id] = (
                row.get("originalText"),
                row.get("requestedPackages"),
            )
            if (
                group_name == "unresolvedLines"
                and row.get("reason")
                == "material_difference_requires_consent"
            ):
                consent_unresolved_ids.add(line_id)
    if received != expected:
        raise ValueError("plan lines do not match the requested list")

    consent_group = plan.get("consentRequiredLines")
    if not isinstance(consent_group, list):
        raise ValueError("invalid consent line group")
    consent_ids: set[str] = set()
    for row in consent_group:
        if not isinstance(row, dict):
            raise ValueError("invalid consent line")
        line_id = row.get("lineId")
        if (
            not isinstance(line_id, str)
            or line_id in consent_ids
            or line_id not in expected
        ):
            raise ValueError("invalid or duplicate consent lineId")
        if (
            row.get("originalText"),
            row.get("requestedPackages"),
        ) != expected[line_id]:
            raise ValueError("consent line does not match the request")
        consent_ids.add(line_id)
    if consent_ids != consent_unresolved_ids:
        raise ValueError("consent and unresolved lines do not match")


def _canonical_lines(lines: tuple[ShoppingLineInput, ...]) -> str:
    return json.dumps(
        {
            "lines": [
                line.model_dump(by_alias=True)
                for line in lines
            ]
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _canonical_stored_request(record: dict[str, Any]) -> str | None:
    request = record.get("request")
    if not isinstance(request, dict):
        return None
    lines = request.get("lines")
    if not isinstance(lines, list):
        return None
    try:
        return json.dumps(
            {"lines": lines},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        return None


class JobManager:
    def __init__(
        self,
        *,
        store: LocalFileStore,
        runner: PipelineRunner,
        diagnostics: CreateJobDiagnostics | None = None,
        executor: ThreadPoolExecutor | None = None,
        clarification_timeout_seconds: float = (
            DEFAULT_CLARIFICATION_TIMEOUT_SECONDS
        ),
        answer_receipt_limit: int = DEFAULT_ANSWER_RECEIPT_LIMIT,
    ) -> None:
        if clarification_timeout_seconds <= 0:
            raise ValueError("clarification_timeout_seconds must be positive")
        if (
            isinstance(answer_receipt_limit, bool)
            or answer_receipt_limit <= 0
        ):
            raise ValueError("answer_receipt_limit must be positive")
        self.store = store
        self.runner = runner
        self.diagnostics = diagnostics or CreateJobDiagnostics(
            enabled=False,
            data_dir=store.root,
            project_root=Path(__file__).resolve().parents[1],
        )
        self.executor = executor or ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="foodagent-plan-worker",
        )
        self.clarification_timeout_seconds = clarification_timeout_seconds
        self.answer_receipt_limit = answer_receipt_limit
        self._lock = RLock()
        self._condition = Condition(self._lock)
        self._events: dict[str, Event] = {}
        self._futures: dict[str, Future] = {}
        self._pending_actions: dict[str, _PendingClarification] = {}
        self._answer_receipts: OrderedDict[str, _AnswerReceipt] = (
            OrderedDict()
        )
        self._shutdown_requested = False

    def _active_record(self) -> dict[str, Any] | None:
        for record in self.store.list_jobs():
            if record.get("status") in ACTIVE_STATUSES:
                return record
        return None

    def is_active(self) -> bool:
        with self._lock:
            return self._active_record() is not None

    def inspect_browser(self) -> BrowserReadiness:
        return self.runner.inspect_browser()

    def _find_client_request_locked(
        self,
        client_request_id: str,
        canonical_request: str,
    ) -> dict[str, Any] | None:
        matches = [
            record
            for record in self.store.list_jobs()
            if record.get("clientRequestId") == client_request_id
        ]
        if not matches:
            return None
        if any(
            _canonical_stored_request(record) != canonical_request
            for record in matches
        ):
            raise RequestConflictError()
        return max(
            matches,
            key=lambda record: (
                str(record.get("createdAt", "")),
                str(record.get("jobId", "")),
            ),
        )

    def _future_completed(
        self,
        job_id: str,
        future: Future,
    ) -> None:
        with self._condition:
            if self._futures.get(job_id) is future:
                self._futures.pop(job_id, None)
                self._events.pop(job_id, None)
            self._condition.notify_all()

    @staticmethod
    def _view(record: dict[str, Any]) -> JobView:
        public = {
            key: record.get(key)
            for key in (
                "jobId",
                "status",
                "stage",
                "processedLines",
                "totalLines",
                "stateCode",
                "planId",
                "errorCode",
                "createdAt",
                "startedAt",
                "completedAt",
                "userAction",
            )
        }
        return JobView.model_validate(public)

    def create(
        self,
        request: PlanJobCreateRequest,
        *,
        correlation_id: str | None = None,
    ) -> JobView:
        diagnostic_id = (
            correlation_id or self.diagnostics.new_correlation_id()
        )
        stage = "active_job_check"
        with self._lock:
            try:
                lines = tuple(request.lines)
                canonical_request = _canonical_lines(lines)
                existing = self._find_client_request_locked(
                    request.client_request_id,
                    canonical_request,
                )
                if existing is not None:
                    return self._view(existing)
                if self._active_record() is not None:
                    raise JobInProgressError()
                stage = "job_id_generation"
                job_id = "job-" + secrets.token_hex(12)
                stage = "record_build"
                created_at = utc_now()
                # Persist a non-active tombstone before asking the executor to
                # accept work. If submit or any later activation step fails,
                # the durable record is already terminal and can never block a
                # following job. The same clientRequestId still resolves to
                # this one safe record.
                record: dict[str, Any] = {
                    "jobId": job_id,
                    "status": JobStatus.FAILED.value,
                    "stage": JobStage.COMPLETED.value,
                    "processedLines": 0,
                    "totalLines": len(request.lines),
                    "stateCode": "internal_error",
                    "planId": None,
                    "errorCode": "internal_error",
                    "createdAt": created_at,
                    "startedAt": None,
                    "completedAt": created_at,
                    "userAction": None,
                    "clientRequestId": request.client_request_id,
                    "request": {
                        "lines": [
                            line.model_dump(by_alias=True)
                            for line in lines
                        ]
                    },
                }
                stage = "persist_job_record"
                self.store.save_job(record)
                stage = "enqueue_background_task"
                event = Event()
                self._events[job_id] = event
                try:
                    future = self.executor.submit(
                        self._execute,
                        job_id,
                        lines,
                        event,
                    )
                except Exception:
                    event.set()
                    self._events.pop(job_id, None)
                    self._futures.pop(job_id, None)
                    raise
                self._futures[job_id] = future
                # add_done_callback also runs immediately for an already
                # completed Future. This closes both sides of the race where
                # _execute finishes before or just after this map assignment.
                future.add_done_callback(
                    lambda completed, current_job_id=job_id: (
                        self._future_completed(
                            current_job_id, completed
                        )
                    )
                )
                # A normal ThreadPoolExecutor worker cannot enter _execute's
                # first locked update until this create transaction releases
                # the manager lock. Synchronous test executors may complete
                # here; in that case their already-terminal record wins.
                if not future.done():
                    stage = "activate_queued_job"
                    record.update(
                        {
                            "status": JobStatus.QUEUED.value,
                            "stage": JobStage.CHECKING_BROWSER.value,
                            "stateCode": "queued",
                            "errorCode": None,
                            "completedAt": None,
                        }
                    )
                    try:
                        self.store.save_job(record)
                    except Exception:
                        # The durable tombstone remains terminal when the
                        # atomic replacement fails. The worker sees the event
                        # before any catalog/provider operation.
                        event.set()
                        if future.cancel():
                            self._events.pop(job_id, None)
                            self._futures.pop(job_id, None)
                        raise
                else:
                    stored = self.store.load_job(job_id)
                    if stored is not None:
                        record = stored
                stage = "serialize_job_view"
                return self._view(record)
            except (JobInProgressError, RequestConflictError):
                raise
            except Exception as exc:
                self.diagnostics.record_exception(
                    stage=stage,
                    exception=exc,
                    correlation_id=diagnostic_id,
                    fallback_file="foodagent_local_backend/jobs.py",
                    fallback_function="create",
                    fallback_line=119,
                )
                raise

    def _update(self, job_id: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            record = self.store.load_job(job_id)
            if record is None:
                raise KeyError(job_id)
            record.update(changes)
            self.store.save_job(record)
            return record

    def _terminal_update_or_remove(
        self,
        job_id: str,
        **changes: Any,
    ) -> None:
        try:
            self._update(job_id, **changes)
        except Exception:
            try:
                self.store.delete_job(job_id)
            except Exception:
                pass

    @staticmethod
    def _public_expiry(timeout_seconds: float) -> str:
        expires = datetime.now(timezone.utc) + timedelta(
            seconds=timeout_seconds
        )
        return (
            expires.isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )

    def _expire_clarification_locked(
        self,
        job_id: str,
    ) -> dict[str, Any]:
        record = self.store.load_job(job_id)
        if record is None:
            raise KeyError(job_id)
        record.update(
            {
                "status": JobStatus.FAILED.value,
                "stage": JobStage.COMPLETED.value,
                "stateCode": "clarification_expired",
                "errorCode": "clarification_expired",
                "completedAt": utc_now(),
                "userAction": None,
            }
        )
        self.store.save_job(record)
        self._pending_actions.pop(job_id, None)
        self._condition.notify_all()
        return record

    def _request_clarification(
        self,
        job_id: str,
        lines: tuple[ShoppingLineInput, ...],
        cancel_event: Event,
        request: InternalClarificationRequest,
    ) -> UserVariantDecision:
        if not isinstance(request, InternalClarificationRequest):
            raise TypeError("invalid clarification request")
        with self._condition:
            if self._shutdown_requested:
                raise ClarificationExpiredError()
            if cancel_event.is_set():
                raise ClarificationCancelledError()
            if request.line_id not in {line.line_id for line in lines}:
                raise ValueError("clarification line is not part of the job")
            record = self.store.load_job(job_id)
            if record is None:
                raise KeyError(job_id)
            if job_id in self._pending_actions:
                raise RuntimeError("job already has a pending clarification")

            action_id = "action-" + secrets.token_hex(12)
            option_views: list[UserActionOptionView] = []
            option_decisions: dict[str, UserVariantDecision] = {}
            for internal_option in request.options:
                if not isinstance(
                    internal_option.decision,
                    UserVariantDecision,
                ):
                    raise TypeError("invalid clarification decision")
                option_id = "option-" + secrets.token_hex(12)
                option_views.append(
                    UserActionOptionView(
                        optionId=option_id,
                        label=internal_option.label,
                    )
                )
                option_decisions[option_id] = internal_option.decision

            public_action = UserActionView(
                actionId=action_id,
                type="choose_product_variant",
                lineId=request.line_id,
                question=request.question,
                options=option_views,
                expiresAt=self._public_expiry(
                    self.clarification_timeout_seconds
                ),
            )
            resume_stage = str(
                record.get("stage") or JobStage.MATCHING_PRODUCTS.value
            )
            pending = _PendingClarification(
                action_id=action_id,
                option_decisions=option_decisions,
                deadline=(
                    monotonic() + self.clarification_timeout_seconds
                ),
                resume_stage=resume_stage,
            )
            self._pending_actions[job_id] = pending
            record.update(
                {
                    "status": JobStatus.AWAITING_CLARIFICATION.value,
                    "stage": JobStage.WAITING_FOR_CLARIFICATION.value,
                    "stateCode": "waiting_for_clarification",
                    "errorCode": None,
                    "completedAt": None,
                    "userAction": public_action.model_dump(by_alias=True),
                }
            )
            self.store.save_job(record)
            self._condition.notify_all()

            while pending.selected_option_id is None:
                if self._shutdown_requested:
                    raise ClarificationExpiredError()
                if cancel_event.is_set():
                    self._pending_actions.pop(job_id, None)
                    raise ClarificationCancelledError()
                remaining = pending.deadline - monotonic()
                if remaining <= 0:
                    self._expire_clarification_locked(job_id)
                    raise ClarificationExpiredError()
                self._condition.wait(timeout=remaining)

            if cancel_event.is_set() or self._shutdown_requested:
                self._pending_actions.pop(job_id, None)
                raise ClarificationCancelledError()
            self._pending_actions.pop(job_id, None)
            return pending.option_decisions[pending.selected_option_id]

    def _run_pipeline(
        self,
        job_id: str,
        lines: tuple[ShoppingLineInput, ...],
        cancel_event: Event,
        progress,
    ) -> dict:
        clarification_callback: ClarificationCallback = (
            lambda request: self._request_clarification(
                job_id,
                lines,
                cancel_event,
                request,
            )
        )
        return self.runner.run(
            lines,
            progress=progress,
            cancel_event=cancel_event,
            clarification_callback=clarification_callback,
        )

    def _execute(
        self,
        job_id: str,
        lines: tuple[ShoppingLineInput, ...],
        cancel_event: Event,
    ) -> None:
        def progress(stage: JobStage, processed: int) -> None:
            if cancel_event.is_set():
                raise PipelineCancelled()
            self._update(
                job_id,
                stage=stage.value,
                processedLines=max(0, min(processed, len(lines))),
                stateCode=stage.value,
            )

        try:
            if cancel_event.is_set():
                raise PipelineCancelled()
            self._update(
                job_id,
                status=JobStatus.RUNNING.value,
                stage=JobStage.CHECKING_BROWSER.value,
                stateCode="checking_browser",
                startedAt=utc_now(),
                userAction=None,
            )
            plan = self._run_pipeline(
                job_id,
                lines,
                cancel_event,
                progress,
            )
            if cancel_event.is_set():
                raise PipelineCancelled()
            checked = validate_pwa_plan_v11(plan)
            _validate_plan_lines(checked, lines)
            # The cancellation check, plan persistence and terminal state
            # transition share the same lock. This gives cancel/success a
            # deterministic linearization point and prevents a late success
            # from overwriting an accepted cancellation.
            with self._condition:
                if cancel_event.is_set():
                    raise PipelineCancelled()
                self.store.save_plan(checked)
                self._update(
                    job_id,
                    status=JobStatus.SUCCEEDED.value,
                    stage=JobStage.COMPLETED.value,
                    processedLines=len(lines),
                    stateCode="completed",
                    planId=checked["planId"],
                    completedAt=utc_now(),
                    userAction=None,
                )
        except (PipelineCancelled, ClarificationCancelledError):
            self._terminal_update_or_remove(
                job_id,
                status=JobStatus.CANCELLED.value,
                stage=JobStage.COMPLETED.value,
                stateCode="cancelled",
                completedAt=utc_now(),
                userAction=None,
            )
        except ClarificationExpiredError:
            with self._condition:
                record = self.store.load_job(job_id)
                if (
                    record is not None
                    and record.get("errorCode") != "clarification_expired"
                ):
                    self._terminal_update_or_remove(
                        job_id,
                        status=JobStatus.FAILED.value,
                        stage=JobStage.COMPLETED.value,
                        stateCode="clarification_expired",
                        errorCode="clarification_expired",
                        completedAt=utc_now(),
                        userAction=None,
                    )
        except SafeBackendError as exc:
            self._terminal_update_or_remove(
                job_id,
                status=(
                    JobStatus.NEEDS_USER_ACTION.value
                    if exc.needs_user_action
                    else JobStatus.FAILED.value
                ),
                stage=JobStage.COMPLETED.value,
                stateCode=exc.code,
                errorCode=exc.code,
                completedAt=utc_now(),
                userAction=None,
            )
        except Exception:
            self._terminal_update_or_remove(
                job_id,
                status=JobStatus.FAILED.value,
                stage=JobStage.COMPLETED.value,
                stateCode="internal_error",
                errorCode="internal_error",
                completedAt=utc_now(),
                userAction=None,
            )
        finally:
            with self._condition:
                self._pending_actions.pop(job_id, None)
                self._events.pop(job_id, None)
                self._futures.pop(job_id, None)
                self._condition.notify_all()

    def get(self, job_id: str) -> JobView | None:
        record = self.store.load_job(job_id)
        return self._view(record) if record else None

    def submit_user_action(
        self,
        job_id: str,
        action_id: str,
        option_id: str,
    ) -> JobView | None:
        with self._condition:
            record = self.store.load_job(job_id)
            if record is None:
                return None

            receipt = self._answer_receipts.get(action_id)
            if receipt is not None:
                if (
                    receipt.job_id != job_id
                    or receipt.option_id != option_id
                ):
                    raise ClarificationConflictError()
                self._answer_receipts.move_to_end(action_id)
                return self._view(record)

            pending = self._pending_actions.get(job_id)
            if (
                record.get("status")
                != JobStatus.AWAITING_CLARIFICATION.value
                or pending is None
                or pending.action_id != action_id
            ):
                if record.get("errorCode") == "clarification_expired":
                    raise ClarificationConflictError(
                        "clarification_expired"
                    )
                raise ClarificationConflictError()
            if monotonic() >= pending.deadline:
                self._expire_clarification_locked(job_id)
                raise ClarificationConflictError("clarification_expired")
            if option_id not in pending.option_decisions:
                raise ClarificationConflictError()

            record.update(
                {
                    "status": JobStatus.RUNNING.value,
                    "stage": pending.resume_stage,
                    "stateCode": pending.resume_stage,
                    "errorCode": None,
                    "completedAt": None,
                    "userAction": None,
                }
            )
            self.store.save_job(record)
            self._answer_receipts[action_id] = _AnswerReceipt(
                job_id=job_id,
                option_id=option_id,
            )
            self._answer_receipts.move_to_end(action_id)
            while (
                len(self._answer_receipts)
                > self.answer_receipt_limit
            ):
                self._answer_receipts.popitem(last=False)
            pending.selected_option_id = option_id
            self._condition.notify_all()
            return self._view(record)

    def cancel(self, job_id: str) -> JobView | None:
        with self._condition:
            record = self.store.load_job(job_id)
            if record is None:
                return None
            if record["status"] in TERMINAL_STATUSES:
                return self._view(record)
            event = self._events.get(job_id)
            if event:
                event.set()
            pending = self._pending_actions.get(job_id)
            if pending is not None:
                record.update(
                    {
                        "status": JobStatus.RUNNING.value,
                        "stage": pending.resume_stage,
                        "userAction": None,
                    }
                )
            future = self._futures.get(job_id)
            if future and future.cancel():
                record.update(
                    {
                        "status": JobStatus.CANCELLED.value,
                        "stage": JobStage.COMPLETED.value,
                        "stateCode": "cancelled",
                        "completedAt": utc_now(),
                        "userAction": None,
                    }
                )
                self._pending_actions.pop(job_id, None)
                self._events.pop(job_id, None)
                self._futures.pop(job_id, None)
                self.store.save_job(record)
            else:
                record["stateCode"] = "cancellation_requested"
                record["userAction"] = None
                self.store.save_job(record)
            self._condition.notify_all()
            return self._view(record)

    def load_plan(self, plan_id: str) -> dict[str, Any] | None:
        return self.store.load_plan(plan_id)

    def shutdown(self) -> None:
        with self._condition:
            self._shutdown_requested = True
            for event in self._events.values():
                event.set()
            # A waiting action cannot be resumed after process restart because
            # its private option mapping is intentionally memory-only.
            for job_id in tuple(self._pending_actions):
                self._expire_clarification_locked(job_id)
            self._condition.notify_all()
        self.executor.shutdown(wait=True, cancel_futures=True)
        with self._condition:
            for record in self.store.list_jobs():
                if record.get("status") not in ACTIVE_STATUSES:
                    continue
                record.update(
                    {
                        "status": JobStatus.CANCELLED.value,
                        "stage": JobStage.COMPLETED.value,
                        "stateCode": "cancelled",
                        "completedAt": utc_now(),
                        "userAction": None,
                    }
                )
                self.store.save_job(record)
            self._pending_actions.clear()
            self._answer_receipts.clear()
            self._events.clear()
            self._futures.clear()
            self._condition.notify_all()
