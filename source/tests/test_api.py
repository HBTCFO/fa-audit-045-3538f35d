from __future__ import annotations

from fastapi.testclient import TestClient

from foodagent_local_backend.app import create_app

from conftest import FakeRunner, wait_for_terminal


def _payload(
    count: int = 3,
    client_request_id: str = "request-api-default-00000001",
) -> dict:
    texts = [
        "молоко 2,5%",
        "Сосиски Сибагро 400 г",
        "Каша ФрутоНяня с 6 месяцев 200 мл",
    ]
    return {
        "clientRequestId": client_request_id,
        "lines": [
            {
                "lineId": f"line-{index + 1}",
                "text": texts[index % len(texts)],
                "requestedPackages": 1,
            }
            for index in range(count)
        ]
    }


def test_status_and_api_are_safe_and_not_cached(config, plan_fixture):
    runner = FakeRunner(plan_fixture)
    with TestClient(create_app(config, runner=runner)) as client:
        response = client.get("/api/v1/status")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert "access-control-allow-origin" not in response.headers
        assert response.json() == {
            "backendWorking": True,
            "kuperWindowFound": True,
            "matchingStorefrontOpen": True,
            "calculationInProgress": False,
        }
        serialized = response.text.lower()
        assert "cookie" not in serialized
        assert "cdp" not in serialized
        assert "127.0.0.1:9223" not in serialized


def test_pwa_and_api_share_one_origin_without_wildcard_cors(
    config,
    plan_fixture,
):
    with TestClient(
        create_app(config, runner=FakeRunner(plan_fixture))
    ) as client:
        page = client.get("/")
        api = client.get("/api/v1/status")
        assert page.status_code == 200
        assert page.text == "ok"
        assert api.status_code == 200
        assert "access-control-allow-origin" not in page.headers
        assert "access-control-allow-origin" not in api.headers


def test_successful_fake_pipeline_and_plan_contract(config, plan_fixture):
    runner = FakeRunner(plan_fixture)
    with TestClient(create_app(config, runner=runner)) as client:
        created = client.post("/api/v1/plan-jobs", json=_payload())
        assert created.status_code == 202
        assert created.headers["cache-control"] == "no-store"
        accepted = created.json()
        assert accepted["status"] == "queued"
        finished = wait_for_terminal(client, accepted["jobId"])
        assert finished["status"] == "succeeded"
        assert finished["stage"] == "completed"
        assert finished["processedLines"] == 3
        assert finished["planId"].startswith("plan-")
        plan_response = client.get(f"/api/v1/plans/{finished['planId']}")
        assert plan_response.status_code == 200
        assert (
            plan_response.json()["schemaVersion"]
            == "foodagent-pwa-basket-plan-v1.1"
        )
        assert runner.run_count == 1
        forbidden = (
            "traceback",
            "providerMetadata",
            "candidateSignals",
            "cookies",
            "storage",
            "cdp",
        )
        assert all(term not in plan_response.text for term in forbidden)


def test_duplicate_texts_are_preserved_as_distinct_lines(config, plan_fixture):
    runner = FakeRunner(plan_fixture)
    payload = {
        "clientRequestId": "request-api-duplicates-0001",
        "lines": [
            {
                "lineId": "a",
                "text": "молоко 2,5%",
                "requestedPackages": 1,
            },
            {
                "lineId": "b",
                "text": "молоко 2,5%",
                "requestedPackages": 2,
            },
        ]
    }
    with TestClient(create_app(config, runner=runner)) as client:
        created = client.post("/api/v1/plan-jobs", json=payload).json()
        finished = wait_for_terminal(client, created["jobId"])
        plan = client.get(f"/api/v1/plans/{finished['planId']}").json()
        assert [item["lineId"] for item in plan["items"]] == ["a", "b"]
        assert [item["requestedPackages"] for item in plan["items"]] == [1, 2]


def test_only_one_active_job_is_allowed(config, plan_fixture):
    runner = FakeRunner(plan_fixture, block=True)
    with TestClient(create_app(config, runner=runner)) as client:
        first = client.post(
            "/api/v1/plan-jobs",
            json=_payload(1, "request-api-active-first-01"),
        )
        assert first.status_code == 202
        assert runner.started.wait(1)
        second = client.post(
            "/api/v1/plan-jobs",
            json=_payload(1, "request-api-active-second-02"),
        )
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "job_in_progress"
        assert "Другой список" in second.json()["error"]["message"]
        runner.release.set()
        wait_for_terminal(client, first.json()["jobId"])


def test_cancel_stops_job_without_retry(config, plan_fixture):
    runner = FakeRunner(plan_fixture, block=True)
    with TestClient(create_app(config, runner=runner)) as client:
        created = client.post("/api/v1/plan-jobs", json=_payload(1)).json()
        assert runner.started.wait(1)
        response = client.post(
            f"/api/v1/plan-jobs/{created['jobId']}/cancel"
        )
        assert response.status_code == 202
        finished = wait_for_terminal(client, created["jobId"])
        assert finished["status"] == "cancelled"
        assert finished["planId"] is None
        assert runner.run_count == 1
        runner.release.set()


def test_input_validation_limits_and_hides_raw_details(config, plan_fixture):
    runner = FakeRunner(plan_fixture)
    invalid_payloads = [
        {"lines": []},
        {"lines": [_payload(1)["lines"][0]] * 51},
        {
            "lines": [
                {
                    "lineId": "line-1",
                    "text": " ",
                    "requestedPackages": 1,
                }
            ]
        },
        {
            "lines": [
                {
                    "lineId": "line-1",
                    "text": "x" * 301,
                    "requestedPackages": 1,
                }
            ]
        },
        {
            "lines": [
                {
                    "lineId": "line-1",
                    "text": "молоко",
                    "requestedPackages": 0,
                }
            ]
        },
        {
            "lines": [
                {
                    "lineId": "line-1",
                    "text": "молоко",
                    "requestedPackages": True,
                }
            ]
        },
    ]
    for index, payload in enumerate(invalid_payloads):
        payload["clientRequestId"] = f"request-api-invalid-{index:04d}"
    with TestClient(create_app(config, runner=runner)) as client:
        for payload in invalid_payloads:
            response = client.post("/api/v1/plan-jobs", json=payload)
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "internal_error"
            assert "traceback" not in response.text.lower()
            assert "input" not in response.text.lower()
        duplicate_ids = {
            "clientRequestId": "request-api-duplicate-ids-01",
            "lines": [
                {
                    "lineId": "same",
                    "text": "молоко",
                    "requestedPackages": 1,
                },
                {
                    "lineId": "same",
                    "text": "хлеб",
                    "requestedPackages": 1,
                },
            ]
        }
        assert (
            client.post("/api/v1/plan-jobs", json=duplicate_ids).status_code
            == 422
        )
    assert runner.run_count == 0


def test_unknown_ids_and_routes_do_not_leak_details(config, plan_fixture):
    with TestClient(
        create_app(config, runner=FakeRunner(plan_fixture))
    ) as client:
        for path in (
            "/api/v1/plan-jobs/not-a-job",
            "/api/v1/plans/not-a-plan",
        ):
            response = client.get(path)
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "internal_error"
            assert "/" not in response.json()["error"]["message"]
