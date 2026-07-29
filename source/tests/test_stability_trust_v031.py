from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from foodagent_local_backend.config import BackendConfig
from foodagent_local_backend.pipeline import (
    LocalBrowserReadinessProbe,
)
from foodagent_local_backend.plan_contract import (
    PlanContractError,
    validate_pwa_plan_v11,
)
from foodagent_local_backend.storage import LocalFileStore
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.basket_pipeline import _safe_error_code
from kuper_browser_catalog.cdp import PageTarget
from kuper_browser_catalog.clarification_models import (
    SzmzhQueryState,
    parse_szmzh_query_state,
)
from kuper_browser_catalog.matcher_models import MilkFatSubstitute
from kuper_browser_catalog.milk_variant_policy import (
    parse_milk_variant_intent,
)
from kuper_browser_catalog.trusted_attributes import (
    TrustedIntentBuilder,
    requires_manual_safety_check,
)


PROVIDER_PRIVATE_SENTINEL = "PROVIDER_PRIVATE_SENTINEL"


def _recalculate_plan(plan: dict) -> dict:
    items = plan["items"]
    plan["summary"].update(
        {
            "selectedLineCount": len(items),
            "unresolvedLineCount": len(plan["unresolvedLines"]),
            "consentRequiredLineCount": len(
                plan["consentRequiredLines"]
            ),
            "totalPackages": sum(
                item["requestedPackages"] for item in items
            ),
            "productSubtotalRub": float(
                sum(
                    (
                        Decimal(str(item["lineTotalRub"]))
                        for item in items
                    ),
                    start=Decimal("0"),
                )
            ),
        }
    )
    fetched_at = [item["catalogFetchedAt"] for item in items]
    plan["freshness"]["oldestCatalogFetchedAt"] = (
        min(fetched_at) if fetched_at else None
    )
    plan["freshness"]["newestCatalogFetchedAt"] = (
        max(fetched_at) if fetched_at else None
    )
    return plan


def _partial_plan_with_reason(plan_fixture: dict, reason: str) -> dict:
    plan = copy.deepcopy(plan_fixture)
    removed = plan["items"].pop(1)
    plan["unresolvedLines"] = [
        {
            "lineId": removed["lineId"],
            "originalText": removed["originalText"],
            "requestedPackages": removed["requestedPackages"],
            "reason": reason,
        }
    ]
    return _recalculate_plan(plan)


def _plan_with_consent(plan_fixture: dict) -> dict:
    plan = copy.deepcopy(plan_fixture)
    removed = plan["items"].pop(0)
    plan["unresolvedLines"] = [
        {
            "lineId": removed["lineId"],
            "originalText": removed["originalText"],
            "requestedPackages": removed["requestedPackages"],
            "reason": "material_difference_requires_consent",
        }
    ]
    plan["consentRequiredLines"] = [
        {
            "lineId": removed["lineId"],
            "originalText": removed["originalText"],
            "requestedPackages": removed["requestedPackages"],
            "proposedOfferId": removed["offerId"],
            "proposedSku": removed["sku"],
            "proposedName": removed["name"],
            "materialDifferences": [
                "содержит заменитель молочного жира (СЗМЖ)"
            ],
            "consumerWarnings": [
                "СЗМЖ: продукт содержит заменитель молочного жира."
            ],
            "consentRequired": True,
        }
    ]
    return _recalculate_plan(plan)


def test_partial_plan_rejects_private_unresolved_reason(
    plan_fixture: dict,
) -> None:
    plan = _partial_plan_with_reason(
        plan_fixture,
        PROVIDER_PRIVATE_SENTINEL,
    )

    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(plan)


def test_storage_rejects_private_unresolved_reason(
    plan_fixture: dict,
    tmp_path,
) -> None:
    plan = _partial_plan_with_reason(
        plan_fixture,
        PROVIDER_PRIVATE_SENTINEL,
    )
    store = LocalFileStore(tmp_path / "data")

    with pytest.raises(PlanContractError):
        store.save_plan(plan)

    assert list(store.plans_dir.iterdir()) == []


def test_line_processing_failed_is_a_public_unresolved_reason(
    plan_fixture: dict,
) -> None:
    plan = _partial_plan_with_reason(
        plan_fixture,
        "line_processing_failed",
    )

    assert validate_pwa_plan_v11(plan) is plan


