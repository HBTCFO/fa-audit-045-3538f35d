from __future__ import annotations

import json
import socket
import subprocess
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from foodagent_local_backend.diagnostics import CreateJobDiagnostics
from foodagent_local_backend.variant_artifacts import (
    _explicit_cucumber_fixture,
    _explicit_ground_coffee_fixture,
)
from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.cdp import StdlibCdpBackend
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import (
    CandidateClassification,
    MatcherRun,
    MilkFatSubstitute,
)
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.milk_variant_policy import (
    explicitly_requires_szmzh,
    parse_milk_variant_intent,
)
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
    SyntheticVariantItem,
)
from kuper_browser_catalog.pipeline_models import (
    PipelineMode,
    ShoppingListLineRequest,
    ShoppingListRequest,
)
from kuper_browser_catalog.product_variant_resolver import (
    ProductVariantResolver,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.recommendation_models import OptimizationPolicy
from kuper_browser_catalog.trusted_attributes import (
    SAFETY_STOP_CODE,
    TrustedIntentBuilder,
    requires_manual_safety_check,
)
from kuper_browser_catalog.variant_family_policy import (
    APP_CHOOSE_BEST_LABEL,
    candidate_variant_code,
    requested_variant_code,
)
from kuper_browser_catalog.variant_models import (
    ResolverInput,
    VariantCandidateInput,
    VariantResolutionStatus,
)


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


def _resolver_input_without_proposal(
    fixture: SyntheticVariantFixture,
    *,
    reverse: bool = False,
) -> ResolverInput:
    candidates = fixture.matcher_candidates(reverse=reverse)
    classifications = {
        item.offer_id: item.classification for item in fixture.items
    }
    return ResolverInput(
        intent=TrustedIntentBuilder().build(fixture.original_query),
        candidates=tuple(
            VariantCandidateInput(
                offer_id=candidate.offer_id,
                name=candidate.name,
                volume_raw=candidate.volume_raw,
                volume_from_name_raw=candidate.volume_from_name_raw,
                normalized_quantity=candidate.normalized_quantity,
                normalized_unit=candidate.normalized_unit,
                candidate_signals=candidate.candidate_signals,
                classification=classifications[candidate.offer_id],
            )
            for candidate in candidates
        ),
        proposal=None,
    )


def _payload_without_proposal(
    fixture: SyntheticVariantFixture,
) -> dict[str, Any]:
    payload = fixture.combined_matcher_payload()
    payload.pop("variantProposal")
    payload["shoppingIntent"]["clarificationNeeded"] = False
    payload["shoppingIntent"]["clarificationQuestion"] = None
    signals_by_id = {
        candidate.offer_id: candidate.candidate_signals.to_dict()
        for candidate in fixture.matcher_candidates()
    }
    for row in payload["matches"]:
        row["candidateSignals"] = signals_by_id[row["offerId"]]
    return payload


def _recommend_without_proposal(
    fixture: SyntheticVariantFixture,
    *,
    reverse: bool = False,
):
    return SingleItemRecommendationEngine().recommend(
        normalized_products=fixture.normalized_offers(reverse=reverse),
        matcher_payload=_payload_without_proposal(fixture),
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        policy=OptimizationPolicy(),
    )


def _plan_without_proposal(
    fixture: SyntheticVariantFixture,
    *,
    reverse: bool = False,
) -> dict[str, Any]:
    item = _recommend_without_proposal(fixture, reverse=reverse)
    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id=f"line-{fixture.key}",
                original_text=fixture.original_query,
                requested_packages=1,
                item_result=item,
            ),
        ),
    )
    return PwaBasketPlanExporter().export(basket)


