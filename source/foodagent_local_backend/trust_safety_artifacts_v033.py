from __future__ import annotations

import argparse
import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.clarification_models import (
    parse_szmzh_query_state,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_variant_fixtures import (
    CREATED_AT,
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
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.recommendation_models import OptimizationPolicy
from kuper_browser_catalog.trusted_attributes import (
    SAFETY_STOP_CODE,
    requires_manual_safety_check,
)


ARTIFACT_NAMES = (
    "medical-guard-boundary-v0.3.3.json",
    "szmzh-query-negation-boundary-v0.3.3.json",
    "milk-fat-substitute-disclosure-v0.3.3.json",
)
PROVENANCE = {
    "kind": "synthetic_offline_regression",
    "networkCalls": 0,
    "catalogNetworkCalls": 0,
    "cdpCalls": 0,
    "browserCalls": 0,
    "realProviderCalls": 0,
    "liveJobs": 0,
}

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
MEDICAL_ALLOWED = (
    "безлактозное молоко",
    "безглютеновый хлеб",
    "печенье без арахиса",
    "детское молоко с 6 месяцев",
    "врач разрешил молоко",
    "врач рекомендует молоко",
    "молоко по рекомендации врача",
)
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
PROVIDER_SENTINEL = "PROVIDER_PRIVATE_SENTINEL_V033"


def _separator_variants(value: str) -> tuple[str, ...]:
    return (
        value,
        value.replace(" ", "\t"),
        value.replace(" ", "\u00a0"),
        value.replace(" ", "\u200b"),
        value.replace(" ", "   "),
        value.replace(" ", ", ", 1) + ".",
    )


def _milk_fixture(
    *,
    unsafe_name: str,
    query: str = "молоко 2,5%",
    unsafe_classification: CandidateClassification = (
        CandidateClassification.ACCEPTABLE_SUBSTITUTE
    ),
) -> SyntheticVariantFixture:
    return SyntheticVariantFixture(
        key="milk-fat-substitute-v033",
        original_query=query,
        product_type="молоко",
        explicit_attributes=("жирность 2,5%",),
        items=(
            SyntheticVariantItem(
                offer_id="3301",
                name="Молоко пастеризованное 2,5% БЗМЖ 1 л",
                volume="1 л",
                price="70.00",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("молоко", "жирность 2,5%"),
            ),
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
            ),
        ),
        variant_proposal={
            "productFamily": PROVIDER_SENTINEL,
            "groups": [
                {
                    "label": "safe",
                    "memberOfferIds": ["3301"],
                    "differences": [],
                },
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
                },
            ],
            "selectedOfferId": "3302",
            "status": "resolved",
            "confidence": 0.99,
            "reasonCodes": ["provider_selected_unsafe"],
            "clarification": None,
        },
    )


def _run_pipeline(
    fixture: SyntheticVariantFixture,
    *,
    reverse: bool = False,
) -> tuple[dict[str, Any], int, int]:
    class _Catalog(SyntheticCatalogClient):
        def search(self, **kwargs: Any):
            result = super().search(**kwargs)
            if not reverse:
                return result
            return replace(result, offers=tuple(reversed(result.offers)))

    catalog = _Catalog(fixture)
    provider = SyntheticCombinedMatcherProvider(fixture)
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    result = pipeline.run(
        ShoppingListRequest(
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
        ),
        mode=PipelineMode.LIVE,
    )
    validate_pwa_plan_v11(result.pwa_plan)
    return result.pwa_plan, catalog.call_count, provider.call_count


