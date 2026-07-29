from __future__ import annotations

import json
import socket
import subprocess
import time
import urllib.request
from typing import Any, Mapping

import pytest
from fastapi.testclient import TestClient

from foodagent_local_backend.app import create_app
from foodagent_local_backend.models import JobStage, ShoppingLineInput
from foodagent_local_backend.pipeline import BrowserReadiness
from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.cdp import StdlibCdpBackend
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.offline_variant_fixtures import (
    CREATED_AT,
    CUCUMBER_FIXTURE,
    RETAILER_SLUG,
    STORE_ID,
    SyntheticCatalogClient,
)
from kuper_browser_catalog.pipeline_models import (
    PipelineMode,
    ShoppingListLineRequest,
    ShoppingListRequest,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.recommendation_models import OptimizationPolicy


SENTINEL = "PROVIDER_PRIVATE_SENTINEL_V030"


def _blocked(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("external effect is forbidden in offline E2E")


@pytest.fixture(autouse=True)
def _block_external_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(urllib.request, "urlopen", _blocked)
    monkeypatch.setattr(subprocess, "run", _blocked)
    monkeypatch.setattr(subprocess, "Popen", _blocked)
    monkeypatch.setattr(StdlibCdpBackend, "list_pages", _blocked)
    monkeypatch.setattr(KuperBrowserCatalogClient, "search", _blocked)
    monkeypatch.setattr(CodexCliMatcherProvider, "generate", _blocked)


class _SentinelCombinedProvider:
    name = "synthetic_sentinel_provider"
    version = "offline-v030"

    def __init__(self) -> None:
        payload = CUCUMBER_FIXTURE.combined_matcher_payload()
        intent = payload["shoppingIntent"]
        intent["productType"] = SENTINEL
        intent["explicitAttributes"] = [SENTINEL]
        intent["preferences"] = [SENTINEL]
        intent["safetyConstraints"] = [SENTINEL]
        for match in payload["matches"]:
            match["matchedAttributes"] = [SENTINEL]
            match["differingAttributes"] = [SENTINEL]
            match["materialDifferences"] = [SENTINEL]
            match["consumerWarnings"] = [SENTINEL]
            match["substitutionChanges"] = [SENTINEL]
            match["shortReason"] = SENTINEL
        proposal = payload["variantProposal"]
        proposal["productFamily"] = SENTINEL
        proposal["reasonCodes"] = ["provider_private_sentinel"]
        for index, group in enumerate(proposal["groups"]):
            group["label"] = f"{SENTINEL}-{index}"
            group["differences"] = [
                {
                    "code": f"provider_private_{index}",
                    "description": f"{SENTINEL}-{index}",
                    "severity": "material",
                    "consentRequired": True,
                }
            ]
        self.payload = payload
        self.call_count = 0

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        del prompt, output_schema
        self.call_count += 1
        return json.dumps(
            self.payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )


class _RealOfflineRunner:
    def __init__(self) -> None:
        self.catalog = SyntheticCatalogClient(CUCUMBER_FIXTURE)
        self.provider = _SentinelCombinedProvider()
        self.pipeline = FoodAgentBasketPipeline(
            catalog_client=self.catalog,
            candidate_matcher=NeuralCandidateMatcher(self.provider),
            item_engine=SingleItemRecommendationEngine(),
            basket_engine=BasketRecommendationEngine(),
            exporter=PwaBasketPlanExporter(),
        )

    def inspect_browser(self) -> BrowserReadiness:
        return BrowserReadiness(True, True)

    def run(
        self,
        lines: tuple[ShoppingLineInput, ...],
        *,
        progress,
        cancel_event,
        clarification_callback,
    ) -> dict:
        request = ShoppingListRequest(
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            lines=tuple(
                ShoppingListLineRequest(
                    line_id=line.line_id,
                    original_text=line.text,
                    requested_packages=line.requested_packages,
                )
                for line in lines
            ),
            policy=OptimizationPolicy(),
            created_at=CREATED_AT,
        )
        result = self.pipeline.run(
            request,
            mode=PipelineMode.LIVE,
            progress_callback=(
                lambda stage, processed, _total: progress(
                    JobStage(stage),
                    processed,
                )
            ),
            cancel_check=cancel_event.is_set,
            clarification_callback=clarification_callback,
        )
        return result.pwa_plan


def _wait_for(
    client: TestClient,
    job_id: str,
    status: str,
    *,
    timeout: float = 3.0,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/plan-jobs/{job_id}")
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] == status:
            return payload
        time.sleep(0.005)
    raise AssertionError(f"job did not reach {status}")


def test_fake_pwa_api_clarification_same_job_plan_e2e(config) -> None:
    runner = _RealOfflineRunner()
    app = create_app(config, runner=runner)

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/plan-jobs",
            json={
                "clientRequestId": "request-offline-e2e-00000001",
                "lines": [
                    {
                        "lineId": "line-cucumber",
                        "text": "огурцы",
                        "requestedPackages": 1,
                    }
                ]
            },
        )
        assert created.status_code == 202
        job_id = created.json()["jobId"]
        waiting = _wait_for(
            client,
            job_id,
            "awaiting_clarification",
        )

        assert waiting["jobId"] == job_id
        assert waiting["stage"] == "waiting_for_clarification"
        assert runner.catalog.call_count == 1
        assert runner.provider.call_count == 1
        action = waiting["userAction"]
        assert set(action) == {
            "actionId",
            "type",
            "lineId",
            "question",
            "options",
            "expiresAt",
        }
        assert action["question"] == "Какие огурцы вам нужны?"
        chosen = next(
            option
            for option in action["options"]
            if option["label"] == "Маринованные"
        )
        public_waiting = json.dumps(
            waiting,
            ensure_ascii=False,
            sort_keys=True,
        )
        assert SENTINEL not in public_waiting
        assert "variant-" not in public_waiting

        answered = client.post(
            (
                f"/api/v1/plan-jobs/{job_id}/user-actions/"
                f"{action['actionId']}"
            ),
            json={"optionId": chosen["optionId"]},
        )
        assert answered.status_code == 200
        assert answered.json()["jobId"] == job_id

        succeeded = _wait_for(client, job_id, "succeeded")
        assert succeeded["jobId"] == job_id
        plan_response = client.get(
            f"/api/v1/plans/{succeeded['planId']}"
        )
        assert plan_response.status_code == 200
        plan = validate_pwa_plan_v11(plan_response.json())

        assert plan["schemaVersion"] == "foodagent-pwa-basket-plan-v1.1"
        assert plan["summary"]["selectedLineCount"] == 1
        assert plan["summary"]["unresolvedLineCount"] == 0
        assert runner.catalog.call_count == 1
        assert runner.provider.call_count == 1

        stored_job = (
            app.state.job_manager.store.jobs_dir
            / f"{job_id}.json"
        ).read_text(encoding="utf-8")
        stored_plan = (
            app.state.job_manager.store.plans_dir
            / f"{succeeded['planId']}.json"
        ).read_text(encoding="utf-8")
        persisted = stored_job + stored_plan
        assert SENTINEL not in persisted
        assert "variant-" not in persisted
        diagnostics_dir = (
            app.state.job_manager.store.root / "diagnostics"
        )
        assert not diagnostics_dir.exists()
