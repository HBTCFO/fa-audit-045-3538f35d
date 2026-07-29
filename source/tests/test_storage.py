from __future__ import annotations

import json
from pathlib import Path

from foodagent_local_backend.models import JobStage, JobStatus, utc_now
from foodagent_local_backend.storage import LocalFileStore


def _job_record(job_id: str, status: str) -> dict:
    return {
        "jobId": job_id,
        "status": status,
        "stage": JobStage.CHECKING_BROWSER.value,
        "processedLines": 0,
        "totalLines": 1,
        "stateCode": status,
        "planId": None,
        "errorCode": None,
        "createdAt": utc_now(),
        "startedAt": None,
        "completedAt": None,
        "request": {
            "lines": [
                {
                    "lineId": "line-1",
                    "text": "молоко",
                    "requestedPackages": 1,
                }
            ]
        },
    }


def test_atomic_job_and_plan_persistence(tmp_path: Path, plan_fixture):
    store = LocalFileStore(tmp_path)
    record = _job_record("job-" + "1" * 24, JobStatus.SUCCEEDED.value)
    store.save_job(record)
    store.save_plan(plan_fixture)
    assert store.load_job(record["jobId"]) == record
    assert store.load_plan(plan_fixture["planId"]) == plan_fixture
    assert list(tmp_path.rglob("*.tmp")) == []


def test_interrupted_job_is_not_restarted(tmp_path: Path):
    store = LocalFileStore(tmp_path)
    job_id = "job-" + "2" * 24
    store.save_job(_job_record(job_id, JobStatus.RUNNING.value))
    restarted = LocalFileStore(tmp_path)
    recovered = restarted.load_job(job_id)
    assert recovered["status"] == "failed"
    assert recovered["stage"] == "completed"
    assert recovered["stateCode"] == "interrupted"
    assert recovered["errorCode"] == "internal_error"
    assert recovered["completedAt"] is not None


def test_storage_files_contain_only_safe_json(tmp_path: Path):
    store = LocalFileStore(tmp_path)
    record = _job_record("job-" + "3" * 24, JobStatus.QUEUED.value)
    store.save_job(record)
    payload = json.loads(
        (store.jobs_dir / f"{record['jobId']}.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["request"]["lines"][0]["text"] == "молоко"
    forbidden = ("cookie", "token", "authorization", "traceback", "cdp")
    serialized = json.dumps(payload, ensure_ascii=False).lower()
    assert all(term not in serialized for term in forbidden)

