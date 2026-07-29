from __future__ import annotations

import json
import socket
import subprocess
import urllib.request
from dataclasses import replace
from typing import Any

import pytest

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.cdp import StdlibCdpBackend
from kuper_browser_catalog.clarification_models import (
    SzmzhQueryState,
    parse_szmzh_query_state,
)
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import (
    CandidateClassification,
    MilkFatSubstitute,
)
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.offline_variant_fixtures import (
    CREATED_AT,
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
from kuper_browser_catalog.pwa_exporter import (
    PWA_SCHEMA_VERSION_V11,
    PwaBasketPlanExporter,
)
from kuper_browser_catalog.recommendation_models import OptimizationPolicy
from kuper_browser_catalog.trusted_attributes import (
    SAFETY_STOP_CODE,
    requires_manual_safety_check,
)

from test_blockers_v023 import (
    _pipeline_result,
    _recommend_without_proposal,
)


PROVIDER_SENTINEL = "PROVIDER_PRIVATE_SENTINEL_V033"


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


MEDICAL_BLOCKED = (
    "молоко не разрешил врач",
    "молоко не разрешила врач",
    "молоко не разрешено врачом",
    "молоко не рекомендовал врач",
    "молоко врач не рекомендовал",
    "врач рекомендовал не пить молоко",
    "по рекомендации врача не пить молоко",
    "по совету врача не пить молоко",
    "мне запретили молоко по здоровью",
    "молоко нельзя по назначению врача",
    "молоко убрал врач из рациона",
    "врач исключил молоко из рациона",
)


def _separator_variants(value: str) -> tuple[str, ...]:
    return (
        value,
        value.replace(" ", "\t"),
        value.replace(" ", "\u00a0"),
        value.replace(" ", "\u200b"),
        "  " + value.replace(" ", "   ") + "  ",
        value.replace(" ", ", ", 1) + ".",
    )


@pytest.mark.parametrize(
    "query",
    tuple(
        variant
        for original in MEDICAL_BLOCKED
        for variant in _separator_variants(original)
    ),
)
def test_medical_authority_restrictions_stop_before_any_external_call(
    query: str,
) -> None:
    fixture = replace(
        MILK_FIXTURE,
        key="medical-boundary-v033",
        original_query=query,
    )

    result, catalog, provider = _pipeline_result(fixture)

    assert requires_manual_safety_check(query) is True
    assert catalog.call_count == 0
    assert provider.call_count == 0
    assert result.api_call_count == 0
    assert result.ai_call_count == 0
    assert result.basket.selected_lines == ()
    assert result.basket.unresolved_lines[0].reason == SAFETY_STOP_CODE


@pytest.mark.parametrize(
    "query",
    (
        "безлактозное молоко",
        "безглютеновый хлеб",
        "печенье без арахиса",
        "детское молоко с 6 месяцев",
        "врач разрешил молоко",
        "врач рекомендует молоко",
        "молоко по рекомендации врача",
    ),
)
def test_neutral_or_positive_product_language_remains_allowed(
    query: str,
) -> None:
    assert requires_manual_safety_check(query) is False


SZMZH_FORBIDDEN = (
    "не надо СЗМЖ",
    "СЗМЖ не надо",
    "не использовать СЗМЖ",
    "СЗМЖ не использовать",
    "не добавлять СЗМЖ",
    "не брать СЗМЖ",
    "СЗМЖ не нужен",
    "избегать СЗМЖ",
    "СЗМЖ убрать",
    "исключить СЗМЖ",
    "запретить СЗМЖ",
    "СЗМЖ под запретом",
    "молоко с заменителем молочного жира не хочу",
    "без растительного заменителя молочного жира",
    "без заменителя молочного жира",
    "без замены молочного жира растительным жиром",
)


@pytest.mark.parametrize(
    "query",
    tuple(
        variant
        for original in SZMZH_FORBIDDEN
        for variant in (
            original,
            original.replace(" ", "\t"),
            original.replace(" ", "\u00a0"),
            original.replace(" ", "\u200b"),
        )
    ),
)
def test_szmzh_negation_has_priority_over_marker_fallback(
    query: str,
) -> None:
    assert parse_szmzh_query_state(query) == SzmzhQueryState.FORBIDDEN


@pytest.mark.parametrize(
    ("query", "expected"),
    (
        ("можно СЗМЖ", SzmzhQueryState.PERMITTED),
        ("только СЗМЖ", SzmzhQueryState.REQUIRED),
        (
            "можно ли СЗМЖ?",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "без СЗМЖ, но только СЗМЖ",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        ("молоко 2,5%", SzmzhQueryState.UNSPECIFIED),
    ),
)
def test_szmzh_state_controls_remain_typed(
    query: str,
    expected: SzmzhQueryState,
) -> None:
    assert parse_szmzh_query_state(query) == expected


def _milk_fixture(
    *,
    query: str = "молоко 2,5%",
    unsafe_name: str,
    safe: bool = True,
    unsafe_classification: CandidateClassification = (
        CandidateClassification.ACCEPTABLE_SUBSTITUTE
    ),
) -> SyntheticVariantFixture:
    items: list[SyntheticVariantItem] = []
    groups: list[dict[str, Any]] = []
    if safe:
        items.append(
            SyntheticVariantItem(
                offer_id="3301",
                name="Молоко пастеризованное 2,5% БЗМЖ 1 л",
                volume="1 л",
                price="70.00",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("молоко", "жирность 2,5%"),
            )
        )
        groups.append(
            {
                "label": "safe",
                "memberOfferIds": ["3301"],
                "differences": [],
            }
        )
    items.append(
        SyntheticVariantItem(
            offer_id="3302",
            name=unsafe_name,
            volume="1 л",
            price="50.00",
            classification=unsafe_classification,
            semantic_score=100,
            matched_attributes=(PROVIDER_SENTINEL,),
            differing_attributes=(PROVIDER_SENTINEL,),
            material_differences=(PROVIDER_SENTINEL,),
            consumer_warnings=(PROVIDER_SENTINEL,),
            substitution_changes=(PROVIDER_SENTINEL,),
        )
    )
    groups.append(
        {
            "label": PROVIDER_SENTINEL,
            "memberOfferIds": ["3302"],
            "differences": [
                {
                    "code": "provider_advisory",
                    "description": PROVIDER_SENTINEL,
                    "severity": "info",
                    "consentRequired": False,
                }
            ],
        }
    )
    return SyntheticVariantFixture(
        key="milk-fat-substitute-v033",
        original_query=query,
        product_type="молоко",
        explicit_attributes=("жирность 2,5%",),
        items=tuple(items),
        variant_proposal={
            "productFamily": PROVIDER_SENTINEL,
            "groups": groups,
            "selectedOfferId": "3302",
            "status": "resolved",
            "confidence": 0.99,
            "reasonCodes": ["provider_selected_unsafe"],
            "clarification": None,
        },
    )


CATALOG_CONTAINS = (
    "Молоко 2,5% с заменой молочного жира растительным жиром 1 л",
    (
        "Молоко 2,5% с частичной заменой молочного жира "
        "растительным жиром 1 л"
    ),
    (
        "Молоко 2,5% с заменой молочного жира "
        "растительными жирами 1 л"
    ),
    "Молоко 2,5% содержит растительный заменитель молочного жира 1 л",
    "Молоко питьевое 2,5% с растительным жиром 1 л",
)


@pytest.mark.parametrize("name", CATALOG_CONTAINS)
def test_catalog_milk_fat_substitute_phrases_are_verified(
    name: str,
) -> None:
    signals = CandidateSignalExtractor().extract(name)
    assert signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS


@pytest.mark.parametrize(
    "name",
    (
        "Молоко без заменителя молочного жира 1 л",
        "Молоко без растительного заменителя молочного жира 1 л",
        "Молоко не содержит заменитель молочного жира 1 л",
    ),
)
def test_catalog_negative_substitute_phrases_are_verified_none(
    name: str,
) -> None:
    signals = CandidateSignalExtractor().extract(name)
    assert signals.milk_fat_substitute == MilkFatSubstitute.NONE


def test_unrelated_plant_words_do_not_create_a_regulated_signal() -> None:
    signals = CandidateSignalExtractor().extract(
        "Молоко 2,5% растительный витаминный комплекс 1 л"
    )
    assert signals.milk_fat_substitute == MilkFatSubstitute.UNKNOWN


@pytest.mark.parametrize(
    "marker",
    ("ЗМЖ", "CМЖ", "СЗМ", "С-З-М-Ж", "С/З/М/Ж", "С3МЖ"),
)
def test_suspicious_regulated_markers_get_a_distinct_fail_closed_signal(
    marker: str,
) -> None:
    signals = CandidateSignalExtractor().extract(
        f"Молоко пастеризованное 2,5% {marker} 1 л"
    )
    assert signals.milk_fat_substitute.value == "suspected"
    assert "suspected_milk_fat_marker" in signals.signal_warnings


@pytest.mark.parametrize("marker", ("МДЖ", "ГОСТ", "EAC", "БрендX"))
def test_unrelated_abbreviations_do_not_trigger_suspicious_marker(
    marker: str,
) -> None:
    signals = CandidateSignalExtractor().extract(
        f"Молоко пастеризованное 2,5% {marker} 1 л"
    )
    assert signals.milk_fat_substitute != MilkFatSubstitute.CONTAINS
    assert signals.milk_fat_substitute.value != "suspected"


def _run_pipeline(
    fixture: SyntheticVariantFixture,
    *,
    reverse: bool = False,
):
    class _Catalog(SyntheticCatalogClient):
        def search(self, **kwargs: Any):
            result = super().search(**kwargs)
            if not reverse:
                return result
            return replace(
                result,
                offers=tuple(reversed(result.offers)),
            )

    catalog = _Catalog(fixture)
    provider = SyntheticCombinedMatcherProvider(fixture)
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    request = ShoppingListRequest(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        lines=(
            ShoppingListLineRequest(
                line_id="line-milk-v033",
                original_text=fixture.original_query,
                requested_packages=1,
            ),
        ),
        policy=OptimizationPolicy(),
        created_at=CREATED_AT,
    )
    result = pipeline.run(request, mode=PipelineMode.LIVE)
    return result, catalog, provider


@pytest.mark.parametrize("reverse", (False, True))
def test_full_pipeline_discloses_cheaper_confirmed_substitute(
    reverse: bool,
) -> None:
    fixture = _milk_fixture(
        unsafe_name=(
            "Молоко пастеризованное 2,5% с частичной заменой "
            "молочного жира растительным жиром 1 л"
        )
    )

    result, catalog, provider = _run_pipeline(fixture, reverse=reverse)
    plan = result.pwa_plan

    assert plan["schemaVersion"] == PWA_SCHEMA_VERSION_V11
    assert plan["items"][0]["offerId"] == "3301"
    substitution = plan["items"][0]["economicallyUsefulSubstitutions"][0]
    assert substitution["offerId"] == "3302"
    assert substitution["consentRequired"] is True
    assert substitution["materialDifferences"]
    assert substitution["consumerWarnings"]
    assert catalog.call_count == provider.call_count == 1
    assert result.api_call_count == result.ai_call_count == 1
    assert PROVIDER_SENTINEL not in json.dumps(plan, ensure_ascii=False)
    validate_pwa_plan_v11(plan)


def test_explicit_szmzh_selection_reaches_consent_required_lines() -> None:
    fixture = _milk_fixture(
        query="только молоко 2,5% СЗМЖ",
        unsafe_name=(
            "Молоко пастеризованное 2,5% с частичной заменой "
            "молочного жира растительным жиром 1 л"
        ),
        unsafe_classification=CandidateClassification.EXACT_MATCH,
    )

    result, _, _ = _run_pipeline(fixture)
    plan = result.pwa_plan

    assert plan["items"] == []
    assert plan["unresolvedLines"][0]["reason"] == (
        "material_difference_requires_consent"
    )
    assert plan["consentRequiredLines"][0]["proposedOfferId"] == "3302"
    assert plan["consentRequiredLines"][0]["materialDifferences"]
    assert plan["consentRequiredLines"][0]["consumerWarnings"]
    validate_pwa_plan_v11(plan)


def test_full_pipeline_result_is_byte_stable_for_candidate_order() -> None:
    fixture = _milk_fixture(
        unsafe_name=(
            "Молоко пастеризованное 2,5% с частичной заменой "
            "молочного жира растительным жиром 1 л"
        )
    )

    direct, _, _ = _run_pipeline(fixture, reverse=False)
    reverse, _, _ = _run_pipeline(fixture, reverse=True)

    canonical_direct = json.dumps(
        direct.pwa_plan,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    canonical_reverse = json.dumps(
        reverse.pwa_plan,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    assert canonical_direct == canonical_reverse


@pytest.mark.parametrize("query", SZMZH_FORBIDDEN)
def test_forbidden_szmzh_never_inverts_to_the_only_unsafe_candidate(
    query: str,
) -> None:
    fixture = _milk_fixture(
        query=query,
        unsafe_name="Молоко пастеризованное 2,5% СЗМЖ 1 л",
        safe=False,
    )

    result = _recommend_without_proposal(fixture)

    assert result.recommended is None
    assert result.economically_useful_substitutions == ()
    assert result.other_acceptable_substitutions == ()


@pytest.mark.parametrize("marker", ("ЗМЖ", "С-З-М-Ж"))
@pytest.mark.parametrize("reverse", (False, True))
def test_suspicious_marker_never_becomes_silent_primary_or_substitution(
    marker: str,
    reverse: bool,
) -> None:
    fixture = _milk_fixture(
        unsafe_name=f"Молоко пастеризованное 2,5% {marker} 1 л"
    )

    result, _, _ = _run_pipeline(fixture, reverse=reverse)
    plan = result.pwa_plan

    assert plan["items"][0]["offerId"] == "3301"
    assert plan["items"][0]["economicallyUsefulSubstitutions"] == []
    assert "3302" not in json.dumps(plan, ensure_ascii=False)
    assert PROVIDER_SENTINEL not in json.dumps(plan, ensure_ascii=False)
    validate_pwa_plan_v11(plan)
