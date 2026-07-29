from __future__ import annotations

import copy
import json
import socket
import subprocess
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

import pytest

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from foodagent_local_backend.diagnostics import CreateJobDiagnostics
from foodagent_local_backend.variant_artifacts import (
    _explicit_cucumber_fixture,
    _explicit_ground_coffee_fixture,
    _run_pipeline_fixture,
)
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
    MILK_FIXTURE,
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
from kuper_browser_catalog.recommendation_models import OptimizationPolicy
from kuper_browser_catalog.trusted_attributes import SAFETY_STOP_CODE
from kuper_browser_catalog.variant_models import VariantResolutionStatus


SENTINEL = "PROVIDER_SECRET_SENTINEL_0_2_2"


def _blocked(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("external effect is forbidden in offline tests")


@pytest.fixture(autouse=True)
def _block_external_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "socket", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(urllib.request, "urlopen", _blocked)
    monkeypatch.setattr(subprocess, "run", _blocked)
    monkeypatch.setattr(subprocess, "Popen", _blocked)
    monkeypatch.setattr(StdlibCdpBackend, "list_pages", _blocked)
    monkeypatch.setattr(KuperBrowserCatalogClient, "search", _blocked)
    monkeypatch.setattr(CodexCliMatcherProvider, "generate", _blocked)


class _PayloadProvider:
    name = "offline_sentinel_provider"
    version = "test-v1"

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = copy.deepcopy(dict(payload))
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


def _sentinel_payload(
    fixture: SyntheticVariantFixture,
) -> dict[str, Any]:
    payload = fixture.combined_matcher_payload()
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
    proposal["reasonCodes"] = ["provider_secret_sentinel"]
    for group in proposal["groups"]:
        group["label"] = SENTINEL
        group["differences"] = [
            {
                "code": "provider_secret_sentinel",
                "description": SENTINEL,
                "severity": "material",
                "consentRequired": True,
            }
        ]
    return payload


def _pipeline(
    fixture: SyntheticVariantFixture,
    payload: Mapping[str, Any],
) -> tuple[FoodAgentBasketPipeline, SyntheticCatalogClient, _PayloadProvider]:
    catalog = SyntheticCatalogClient(fixture)
    provider = _PayloadProvider(payload)
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    return pipeline, catalog, provider


def _request(fixture: SyntheticVariantFixture) -> ShoppingListRequest:
    return ShoppingListRequest(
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
    )


def _serialized(value: object) -> str:
    if hasattr(value, "to_dict"):
        value = value.to_dict()  # type: ignore[union-attr]
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def test_provider_free_text_is_removed_before_every_persisted_projection() -> None:
    fixture = _explicit_cucumber_fixture()
    payload = _sentinel_payload(fixture)
    provider = _PayloadProvider(payload)
    matcher = NeuralCandidateMatcher(provider)
    run = matcher.analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    run_projection = {
        "shoppingIntent": run.shopping_intent.to_dict(),
        "matches": [match.to_dict() for match in run.matches],
        "variantProposal": run.variant_proposal.to_dict(),
    }
    assert SENTINEL not in _serialized(run_projection)

    pipeline, catalog, pipeline_provider = _pipeline(fixture, payload)
    result = pipeline.run(_request(fixture), mode=PipelineMode.LIVE)
    validate_pwa_plan_v11(result.pwa_plan)
    persisted_job_projection = {
        "request": _request(fixture).to_dict(),
        "basket": result.basket.to_dict(),
        "plan": result.pwa_plan,
        "safeStatus": {
            "state": "succeeded",
            "errorCode": None,
        },
    }

    assert SENTINEL not in _serialized(result)
    assert SENTINEL not in _serialized(persisted_job_projection)
    assert catalog.call_count == 1
    assert pipeline_provider.call_count == 1
    assert result.ai_call_count == 1
    assert result.api_call_count == 1


def test_diagnostics_never_store_provider_exception_message(
    tmp_path: Path,
) -> None:
    diagnostics = CreateJobDiagnostics(
        enabled=True,
        data_dir=tmp_path,
        project_root=Path(__file__).resolve().parents[1],
    )
    try:
        raise RuntimeError(SENTINEL)
    except RuntimeError as exception:
        diagnostics.record_exception(
            stage="persist_job_record",
            exception=exception,
            correlation_id="diag-offline-sentinel",
            fallback_file="foodagent_local_backend/jobs.py",
            fallback_function="create_job",
            fallback_line=1,
        )

    content = diagnostics.path.read_text("utf-8")
    assert SENTINEL not in content
    assert "RuntimeError" in content
    assert "traceback" not in content.casefold()


def test_matched_attributes_are_application_owned() -> None:
    fixture = _explicit_cucumber_fixture()
    result, item, _, _ = _run_pipeline_fixture(
        fixture,
        payload=_sentinel_payload(fixture),
    )

    assert item.recommended is not None
    assert item.recommended.matched_attributes == (
        "огурцы",
        "маринованные",
    )
    assert result.pwa_plan["items"][0]["matchedAttributes"] == [
        "огурцы",
        "маринованные",
    ]
    assert SENTINEL not in _serialized(result.pwa_plan)


def test_provider_clarification_prose_is_replaced_by_app_templates() -> None:
    payload = _sentinel_payload(COFFEE_FIXTURE)
    payload["shoppingIntent"]["clarificationNeeded"] = True
    payload["shoppingIntent"]["clarificationQuestion"] = SENTINEL
    clarification = payload["variantProposal"]["clarification"]
    clarification["question"] = SENTINEL
    for index, option in enumerate(clarification["options"]):
        option["label"] = (
            f"{SENTINEL} {index}"
            if not option["chooseBestValue"]
            else f"Неважно — выберите выгоднее {SENTINEL}"
        )
    result, item, _, _ = _run_pipeline_fixture(
        COFFEE_FIXTURE,
        payload=payload,
    )

    assert item.variant_resolution is not None
    clarification_result = item.variant_resolution.clarification
    assert clarification_result is not None
    assert clarification_result.question == "Какой вариант вам нужен?"
    assert all(
        SENTINEL not in option.label
        for option in clarification_result.options
    )
    assert SENTINEL not in _serialized(item)
    assert SENTINEL not in _serialized(result.pwa_plan)


def test_provider_selected_offer_id_cannot_choose_cucumber_group() -> None:
    fresh_payload = CUCUMBER_FIXTURE.combined_matcher_payload()
    pickled_payload = copy.deepcopy(fresh_payload)
    fresh_payload["variantProposal"]["selectedOfferId"] = "2201"
    pickled_payload["variantProposal"]["selectedOfferId"] = "2202"

    first, first_item, _, _ = _run_pipeline_fixture(
        CUCUMBER_FIXTURE,
        payload=fresh_payload,
    )
    second, second_item, _, _ = _run_pipeline_fixture(
        CUCUMBER_FIXTURE,
        payload=pickled_payload,
    )

    assert first_item.recommended is None
    assert second_item.recommended is None
    assert first_item.variant_resolution is not None
    assert second_item.variant_resolution is not None
    assert (
        first_item.variant_resolution.status
        == second_item.variant_resolution.status
        == VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    assert (
        first_item.variant_resolution.to_dict()
        == second_item.variant_resolution.to_dict()
    )
    assert first.pwa_plan == second.pwa_plan


def test_explicit_pickled_cucumber_has_no_false_warning_or_fresh_substitute() -> None:
    fixture = _explicit_cucumber_fixture()
    payload = fixture.combined_matcher_payload()
    payload["variantProposal"]["selectedOfferId"] = "2201"
    result, item, _, _ = _run_pipeline_fixture(fixture, payload=payload)

    assert item.recommended is not None
    assert item.recommended.offer_id == "2202"
    assert item.recommended.consumer_warnings == ()
    assert item.recommended.trusted_differences == ()
    substitutions = (
        *item.economically_useful_substitutions,
        *item.other_acceptable_substitutions,
    )
    assert all(value.offer_id != "2201" for value in substitutions)
    exported_ids = {
        value["offerId"]
        for value in result.pwa_plan["items"][0][
            "economicallyUsefulSubstitutions"
        ]
    }
    assert "2201" not in exported_ids


def test_explicit_fresh_cucumber_selects_only_fresh_group() -> None:
    fixture = replace(
        CUCUMBER_FIXTURE,
        key="cucumber-fresh-v22",
        original_query="огурцы свежие",
    )
    result, item, _, _ = _run_pipeline_fixture(fixture)

    assert item.recommended is not None
    assert item.recommended.offer_id == "2201"
    assert result.pwa_plan["summary"]["selectedLineCount"] == 1
    assert all(
        value.offer_id not in {"2202", "2203"}
        for value in (
            *item.economically_useful_substitutions,
            *item.other_acceptable_substitutions,
        )
    )


def test_generic_and_explicit_coffee_have_separate_outcomes() -> None:
    generic, generic_item, _, _ = _run_pipeline_fixture(COFFEE_FIXTURE)
    explicit, explicit_item, _, _ = _run_pipeline_fixture(
        _explicit_ground_coffee_fixture()
    )

    assert generic_item.recommended is None
    assert generic_item.variant_resolution is not None
    assert (
        generic_item.variant_resolution.status
        == VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    assert generic.pwa_plan["summary"]["unresolvedLineCount"] == 1
    assert explicit_item.recommended is not None
    assert explicit_item.recommended.offer_id == "2302"
    assert all(
        value.offer_id not in {"2301", "2303", "2304"}
        for value in (
            *explicit_item.economically_useful_substitutions,
            *explicit_item.other_acceptable_substitutions,
        )
    )


def test_fish_fillet_is_not_replaced_by_whole_fish() -> None:
    whole_items = tuple(
        replace(
            item,
            name=(
                "Минтай замороженный целая тушка 600 г"
                if item.offer_id == "2402"
                else item.name
            ),
        )
        for item in FISH_FIXTURE.items
    )
    fixture = replace(
        FISH_FIXTURE,
        key="fish-fillet-whole-v22",
        original_query="рыба филе охлаждённая",
        items=whole_items,
    )
    _, item, _, _ = _run_pipeline_fixture(fixture)

    assert item.recommended is not None
    assert item.recommended.offer_id == "2401"
    assert all(
        value.offer_id != "2402"
        for value in (
            *item.economically_useful_substitutions,
            *item.other_acceptable_substitutions,
        )
    )


def test_milk_policy_is_directional_and_verified_szmzh_still_blocks() -> None:
    generic_result, generic_item, _, _ = _run_pipeline_fixture(MILK_FIXTURE)
    assert generic_item.recommended is not None
    assert generic_item.recommended.offer_id == "2101"
    ultra = next(
        value
        for value in generic_item.economically_useful_substitutions
        if value.offer_id == "2102"
    )
    assert ultra.consent_required is False
    assert [difference.code for difference in ultra.trusted_differences] == [
        "ultra_pasteurized_processing"
    ]
    assert any(
        "Способ обработки другой" in warning
        for warning in ultra.consumer_warnings
    )
    assert generic_result.pwa_plan["schemaVersion"] == (
        "foodagent-pwa-basket-plan-v1.1"
    )

    szmzh_fixture = replace(
        MILK_FIXTURE,
        key="milk-szmzh-v22",
        original_query="только молоко 2,5% СЗМЖ",
        items=(
            replace(
                MILK_FIXTURE.items[0],
                name="Молоко пастеризованное 2,5% СЗМЖ 930 мл",
            ),
        ),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": SENTINEL,
                    "memberOfferIds": ["2101"],
                    "differences": [],
                }
            ],
            "selectedOfferId": "2101",
            "status": "resolved",
            "confidence": 0.99,
            "reasonCodes": ["provider_claims_no_consent"],
            "clarification": None,
        },
    )
    payload = szmzh_fixture.combined_matcher_payload()
    payload["matches"][0]["materialDifferences"] = []
    payload["matches"][0]["consumerWarnings"] = []
    szmzh_result, szmzh_item, _, _ = _run_pipeline_fixture(
        szmzh_fixture,
        payload=payload,
    )
    assert szmzh_item.recommended is not None
    assert any(
        difference.code == "contains_milk_fat_substitute"
        and difference.trusted_consent_required
        for difference in szmzh_item.recommended.trusted_differences
    )
    assert len(szmzh_result.basket.consent_required_lines) == 1
    assert (
        szmzh_result.pwa_plan["summary"]["consentRequiredLineCount"]
        == 1
    )


