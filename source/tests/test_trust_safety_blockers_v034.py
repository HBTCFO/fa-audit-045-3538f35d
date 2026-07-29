from __future__ import annotations

import json
import socket
import subprocess
import urllib.request
from dataclasses import replace
from typing import Any

import pytest

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.cdp import StdlibCdpBackend
from kuper_browser_catalog.clarification_models import (
    SzmzhQueryState,
    parse_szmzh_query_state,
)
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.matcher_models import (
    CandidateClassification,
    MilkFatSubstitute,
)
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.trusted_attributes import (
    SAFETY_STOP_CODE,
    requires_manual_safety_check,
)

from test_blockers_v023 import _pipeline_result
from test_trust_safety_blockers_v033 import (
    PROVIDER_SENTINEL,
    _milk_fixture,
    _run_pipeline,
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


MEDICAL_BLOCKED = (
    "по совету врача отказаться от молока",
    "врач посоветовал отказаться от молока",
    "врач сказал отказаться от молока",
    "не употребляю молоко по рекомендации врача",
    "гастроэнтеролог запретил молоко",
    "эндокринолог рекомендовал исключить сахар",
    "по предписанию врача убрать молоко",
    "по назначению врача отказаться от молока",
    "врач рекомендовал воздержаться от молока",
    "врач рекомендовал ограничить употребление молока",
    "врач не советует пить молоко",
    "педиатр попросил убрать молоко из питания",
    "отказаться от молока по рекомендации врача",
    "врач — не — рекомендовал молоко",
    "врач не-рекомендовал молоко",
    "по рекомендации врача — не — пить молоко",
)
MEDICAL_ALLOWED = (
    "врач разрешил молоко",
    "врач рекомендует молоко",
    "молоко по рекомендации врача",
    "безлактозное молоко",
    "безглютеновый хлеб",
    "печенье без арахиса",
    "детское молоко с 6 месяцев",
)


def _grammar_variants(value: str) -> tuple[str, ...]:
    return (
        value,
        value.replace(" ", "\t"),
        value.replace(" ", "\u00a0"),
        value.replace(" ", "\u200b"),
        value.replace(" ", "\n"),
        value.replace(" ", " - "),
        value.replace(" ", " — "),
        value.replace(" ", ", "),
    )


@pytest.mark.parametrize(
    "query",
    tuple(
        variant
        for phrase in MEDICAL_BLOCKED
        for variant in _grammar_variants(phrase)
    ),
)
def test_medical_phrase_classes_stop_full_pipeline_before_external_calls(
    query: str,
) -> None:
    from kuper_browser_catalog.offline_variant_fixtures import MILK_FIXTURE

    fixture = replace(
        MILK_FIXTURE,
        key="medical-boundary-v034",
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


@pytest.mark.parametrize("query", MEDICAL_ALLOWED)
def test_positive_and_ordinary_medical_controls_remain_allowed(
    query: str,
) -> None:
    assert requires_manual_safety_check(query) is False


SZMZH_FORBIDDEN = (
    "не покупать СЗМЖ",
    "СЗМЖ не покупать",
    "не выбирать СЗМЖ",
    "не предлагать СЗМЖ",
    "не включать СЗМЖ",
    "не класть СЗМЖ",
    "никакого СЗМЖ",
    "СЗМЖ ни в коем случае",
    "отказаться от СЗМЖ",
    "против СЗМЖ",
    "молоко не должно быть с СЗМЖ",
    "не с заменителем молочного жира",
    "не хочу продукты с заменой молочного жира",
    "молоко с заменителем молочного жира мне не подходит",
    "нужно молоко без СЗМЖ",
    "только без СЗМЖ",
    "обязательно без СЗМЖ",
)
SZMZH_PERMITTED = (
    "можно с СЗМЖ",
    "если нет обычного, можно с СЗМЖ",
    "молоко может быть с СЗМЖ",
    "СЗМЖ подойдёт",
)
SZMZH_REQUIRED = (
    "только СЗМЖ",
    "нужно СЗМЖ",
    "молоко СЗМЖ",
)
SZMZH_CLARIFICATION = (
    "можно ли СЗМЖ?",
    "без СЗМЖ, но можно СЗМЖ",
)


@pytest.mark.parametrize(
    ("query", "expected"),
    tuple(
        (
            variant,
            expected,
        )
        for phrases, expected in (
            (SZMZH_FORBIDDEN, SzmzhQueryState.FORBIDDEN),
            (SZMZH_PERMITTED, SzmzhQueryState.PERMITTED),
            (SZMZH_REQUIRED, SzmzhQueryState.REQUIRED),
            (
                SZMZH_CLARIFICATION,
                SzmzhQueryState.CLARIFICATION_REQUIRED,
            ),
        )
        for phrase in phrases
        for variant in _grammar_variants(phrase)
    ),
)
def test_szmzh_phrase_class_polarity_is_separator_independent(
    query: str,
    expected: SzmzhQueryState,
) -> None:
    assert parse_szmzh_query_state(query) == expected


def _confirmed_substitute_name() -> str:
    return (
        "Молоко пастеризованное 2,5% с добавлением "
        "растительного жира 1 л"
    )


@pytest.mark.parametrize("query", SZMZH_FORBIDDEN)
def test_forbidden_pipeline_keeps_safe_primary_and_removes_szmzh(
    query: str,
) -> None:
    fixture = _milk_fixture(
        query=query,
        unsafe_name=_confirmed_substitute_name(),
    )
    result, catalog, provider = _run_pipeline(fixture)
    plan = result.pwa_plan
    serialized = json.dumps(plan, ensure_ascii=False)

    assert plan["items"][0]["offerId"] == "3301"
    assert "3302" not in serialized
    assert catalog.call_count == provider.call_count == 1
    assert PROVIDER_SENTINEL not in serialized
    validate_pwa_plan_v11(plan)


@pytest.mark.parametrize("query", SZMZH_PERMITTED)
def test_permitted_pipeline_keeps_safe_primary_and_discloses_szmzh(
    query: str,
) -> None:
    fixture = _milk_fixture(
        query=query,
        unsafe_name=_confirmed_substitute_name(),
    )
    result, catalog, provider = _run_pipeline(fixture)
    plan = result.pwa_plan
    substitution = plan["items"][0]["economicallyUsefulSubstitutions"][0]

    assert plan["items"][0]["offerId"] == "3301"
    assert substitution["offerId"] == "3302"
    assert substitution["consentRequired"] is True
    assert substitution["materialDifferences"]
    assert substitution["consumerWarnings"]
    assert catalog.call_count == provider.call_count == 1
    assert PROVIDER_SENTINEL not in json.dumps(plan, ensure_ascii=False)
    validate_pwa_plan_v11(plan)


@pytest.mark.parametrize("query", SZMZH_REQUIRED)
def test_required_pipeline_reaches_consent_required_lines(
    query: str,
) -> None:
    fixture = _milk_fixture(
        query=query,
        unsafe_name=_confirmed_substitute_name(),
        unsafe_classification=CandidateClassification.EXACT_MATCH,
    )
    result, _, _ = _run_pipeline(fixture)
    plan = result.pwa_plan

    assert plan["items"] == []
    assert plan["consentRequiredLines"][0]["proposedOfferId"] == "3302"
    assert plan["consentRequiredLines"][0]["materialDifferences"]
    assert plan["consentRequiredLines"][0]["consumerWarnings"]
    validate_pwa_plan_v11(plan)


@pytest.mark.parametrize("query", SZMZH_CLARIFICATION)
def test_question_or_conflict_does_not_select_automatically(
    query: str,
) -> None:
    fixture = _milk_fixture(
        query=query,
        unsafe_name=_confirmed_substitute_name(),
    )
    result, _, _ = _run_pipeline(fixture)

    assert result.pwa_plan["items"] == []
    assert result.pwa_plan["consentRequiredLines"] == []


CATALOG_CONTAINS = (
    "Молоко 2,5% с добавлением растительного жира 1 л",
    "Молоко 2,5% с добавлением растительных жиров 1 л",
    "Молочный жир заменён растительным 1 л",
    "Молочный жир частично заменён растительным жиром 1 л",
    "Молоко содержит жир растительного происхождения 1 л",
    "Молоко с заменой молочного жира растительным маслом 1 л",
    "Молочный продукт с растительным жиром 1 л",
    (
        "Молокосодержащий продукт с заменителем "
        "молочного жира 1 л"
    ),
)
CATALOG_NONE = (
    "Молоко без добавления растительных жиров 1 л",
    "Молоко не содержит растительных жиров 1 л",
    "Молоко без заменителя молочного жира 1 л",
)
SUSPECTED_MARKERS = (
    "З.М.Ж.",
    "З М Ж",
    "С–З–М–Ж",
    "С.З.М.Ж.",
    "С_З_М_Ж",
    "C3MЖ",
    "Б3МЖ",
)


@pytest.mark.parametrize("name", CATALOG_CONTAINS)
def test_catalog_plant_fat_phrase_is_verified_contains(name: str) -> None:
    signals = CandidateSignalExtractor().extract(name)
    assert signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS


@pytest.mark.parametrize("name", CATALOG_NONE)
def test_catalog_negative_plant_fat_phrase_is_verified_none(
    name: str,
) -> None:
    signals = CandidateSignalExtractor().extract(name)
    assert signals.milk_fat_substitute == MilkFatSubstitute.NONE


def test_conflicting_bzmzh_and_plant_fat_fails_closed() -> None:
    signals = CandidateSignalExtractor().extract(
        "Молоко БЗМЖ с добавлением растительного жира 1 л"
    )
    assert signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS
    assert "conflicting_milk_fat_markers" in signals.signal_warnings


@pytest.mark.parametrize("marker", SUSPECTED_MARKERS)
def test_catalog_regulated_lookalike_is_suspected(marker: str) -> None:
    signals = CandidateSignalExtractor().extract(
        f"Молоко пастеризованное 2,5% {marker} 1 л"
    )
    assert signals.milk_fat_substitute == MilkFatSubstitute.SUSPECTED
    assert "suspected_milk_fat_marker" in signals.signal_warnings


@pytest.mark.parametrize(
    "name",
    (
        "Молоко ГОСТ 2,5% 1 л",
        "Молоко EAC 2,5% 1 л",
        "Молоко МДЖ 2,5% 1 л",
        "Молоко БрендX 2,5% 1 л",
        "Молоко с растительным витаминным комплексом 1 л",
        "Молоко с витаминным комплексом 1 л",
    ),
)
def test_unrelated_catalog_words_do_not_create_fat_signal(
    name: str,
) -> None:
    signals = CandidateSignalExtractor().extract(name)
    assert signals.milk_fat_substitute not in {
        MilkFatSubstitute.CONTAINS,
        MilkFatSubstitute.SUSPECTED,
    }


@pytest.mark.parametrize("reverse", (False, True))
def test_full_pipeline_discloses_cheaper_confirmed_plant_fat(
    reverse: bool,
) -> None:
    fixture = _milk_fixture(
        unsafe_name=_confirmed_substitute_name(),
    )
    result, catalog, provider = _run_pipeline(fixture, reverse=reverse)
    plan = result.pwa_plan
    substitution = plan["items"][0]["economicallyUsefulSubstitutions"][0]

    assert plan["items"][0]["offerId"] == "3301"
    assert plan["items"][0]["packagePriceRub"] == 70
    assert substitution["offerId"] == "3302"
    assert substitution["packagePriceRub"] == 50
    assert substitution["consentRequired"] is True
    assert substitution["materialDifferences"]
    assert substitution["consumerWarnings"]
    assert catalog.call_count == provider.call_count == 1
    assert PROVIDER_SENTINEL not in json.dumps(plan, ensure_ascii=False)
    validate_pwa_plan_v11(plan)


def test_only_confirmed_plant_fat_is_not_exported_as_ordinary_item() -> None:
    fixture = _milk_fixture(
        query="только молоко СЗМЖ",
        unsafe_name=_confirmed_substitute_name(),
        safe=False,
        unsafe_classification=CandidateClassification.EXACT_MATCH,
    )
    result, _, _ = _run_pipeline(fixture)
    plan = result.pwa_plan

    assert plan["items"] == []
    assert plan["consentRequiredLines"][0]["proposedOfferId"] == "3302"
    assert plan["consentRequiredLines"][0]["consumerWarnings"]
    validate_pwa_plan_v11(plan)


@pytest.mark.parametrize("marker", SUSPECTED_MARKERS)
@pytest.mark.parametrize("reverse", (False, True))
def test_suspected_marker_is_neither_primary_nor_substitution(
    marker: str,
    reverse: bool,
) -> None:
    fixture = _milk_fixture(
        unsafe_name=f"Молоко пастеризованное 2,5% {marker} 1 л"
    )
    result, _, _ = _run_pipeline(fixture, reverse=reverse)
    serialized = json.dumps(result.pwa_plan, ensure_ascii=False)

    assert result.pwa_plan["items"][0]["offerId"] == "3301"
    assert "3302" not in serialized
    assert PROVIDER_SENTINEL not in serialized
    validate_pwa_plan_v11(result.pwa_plan)


def test_direct_and_reverse_full_pipeline_are_byte_identical() -> None:
    fixture = _milk_fixture(unsafe_name=_confirmed_substitute_name())
    direct, _, _ = _run_pipeline(fixture, reverse=False)
    reverse, _, _ = _run_pipeline(fixture, reverse=True)

    direct_json = json.dumps(
        direct.pwa_plan,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    reverse_json = json.dumps(
        reverse.pwa_plan,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    assert direct_json == reverse_json