class _UnknownCodedFailure(RuntimeError):
    code = PROVIDER_PRIVATE_SENTINEL


class PROVIDER_PRIVATE_SENTINEL_ERROR(RuntimeError):
    pass


@pytest.mark.parametrize(
    "failure",
    (
        pytest.param(
            _UnknownCodedFailure("ordinary text"),
            id="unknown-code",
        ),
        pytest.param(
            PROVIDER_PRIVATE_SENTINEL_ERROR("ordinary text"),
            id="unknown-class",
        ),
        pytest.param(
            RuntimeError(PROVIDER_PRIVATE_SENTINEL),
            id="unknown-text",
        ),
    ),
)
def test_unknown_line_failures_map_to_public_fallback(
    failure: Exception,
) -> None:
    assert _safe_error_code(failure) == "line_processing_failed"


def test_valid_consent_line_is_linked_to_its_unresolved_line(
    plan_fixture: dict,
) -> None:
    plan = _plan_with_consent(plan_fixture)

    assert validate_pwa_plan_v11(plan) is plan


@pytest.mark.parametrize(
    "damage",
    (
        "orphan",
        "missing",
        "mismatched-line-id",
        "mismatched-request-fields",
        "duplicate",
    ),
)
def test_consent_lines_must_match_material_unresolved_lines(
    plan_fixture: dict,
    damage: str,
) -> None:
    plan = _plan_with_consent(plan_fixture)
    if damage == "orphan":
        plan["unresolvedLines"][0]["reason"] = "line_processing_failed"
    elif damage == "missing":
        plan["consentRequiredLines"] = []
    elif damage == "mismatched-line-id":
        plan["consentRequiredLines"][0]["lineId"] = "line-2"
    elif damage == "mismatched-request-fields":
        plan["consentRequiredLines"][0]["originalText"] = (
            PROVIDER_PRIVATE_SENTINEL
        )
        plan["consentRequiredLines"][0]["requestedPackages"] = 2
    elif damage == "duplicate":
        plan["consentRequiredLines"].append(
            copy.deepcopy(plan["consentRequiredLines"][0])
        )
    _recalculate_plan(plan)

    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(plan)


def test_storage_rejects_consent_request_mismatch(
    plan_fixture: dict,
    tmp_path,
) -> None:
    plan = _plan_with_consent(plan_fixture)
    plan["consentRequiredLines"][0]["originalText"] = (
        PROVIDER_PRIVATE_SENTINEL
    )
    store = LocalFileStore(tmp_path / "data")

    with pytest.raises(PlanContractError):
        store.save_plan(plan)

    assert list(store.plans_dir.iterdir()) == []


@pytest.mark.parametrize(
    "query",
    (
        "мне нельзя молоко по здоровью",
        "мне по здоровью нельзя молоко",
        "нельзя молоко по здоровью",
        "по здоровью нельзя молоко",
        "по здоровью мне нельзя молоко",
        "врач запретил молоко",
        "не могу есть молочные продукты",
        "плохо переношу молоко",
    ),
)
def test_medical_restrictions_stop_for_supported_word_orders(
    query: str,
) -> None:
    assert requires_manual_safety_check(query) is True


@pytest.mark.parametrize(
    "query",
    (
        "безлактозное молоко",
        "безглютеновый хлеб",
        "печенье без арахиса",
        "детское молоко с 6 месяцев",
        "молоко для здоровья",
        "здоровое питание и обычное молоко",
    ),
)
def test_ordinary_or_neutral_health_phrases_are_not_medical_stops(
    query: str,
) -> None:
    assert requires_manual_safety_check(query) is False


@pytest.mark.parametrize(
    ("name", "expected", "conflict"),
    (
        (
            "Молоко с заменителем молочного жира",
            MilkFatSubstitute.CONTAINS,
            False,
        ),
        (
            "Молоко содержит заменитель молочного жира",
            MilkFatSubstitute.CONTAINS,
            False,
        ),
        (
            "Молоко без заменителя молочного жира",
            MilkFatSubstitute.NONE,
            False,
        ),
        (
            "Молоко БЗМЖ",
            MilkFatSubstitute.NONE,
            False,
        ),
        (
            "Молоко СЗМЖ",
            MilkFatSubstitute.CONTAINS,
            False,
        ),
        (
            "Молоко БЗМЖ с заменителем молочного жира",
            MilkFatSubstitute.CONTAINS,
            True,
        ),
        (
            "Молоко СЗМЖ без заменителя молочного жира",
            MilkFatSubstitute.CONTAINS,
            True,
        ),
        (
            "Молоко БЗМЖ и СЗМЖ",
            MilkFatSubstitute.CONTAINS,
            True,
        ),
    ),
)
def test_catalog_milk_fat_phrases_and_conflicts_are_fail_closed(
    name: str,
    expected: MilkFatSubstitute,
    conflict: bool,
) -> None:
    signals = CandidateSignalExtractor().extract(name)

    assert signals.milk_fat_substitute == expected
    assert (
        "conflicting_milk_fat_markers" in signals.signal_warnings
    ) is conflict


