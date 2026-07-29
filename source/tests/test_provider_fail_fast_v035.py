from __future__ import annotations

import subprocess
from pathlib import Path
from threading import Event

import pytest

from foodagent_local_backend.errors import SafeBackendError
from foodagent_local_backend.models import ShoppingLineInput
from foodagent_local_backend.pipeline import (
    BrowserReadiness,
    LivePipelineRunner,
)
from kuper_browser_catalog import (
    BasketRecommendationEngine,
    CatalogSearchResult,
    FoodAgentBasketPipeline,
    OptimizationPolicy,
    PipelineMode,
    PwaBasketPlanExporter,
    ShoppingListLineRequest,
    ShoppingListRequest,
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog import matcher_errors
from kuper_browser_catalog.matcher_errors import MatcherValidationError
from kuper_browser_catalog.matcher_errors import (
    MatcherProviderInfrastructureError,
    MatcherProviderTimeoutError,
)
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.offline_milk_fixture import (
    CREATED_AT,
    FETCHED_AT,
    GENERIC_QUERY,
    RETAILER_SLUG,
    STORE_ID,
    make_offer,
)


class _Catalog:
    def __init__(self) -> None:
        self.call_count = 0
        self.offer = make_offer(
            "synthetic-provider-failure-offer",
            query=GENERIC_QUERY,
            name="Молоко пастеризованное 2,5% 1 л",
            price="70",
            volume="1 л",
        )

    def search(self, *, store_id, query, page, per_page):
        self.call_count += 1
        return CatalogSearchResult(
            source="synthetic_offline_fixture",
            store_id=store_id,
            retailer_slug=RETAILER_SLUG,
            query=query,
            fetched_at=FETCHED_AT,
            http_status=200,
            content_type="application/json",
            offers=(self.offer,),
            request_count=1,
            retries=0,
        )


class _InfrastructureFailingMatcher:
    def __init__(self) -> None:
        self.call_count = 0

    def analyze(self, *, original_query, candidates):
        self.call_count += 1
        error_type = getattr(
            matcher_errors,
            "MatcherProviderInfrastructureError",
            matcher_errors.MatcherProviderError,
        )
        raise error_type("subprocess_exit")


class _LineValidationFailingMatcher:
    def __init__(self) -> None:
        self.call_count = 0

    def analyze(self, *, original_query, candidates):
        self.call_count += 1
        raise MatcherValidationError(["synthetic line-local mismatch"])


class _ReadyProbe:
    def inspect(self) -> BrowserReadiness:
        return BrowserReadiness(True, True)


def _empty_transport_schema() -> dict[str, object]:
    return {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    }


def _request() -> ShoppingListRequest:
    return ShoppingListRequest(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        lines=tuple(
            ShoppingListLineRequest(
                line_id=f"line-{index}",
                original_text=f"{GENERIC_QUERY} synthetic {index}",
                requested_packages=1,
            )
            for index in range(1, 4)
        ),
        policy=OptimizationPolicy(),
        created_at=CREATED_AT,
    )


def _pipeline(catalog, matcher) -> FoodAgentBasketPipeline:
    return FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=matcher,
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )


def test_global_provider_infrastructure_failure_stops_catalog_and_provider() -> None:
    catalog = _Catalog()
    matcher = _InfrastructureFailingMatcher()

    result = _pipeline(catalog, matcher).run(
        _request(),
        mode=PipelineMode.LIVE,
    )

    assert catalog.call_count == 1
    assert matcher.call_count == 1
    assert result.api_call_count == 1
    assert result.ai_call_count == 1
    assert len(result.pwa_plan["unresolvedLines"]) == 3
    assert {
        line["reason"] for line in result.pwa_plan["unresolvedLines"]
    } == {"matcher_provider_error"}


def test_line_local_output_validation_does_not_open_global_breaker() -> None:
    catalog = _Catalog()
    matcher = _LineValidationFailingMatcher()

    result = _pipeline(catalog, matcher).run(
        _request(),
        mode=PipelineMode.LIVE,
    )

    assert catalog.call_count == 3
    assert matcher.call_count == 3
    assert result.api_call_count == 3
    assert result.ai_call_count == 3
    assert {
        line["reason"] for line in result.pwa_plan["unresolvedLines"]
    } == {"matcher_output_validation_error"}


