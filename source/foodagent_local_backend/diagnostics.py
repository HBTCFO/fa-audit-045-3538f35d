from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from types import TracebackType


CREATE_JOB_REASON_CODES = {
    "active_job_check": "active_job_check_failed",
    "job_id_generation": "job_id_generation_failed",
    "record_build": "job_record_build_failed",
    "persist_job_record": "job_persistence_failed",
    "enqueue_background_task": "job_enqueue_failed",
    "serialize_job_view": "job_view_serialization_failed",
    "serialize_response": "job_response_serialization_failed",
    "request_validation": "request_validation_failed",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(
        timespec="seconds"
    ).replace("+00:00", "Z")


class CreateJobDiagnostics:
    """Writes a bounded, payload-free diagnostic event for create_job."""

    def __init__(
        self,
        *,
        enabled: bool,
        data_dir: Path,
        project_root: Path,
    ) -> None:
        self.enabled = enabled
        self.path = data_dir / "diagnostics" / "create-job.jsonl"
        self.project_root = project_root.resolve()
        self._lock = RLock()

    @staticmethod
    def new_correlation_id() -> str:
        return "diag-" + secrets.token_hex(12)

    def _project_location(
        self,
        traceback: TracebackType | None,
        *,
        fallback_file: str,
        fallback_function: str,
        fallback_line: int,
    ) -> tuple[str, str, int]:
        selected: tuple[str, str, int] | None = None
        current = traceback
        while current is not None:
            code = current.tb_frame.f_code
            try:
                relative = Path(code.co_filename).resolve().relative_to(
                    self.project_root
                )
            except (OSError, ValueError):
                current = current.tb_next
                continue
            if ".venv" not in relative.parts:
                selected = (
                    relative.as_posix(),
                    code.co_name,
                    current.tb_lineno,
                )
            current = current.tb_next
        return selected or (
            fallback_file,
            fallback_function,
            fallback_line,
        )

    def record_exception(
        self,
        *,
        stage: str,
        exception: BaseException,
        correlation_id: str,
        fallback_file: str,
        fallback_function: str,
        fallback_line: int,
    ) -> None:
        if not self.enabled:
            return
        reason_code = CREATE_JOB_REASON_CODES.get(
            stage,
            "create_job_failed",
        )
        source_file, function, line = self._project_location(
            exception.__traceback__,
            fallback_file=fallback_file,
            fallback_function=fallback_function,
            fallback_line=fallback_line,
        )
        event: dict[str, object] = {
            "timestamp": _utc_now(),
            "operation": "create_job",
            "stage": stage,
            "exceptionType": type(exception).__name__,
            "sourceFile": source_file,
            "function": function,
            "line": line,
            "reasonCode": reason_code,
            "correlationId": correlation_id,
        }
        if isinstance(exception, OSError) and exception.errno is not None:
            event["errno"] = exception.errno
        encoded = (
            json.dumps(
                event,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                descriptor = os.open(
                    self.path,
                    os.O_APPEND | os.O_CREAT | os.O_WRONLY,
                    0o600,
                )
                try:
                    os.write(descriptor, encoded)
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        except OSError:
            # Diagnostics must never replace or mask the original failure.
            return