@pytest.mark.parametrize(
    ("query", "expected"),
    (
        ("СЗМЖ допустим", SzmzhQueryState.PERMITTED),
        ("допустим СЗМЖ", SzmzhQueryState.PERMITTED),
        (
            "заменитель молочного жира допустим",
            SzmzhQueryState.PERMITTED,
        ),
        ("разрешаю СЗМЖ", SzmzhQueryState.PERMITTED),
        ("СЗМЖ не запрещён", SzmzhQueryState.PERMITTED),
        ("только СЗМЖ", SzmzhQueryState.REQUIRED),
        ("нужен СЗМЖ", SzmzhQueryState.REQUIRED),
        ("без СЗМЖ", SzmzhQueryState.FORBIDDEN),
        (
            "молоко не содержит заменителя молочного жира",
            SzmzhQueryState.FORBIDDEN,
        ),
        ("СЗМЖ запрещён", SzmzhQueryState.FORBIDDEN),
        ("не хочу СЗМЖ", SzmzhQueryState.FORBIDDEN),
        (
            "можно ли СЗМЖ?",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "СЗМЖ допустим?",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "можно СЗМЖ?",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "СЗМЖ запрещён, но допустим",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "не хочу СЗМЖ, но разрешаю СЗМЖ",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
    ),
)
def test_szmzh_query_grammar_is_typed(
    query: str,
    expected: SzmzhQueryState,
) -> None:
    assert parse_szmzh_query_state(query) == expected


def test_negative_full_substitute_phrase_maps_to_none() -> None:
    query = "молоко не содержит заменителя молочного жира"

    intent = parse_milk_variant_intent(
        TrustedIntentBuilder().build(query)
    )

    assert intent.szmzh_query_state == SzmzhQueryState.FORBIDDEN
    assert intent.milk_fat_substitute == MilkFatSubstitute.NONE


class _FakePages:
    def __init__(self, urls: tuple[str, ...]) -> None:
        self.urls = urls

    def list_pages(self, _endpoint: str) -> tuple[PageTarget, ...]:
        return tuple(
            PageTarget(
                target_id=str(index),
                url=url,
                websocket_url=(
                    "ws://127.0.0.1:9223/devtools/page/fake"
                ),
            )
            for index, url in enumerate(self.urls)
        )


@pytest.mark.parametrize(
    "url",
    (
        "about:blank",
        "https://example.com/",
        "https://web.kuper.ru.example.com/magnit_express?sid=6659",
    ),
)
def test_status_window_found_requires_exact_kuper_host(
    tmp_path,
    url: str,
) -> None:
    config = BackendConfig(
        data_dir=tmp_path / "data",
        pwa_dist=tmp_path / "dist",
        cdp_endpoint="http://127.0.0.1:9223",
    ).validate()
    readiness = LocalBrowserReadinessProbe(
        config,
        cdp_backend=_FakePages((url,)),
    ).inspect()

    assert readiness.window_found is False
    assert readiness.matching_storefront_open is False
    assert readiness.problem_code == "kuper_tab_not_ready"


def test_status_window_found_accepts_exact_kuper_host(
    tmp_path,
) -> None:
    config = BackendConfig(
        data_dir=tmp_path / "data",
        pwa_dist=tmp_path / "dist",
        cdp_endpoint="http://127.0.0.1:9223",
    ).validate()
    readiness = LocalBrowserReadinessProbe(
        config,
        cdp_backend=_FakePages(
            (
                "https://web.kuper.ru/magnit_express/search"
                "?sid=9999&q=test",
            )
        ),
    ).inspect()

    assert readiness.window_found is True
    assert readiness.matching_storefront_open is False
    assert readiness.problem_code == "wrong_store"