def test_live_runner_keeps_public_ai_unavailable_contract(config) -> None:
    catalog = _Catalog()
    matcher = _InfrastructureFailingMatcher()
    runner = LivePipelineRunner(
        config=config,
        pipeline=_pipeline(catalog, matcher),
        browser_probe=_ReadyProbe(),  # type: ignore[arg-type]
    )
    lines = tuple(
        ShoppingLineInput(
            lineId=f"line-{index}",
            text=f"{GENERIC_QUERY} synthetic {index}",
            requestedPackages=1,
        )
        for index in range(1, 4)
    )

    with pytest.raises(SafeBackendError) as caught:
        runner.run(
            lines,
            progress=lambda _stage, _processed: None,
            cancel_event=Event(),
        )

    assert caught.value.code == "ai_unavailable"
    assert catalog.call_count == 1
    assert matcher.call_count == 1


class _FakeProcess:
    def __init__(self, command, mode: str) -> None:
        self.command = command
        self.mode = mode
        self.returncode = 23 if mode == "nonzero" else 0
        self.pid = 999_999
        self._first_communicate = True

    def poll(self):
        if self.mode == "timeout" and self._first_communicate:
            return None
        return self.returncode

    def communicate(self, *, input=None, timeout=None):
        if self.mode == "timeout" and self._first_communicate:
            self._first_communicate = False
            raise subprocess.TimeoutExpired(self.command, timeout)
        if self.mode == "success":
            marker = self.command.index("--output-last-message") + 1
            Path(self.command[marker]).write_text(
                '{"ok":true}',
                encoding="utf-8",
            )
        return "", ""


def _provider_with_fake_process(monkeypatch, mode: str):
    import kuper_browser_catalog.matcher_provider as provider_module

    monkeypatch.setattr(
        provider_module.shutil,
        "which",
        lambda _name: "/synthetic/codex",
    )
    monkeypatch.setattr(
        provider_module.subprocess,
        "Popen",
        lambda command, **_kwargs: _FakeProcess(command, mode),
    )
    monkeypatch.setattr(provider_module.os, "killpg", lambda *_args: None)
    return CodexCliMatcherProvider(
        version="codex-cli synthetic",
        timeout_seconds=1,
    )


def test_provider_adapter_success_with_fully_fake_subprocess(
    monkeypatch,
) -> None:
    provider = _provider_with_fake_process(monkeypatch, "success")

    result = provider.generate(
        prompt="synthetic inert input",
        output_schema=_empty_transport_schema(),
    )

    assert result == '{"ok":true}'
    assert provider.call_count == 1


@pytest.mark.parametrize(
    ("mode", "stage", "error_type"),
    (
        ("nonzero", "subprocess_exit", MatcherProviderInfrastructureError),
        ("missing", "output_file", MatcherProviderInfrastructureError),
        ("timeout", "subprocess_timeout", MatcherProviderTimeoutError),
    ),
)
def test_provider_adapter_classifies_global_failures(
    monkeypatch,
    mode,
    stage,
    error_type,
) -> None:
    provider = _provider_with_fake_process(monkeypatch, mode)

    with pytest.raises(error_type) as caught:
        provider.generate(
            prompt="synthetic inert input",
            output_schema=_empty_transport_schema(),
        )

    assert caught.value.stage == stage
    assert provider.call_count == 1


def test_provider_adapter_classifies_binary_and_launch_failures(
    monkeypatch,
) -> None:
    import kuper_browser_catalog.matcher_provider as provider_module

    monkeypatch.setattr(
        provider_module.shutil,
        "which",
        lambda _name: None,
    )
    with pytest.raises(MatcherProviderInfrastructureError) as missing:
        CodexCliMatcherProvider(version="synthetic")
    assert missing.value.stage == "binary_resolution"

    monkeypatch.setattr(
        provider_module.shutil,
        "which",
        lambda _name: "/synthetic/codex",
    )
    monkeypatch.setattr(
        provider_module.subprocess,
        "Popen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            OSError("synthetic private launch detail")
        ),
    )
    provider = CodexCliMatcherProvider(version="synthetic")
    with pytest.raises(MatcherProviderInfrastructureError) as launch:
        provider.generate(
            prompt="synthetic inert input",
            output_schema=_empty_transport_schema(),
        )
    assert launch.value.stage == "subprocess_start"
    assert "synthetic private launch detail" not in str(launch.value)