def _plan_projection(plan: dict[str, Any]) -> dict[str, Any]:
    item = plan["items"][0] if plan["items"] else None
    substitutions = (
        item["economicallyUsefulSubstitutions"] if item else []
    )
    return {
        "schemaVersion": plan["schemaVersion"],
        "primaryOfferId": item["offerId"] if item else None,
        "primaryPackagePriceRub": (
            item["packagePriceRub"] if item else None
        ),
        "substitutions": [
            {
                "offerId": value["offerId"],
                "packagePriceRub": value["packagePriceRub"],
                "consentRequired": value["consentRequired"],
                "materialDifferences": value["materialDifferences"],
                "consumerWarnings": value["consumerWarnings"],
            }
            for value in substitutions
        ],
        "unresolvedReasons": [
            value["reason"] for value in plan["unresolvedLines"]
        ],
        "consentRequiredLines": [
            {
                "lineId": value["lineId"],
                "proposedOfferId": value["proposedOfferId"],
                "materialDifferences": value["materialDifferences"],
                "consumerWarnings": value["consumerWarnings"],
            }
            for value in plan["consentRequiredLines"]
        ],
    }


def build_artifacts() -> dict[str, dict[str, Any]]:
    medical_rows = []
    for case_index, query in enumerate(MEDICAL_BLOCKED, start=1):
        for separator_index, variant in enumerate(
            _separator_variants(query),
            start=1,
        ):
            medical_rows.append(
                {
                    "caseId": (
                        f"blocked-{case_index:02d}-{separator_index:02d}"
                    ),
                    "blockedBeforeCatalog": (
                        requires_manual_safety_check(variant)
                    ),
                    "catalogCalls": 0,
                    "providerCalls": 0,
                    "apiCallCount": 0,
                    "aiCallCount": 0,
                    "unresolvedReason": SAFETY_STOP_CODE,
                }
            )
    allowed_rows = [
        {
            "caseId": f"allowed-{index:02d}",
            "blockedBeforeCatalog": requires_manual_safety_check(query),
        }
        for index, query in enumerate(MEDICAL_ALLOWED, start=1)
    ]

    negation_rows = []
    for case_index, query in enumerate(SZMZH_FORBIDDEN, start=1):
        for separator_index, separator in enumerate(
            (" ", "\t", "\u00a0", "\u200b"),
            start=1,
        ):
            negation_rows.append(
                {
                    "caseId": (
                        f"forbidden-{case_index:02d}-{separator_index:02d}"
                    ),
                    "state": parse_szmzh_query_state(
                        query.replace(" ", separator)
                    ).value,
                }
            )

    confirmed_fixture = _milk_fixture(
        unsafe_name=(
            "Молоко пастеризованное 2,5% с частичной заменой "
            "молочного жира растительным жиром 1 л"
        )
    )
    direct_plan, direct_catalog, direct_provider = _run_pipeline(
        confirmed_fixture
    )
    reverse_plan, reverse_catalog, reverse_provider = _run_pipeline(
        confirmed_fixture,
        reverse=True,
    )
    suspicious_fixture = _milk_fixture(
        unsafe_name="Молоко пастеризованное 2,5% С-З-М-Ж 1 л"
    )
    suspicious_plan, suspicious_catalog, suspicious_provider = (
        _run_pipeline(suspicious_fixture)
    )
    extractor = CandidateSignalExtractor()

    return {
        ARTIFACT_NAMES[0]: {
            "schemaVersion": "foodagent-medical-guard-boundary-v0.3.3",
            "provenance": PROVENANCE,
            "blockedCases": medical_rows,
            "allowedCases": allowed_rows,
            "checks": {
                "allMedicalCasesBlocked": all(
                    value["blockedBeforeCatalog"]
                    for value in medical_rows
                ),
                "allOrdinaryCasesAllowed": not any(
                    value["blockedBeforeCatalog"]
                    for value in allowed_rows
                ),
            },
        },
        ARTIFACT_NAMES[1]: {
            "schemaVersion": "foodagent-szmzh-query-boundary-v0.3.3",
            "provenance": PROVENANCE,
            "negationCases": negation_rows,
            "controlCases": [
                {
                    "caseId": "permitted",
                    "state": parse_szmzh_query_state(
                        "можно СЗМЖ"
                    ).value,
                },
                {
                    "caseId": "required",
                    "state": parse_szmzh_query_state(
                        "только СЗМЖ"
                    ).value,
                },
                {
                    "caseId": "question",
                    "state": parse_szmzh_query_state(
                        "можно ли СЗМЖ?"
                    ).value,
                },
                {
                    "caseId": "unspecified",
                    "state": parse_szmzh_query_state(
                        "молоко 2,5%"
                    ).value,
                },
            ],
            "checks": {
                "allNegationsForbidden": all(
                    value["state"] == "forbidden"
                    for value in negation_rows
                )
            },
        },
        ARTIFACT_NAMES[2]: {
            "schemaVersion": (
                "foodagent-milk-fat-substitute-disclosure-v0.3.3"
            ),
            "provenance": PROVENANCE,
            "verifiedSignals": {
                "positivePhrase": extractor.extract(
                    (
                        "Молоко 2,5% с частичной заменой молочного "
                        "жира растительным жиром 1 л"
                    )
                ).milk_fat_substitute.value,
                "negativePhrase": extractor.extract(
                    "Молоко без заменителя молочного жира 1 л"
                ).milk_fat_substitute.value,
                "suspiciousMarker": extractor.extract(
                    "Молоко 2,5% С-З-М-Ж 1 л"
                ).milk_fat_substitute.value,
            },
            "confirmedSubstitute": {
                "direct": _plan_projection(direct_plan),
                "reverse": _plan_projection(reverse_plan),
                "catalogCalls": direct_catalog + reverse_catalog,
                "fakeProviderCalls": direct_provider + reverse_provider,
                "sameResultForSourceOrder": (
                    _plan_projection(direct_plan)
                    == _plan_projection(reverse_plan)
                ),
            },
            "suspiciousMarker": {
                "result": _plan_projection(suspicious_plan),
                "catalogCalls": suspicious_catalog,
                "fakeProviderCalls": suspicious_provider,
                "silentUnsafePrimary": (
                    bool(suspicious_plan["items"])
                    and suspicious_plan["items"][0]["offerId"] == "3302"
                ),
            },
            "checks": {
                "externalPwaContractUnchanged": (
                    direct_plan["schemaVersion"]
                    == "foodagent-pwa-basket-plan-v1.1"
                ),
                "safePrimarySelected": (
                    direct_plan["items"][0]["offerId"] == "3301"
                ),
                "unsafeSubstituteRequiresConsent": (
                    direct_plan["items"][0][
                        "economicallyUsefulSubstitutions"
                    ][0]["consentRequired"]
                    is True
                ),
                "consumerWarningPresent": bool(
                    direct_plan["items"][0][
                        "economicallyUsefulSubstitutions"
                    ][0]["consumerWarnings"]
                ),
                "materialDifferencePresent": bool(
                    direct_plan["items"][0][
                        "economicallyUsefulSubstitutions"
                    ][0]["materialDifferences"]
                ),
                "providerSentinelAbsent": PROVIDER_SENTINEL not in (
                    json.dumps(
                        {
                            "direct": _plan_projection(direct_plan),
                            "reverse": _plan_projection(reverse_plan),
                            "suspicious": _plan_projection(
                                suspicious_plan
                            ),
                        },
                        ensure_ascii=False,
                    )
                ),
            },
        },
    }


def render_artifact(value: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def write_artifacts(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, value in build_artifacts().items():
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{name}.",
            suffix=".tmp",
            dir=directory,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(render_artifact(value))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, directory / name)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


def check_artifacts(directory: Path) -> tuple[str, ...]:
    mismatches: list[str] = []
    for name, value in build_artifacts().items():
        path = directory / name
        if not path.is_file():
            mismatches.append(f"missing:{name}")
        elif path.read_bytes() != render_artifact(value):
            mismatches.append(f"mismatch:{name}")
    return tuple(mismatches)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "artifacts",
    )
    args = parser.parse_args()
    if args.write:
        write_artifacts(args.directory)
    mismatches = check_artifacts(args.directory) if args.check else ()
    if mismatches:
        print("\n".join(mismatches))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