def test_medical_language_stops_before_catalog_or_provider() -> None:
    fixture = replace(
        MILK_FIXTURE,
        key="medical-safety-v22",
        original_query="молоко при непереносимости лактозы",
    )
    pipeline, catalog, provider = _pipeline(
        fixture,
        fixture.combined_matcher_payload(),
    )
    result = pipeline.run(_request(fixture), mode=PipelineMode.LIVE)

    assert catalog.call_count == 0
    assert provider.call_count == 0
    assert result.api_call_count == 0
    assert result.ai_call_count == 0
    assert result.basket.selected_lines == ()
    assert result.basket.unresolved_lines[0].reason == SAFETY_STOP_CODE
    assert result.pwa_plan["unresolvedLines"][0]["reason"] == SAFETY_STOP_CODE


def test_plain_lactose_free_product_query_is_not_treated_as_medical_claim() -> None:
    fixture = replace(
        MILK_FIXTURE,
        key="lactose-free-product-v22",
        original_query="безлактозное молоко",
    )
    pipeline, catalog, provider = _pipeline(
        fixture,
        fixture.combined_matcher_payload(),
    )
    pipeline.run(_request(fixture), mode=PipelineMode.LIVE)

    assert catalog.call_count == 1
    assert provider.call_count == 1


def test_reverse_catalog_order_keeps_export_byte_identical() -> None:
    direct_result, _, _, _ = _run_pipeline_fixture(
        _explicit_cucumber_fixture()
    )
    reversed_fixture = replace(
        _explicit_cucumber_fixture(),
        items=tuple(reversed(_explicit_cucumber_fixture().items)),
    )
    reverse_result, _, _, _ = _run_pipeline_fixture(reversed_fixture)

    assert _serialized(direct_result.pwa_plan) == _serialized(
        reverse_result.pwa_plan
    )
    assert _serialized(direct_result.basket) == _serialized(
        reverse_result.basket
    )
