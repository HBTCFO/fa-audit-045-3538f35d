from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from foodagent_local_backend.app import create_app
from foodagent_local_backend.errors import SAFE_MESSAGES

from conftest import FakeRunner, wait_for_terminal


@pytest.mark.parametrize(
    ("code", "needs_action"),
    [
        ("browser_not_running", True),
        ("kuper_tab_not_ready", True),
        ("wrong_store", True),
        ("protection_check", True),
        ("catalog_unavailable", False),
        ("ai_unavailable", False),
        ("no_suitable_product", False),
        ("internal_error", False),
    ],
)
def test_safe_pipeline_errors(config, plan_fixture, code, needs_action):
    runner = FakeRunner(
        plan_fixture,
        error_code=code,
        needs_user_action=needs_action,
    )
    with TestClient(create_app(config, runner=runner)) as client:
        created = client.post(
            "/api/v1/plan-jobs",
            json={
                "clientRequestId": f"request-errors-{code}",
                "lines": [
                    {
                        "lineId": "line-1",
                        "text": "молоко",
                        "requestedPackages": 1,
                    }
                ]
            },
        ).json()
        finished = wait_for_terminal(client, created["jobId"])
        assert finished["status"] == (
            "needs_user_action" if needs_action else "failed"
        )
        assert finished["errorCode"] == code
        assert finished["stateCode"] == code
        assert "traceback" not in str(finished).lower()
        assert runner.run_count == 1
        assert SAFE_MESSAGES[code]