class _NoProposalMatcher:
    def __init__(self, fixture: SyntheticVariantFixture) -> None:
        self.provider = SyntheticCombinedMatcherProvider(fixture)
        self.inner = NeuralCandidateMatcher(self.provider)

    def analyze(self, **kwargs: Any) -> MatcherRun:
        run = self.inner.analyze(**kwargs)
        return replace(
            run,
            shopping_intent=replace(
                run.shopping_intent,
                clarification_needed=False,
                clarification_question=None,
            ),
            variant_proposal=None,
        )


def _pipeline_result(fixture: SyntheticVariantFixture):
    catalog = SyntheticCatalogClient(fixture)
    matcher = _NoProposalMatcher(fixture)
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=matcher,
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    request = ShoppingListRequest(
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
    result = pipeline.run(request, mode=PipelineMode.LIVE)
    return result, catalog, matcher.provider


def _explicit_fish_fixture() -> SyntheticVariantFixture:
    return replace(
        FISH_FIXTURE,
        key="fish-fillet-chilled",
        original_query="рыба филе охлаждённая",
        explicit_attributes=("филе", "охлаждённая"),
        items=(
            FISH_FIXTURE.items[0],
            FISH_FIXTURE.items[1],
            replace(
                FISH_FIXTURE.items[2],
                name="Форель целая охлаждённая 900 г",
                classification=CandidateClassification.ACCEPTABLE_SUBSTITUTE,
            ),
            FISH_FIXTURE.items[3],
        ),
    )


def _milk_szmzh_fixture(query: str) -> SyntheticVariantFixture:
    return replace(
        MILK_FIXTURE,
        key="milk-szmzh-permission",
        original_query=query,
        items=(
            replace(
                MILK_FIXTURE.items[0],
                offer_id="3101",
                name="Молоко пастеризованное 2,5% БЗМЖ 1 л",
                volume="1 л",
                price="70.00",
            ),
            replace(
                MILK_FIXTURE.items[1],
                offer_id="3102",
                name="Молоко пастеризованное 2,5% СЗМЖ 1 л",
                volume="1 л",
                price="50.00",
            ),
        ),
    )


def test_generic_cucumber_without_proposal_requires_clarification() -> None:
    resolution = ProductVariantResolver().resolve(
        _resolver_input_without_proposal(CUCUMBER_FIXTURE)
    )
    result = _recommend_without_proposal(CUCUMBER_FIXTURE)

    assert resolution.status == VariantResolutionStatus.CLARIFICATION_REQUIRED
    assert result.recommended is None
    assert result.economically_useful_substitutions == ()
    assert result.other_acceptable_substitutions == ()


def test_explicit_pickled_without_proposal_excludes_fresh_substitute() -> None:
    fixture = _explicit_cucumber_fixture()
    resolution = ProductVariantResolver().resolve(
        _resolver_input_without_proposal(fixture)
    )
    result = _recommend_without_proposal(fixture)

    assert resolution.status == VariantResolutionStatus.RESOLVED
    assert resolution.selected_offer_ids() == ("2202",)
    assert result.recommended is not None
    assert result.recommended.offer_id == "2202"
    all_substitutions = (
        *result.economically_useful_substitutions,
        *result.other_acceptable_substitutions,
    )
    assert "2201" not in {value.offer_id for value in all_substitutions}


def test_generic_coffee_without_proposal_requires_clarification() -> None:
    result = _recommend_without_proposal(COFFEE_FIXTURE)
    assert result.variant_resolution is not None
    assert result.variant_resolution.status == (
        VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    assert result.recommended is None


def test_explicit_ground_coffee_without_proposal_selects_ground_only() -> None:
    result = _recommend_without_proposal(_explicit_ground_coffee_fixture())
    assert result.recommended is not None
    assert result.recommended.offer_id == "2302"
    assert not result.economically_useful_substitutions
    assert not result.other_acceptable_substitutions


def test_fish_fillet_without_proposal_never_exports_whole_fish() -> None:
    result = _recommend_without_proposal(_explicit_fish_fixture())
    assert result.recommended is not None
    assert result.recommended.offer_id == "2401"
    substitutions = (
        *result.economically_useful_substitutions,
        *result.other_acceptable_substitutions,
    )
    assert "2403" not in {value.offer_id for value in substitutions}


def test_unknown_family_without_proposal_fails_closed_through_pwa() -> None:
    fixture = replace(
        CUCUMBER_FIXTURE,
        key="unknown-family",
        original_query="салфетки бумажные",
        product_type="товар",
        explicit_attributes=(),
    )
    item = _recommend_without_proposal(fixture)
    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="unknown",
                original_text=fixture.original_query,
                requested_packages=1,
                item_result=item,
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)

    assert item.recommended is None
    assert not item.economically_useful_substitutions
    assert not item.other_acceptable_substitutions
    assert len(basket.unresolved_lines) == 1
    assert plan["summary"]["unresolvedLineCount"] == 1
    validate_pwa_plan_v11(plan)


@pytest.mark.parametrize(
    "fixture",
    (
        CUCUMBER_FIXTURE,
        _explicit_cucumber_fixture(),
        COFFEE_FIXTURE,
        _explicit_ground_coffee_fixture(),
        _explicit_fish_fixture(),
    ),
)
def test_no_proposal_resolution_is_source_order_independent(
    fixture: SyntheticVariantFixture,
) -> None:
    direct = ProductVariantResolver().resolve(
        _resolver_input_without_proposal(fixture)
    ).to_dict()
    reverse = ProductVariantResolver().resolve(
        _resolver_input_without_proposal(fixture, reverse=True)
    ).to_dict()
    assert json.dumps(direct, sort_keys=True, ensure_ascii=False) == json.dumps(
        reverse,
        sort_keys=True,
        ensure_ascii=False,
    )


@pytest.mark.parametrize(
    "fixture",
    (CUCUMBER_FIXTURE, _explicit_cucumber_fixture()),
)
def test_no_proposal_pwa_output_is_source_order_independent(
    fixture: SyntheticVariantFixture,
) -> None:
    direct = _plan_without_proposal(fixture)
    reverse = _plan_without_proposal(fixture, reverse=True)
    assert json.dumps(
        direct,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ) == json.dumps(
        reverse,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def test_full_pipeline_without_proposal_is_fail_closed() -> None:
    result, catalog, provider = _pipeline_result(CUCUMBER_FIXTURE)
    validate_pwa_plan_v11(result.pwa_plan)

    assert result.pwa_plan["summary"]["selectedLineCount"] == 0
    assert result.pwa_plan["summary"]["unresolvedLineCount"] == 1
    assert catalog.call_count == 1
    assert provider.call_count == 1
    assert result.api_call_count == 1
    assert result.ai_call_count == 1


def test_full_pipeline_explicit_pickled_without_proposal_resolves() -> None:
    result, catalog, provider = _pipeline_result(
        _explicit_cucumber_fixture()
    )
    validate_pwa_plan_v11(result.pwa_plan)
    assert result.pwa_plan["items"][0]["offerId"] == "2202"
    assert result.pwa_plan["items"][0][
        "economicallyUsefulSubstitutions"
    ] == []
    assert catalog.call_count == provider.call_count == 1


@pytest.mark.parametrize(
    ("fixture", "selected_offer_id", "unresolved_count"),
    (
        (COFFEE_FIXTURE, None, 1),
        (_explicit_ground_coffee_fixture(), "2302", 0),
        (_explicit_fish_fixture(), "2401", 0),
        (
            replace(
                CUCUMBER_FIXTURE,
                key="unknown-family-pipeline",
                original_query="салфетки бумажные",
                product_type="товар",
                explicit_attributes=(),
            ),
            None,
            1,
        ),
    ),
)
def test_no_proposal_full_pipeline_family_outcomes(
    fixture: SyntheticVariantFixture,
    selected_offer_id: str | None,
    unresolved_count: int,
) -> None:
    result, catalog, provider = _pipeline_result(fixture)
    validate_pwa_plan_v11(result.pwa_plan)
    actual_selected = (
        result.pwa_plan["items"][0]["offerId"]
        if result.pwa_plan["items"]
        else None
    )
    assert actual_selected == selected_offer_id
    assert result.pwa_plan["summary"]["unresolvedLineCount"] == (
        unresolved_count
    )
    if fixture.key == "fish-fillet-chilled":
        substitutions = result.pwa_plan["items"][0][
            "economicallyUsefulSubstitutions"
        ]
        assert "2403" not in {
            value["offerId"] for value in substitutions
        }
    assert catalog.call_count == provider.call_count == 1


@pytest.mark.parametrize(
    "query",
    (
        "я не переношу лактозу",
        "ребёнок не переносит молоко",
        "мы не переносим глютен",
        "продукт без аллергена арахиса",
        "аллергия на арахис",
        "риск анафилаксии",
        "непереносимость лактозы",
        "целиакия",
        "мне нельзя лактозу по здоровью",
        "мне нельзя глютен по здоровью",
        "по здоровью нельзя молоко",
        "по здоровью мне нельзя молоко",
    ),
)
def test_medical_language_stops_before_catalog_and_provider(
    query: str,
) -> None:
    fixture = replace(MILK_FIXTURE, key="medical", original_query=query)
    result, catalog, provider = _pipeline_result(fixture)
    assert requires_manual_safety_check(query)
    assert catalog.call_count == 0
    assert provider.call_count == 0
    assert result.api_call_count == 0
    assert result.ai_call_count == 0
    assert result.basket.unresolved_lines[0].reason == SAFETY_STOP_CODE


@pytest.mark.parametrize(
    "query",
    (
        "безлактозное молоко",
        "печенье без арахиса",
        "детское молоко с 6 месяцев",
    ),
)
def test_normal_product_attributes_are_not_medical_stops(query: str) -> None:
    assert not requires_manual_safety_check(query)


def test_medical_details_do_not_enter_diagnostics(tmp_path: Path) -> None:
    query = "ребёнок не переносит молоко"
    diagnostics = CreateJobDiagnostics(
        enabled=True,
        data_dir=tmp_path,
        project_root=Path(__file__).resolve().parents[1],
    )
    try:
        raise RuntimeError(query)
    except RuntimeError as exception:
        diagnostics.record_exception(
            stage="persist_job_record",
            exception=exception,
            correlation_id="medical-guard-offline",
            fallback_file="foodagent_local_backend/jobs.py",
            fallback_function="create_job",
            fallback_line=1,
        )
    content = (tmp_path / "diagnostics" / "create-job.jsonl").read_text(
        encoding="utf-8"
    )
    assert query not in content
    assert "молоко" not in content


@pytest.mark.parametrize(
    "name",
    (
        "Рыба свежемороженая",
        "Рыба свежезамороженная",
        "Рыба мороженая",
        "Рыба замороженная",
    ),
)
def test_fresh_frozen_candidate_is_frozen(name: str) -> None:
    assert candidate_variant_code("рыба", name).endswith(":frozen")


@pytest.mark.parametrize(
    "query",
    (
        "рыба свежемороженая",
        "рыба свежезамороженная",
        "рыба мороженая",
        "рыба замороженная",
    ),
)
def test_fresh_frozen_request_is_frozen(query: str) -> None:
    assert requested_variant_code("рыба", query) == "*:frozen"


def test_fresh_frozen_fish_is_not_grouped_with_chilled() -> None:
    fixture = replace(
        FISH_FIXTURE,
        key="fresh-frozen-fish",
        original_query="рыба филе свежемороженая",
        items=(
            replace(
                FISH_FIXTURE.items[0],
                name="Форель филе свежемороженая 400 г",
            ),
            replace(
                FISH_FIXTURE.items[1],
                name="Форель филе охлаждённая 600 г",
            ),
        ),
    )
    resolution = ProductVariantResolver().resolve(
        _resolver_input_without_proposal(fixture)
    )
    assert resolution.status == VariantResolutionStatus.RESOLVED
    assert resolution.selected_offer_ids() == ("2401",)
    assert len(resolution.groups) == 2
    item = _recommend_without_proposal(fixture)
    assert item.recommended is not None
    assert item.recommended.offer_id == "2401"
    substitutions = (
        *item.economically_useful_substitutions,
        *item.other_acceptable_substitutions,
    )
    assert "2402" not in {value.offer_id for value in substitutions}


@pytest.mark.parametrize(
    ("query", "required", "ordinary_primary"),
    (
        ("молоко 2,5%", False, True),
        ("молоко 2,5%, можно СЗМЖ", False, True),
        ("молоко 2,5%, СЗМЖ допустимо", False, True),
        ("молоко 2,5% СЗМЖ", True, False),
        ("только молоко СЗМЖ", True, False),
    ),
)
def test_szmzh_required_and_permitted_are_distinct(
    query: str,
    required: bool,
    ordinary_primary: bool,
) -> None:
    fixture = _milk_szmzh_fixture(query)
    result = _recommend_without_proposal(fixture)
    intent = parse_milk_variant_intent(
        TrustedIntentBuilder().build(query)
    )
    assert explicitly_requires_szmzh(intent) is required
    assert result.recommended is not None
    assert (
        result.recommended.candidate_signals.milk_fat_substitute
        == MilkFatSubstitute.NONE
    ) is ordinary_primary
    if ordinary_primary:
        substitute = next(
            value
            for value in (
                *result.economically_useful_substitutions,
                *result.other_acceptable_substitutions,
            )
            if value.offer_id == "3102"
        )
        assert substitute.consent_required is True
        assert substitute.material_differences
    else:
        assert any(
            difference.trusted_consent_required
            for difference in result.recommended.trusted_differences
        )


def test_fish_clarification_labels_are_unique_and_complete() -> None:
    labels_and_names = (
        ("4101", "Рыба филе 400 г"),
        ("4102", "Рыба стейк 400 г"),
        ("4103", "Рыба целая 900 г"),
        ("4104", "Рыба охлаждённая 500 г"),
        ("4105", "Рыба замороженная 500 г"),
        ("4106", "Рыба 500 г"),
        ("4107", "Рыба копчёная 300 г"),
        ("4108", "Рыба солёная 300 г"),
        ("4109", "Рыба готовая охлаждённая 300 г"),
        ("4110", "Рыба готовая замороженная 300 г"),
        ("4111", "Рыба готовая 300 г"),
    )
    fixture = SyntheticVariantFixture(
        key="fish-labels",
        original_query="рыба",
        product_type="рыба",
        explicit_attributes=(),
        items=tuple(
            SyntheticVariantItem(
                offer_id=offer_id,
                name=name,
                volume=name.rsplit(" ", 2)[-2] + " г",
                price="100.00",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=90,
                matched_attributes=("рыба",),
            )
            for offer_id, name in labels_and_names
        ),
        variant_proposal=FISH_FIXTURE.variant_proposal,
    )
    resolution = ProductVariantResolver().resolve(
        _resolver_input_without_proposal(fixture)
    )
    assert resolution.status == VariantResolutionStatus.CLARIFICATION_REQUIRED
    assert resolution.clarification is not None
    labels = [option.label for option in resolution.clarification.options]
    assert len(labels) == len(set(label.casefold() for label in labels))
    assert labels.count(APP_CHOOSE_BEST_LABEL) == 1
    ordinary = [
        option
        for option in resolution.clarification.options
        if not option.choose_best_value
    ]
    assert len(ordinary) == len(resolution.groups)
    assert {
        group_id for option in ordinary for group_id in option.group_ids
    } == {group.group_id for group in resolution.groups}


@pytest.mark.parametrize(
    "name",
    (
        "Молоко сзмж 1 л",
        "Молоко Сзмж 1 л",
        "Молоко С\u200bЗМЖ 1 л",
        "Молоко СЗМЖ БЗМЖ 1 л",
    ),
)
def test_szmzh_signal_is_fail_closed_across_case_and_unicode(
    name: str,
) -> None:
    signals = CandidateSignalExtractor().extract(name)
    assert signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS


def _one_group_provider_proposal(
    fixture: SyntheticVariantFixture,
) -> dict[str, Any]:
    payload = _payload_without_proposal(fixture)
    payload["variantProposal"] = {
        "productFamily": fixture.product_type,
        "groups": [
            {
                "label": "provider group",
                "memberOfferIds": sorted(
                    item.offer_id for item in fixture.items
                ),
                "differences": [],
            }
        ],
        "selectedOfferId": fixture.items[-1].offer_id,
        "status": "resolved",
        "confidence": 0.99,
        "reasonCodes": ["provider_group_merge"],
        "clarification": None,
    }
    return payload


def test_provider_cannot_merge_fresh_and_pickled_cucumbers() -> None:
    fixture = _explicit_cucumber_fixture()
    result = SingleItemRecommendationEngine().recommend(
        normalized_products=fixture.normalized_offers(),
        matcher_payload=_one_group_provider_proposal(fixture),
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        policy=OptimizationPolicy(),
    )
    assert result.recommended is not None
    assert result.recommended.offer_id == "2202"
    substitutions = (
        *result.economically_useful_substitutions,
        *result.other_acceptable_substitutions,
    )
    assert "2201" not in {value.offer_id for value in substitutions}


def test_provider_cannot_merge_fillet_and_whole_fish() -> None:
    fixture = _explicit_fish_fixture()
    result = SingleItemRecommendationEngine().recommend(
        normalized_products=fixture.normalized_offers(),
        matcher_payload=_one_group_provider_proposal(fixture),
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        policy=OptimizationPolicy(),
    )
    assert result.recommended is not None
    assert result.recommended.offer_id == "2401"
    substitutions = (
        *result.economically_useful_substitutions,
        *result.other_acceptable_substitutions,
    )
    assert "2403" not in {value.offer_id for value in substitutions}


def test_provider_consent_false_cannot_remove_verified_szmzh_consent() -> None:
    fixture = _milk_szmzh_fixture("только молоко 2,5% СЗМЖ")
    payload = _payload_without_proposal(fixture)
    payload["variantProposal"] = {
        "productFamily": "молоко",
        "groups": [
            {
                "label": "ordinary",
                "memberOfferIds": ["3101"],
                "differences": [],
            },
            {
                "label": "szmzh",
                "memberOfferIds": ["3102"],
                "differences": [
                    {
                        "code": "provider_claims_no_consent",
                        "description": "не требует согласия",
                        "severity": "info",
                        "consentRequired": False,
                    }
                ],
            },
        ],
        "selectedOfferId": "3101",
        "status": "resolved",
        "confidence": 0.99,
        "reasonCodes": ["provider_claims_no_consent"],
        "clarification": None,
    }
    item = SingleItemRecommendationEngine().recommend(
        normalized_products=fixture.normalized_offers(),
        matcher_payload=payload,
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        policy=OptimizationPolicy(),
    )
    assert item.recommended is not None
    assert item.recommended.offer_id == "3102"
    assert any(
        difference.code == "contains_milk_fat_substitute"
        and difference.trusted_consent_required
        for difference in item.recommended.trusted_differences
    )
    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="szmzh",
                original_text=fixture.original_query,
                requested_packages=1,
                item_result=item,
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)
    assert len(basket.consent_required_lines) == 1
    assert plan["consentRequiredLines"][0]["consentRequired"] is True
    assert "не требует согласия" not in json.dumps(
        plan,
        ensure_ascii=False,
    )
