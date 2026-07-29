from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from threading import RLock
from typing import Any

from .models import JobStage, JobStatus, utc_now
from .plan_contract import validate_pwa_plan_v11


SAFE_ID = re.compile(r"^(?:job|plan)-[a-f0-9]{24}$")


class LocalFileStore:
    """Atomic, session-free storage for safe job records and PWA plans."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.jobs_dir = self.root / "jobs"
        self.plans_dir = self.root / "plans"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self.recover_interrupted_jobs()

    @staticmethod
    def _validate_id(value: str) -> str:
        if SAFE_ID.fullmatch(value) is None:
            raise ValueError("invalid storage identifier")
        return value

    @staticmethod
    def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("stored JSON is not an object")
        return payload

    def save_job(self, record: dict[str, Any]) -> None:
        job_id = self._validate_id(str(record.get("jobId", "")))
        with self._lock:
            self._atomic_write(self.jobs_dir / f"{job_id}.json", record)

    def load_job(self, job_id: str) -> dict[str, Any] | None:
        safe_id = self._validate_id(job_id)
        path = self.jobs_dir / f"{safe_id}.json"
        with self._lock:
            return self._read(path) if path.is_file() else None

    def delete_job(self, job_id: str) -> None:
        safe_id = self._validate_id(job_id)
        path = self.jobs_dir / f"{safe_id}.json"
        with self._lock:
            try:
                path.unlink()
            except FileNotFoundError:
                return
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            records: list[dict[str, Any]] = []
            for path in sorted(self.jobs_dir.glob("job-*.json")):
                try:
                    records.append(self._read(path))
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
            return records

    def save_plan(self, plan: dict[str, Any]) -> None:
        checked = validate_pwa_plan_v11(plan)
        plan_id = self._validate_id(str(checked["planId"]))
        with self._lock:
            self._atomic_write(self.plans_dir / f"{plan_id}.json", checked)

    def load_plan(self, plan_id: str) -> dict[str, Any] | None:
        safe_id = self._validate_id(plan_id)
        path = self.plans_dir / f"{safe_id}.json"
        with self._lock:
            if not path.is_file():
                return None
            return validate_pwa_plan_v11(self._read(path))

    def recover_interrupted_jobs(self) -> None:
        active = {
            JobStatus.QUEUED.value,
            JobStatus.RUNNING.value,
            JobStatus.AWAITING_CLARIFICATION.value,
        }
        with self._lock:
            for path in sorted(self.jobs_dir.glob("job-*.json")):
                try:
                    record = self._read(path)
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
                if record.get("status") not in active:
                    continue
                clarification_interrupted = (
                    record.get("status")
                    == JobStatus.AWAITING_CLARIFICATION.value
                )
                error_code = (
                    "clarification_expired"
                    if clarification_interrupted
                    else "internal_error"
                )
                record.update(
                    {
                        "status": JobStatus.FAILED.value,
                        "stage": JobStage.COMPLETED.value,
                        "stateCode": (
                            "clarification_expired"
                            if clarification_interrupted
                            else "interrupted"
                        ),
                        "errorCode": error_code,
                        "completedAt": utc_now(),
                        "userAction": None,
                    }
                )
                self._atomic_write(path, record)
