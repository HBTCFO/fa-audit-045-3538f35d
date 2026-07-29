from __future__ import annotations

import copy
import socket
import subprocess
import urllib.request
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import Any, Callable

import pytest

from foodagent_local_backend.config import BackendConfig
from foodagent_local_backend.errors import SafeBackendError
from foodagent_local_backend.models import ShoppingLineInput
from foodagent_local_backend.pipeline import (
    BrowserReadiness,
    LivePipelineRunner,
)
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
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.offline_variant_fixtures import (
    COFFEE_FIXTURE,
    CREATED_AT,
    CUCUMBER_FIXTURE,
    FISH_FIXTURE,
    RETAILER_SLUG,
    STORE_ID,
    SyntheticCatalogClient,
    SyntheticCombinedMatcherProvider,
    SyntheticVariantFixture,
)
from kuper_browser_catalog.pipeline_models import (
    PipelineMode,
    ShoppingListLineRequest,
    ShoppingListRequest,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.recommendation_models import (
    ItemRecommendationResult,
    OptimizationPolicy,
)
from kuper_browser_catalog.variant_models import VariantResolutionStatus


def _forbidden_external_effect(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError(
        "network/CDP/subprocess/real AI is forbidden in this test"
    )


@pytest.fixture(autouse=True)
def _block_external_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "socket", _forbidden_external_effect)
    monkeypatch.setattr(
        socket,
        "create_connection",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        subprocess,
        "Popen",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        subprocess,
        "check_call",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        subprocess,
        "check_output",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        StdlibCdpBackend,
        "list_pages",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        KuperBrowserCatalogClient,
        "search",
        _forbidden_external_effect,
    )
    monkeypatch.setattr(
        CodexCliMatcherProvider,
        "generate",
        _forbidden_external_effect,
    )


class _CapturingItemEngine:
    """Thin test spy around the real deterministic engine."""

    def __init__(self) -> None:
        self.inner = SingleItemRecommendationEngine()
        self.results: list[ItemRecommendationResult] = []

    def recommend(self, **kwargs: Any) -> ItemRecommendationResult:
        result = self.inner.recommend(**kwargs)
        self.results.append(result)
        return result


class _ReadyBrowserProbe:
    def __init__(self) -> None:
        self.call_count = 0

    def inspect(self) -> BrowserReadiness:
        self.call_count += 1
        return BrowserReadiness(
            window_found=True,
            matching_storefront_open=True,
        )


def _with_item_updates(
    fixture: SyntheticVariantFixture,
    updates: dict[str, dict[str, Any]],
) -> tuple:
    return tuple(
        replace(item, **updates.get(item.offer_id, {}))
        for item in fixture.items
    )


def _generic_cucumber_fixture() -> SyntheticVariantFixture:
    # The marinated pack is deliberately much cheaper, so selection of fresh
    # cucumbers proves that the semantic group is fixed before economics.
    return replace(
        CUCUMBER_FIXTURE,
        key="cucumber-trust-generic",
        items=_with_item_updates(
            CUCUMBER_FIXTURE,
            {"2202": {"price": "19.90"}},
        ),
    )


def _explicit_pickled_cucumber_fixture() -> SyntheticVariantFixture:
    proposal = copy.deepcopy(dict(CUCUMBER_FIXTURE.variant_proposal))
    proposal["selectedOfferId"] = "2202"
    proposal["status"] = "resolved"
    proposal["confidence"] = 0.99
    proposal["reasonCodes"] = ["explicit_pickled_variant"]
    proposal["clarification"] = None
    return replace(
        CUCUMBER_FIXTURE,
        key="cucumber-trust-pickled",
        original_query="огурцы маринованные",
        explicit_attributes=("маринованные",),
        items=_with_item_updates(
            CUCUMBER_FIXTURE,
            {
                "2201": {
                    "classification": (
                        CandidateClassification.ACCEPTABLE_SUBSTITUTE
                    ),
                    "semantic_score": 70,
                    "matched_attributes": ("огурцы",),
                    "differing_attributes": ("свежие",),
                },
                "2202": {
                    "classification": (
                        CandidateClassification.EXACT_MATCH
                    ),
                    "semantic_score": 100,
                    "matched_attributes": (
                        "огурцы",
                        "маринованные",
                    ),
                    "differing_attributes": (),
                    "substitution_changes": (),
                },
            },
        ),
        variant_proposal=proposal,
        clarification_needed=False,
        clarification_question=None,
    )


def _explicit_ground_coffee_fixture() -> SyntheticVariantFixture:
    proposal = copy.deepcopy(dict(COFFEE_FIXTURE.variant_proposal))
    proposal["selectedOfferId"] = "2302"
    proposal["status"] = "resolved"
    proposal["confidence"] = 0.99
    proposal["reasonCodes"] = ["explicit_ground_coffee_selected"]
    proposal["clarification"] = None
    return replace(
        COFFEE_FIXTURE,
        key="coffee-trust-ground",
        original_query="кофе молотый",
        explicit_attributes=("молотый",),
        items=_with_item_updates(
            COFFEE_FIXTURE,
            {
                "2301": {
                    "classification": (
                        CandidateClassification.DISTANT_ALTERNATIVE
                    ),
                    "semantic_score": 55,
                },
                "2302": {
                    "classification": (
                        CandidateClassification.EXACT_MATCH
                    ),
                    "semantic_score": 100,
                    "matched_attributes": ("кофе", "молотый"),
                    "differing_attributes": (),
                },
                # A much lower comparable kilogram price must not move the
                # primary choice out of the explicitly requested group.
                "2303": {
                    "classification": (
                        CandidateClassification.ACCEPTABLE_SUBSTITUTE
                    ),
                    "semantic_score": 72,
                    "price": "49.00",
                },
                "2304": {
                    "classification": (
                        CandidateClassification.DISTANT_ALTERNATIVE
                    ),
                    "semantic_score": 45,
                },
            },
        ),
        variant_proposal=proposal,
        clarification_needed=False,
        clarification_question=None,
    )


def _pipeline_for(
    fixture: SyntheticVariantFixture,
) -> tuple[
    FoodAgentBasketPipeline,
    SyntheticCatalogClient,
    SyntheticCombinedMatcherProvider,
    _CapturingItemEngine,
]:
    catalog = SyntheticCatalogClient(fixture)
    provider = SyntheticCombinedMatcherProvider(fixture)
    item_engine = _CapturingItemEngine()
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=item_engine,  # type: ignore[arg-type]
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    return pipeline, catalog, provider, item_engine


def _run_one_line(
    fixture: SyntheticVariantFixture,
) -> tuple[
    Any,
    ItemRecommendationResult,
    SyntheticCatalogClient,
    SyntheticCombinedMatcherProvider,
]:
    pipeline, catalog, provider, item_engine = _pipeline_for(fixture)
    result = pipeline.run(
        ShoppingListRequest(
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            lines=(
                ShoppingListLineRequest(
                    line_id=f"line-{fixture.key}",
                    original_text=fixture.original_query,
                    requested_packages=1,
                ),
            ),
            policy=OptimizationPolicy(),
            created_at=CREATED_AT,
        ),
        mode=PipelineMode.LIVE,
    )

    assert catalog.call_count == 1
    assert provider.call_count == 1
    assert result.api_call_count == 1
    assert result.ai_call_count == 1
    assert len(item_engine.results) == 1
    assert validate_pwa_plan_v11(result.pwa_plan) is result.pwa_plan
    return result, item_engine.results[0], catalog, provider


@pytest.mark.parametrize(
    ("fixture_factory", "expected_offer_id", "cheaper_other_offer_id"),
    [
        (_explicit_pickled_cucumber_fixture, "2202", "2201"),
        (lambda: FISH_FIXTURE, "2401", "2402"),
        (_explicit_ground_coffee_fixture, "2302", "2303"),
    ],
)
def test_resolved_variants_use_real_pipeline_and_select_group_before_price(
    fixture_factory: Callable[[], SyntheticVariantFixture],
    expected_offer_id: str,
    cheaper_other_offer_id: str,
) -> None:
    result, item, _, _ = _run_one_line(fixture_factory())

    assert item.variant_resolution is not None
    assert (
        item.variant_resolution.status
        == VariantResolutionStatus.RESOLVED
    )
    assert item.recommended is not None
    assert item.recommended.offer_id == expected_offer_id
    assert item.variant_resolution.selected_offer_ids() == (
        expected_offer_id,
    )
    assert item.recommended.offer_id != cheaper_other_offer_id
    assert (
        "variant_group_selected_before_price"
        in item.variant_selection_reason_codes
    )
    assert result.basket.selected_lines[0].offer_id == expected_offer_id
    assert result.pwa_plan["schemaVersion"] == (
        "foodagent-pwa-basket-plan-v1.1"
    )
    evaluated = {
        candidate.offer_id: candidate
        for candidate in item.evaluated_candidates
    }
    assert (
        evaluated[cheaper_other_offer_id].unit_price_exact_rub
        < evaluated[expected_offer_id].unit_price_exact_rub
    )


def test_directional_differences_do_not_create_cross_group_substitutions() -> None:
    _, pickled_item, _, _ = _run_one_line(
        _explicit_pickled_cucumber_fixture()
    )
    assert pickled_item.recommended is not None
    assert pickled_item.recommended.offer_id == "2202"
    assert pickled_item.recommended.trusted_differences == ()
    assert pickled_item.recommended.consumer_warnings == ()
    assert pickled_item.recommended.material_differences == ()
    pickled_substitutions = (
        *pickled_item.economically_useful_substitutions,
        *pickled_item.other_acceptable_substitutions,
    )
    assert all(item.offer_id != "2201" for item in pickled_substitutions)

    _, fish_item, _, _ = _run_one_line(FISH_FIXTURE)
    fish_substitutions = (
        *fish_item.economically_useful_substitutions,
        *fish_item.other_acceptable_substitutions,
    )
    assert all(item.offer_id != "2402" for item in fish_substitutions)


def test_generic_cucumber_is_unresolved_instead_of_provider_selected() -> None:
    result, item, _, _ = _run_one_line(_generic_cucumber_fixture())

    assert item.variant_resolution is not None
    assert (
        item.variant_resolution.status
        == VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    assert item.variant_resolution.selected_group_id is None
    assert item.recommended is None
    assert result.basket.selected_lines == ()
    assert len(result.basket.unresolved_lines) == 1


def test_ambiguous_coffee_is_unresolved_without_fake_success() -> None:
    result, item, _, _ = _run_one_line(COFFEE_FIXTURE)

    assert item.variant_resolution is not None
    assert (
        item.variant_resolution.status
        == VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    assert item.variant_resolution.clarification is not None
    assert item.recommended is None
    assert result.basket.selected_lines == ()
    assert len(result.basket.unresolved_lines) == 1
    assert result.basket.unresolved_lines[0].reason == (
        "no_reliable_exact_recommendation"
    )
    assert result.pwa_plan["items"] == []
    assert len(result.pwa_plan["unresolvedLines"]) == 1
    assert result.pwa_plan["summary"]["selectedLineCount"] == 0
    assert result.pwa_plan["summary"]["unresolvedLineCount"] == 1


def test_live_runner_maps_ambiguous_coffee_to_honest_current_api_limit(
    tmp_path: Path,
) -> None:
    pipeline, catalog, provider, item_engine = _pipeline_for(COFFEE_FIXTURE)
    browser_probe = _ReadyBrowserProbe()
    runner = LivePipelineRunner(
        config=BackendConfig(
            data_dir=tmp_path / "data",
            pwa_dist=tmp_path / "dist",
            cdp_endpoint="http://127.0.0.1:9223",
        ),
        pipeline=pipeline,
        browser_probe=browser_probe,  # type: ignore[arg-type]
    )

    with pytest.raises(SafeBackendError) as captured:
        runner.run(
            (
                ShoppingLineInput(
                    lineId="line-coffee",
                    text=COFFEE_FIXTURE.original_query,
                    requestedPackages=1,
                ),
            ),
            progress=lambda _stage, _processed: None,
            cancel_event=Event(),
        )

    assert captured.value.code == "no_suitable_product"
    assert browser_probe.call_count == 1
    assert catalog.call_count == 1
    assert provider.call_count == 1
    assert len(item_engine.results) == 1
    assert (
        item_engine.results[0].variant_resolution is not None
        and item_engine.results[0].variant_resolution.status
        == VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
