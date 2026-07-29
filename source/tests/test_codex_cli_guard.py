from __future__ import annotations

from threading import Event

import pytest
from fastapi.testclient import TestClient

from foodagent_local_backend.app import create_app
from foodagent_local_backend.config import BackendConfig, ConfigurationError
from foodagent_local_backend.errors import SafeBackendError
from foodagent_local_backend.models import ShoppingLineInput
from foodagent_local_backend.pipeline import (
    LazyLivePipelineRunner,
    LivePipelineRunner,
)
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter

from conftest import FakeRunner, wait_for_terminal


def _line() -> ShoppingLineInput:
    return ShoppingLineInput(
        lineId="line-1",
        text="безопасный тестовый товар",
        requestedPackages=1,
    )


def _medical_line() -> ShoppingLineInput:
    return ShoppingLineInput(
        lineId="line-medical",
        text="педиатр запретил молоко",
        requestedPackages=1,
    )


def test_codex_cli_is_disabled_by_default_and_requires_exact_local_flag(
    monkeypatch,
    tmp_path,
):
    monkeypatch.delenv("FOODAGENT_ALLOW_CODEX_CLI", raising=False)
    assert BackendConfig.from_environment(tmp_path).allow_codex_cli is False

    monkeypatch.setenv("FOODAGENT_ALLOW_CODEX_CLI", "1")
    assert BackendConfig.from_environment(tmp_path).allow_codex_cli is True

    monkeypatch.setenv("FOODAGENT_ALLOW_CODEX_CLI", "true")
    with pytest.raises(ConfigurationError, match="значением 1"):
        BackendConfig.from_environment(tmp_path)

    with pytest.raises(ConfigurationError, match="некорректна"):
        BackendConfig(
            data_dir=tmp_path / "data",
            pwa_dist=tmp_path / "dist",
            cdp_endpoint="http://127.0.0.1:9223",
            allow_codex_cli="1",  # type: ignore[arg-type]
        ).validate()


def test_disabled_live_runner_fails_before_catalog_cdp_or_codex(
    monkeypatch,
    config,
):
    import foodagent_local_backend.pipeline as pipeline_module

    def forbidden(*_args, **_kwargs):
        raise AssertionError("developer-only dependency must not be created")

    monkeypatch.setattr(
        pipeline_module,
        "KuperBrowserCatalogClient",
        forbidden,
    )
    monkeypatch.setattr(
        pipeline_module,
        "CodexCliMatcherProvider",
        forbidden,
    )
    monkeypatch.setattr(
        pipeline_module,
        "NeuralCandidateMatcher",
        forbidden,
    )

    runner = LazyLivePipelineRunner(config)
    with pytest.raises(SafeBackendError) as caught:
        runner.run(
            (_line(),),
            progress=lambda _stage, _processed: None,
            cancel_event=Event(),
        )

    assert caught.value.code == "ai_provider_not_enabled"
    assert "Traceback" not in str(caught.value)


def test_disabled_live_job_returns_safe_configuration_code(
    monkeypatch,
    config,
):
    import foodagent_local_backend.pipeline as pipeline_module

    monkeypatch.setattr(
        pipeline_module,
        "CodexCliMatcherProvider",
        lambda: (_ for _ in ()).throw(
            AssertionError("Codex CLI must not be created")
        ),
    )
    with TestClient(create_app(config)) as client:
        response = client.post(
            "/api/v1/plan-jobs",
            json={
                "clientRequestId": "request-codex-disabled-0001",
                "lines": [
                    {
                        "lineId": f"line-{index}",
                        "text": f"безопасный тестовый товар {index}",
                        "requestedPackages": 1,
                    }
                    for index in range(1, 4)
                ]
            },
        )
        assert response.status_code == 202
        finished = wait_for_terminal(client, response.json()["jobId"])

    assert finished["status"] == "failed"
    assert finished["stateCode"] == "ai_provider_not_enabled"
    assert finished["errorCode"] == "ai_provider_not_enabled"
    assert "traceback" not in str(finished).lower()


def test_injected_fake_runner_does_not_require_codex_flag(
    config,
    plan_fixture,
):
    assert config.allow_codex_cli is False
    runner = FakeRunner(plan_fixture)
    with TestClient(create_app(config, runner=runner)) as client:
        response = client.post(
            "/api/v1/plan-jobs",
            json={
                "clientRequestId": "request-codex-fake-00000001",
                "lines": [
                    {
                        "lineId": f"line-{index}",
                        "text": f"безопасный тестовый товар {index}",
                        "requestedPackages": 1,
                    }
                    for index in range(1, 4)
                ]
            },
        )
        assert response.status_code == 202
        finished = wait_for_terminal(client, response.json()["jobId"])

    assert finished["status"] == "succeeded"
    assert runner.run_count == 1


def test_live_runner_medical_guard_precedes_browser_probe(config) -> None:
    class ForbiddenBrowserProbe:
        def inspect(self):
            raise AssertionError("medical guard must precede CDP")

    runner = LivePipelineRunner(
        config=config,
        pipeline=FoodAgentBasketPipeline(
            catalog_client=None,
            candidate_matcher=None,
            item_engine=SingleItemRecommendationEngine(),
            basket_engine=BasketRecommendationEngine(),
            exporter=PwaBasketPlanExporter(),
        ),
        browser_probe=ForbiddenBrowserProbe(),  # type: ignore[arg-type]
    )

    plan = runner.run(
        (_medical_line(),),
        progress=lambda _stage, _processed: None,
        cancel_event=Event(),
    )

    assert plan["items"] == []
    assert plan["unresolvedLines"][0]["reason"] == (
        "safety_constraint_requires_manual_check"
    )


def test_lazy_runner_medical_guard_precedes_flag_cdp_and_provider(
    monkeypatch,
    config,
) -> None:
    import foodagent_local_backend.pipeline as pipeline_module

    def forbidden(*_args, **_kwargs):
        raise AssertionError("guarded request cannot touch live dependencies")

    monkeypatch.setattr(
        pipeline_module,
        "KuperBrowserCatalogClient",
        forbidden,
    )
    monkeypatch.setattr(
        pipeline_module,
        "CodexCliMatcherProvider",
        forbidden,
    )
    monkeypatch.setattr(
        pipeline_module,
        "NeuralCandidateMatcher",
        forbidden,
    )
    runner = LazyLivePipelineRunner(config)
    monkeypatch.setattr(runner.browser_probe, "inspect", forbidden)

    plan = runner.run(
        (_medical_line(),),
        progress=lambda _stage, _processed: None,
        cancel_event=Event(),
    )

    assert config.allow_codex_cli is False
    assert plan["items"] == []
    assert plan["unresolvedLines"][0]["reason"] == (
        "safety_constraint_requires_manual_check"
    )
