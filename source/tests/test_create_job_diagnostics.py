from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from foodagent_local_backend.app import create_app
from foodagent_local_backend.config import BackendConfig
from foodagent_local_backend.storage import LocalFileStore

from conftest import FakeRunner, wait_for_terminal


def _three_line_payload() -> dict:
    return {
        "clientRequestId": "request-diagnostics-00000001",
        "lines": [
            {
                "lineId": "line-safe-1",
                "text": "безопасный тестовый товар один",
                "requestedPackages": 1,
            },
            {
                "lineId": "line-safe-2",
                "text": "безопасный тестовый товар два",
                "requestedPackages": 1,
            },
            {
                "lineId": "line-safe-3",
                "text": "безопасный тестовый товар три",
                "requestedPackages": 1,
            },
        ]
    }


def test_real_route_persists_three_line_job_before_returning(
    config,
    plan_fixture,
):
    runner = FakeRunner(plan_fixture, block=True)
    try:
        with TestClient(create_app(config, runner=runner)) as client:
            response = client.post(
                "/api/v1/plan-jobs",
                json=_three_line_payload(),
            )
            assert response.status_code == 202
            accepted = response.json()
            assert accepted == {
                "jobId": accepted["jobId"],
                "status": "queued",
            }
            job_path = (
                config.data_dir
                / "jobs"
                / f"{accepted['jobId']}.json"
            )
            assert job_path.is_file()
            record = json.loads(job_path.read_text(encoding="utf-8"))
            assert record["clientRequestId"] == (
                _three_line_payload()["clientRequestId"]
            )
            assert record["request"] == {
                "lines": _three_line_payload()["lines"]
            }
            assert record["totalLines"] == 3
            runner.release.set()
            assert wait_for_terminal(
                client,
                accepted["jobId"],
            )["status"] == "succeeded"
    finally:
        runner.release.set()


class FailingJobStore(LocalFileStore):
    def save_job(self, record: dict) -> None:
        raise PermissionError(13, "raw storage message must not be logged")


def _diagnostic_config(
    tmp_path: Path,
    *,
    enabled: bool,
) -> BackendConfig:
    pwa_dist = tmp_path / "dist"
    pwa_dist.mkdir()
    (pwa_dist / "index.html").write_text("ok", encoding="utf-8")
    return BackendConfig(
        data_dir=tmp_path / "data",
        pwa_dist=pwa_dist,
        cdp_endpoint="http://127.0.0.1:9223",
        diagnostics_enabled=enabled,
    ).validate()


def test_diagnostic_mode_records_only_bounded_create_job_fields(
    tmp_path,
    plan_fixture,
):
    config = _diagnostic_config(tmp_path, enabled=True)
    store = FailingJobStore(config.data_dir)
    with TestClient(
        create_app(
            config,
            runner=FakeRunner(plan_fixture),
            store=store,
        ),
        raise_server_exceptions=False,
    ) as client:
        response = client.post(
            "/api/v1/plan-jobs",
            json=_three_line_payload(),
        )
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    path = config.data_dir / "diagnostics" / "create-job.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert set(event) == {
        "timestamp",
        "operation",
        "stage",
        "exceptionType",
        "sourceFile",
        "function",
        "line",
        "errno",
        "reasonCode",
        "correlationId",
    }
    assert event["operation"] == "create_job"
    assert event["stage"] == "persist_job_record"
    assert event["exceptionType"] == "PermissionError"
    assert event["errno"] == 13
    assert event["reasonCode"] == "job_persistence_failed"
    assert not Path(event["sourceFile"]).is_absolute()
    assert event["correlationId"].startswith("diag-")
    serialized = json.dumps(event, ensure_ascii=False).lower()
    forbidden = (
        "безопасный тестовый товар",
        "raw storage message",
        str(tmp_path).lower(),
        "/users/",
        "cookie",
        "authorization",
        "token",
        "traceback",
        "cdp",
        "prompt",
    )
    assert all(value not in serialized for value in forbidden)
    assert "raw storage message" not in response.text.lower()


def test_diagnostic_file_is_absent_when_mode_is_disabled(
    tmp_path,
    plan_fixture,
):
    config = _diagnostic_config(tmp_path, enabled=False)
    store = FailingJobStore(config.data_dir)
    with TestClient(
        create_app(
            config,
            runner=FakeRunner(plan_fixture),
            store=store,
        ),
        raise_server_exceptions=False,
    ) as client:
        response = client.post(
            "/api/v1/plan-jobs",
            json=_three_line_payload(),
        )
    assert response.status_code == 500
    assert not (
        config.data_dir / "diagnostics" / "create-job.jsonl"
    ).exists()


def test_request_validation_diagnostic_never_contains_payload(
    tmp_path,
    plan_fixture,
):
    config = _diagnostic_config(tmp_path, enabled=True)
    payload = _three_line_payload()
    payload["lines"][0]["requestedPackages"] = True
    with TestClient(
        create_app(config, runner=FakeRunner(plan_fixture))
    ) as client:
        response = client.post("/api/v1/plan-jobs", json=payload)
    assert response.status_code == 422
    path = config.data_dir / "diagnostics" / "create-job.jsonl"
    event = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert event["stage"] == "request_validation"
    assert event["exceptionType"] == "RequestValidationError"
    assert event["reasonCode"] == "request_validation_failed"
    serialized = json.dumps(event, ensure_ascii=False).lower()
    assert "безопасный тестовый товар" not in serialized
    assert "requestedpackages" not in serialized
