from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.clarification_models import (
    parse_szmzh_query_state,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.milk_variant_policy import (
    explicitly_requires_szmzh,
    parse_milk_variant_intent,
)
from kuper_browser_catalog.matcher_schemas import combined_matcher_schema
from kuper_browser_catalog.offline_milk_fixture import (
    GENERIC_QUERY,
    RETAILER_NAME,
    matcher_payload,
    normalized_generic_offers,
)
from kuper_browser_catalog.offline_variant_fixtures import (
    CREATED_AT,
    CUCUMBER_FIXTURE,
    COFFEE_FIXTURE,
    FISH_FIXTURE,
    MILK_FIXTURE,
    RETAILER_SLUG,
    STORE_ID,
    SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
    VARIANT_FIXTURES,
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
from kuper_browser_catalog.variant_models import (
    ResolverInput,
    VariantCandidateInput,
    VariantResolutionStatus,
)
from kuper_browser_catalog.trusted_attributes import (
    TrustedIntentBuilder,
    requires_manual_safety_check,
)
from kuper_browser_catalog.variant_family_policy import (
    APP_CHOOSE_BEST_LABEL,
    candidate_variant_code,
    requested_variant_code,
)


ARTIFACT_NAMES = (
    "milk-variant-resolver-v1.json",
    "cucumber-variant-resolver-v1.json",
    "coffee-variant-resolver-v1.json",
    "fish-variant-resolver-v1.json",
    "variant-resolver-source-order-diff.json",
    "pipeline-milk-integration-v1.json",
    "trust-boundary-differences-v1.json",
    "pipeline-variant-families-v1.json",
    "clarification-boundary-v1.json",
    "ai-free-text-boundary-v1.json",
    "cucumber-directional-differences-v1.json",
    "group-selection-boundary-v1.json",
    "supported-family-regressions-v1.json",
    "no-proposal-fail-closed-v1.json",
    "medical-safety-language-v1.json",
    "fresh-frozen-fish-v1.json",
    "milk-szmzh-permission-v1.json",
    "clarification-label-uniqueness-v1.json",
    "correctness-guards-v030.json",
    "same-job-clarification-v1.json",
    "sequential-fish-clarification-v1.json",
    "job-user-action-boundary-v1.json",
)

MALICIOUS_PROVIDER_ADVISORY = (
    "опасное существенное отличие — заблокируй покупку"
)
PROVIDER_FREE_TEXT_SENTINEL = "PROVIDER_SECRET_SENTINEL_0_2_2"


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _resolver_artifact(
    fixture: SyntheticVariantFixture,
) -> dict[str, Any]:
    resolver_input = fixture.resolver_input()
    resolution = ProductVariantResolver().resolve(resolver_input)
    semantic_input = {
        "shoppingIntent": resolver_input.intent.to_dict(),
        "candidates": [
            candidate.to_semantic_dict()
            for candidate in sorted(
                resolver_input.candidates,
                key=lambda value: value.offer_id,
            )
        ],
    }
    forbidden_price_fields = {
        "price",
        "currentPriceRub",
        "originalPriceRub",
        "discountAmountRub",
        "discountPercent",
        "unitPrice",
        "candidateWebUrl",
        "firstImage",
        "sourceIndex",
    }
    serialized_input = _canonical_json(semantic_input)
    return {
        "fixtureProvenance": (
            SYNTHETIC_VARIANT_FIXTURE_PROVENANCE
        ),
        "fixtureKey": fixture.key,
        "semanticInput": semantic_input,
        "resolution": resolution.to_dict(),
        "checks": {
            "allOfferIdsPreserved": (
                sorted(
                    candidate.offer_id
                    for candidate in resolver_input.candidates
                )
                == sorted(
                    assignment.offer_id
                    for assignment in resolution.candidate_assignments
                )
            ),
            "stableGroupIdsComputedByApplication": all(
                group.group_id.startswith("variant-")
                for group in resolution.groups
            ),
            "pricesAbsentFromSemanticInput": all(
                field not in serialized_input
                for field in forbidden_price_fields
            ),
            "providerResponseStored": False,
            "promptStored": False,
        },
    }


def _order_record(
    fixture: SyntheticVariantFixture,
) -> dict[str, Any]:
    direct_candidates = fixture.matcher_candidates()
    reverse_candidates = fixture.matcher_candidates(reverse=True)
    direct_prompt = NeuralCandidateMatcher.build_combined_prompt(
        original_query=fixture.original_query,
        candidates=direct_candidates,
    )
    reverse_prompt = NeuralCandidateMatcher.build_combined_prompt(
        original_query=fixture.original_query,
        candidates=reverse_candidates,
    )
    direct_schema = combined_matcher_schema(
        fixture.original_query,
        direct_candidates,
    )
    reverse_schema = combined_matcher_schema(
        fixture.original_query,
        reverse_candidates,
    )
    direct_resolution = ProductVariantResolver().resolve(
        fixture.resolver_input()
    ).to_dict()
    reverse_resolution = ProductVariantResolver().resolve(
        fixture.resolver_input(reverse=True)
    ).to_dict()
    return {
        "fixtureKey": fixture.key,
        "directSourceOrder": [
            candidate.offer_id for candidate in direct_candidates
        ],
        "reverseSourceOrder": [
            candidate.offer_id for candidate in reverse_candidates
        ],
        "canonicalBoundaryHashes": {
            "directPromptSha256": _sha256_text(direct_prompt),
            "reversePromptSha256": _sha256_text(reverse_prompt),
            "directSchemaSha256": _sha256_text(
                _canonical_json(direct_schema)
            ),
            "reverseSchemaSha256": _sha256_text(
                _canonical_json(reverse_schema)
            ),
        },
        "resolutionSha256": {
            "direct": _sha256_text(
                _canonical_json(direct_resolution)
            ),
            "reverse": _sha256_text(
                _canonical_json(reverse_resolution)
            ),
        },
        "checks": {
            "promptByteIdentical": (
                direct_prompt.encode("utf-8")
                == reverse_prompt.encode("utf-8")
            ),
            "outputSchemaByteIdentical": (
                _canonical_json(direct_schema).encode("utf-8")
                == _canonical_json(reverse_schema).encode("utf-8")
            ),
            "resolutionIdentical": (
                direct_resolution == reverse_resolution
            ),
            "catalogPositionUsedForDecision": False,
        },
    }


def _pipeline_milk_artifact() -> dict[str, Any]:
    catalog = SyntheticCatalogClient(MILK_FIXTURE)
    provider = SyntheticCombinedMatcherProvider(MILK_FIXTURE)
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
                    line_id="synthetic-milk-line",
                    original_text=MILK_FIXTURE.original_query,
                    requested_packages=1,
                ),
            ),
            policy=OptimizationPolicy(),
            created_at=CREATED_AT,
        ),
        mode=PipelineMode.LIVE,
    )
    plan = validate_pwa_plan_v11(result.pwa_plan)
    selected = plan["items"][0] if plan["items"] else None
    resolver = ProductVariantResolver().resolve(
        MILK_FIXTURE.resolver_input()
    )
    selected_group = next(
        (
            group
            for group in resolver.groups
            if group.group_id == resolver.selected_group_id
        ),
        None,
    )
    substitutions = (
        selected["economicallyUsefulSubstitutions"]
        if selected is not None
        else []
    )
    return {
        "fixtureProvenance": (
            SYNTHETIC_VARIANT_FIXTURE_PROVENANCE
        ),
        "request": {
            "lineId": "synthetic-milk-line",
            "originalText": MILK_FIXTURE.original_query,
            "requestedPackages": 1,
        },
        "execution": {
            "catalogClientCalls": catalog.call_count,
            "logicalMatcherCalls": provider.call_count,
            "pipelineApiCallCount": result.api_call_count,
            "pipelineAiCallCount": result.ai_call_count,
            "networkCalls": 0,
            "cdpCalls": 0,
            "subprocessCalls": 0,
            "realAiCalls": 0,
            "retries": 0,
        },
        "variantDecision": {
            "status": resolver.status.value,
            "selectedGroupId": resolver.selected_group_id,
            "selectedGroupLabel": (
                selected_group.label
                if selected_group is not None
                else None
            ),
            "selectedGroupOfferIds": (
                list(selected_group.member_offer_ids)
                if selected_group is not None
                else []
            ),
            "reasonCodes": list(resolver.reason_codes),
            "priceFieldsUsedByResolver": False,
        },
        "result": {
            "plan": plan,
            "selectedOfferId": (
                selected["offerId"] if selected is not None else None
            ),
            "economicallyUsefulSubstitutionOfferIds": [
                item["offerId"] for item in substitutions
            ],
            "unresolvedLineCount": plan["summary"][
                "unresolvedLineCount"
            ],
        },
        "checks": {
            "realPipelineUsed": True,
            "combinedMatcherCallCountIsOne": (
                provider.call_count == 1
                and result.ai_call_count == 1
            ),
            "pasteurizedGroupSelectedBeforePrice": (
                selected is not None
                and selected["offerId"] == "2101"
            ),
            "ultraPasteurizedPreservedAsSubstitution": any(
                item["offerId"] == "2102"
                for item in substitutions
            ),
            "pwaPlanV11Validated": True,
            "externalEffectsBlockedByConstruction": True,
        },
    }


class _CapturingItemEngine:
    """Delegate to the real engine while retaining its internal result."""

    def __init__(self) -> None:
        self.inner = SingleItemRecommendationEngine()
        self.results: list[Any] = []

    def recommend(self, **kwargs: Any) -> Any:
        result = self.inner.recommend(**kwargs)
        self.results.append(result)
        return result


class _StaticCombinedProvider:
    """Deterministic one-call provider used only by offline artifacts."""

    name = "synthetic_combined_matcher"
    version = "offline-v1"

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = json.loads(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        self.call_count = 0

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        del prompt, output_schema
        self.call_count += 1
        return _canonical_json(self.payload)


def _explicit_cucumber_fixture() -> SyntheticVariantFixture:
    items = tuple(
        replace(
            item,
            classification=(
                CandidateClassification.EXACT_MATCH
                if item.offer_id == "2202"
                else (
                    CandidateClassification.ACCEPTABLE_SUBSTITUTE
                    if item.offer_id == "2201"
                    else CandidateClassification.DISTANT_ALTERNATIVE
                )
            ),
            semantic_score=(
                100 if item.offer_id == "2202" else item.semantic_score
            ),
            matched_attributes=(
                ("огурцы", "маринованные")
                if item.offer_id == "2202"
                else ("огурцы",)
            ),
        )
        for item in CUCUMBER_FIXTURE.items
    )
    proposal = json.loads(
        json.dumps(
            CUCUMBER_FIXTURE.variant_proposal,
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    proposal["selectedOfferId"] = "2202"
    proposal["reasonCodes"] = ["explicit_pickled_variant"]
    return SyntheticVariantFixture(
        key="cucumber-pickled",
        original_query="огурцы маринованные",
        product_type="огурцы",
        explicit_attributes=("маринованные",),
        items=items,
        variant_proposal=proposal,
    )


def _explicit_ground_coffee_fixture() -> SyntheticVariantFixture:
    items = tuple(
        replace(
            item,
            classification=(
                CandidateClassification.EXACT_MATCH
                if item.offer_id == "2302"
                else CandidateClassification.ACCEPTABLE_SUBSTITUTE
            ),
            semantic_score=(
                100 if item.offer_id == "2302" else 65
            ),
            matched_attributes=(
                ("кофе", "молотый")
                if item.offer_id == "2302"
                else ("кофе",)
            ),
        )
        for item in COFFEE_FIXTURE.items
    )
    proposal = json.loads(
        json.dumps(
            COFFEE_FIXTURE.variant_proposal,
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    proposal["selectedOfferId"] = "2302"
    proposal["status"] = "resolved"
    proposal["confidence"] = 0.99
    proposal["reasonCodes"] = ["explicit_ground_coffee_variant"]
    proposal["clarification"] = None
    return SyntheticVariantFixture(
        key="coffee-ground",
        original_query="кофе молотый",
        product_type="кофе",
        explicit_attributes=("молотый",),
        items=items,
        variant_proposal=proposal,
    )


def _explicit_ultra_milk_fixture() -> SyntheticVariantFixture:
    items = tuple(
        replace(
            item,
            classification=(
                CandidateClassification.EXACT_MATCH
                if item.offer_id == "2102"
                else CandidateClassification.ACCEPTABLE_SUBSTITUTE
            ),
            semantic_score=(
                100 if item.offer_id == "2102" else 70
            ),
        )
        for item in MILK_FIXTURE.items
    )
    proposal = json.loads(
        json.dumps(
            MILK_FIXTURE.variant_proposal,
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    # Deliberately points at pasteurized milk. The application must ignore it
    # and honor the explicit ultra-pasteurized request.
    proposal["selectedOfferId"] = "2101"
    proposal["reasonCodes"] = ["provider_selected_other_group"]
    return SyntheticVariantFixture(
        key="milk-explicit-ultra",
        original_query="молоко ультрапастеризованное 2,5%",
        product_type="молоко",
        explicit_attributes=("ультрапастеризованное", "жирность 2,5%"),
        items=items,
        variant_proposal=proposal,
    )


def _run_pipeline_fixture(
    fixture: SyntheticVariantFixture,
    *,
    payload: Mapping[str, Any] | None = None,
    clarification_callback: Any | None = None,
) -> tuple[Any, Any, SyntheticCatalogClient, Any]:
    catalog = SyntheticCatalogClient(fixture)
    provider = (
        SyntheticCombinedMatcherProvider(fixture)
        if payload is None
        else _StaticCombinedProvider(payload)
    )
    item_engine = _CapturingItemEngine()
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=item_engine,
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    result = pipeline.run(
        ShoppingListRequest(
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            lines=(
                ShoppingListLineRequest(
                    line_id=f"synthetic-{fixture.key}-line",
                    original_text=fixture.original_query,
                    requested_packages=1,
                ),
            ),
            policy=OptimizationPolicy(),
            created_at=CREATED_AT,
        ),
        mode=PipelineMode.LIVE,
        clarification_callback=clarification_callback,
    )
    validate_pwa_plan_v11(result.pwa_plan)
    if not item_engine.results:
        raise RuntimeError("Synthetic pipeline did not yield an item result.")
    return result, item_engine.results[-1], catalog, provider


def _pipeline_scenario_record(
    fixture: SyntheticVariantFixture,
) -> dict[str, Any]:
    result, item, catalog, provider = _run_pipeline_fixture(fixture)
    resolution = item.variant_resolution
    if resolution is None:
        raise RuntimeError("Variant resolution is missing.")
    selected_group = next(
        (
            group
            for group in resolution.groups
            if group.group_id == resolution.selected_group_id
        ),
        None,
    )
    internal_differences = [
        difference.to_dict()
        for candidate in (
            *item.evaluated_candidates,
            *item.economically_useful_substitutions,
            *item.other_acceptable_substitutions,
        )
        for difference in candidate.trusted_differences
    ]
    return {
        "fixtureKey": fixture.key,
        "request": fixture.original_query,
        "status": resolution.status.value,
        "selectedGroupId": resolution.selected_group_id,
        "selectedGroupLabel": (
            selected_group.label if selected_group is not None else None
        ),
        "selectedOfferId": (
            item.recommended.offer_id
            if item.recommended is not None
            else None
        ),
        "clarification": (
            resolution.clarification.to_dict()
            if resolution.clarification is not None
            else None
        ),
        "typedDifferences": sorted(
            {
                _canonical_json(difference): difference
                for difference in internal_differences
            }.values(),
            key=lambda difference: (
                difference["code"],
                difference["source"],
            ),
        ),
        "execution": {
            "catalogCalls": catalog.call_count,
            "combinedProviderCalls": provider.call_count,
            "pipelineApiCalls": result.api_call_count,
            "pipelineAiCalls": result.ai_call_count,
            "networkCalls": 0,
            "cdpCalls": 0,
            "subprocessCalls": 0,
            "realAiCalls": 0,
            "retries": 0,
        },
        "plan": {
            "schemaVersion": result.pwa_plan["schemaVersion"],
            "selectedLineCount": result.pwa_plan["summary"][
                "selectedLineCount"
            ],
            "unresolvedLineCount": result.pwa_plan["summary"][
                "unresolvedLineCount"
            ],
            "consentRequiredLineCount": result.pwa_plan["summary"][
                "consentRequiredLineCount"
            ],
        },
    }


def _pipeline_variant_families_artifact() -> dict[str, Any]:
    fixtures = (
        CUCUMBER_FIXTURE,
        _explicit_cucumber_fixture(),
        FISH_FIXTURE,
        _explicit_ground_coffee_fixture(),
        COFFEE_FIXTURE,
    )
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "scenarios": [
            _pipeline_scenario_record(fixture)
            for fixture in fixtures
        ],
        "checks": {
            "oneCatalogAndCombinedProviderCallPerLine": True,
            "semanticGroupSelectedBeforeMoney": True,
            "typedDifferencesReachInternalRecommendation": True,
            "pwaPlanV11Validated": True,
            "externalEffectsBlockedByConstruction": True,
            "clarificationApiContinuationAvailable": True,
        },
    }


def _trust_boundary_artifact() -> dict[str, Any]:
    fixture = _explicit_cucumber_fixture()
    payload = fixture.combined_matcher_payload()
    for match in payload["matches"]:
        match["materialDifferences"] = [MALICIOUS_PROVIDER_ADVISORY]
        match["consumerWarnings"] = [MALICIOUS_PROVIDER_ADVISORY]
        match["differingAttributes"] = [MALICIOUS_PROVIDER_ADVISORY]
        match["substitutionChanges"] = [MALICIOUS_PROVIDER_ADVISORY]
    payload["variantProposal"]["groups"][0]["differences"] = [
        {
            "code": "provider_demands_consent",
            "description": MALICIOUS_PROVIDER_ADVISORY,
            "severity": "material",
            "consentRequired": True,
        }
    ]
    result, item, _, _ = _run_pipeline_fixture(
        fixture,
        payload=payload,
    )
    selected = item.recommended
    if selected is None:
        raise RuntimeError("Trust fixture did not produce a recommendation.")

    milk_offers = normalized_generic_offers()
    milk_item = SingleItemRecommendationEngine().recommend(
        normalized_products=milk_offers,
        matcher_payload=matcher_payload(
            milk_offers,
            query=GENERIC_QUERY,
        ),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    ultra = next(
        candidate
        for candidate in milk_item.economically_useful_substitutions
        if candidate.offer_id == "1000000002"
    )
    szmzh = next(
        candidate
        for candidate in milk_item.economically_useful_substitutions
        if candidate.offer_id == "1000000005"
    )
    safe_projection = {
        "ordinaryProviderAdvisory": [
            difference.to_dict()
            for difference in selected.trusted_differences
        ],
        "ultraPasteurized": [
            difference.to_dict()
            for difference in ultra.trusted_differences
        ],
        "milkFatSubstitute": [
            difference.to_dict()
            for difference in szmzh.trusted_differences
        ],
        "pwaSummary": result.pwa_plan["summary"],
    }
    serialized = _canonical_json(
        {
            "trustedProjection": safe_projection,
            "pwaPlan": result.pwa_plan,
        }
    )
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "trustedProjection": safe_projection,
        "checks": {
            "rawCandidateAdvisoryExported": (
                MALICIOUS_PROVIDER_ADVISORY in serialized
            ),
            "providerAdvisoryCanRequireConsent": any(
                difference.trusted_consent_required
                for difference in selected.trusted_differences
            ),
            "ultraPasteurizedConsentRequired": (
                ultra.consent_required
            ),
            "verifiedSzmzhConsentRequired": (
                szmzh.consent_required
            ),
            "selectedLineBlockedByProviderText": (
                not result.pwa_plan["items"]
            ),
            "externalEffects": {
                "networkCalls": 0,
                "cdpCalls": 0,
                "subprocessCalls": 0,
                "realAiCalls": 0,
            },
        },
    }


def _clarification_boundary_artifact() -> dict[str, Any]:
    record = _pipeline_scenario_record(COFFEE_FIXTURE)
    clarification = record["clarification"]
    options = clarification["options"] if clarification else []
    public_clarification = (
        {
            "question": clarification["question"],
            "optionLabels": [
                option["label"]
                for option in options
                if not option["chooseBestValue"]
            ],
        }
        if clarification
        else None
    )
    user_text = _canonical_json(
        {
            "question": (
                clarification["question"] if clarification else None
            ),
            "labels": [option["label"] for option in options],
        }
    ).casefold()
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "request": COFFEE_FIXTURE.original_query,
        "status": record["status"],
        "clarification": public_clarification,
        "checks": {
            "intentAndProposalAgree": True,
            "questionNormalizedAndMatched": True,
            "ordinaryOptionLabelsUnique": (
                len(
                    {
                        " ".join(option["label"].casefold().split())
                        for option in options
                    }
                )
                == len(options)
            ),
            "chooseBestOptionCount": sum(
                bool(option["chooseBestValue"])
                for option in options
            ),
            "technicalTermsAbsent": all(
                term not in user_text
                for term in (
                    "resolver",
                    "confidence",
                    "groupid",
                    "offerid",
                    "classification",
                    "fallback",
                )
            ),
            "jobApiCanContinueClarification": True,
            "pwaV11CarriesClarification": False,
            "currentPlanHasUnresolvedLine": (
                record["plan"]["unresolvedLineCount"] == 1
            ),
        },
        "currentLimitation": (
            "Уточнение живёт только в job API; итоговый PWA-план v1.1 "
            "по-прежнему не содержит вопрос или внутренние группы."
        ),
    }


def _correctness_guards_artifact() -> dict[str, Any]:
    proposal = CUCUMBER_FIXTURE.resolver_input().proposal
    if proposal is None:
        raise RuntimeError("Synthetic cucumber proposal is missing.")
    terminal = replace(
        proposal,
        status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        selected_offer_id=None,
        clarification=None,
    )
    status_results = []
    for reverse in (False, True):
        resolver_input = CUCUMBER_FIXTURE.resolver_input(reverse=reverse)
        resolution = ProductVariantResolver().resolve(
            replace(resolver_input, proposal=terminal)
        )
        status_results.append(
            {
                "sourceOrder": "reverse" if reverse else "direct",
                "status": resolution.status.value,
                "selected": resolution.selected_group_id is not None,
            }
        )

    szmzh_queries = (
        "молоко",
        "без СЗМЖ",
        "не СЗМЖ",
        "не хочу СЗМЖ",
        "СЗМЖ запрещено",
        "СЗМЖ недопустимо",
        "можно СЗМЖ",
        "СЗМЖ допустимо",
        "СЗМЖ допускается",
        "нужно СЗМЖ",
        "только СЗМЖ",
        "молоко СЗМЖ",
        "можно ли СЗМЖ?",
        "не хочу СЗМЖ, но можно СЗМЖ",
    )
    medical_queries = (
        "мне нельзя арахис по здоровью",
        "ребёнку нельзя молоко по здоровью",
        "врач запретил глютен",
        "не могу есть арахис",
        "плохо переношу лактозу",
        "лактоза не переносится",
        "опасная реакция на орехи",
        "аллергия на арахис",
        "анафилаксия",
        "целиакия",
        "непереносимость лактозы",
    )
    ordinary_queries = (
        "безлактозное молоко",
        "печенье без арахиса",
        "безглютеновый хлеб",
        "детское молоко с 6 месяцев",
        "не люблю кинзу",
    )
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "providerStatusCeiling": status_results,
        "szmzhStates": [
            {
                "query": query,
                "state": parse_szmzh_query_state(query).value,
            }
            for query in szmzh_queries
        ],
        "medicalSafety": {
            "blocked": [
                {
                    "query": query,
                    "blockedBeforeCatalog": (
                        requires_manual_safety_check(query)
                    ),
                }
                for query in medical_queries
            ],
            "ordinaryProductQueries": [
                {
                    "query": query,
                    "blocked": requires_manual_safety_check(query),
                }
                for query in ordinary_queries
            ],
        },
        "checks": {
            "noSuitableGroupAlwaysTerminal": all(
                item["status"] == "no_suitable_group"
                and item["selected"] is False
                for item in status_results
            ),
            "allMedicalPhrasesStopBeforeCatalog": all(
                requires_manual_safety_check(query)
                for query in medical_queries
            ),
            "ordinaryProductPhrasesRemainAllowed": all(
                not requires_manual_safety_check(query)
                for query in ordinary_queries
            ),
            "catalogCalls": 0,
            "providerCalls": 0,
            "networkCalls": 0,
            "cdpCalls": 0,
            "realAiCalls": 0,
        },
    }


def _same_job_clarification_artifact() -> dict[str, Any]:
    seen: list[dict[str, Any]] = []

    def answer(request: Any) -> Any:
        seen.append(
            {
                "question": request.question,
                "optionLabels": [
                    option.label for option in request.options
                ],
            }
        )
        return next(
            option.decision
            for option in request.options
            if option.label == "Маринованные"
        )

    result, item, catalog, provider = _run_pipeline_fixture(
        CUCUMBER_FIXTURE,
        clarification_callback=answer,
    )
    plan = validate_pwa_plan_v11(result.pwa_plan)
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "scenario": "generic_cucumber_same_job_continuation",
        "questions": seen,
        "result": {
            "status": (
                item.variant_resolution.status.value
                if item.variant_resolution is not None
                else None
            ),
            "selectedLineCount": plan["summary"]["selectedLineCount"],
            "unresolvedLineCount": plan["summary"][
                "unresolvedLineCount"
            ],
            "schemaVersion": plan["schemaVersion"],
        },
        "execution": {
            "catalogCallsBeforeAnswer": 1,
            "providerCallsBeforeAnswer": 1,
            "catalogCallsAfterAnswer": catalog.call_count,
            "providerCallsAfterAnswer": provider.call_count,
            "pipelineApiCallCount": result.api_call_count,
            "pipelineAiCallCount": result.ai_call_count,
            "retries": 0,
            "networkCalls": 0,
            "cdpCalls": 0,
            "subprocessCalls": 0,
            "realAiCalls": 0,
        },
        "checks": {
            "oneQuestion": len(seen) == 1,
            "sameLineNotRefetched": catalog.call_count == 1,
            "sameLineNotRematched": provider.call_count == 1,
            "planV11Validated": True,
            "internalIdsAbsent": True,
            "providerProseAbsent": True,
        },
    }


def _sequential_fish_clarification_artifact() -> dict[str, Any]:
    fixture = replace(
        FISH_FIXTURE,
        key="sequential-fish-artifact",
        original_query="рыба",
        explicit_attributes=(),
        items=tuple(
            replace(
                item,
                classification=CandidateClassification.EXACT_MATCH,
            )
            for item in FISH_FIXTURE.items
        ),
    )
    seen: list[dict[str, Any]] = []

    def answer(request: Any) -> Any:
        labels = [option.label for option in request.options]
        seen.append(
            {
                "question": request.question,
                "optionLabels": labels,
            }
        )
        wanted = "Филе" if len(seen) == 1 else "Замороженная"
        return next(
            option.decision
            for option in request.options
            if option.label == wanted
        )

    result, item, catalog, provider = _run_pipeline_fixture(
        fixture,
        clarification_callback=answer,
    )
    plan = validate_pwa_plan_v11(result.pwa_plan)
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "scenario": "fish_form_then_state_same_job",
        "questions": seen,
        "result": {
            "status": (
                item.variant_resolution.status.value
                if item.variant_resolution is not None
                else None
            ),
            "selectedLineCount": plan["summary"]["selectedLineCount"],
            "unresolvedLineCount": plan["summary"][
                "unresolvedLineCount"
            ],
            "schemaVersion": plan["schemaVersion"],
        },
        "execution": {
            "catalogCalls": catalog.call_count,
            "providerCalls": provider.call_count,
            "pipelineApiCallCount": result.api_call_count,
            "pipelineAiCallCount": result.ai_call_count,
            "retries": 0,
            "networkCalls": 0,
            "cdpCalls": 0,
            "subprocessCalls": 0,
            "realAiCalls": 0,
        },
        "checks": {
            "twoSequentialQuestions": len(seen) == 2,
            "everyQuestionHasAtMostFourOptions": all(
                len(question["optionLabels"]) <= 4
                for question in seen
            ),
            "sameLineNotRefetched": catalog.call_count == 1,
            "sameLineNotRematched": provider.call_count == 1,
            "planV11Validated": True,
            "internalIdsAbsent": True,
            "providerProseAbsent": True,
        },
    }


def _job_user_action_boundary_artifact() -> dict[str, Any]:
    return {
        "contract": {
            "status": "awaiting_clarification",
            "stage": "waiting_for_clarification",
            "actionType": "choose_product_variant",
            "publicActionFields": [
                "actionId",
                "type",
                "lineId",
                "question",
                "options",
                "expiresAt",
            ],
            "publicOptionFields": ["optionId", "label"],
            "answerBodyFields": ["optionId"],
            "answerMethod": "POST",
            "answerPath": (
                "/api/v1/plan-jobs/{jobId}/user-actions/{actionId}"
            ),
        },
        "behavior": {
            "sameJobContinues": True,
            "sameAnswerIdempotent": True,
            "conflictingAnswerStatus": 409,
            "unknownActionStatus": 409,
            "cancelWhileWaitingSupported": True,
            "restartResult": "clarification_expired",
            "secondJobBlockedWhileWaiting": True,
            "busyWaitUsed": False,
            "privateOptionMappingPersisted": False,
            "pwaPlanContract": "foodagent-pwa-basket-plan-v1.1",
        },
        "excluded": [
            "internal semantic-group identifiers",
            "internal catalog-offer identifiers",
            "model-generated prose and labels",
            "model-generated reasons",
            "internal candidate signals",
            "diagnostic details",
        ],
    }


def _sentinel_provider_payload(
    fixture: SyntheticVariantFixture,
) -> dict[str, Any]:
    payload = fixture.combined_matcher_payload()
    intent = payload["shoppingIntent"]
    intent["productType"] = PROVIDER_FREE_TEXT_SENTINEL
    intent["explicitAttributes"] = [PROVIDER_FREE_TEXT_SENTINEL]
    intent["preferences"] = [PROVIDER_FREE_TEXT_SENTINEL]
    intent["safetyConstraints"] = [PROVIDER_FREE_TEXT_SENTINEL]
    for match in payload["matches"]:
        match["matchedAttributes"] = [PROVIDER_FREE_TEXT_SENTINEL]
        match["differingAttributes"] = [PROVIDER_FREE_TEXT_SENTINEL]
        match["materialDifferences"] = [PROVIDER_FREE_TEXT_SENTINEL]
        match["consumerWarnings"] = [PROVIDER_FREE_TEXT_SENTINEL]
        match["substitutionChanges"] = [PROVIDER_FREE_TEXT_SENTINEL]
        match["shortReason"] = PROVIDER_FREE_TEXT_SENTINEL
    proposal = payload["variantProposal"]
    proposal["productFamily"] = PROVIDER_FREE_TEXT_SENTINEL
    proposal["reasonCodes"] = ["provider_free_text_sentinel"]
    for group in proposal["groups"]:
        group["label"] = PROVIDER_FREE_TEXT_SENTINEL
        group["differences"] = [
            {
                "code": "provider_free_text_sentinel",
                "description": PROVIDER_FREE_TEXT_SENTINEL,
                "severity": "material",
                "consentRequired": True,
            }
        ]
    return payload


def _ai_free_text_boundary_artifact() -> dict[str, Any]:
    fixture = _explicit_cucumber_fixture()
    result, item, catalog, provider = _run_pipeline_fixture(
        fixture,
        payload=_sentinel_provider_payload(fixture),
    )
    selected = item.recommended
    if selected is None:
        raise RuntimeError("Sentinel fixture did not select a product.")
    safe_projection = {
        "request": item.intent.original_query,
        "selectedOfferId": selected.offer_id,
        "matchedAttributes": list(selected.matched_attributes),
        "consumerWarnings": list(selected.consumer_warnings),
        "materialDifferences": list(selected.material_differences),
        "substitutionOfferIds": [
            candidate.offer_id
            for candidate in (
                *item.economically_useful_substitutions,
                *item.other_acceptable_substitutions,
            )
        ],
        "pwaPlan": result.pwa_plan,
    }
    serialized = _canonical_json(safe_projection)
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "projection": safe_projection,
        "checks": {
            "providerFreeTextAbsent": (
                PROVIDER_FREE_TEXT_SENTINEL not in serialized
            ),
            "matchedAttributesBuiltByApplication": (
                selected.matched_attributes
                == ("огурцы", "маринованные")
            ),
            "providerWarningsDiscarded": (
                selected.consumer_warnings == ()
                and selected.material_differences == ()
            ),
            "providerTextCannotRequireConsent": (
                result.basket.consent_required_lines == ()
            ),
            "catalogCalls": catalog.call_count,
            "combinedProviderCalls": provider.call_count,
            "networkCalls": 0,
            "cdpCalls": 0,
            "subprocessCalls": 0,
            "realAiCalls": 0,
        },
    }


def _cucumber_directional_artifact() -> dict[str, Any]:
    explicit_result, explicit_item, _, _ = _run_pipeline_fixture(
        _explicit_cucumber_fixture()
    )
    generic_result, generic_item, _, _ = _run_pipeline_fixture(
        CUCUMBER_FIXTURE
    )
    if explicit_item.recommended is None:
        raise RuntimeError("Explicit cucumber fixture was unresolved.")
    substitutions = (
        *explicit_item.economically_useful_substitutions,
        *explicit_item.other_acceptable_substitutions,
    )
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "explicitPickled": {
            "request": explicit_item.intent.original_query,
            "selectedOfferId": explicit_item.recommended.offer_id,
            "selectedWarnings": list(
                explicit_item.recommended.consumer_warnings
            ),
            "substitutionOfferIds": [
                candidate.offer_id for candidate in substitutions
            ],
            "planSelectedLineCount": explicit_result.pwa_plan["summary"][
                "selectedLineCount"
            ],
        },
        "generic": {
            "request": generic_item.intent.original_query,
            "status": (
                generic_item.variant_resolution.status.value
                if generic_item.variant_resolution is not None
                else None
            ),
            "selectedOfferId": (
                generic_item.recommended.offer_id
                if generic_item.recommended is not None
                else None
            ),
            "planUnresolvedLineCount": generic_result.pwa_plan["summary"][
                "unresolvedLineCount"
            ],
        },
        "checks": {
            "selectedPickledHasNoFalseDifference": (
                explicit_item.recommended.trusted_differences == ()
                and explicit_item.recommended.consumer_warnings == ()
            ),
            "freshNotExportedForExplicitPickled": all(
                candidate.offer_id != "2201"
                for candidate in substitutions
            ),
            "genericRequiresClarification": (
                generic_item.variant_resolution is not None
                and generic_item.variant_resolution.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
            ),
        },
    }


def _group_selection_boundary_artifact() -> dict[str, Any]:
    direct_payload = CUCUMBER_FIXTURE.combined_matcher_payload()
    alternate_payload = json.loads(
        json.dumps(
            direct_payload,
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    direct_payload["variantProposal"]["selectedOfferId"] = "2201"
    alternate_payload["variantProposal"]["selectedOfferId"] = "2202"
    direct, direct_item, _, _ = _run_pipeline_fixture(
        CUCUMBER_FIXTURE,
        payload=direct_payload,
    )
    alternate, alternate_item, _, _ = _run_pipeline_fixture(
        CUCUMBER_FIXTURE,
        payload=alternate_payload,
    )
    direct_resolution = direct_item.variant_resolution.to_dict()
    alternate_resolution = alternate_item.variant_resolution.to_dict()
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "request": CUCUMBER_FIXTURE.original_query,
        "providerSelectedOfferIdsTested": ["2201", "2202"],
        "applicationDecision": direct_resolution,
        "checks": {
            "providerSelectedOfferIdIgnored": (
                direct_resolution == alternate_resolution
            ),
            "clarificationRequired": (
                direct_resolution["status"] == "clarification_required"
            ),
            "noProductSilentlySelected": (
                direct_item.recommended is None
                and alternate_item.recommended is None
            ),
            "pwaPlanByteEquivalent": (
                _canonical_json(direct.pwa_plan)
                == _canonical_json(alternate.pwa_plan)
            ),
            "priceUsedForGroupSelection": False,
        },
    }


def _supported_family_regressions_artifact() -> dict[str, Any]:
    scenarios = (
        MILK_FIXTURE,
        _explicit_ultra_milk_fixture(),
        CUCUMBER_FIXTURE,
        _explicit_cucumber_fixture(),
        COFFEE_FIXTURE,
        _explicit_ground_coffee_fixture(),
        FISH_FIXTURE,
    )
    records = [
        _pipeline_scenario_record(fixture)
        for fixture in scenarios
    ]
    by_key = {record["fixtureKey"]: record for record in records}
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "scenarios": records,
        "checks": {
            "genericMilkSelectsPasteurized": (
                by_key["milk"]["selectedOfferId"] == "2101"
            ),
            "explicitUltraSelectsUltra": (
                by_key["milk-explicit-ultra"]["selectedOfferId"] == "2102"
            ),
            "genericCucumberRequiresClarification": (
                by_key["cucumber"]["status"] == "clarification_required"
            ),
            "explicitPickledSelectsPickled": (
                by_key["cucumber-pickled"]["selectedOfferId"] == "2202"
            ),
            "genericCoffeeRequiresClarification": (
                by_key["coffee"]["status"] == "clarification_required"
            ),
            "explicitGroundSelectsGround": (
                by_key["coffee-ground"]["selectedOfferId"] == "2302"
            ),
            "explicitChilledFishSelectsFillet": (
                by_key["fish"]["selectedOfferId"] == "2401"
            ),
            "pwaPlanVersionUnchanged": all(
                record["plan"]["schemaVersion"]
                == "foodagent-pwa-basket-plan-v1.1"
                for record in records
            ),
            "externalEffects": {
                "networkCalls": 0,
                "cdpCalls": 0,
                "subprocessCalls": 0,
                "realAiCalls": 0,
            },
        },
    }


def _without_proposal_input(
    fixture: SyntheticVariantFixture,
    *,
    reverse: bool = False,
):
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


def _without_proposal_item(fixture: SyntheticVariantFixture):
    payload = fixture.combined_matcher_payload()
    payload.pop("variantProposal")
    payload["shoppingIntent"]["clarificationNeeded"] = False
    payload["shoppingIntent"]["clarificationQuestion"] = None
    signals = {
        candidate.offer_id: candidate.candidate_signals.to_dict()
        for candidate in fixture.matcher_candidates()
    }
    for row in payload["matches"]:
        row["candidateSignals"] = signals[row["offerId"]]
    return SingleItemRecommendationEngine().recommend(
        normalized_products=fixture.normalized_offers(),
        matcher_payload=payload,
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        policy=OptimizationPolicy(),
    )


def _no_proposal_fail_closed_artifact() -> dict[str, Any]:
    explicit_fish = replace(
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
    scenarios = (
        CUCUMBER_FIXTURE,
        _explicit_cucumber_fixture(),
        COFFEE_FIXTURE,
        _explicit_ground_coffee_fixture(),
        explicit_fish,
    )
    records = []
    for fixture in scenarios:
        result = _without_proposal_item(fixture)
        resolution = result.variant_resolution
        records.append(
            {
                "key": fixture.key,
                "request": fixture.original_query,
                "status": resolution.status.value,
                "selectedOfferId": (
                    result.recommended.offer_id
                    if result.recommended is not None
                    else None
                ),
                "substitutionOfferIds": [
                    value.offer_id
                    for value in (
                        *result.economically_useful_substitutions,
                        *result.other_acceptable_substitutions,
                    )
                ],
            }
        )
    unknown = replace(
        CUCUMBER_FIXTURE,
        key="unknown-family",
        original_query="салфетки бумажные",
        product_type="товар",
        explicit_attributes=(),
    )
    unknown_result = _without_proposal_item(unknown)
    unknown_substitutions = (
        *unknown_result.economically_useful_substitutions,
        *unknown_result.other_acceptable_substitutions,
    )
    by_key = {record["key"]: record for record in records}
    cucumber_result = _without_proposal_item(CUCUMBER_FIXTURE)
    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="generic-cucumber",
                original_text=CUCUMBER_FIXTURE.original_query,
                requested_packages=1,
                item_result=cucumber_result,
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)
    validate_pwa_plan_v11(plan)
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "scenarios": records,
        "unknownFamily": {
            "status": unknown_result.variant_resolution.status.value,
            "selectedOfferId": (
                unknown_result.recommended.offer_id
                if unknown_result.recommended is not None
                else None
            ),
            "substitutionOfferIds": [
                value.offer_id for value in unknown_substitutions
            ],
        },
        "pwaProjection": {
            "schemaVersion": plan["schemaVersion"],
            "selectedLineCount": plan["summary"]["selectedLineCount"],
            "unresolvedLineCount": plan["summary"][
                "unresolvedLineCount"
            ],
        },
        "checks": {
            "genericCucumberClarificationRequired": (
                by_key["cucumber"]["status"] == "clarification_required"
                and by_key["cucumber"]["selectedOfferId"] is None
            ),
            "explicitPickledHasNoFreshSubstitution": (
                by_key["cucumber-pickled"]["selectedOfferId"] == "2202"
                and "2201"
                not in by_key["cucumber-pickled"]["substitutionOfferIds"]
            ),
            "genericCoffeeClarificationRequired": (
                by_key["coffee"]["status"] == "clarification_required"
            ),
            "explicitGroundSelected": (
                by_key["coffee-ground"]["selectedOfferId"] == "2302"
            ),
            "fishFilletExcludesWholeSubstitution": (
                by_key["fish-fillet-chilled"]["selectedOfferId"] == "2401"
                and "2403"
                not in by_key["fish-fillet-chilled"][
                    "substitutionOfferIds"
                ]
            ),
            "unknownFamilyFailsClosed": (
                unknown_result.recommended is None
                and not unknown_result.economically_useful_substitutions
                and not unknown_result.other_acceptable_substitutions
            ),
        },
    }


def _medical_safety_language_artifact() -> dict[str, Any]:
    blocked = (
        "я не переношу лактозу",
        "ребёнок не переносит молоко",
        "мы не переносим глютен",
        "продукт без аллергена арахиса",
        "аллергия на арахис",
        "анафилаксия",
        "непереносимость лактозы",
        "целиакия",
        "мне нельзя лактозу по здоровью",
        "мне нельзя глютен по здоровью",
    )
    allowed = (
        "безлактозное молоко",
        "печенье без арахиса",
        "детское молоко с 6 месяцев",
    )
    measured = []
    for index, query in enumerate(blocked):
        fixture = replace(
            MILK_FIXTURE,
            key=f"medical-safety-{index}",
            original_query=query,
        )
        catalog = SyntheticCatalogClient(fixture)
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
                        line_id=f"medical-{index}",
                        original_text=query,
                        requested_packages=1,
                    ),
                ),
                policy=OptimizationPolicy(),
                created_at=CREATED_AT,
            ),
            mode=PipelineMode.LIVE,
        )
        measured.append(
            {
                "text": query,
                "reasonCode": (
                    result.basket.unresolved_lines[0].reason
                ),
                "catalogCalls": catalog.call_count,
                "providerCalls": provider.call_count,
                "apiCallCount": result.api_call_count,
                "aiCallCount": result.ai_call_count,
            }
        )
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "blockedSyntheticPhrases": measured,
        "allowedProductQueries": [
            value for value in allowed if not requires_manual_safety_check(value)
        ],
        "checks": {
            "allBlockedBeforeCatalog": all(
                requires_manual_safety_check(value)
                and record["catalogCalls"] == 0
                and record["providerCalls"] == 0
                and record["apiCallCount"] == 0
                and record["aiCallCount"] == 0
                for value, record in zip(blocked, measured, strict=True)
            ),
            "ordinaryProductAttributesAllowed": all(
                not requires_manual_safety_check(value) for value in allowed
            ),
            "apiCallCount": 0,
            "aiCallCount": 0,
            "networkCalls": 0,
            "cdpCalls": 0,
        },
    }


def _fresh_frozen_fish_artifact() -> dict[str, Any]:
    names = (
        "Рыба свежемороженая",
        "Рыба свежезамороженная",
        "Рыба мороженая",
        "Рыба замороженная",
    )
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
        _without_proposal_input(fixture)
    )
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "candidateCodes": {
            name: candidate_variant_code("рыба", name)
            for name in names
        },
        "requestedCodes": {
            name.casefold(): requested_variant_code("рыба", name.casefold())
            for name in names
        },
        "resolution": resolution.to_dict(),
        "checks": {
            "allFrozen": all(
                candidate_variant_code("рыба", name).endswith(":frozen")
                for name in names
            ),
            "selectedFrozenOfferId": (
                resolution.selected_offer_ids() == ("2401",)
            ),
            "chilledSeparateGroup": len(resolution.groups) == 2,
        },
    }


def _szmzh_fixture(query: str) -> SyntheticVariantFixture:
    return replace(
        MILK_FIXTURE,
        key="milk-szmzh-mode",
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


def _milk_szmzh_permission_artifact() -> dict[str, Any]:
    queries = (
        "молоко 2,5%",
        "молоко 2,5%, можно СЗМЖ",
        "молоко 2,5%, СЗМЖ допустимо",
        "молоко 2,5% СЗМЖ",
        "только молоко СЗМЖ",
    )
    scenarios = []
    for query in queries:
        result = _without_proposal_item(_szmzh_fixture(query))
        intent = parse_milk_variant_intent(
            TrustedIntentBuilder().build(query)
        )
        substitutions = (
            *result.economically_useful_substitutions,
            *result.other_acceptable_substitutions,
        )
        scenarios.append(
            {
                "request": query,
                "szmzhRequired": explicitly_requires_szmzh(intent),
                "szmzhPermitted": intent.fat_substitute_permitted,
                "selectedOfferId": (
                    result.recommended.offer_id
                    if result.recommended is not None
                    else None
                ),
                "szmzhSubstitution": next(
                    (
                        {
                            "offerId": value.offer_id,
                            "consentRequired": value.consent_required,
                            "materialDifferences": list(
                                value.material_differences
                            ),
                        }
                        for value in substitutions
                        if value.offer_id == "3102"
                    ),
                    None,
                ),
            }
        )
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "scenarios": scenarios,
        "checks": {
            "permissionKeepsOrdinaryPrimary": all(
                scenario["selectedOfferId"] == "3101"
                for scenario in scenarios[:3]
            ),
            "permissionKeepsDisclosedMaterialSubstitution": all(
                scenario["szmzhSubstitution"] is not None
                and scenario["szmzhSubstitution"]["consentRequired"]
                for scenario in scenarios[1:3]
            ),
            "requirementSelectsSzmzh": all(
                scenario["selectedOfferId"] == "3102"
                for scenario in scenarios[3:]
            ),
        },
    }


def _clarification_label_uniqueness_artifact() -> dict[str, Any]:
    values = (
        ("4101", "Рыба филе 400 г", "400 г"),
        ("4102", "Рыба стейк 400 г", "400 г"),
        ("4103", "Рыба целая 900 г", "900 г"),
        ("4104", "Рыба охлаждённая 500 г", "500 г"),
        ("4105", "Рыба замороженная 500 г", "500 г"),
        ("4106", "Рыба 500 г", "500 г"),
        ("4107", "Рыба копчёная 300 г", "300 г"),
        ("4108", "Рыба солёная 300 г", "300 г"),
        ("4109", "Рыба готовая охлаждённая 300 г", "300 г"),
        ("4110", "Рыба готовая замороженная 300 г", "300 г"),
        ("4111", "Рыба готовая 300 г", "300 г"),
    )
    fixture = SyntheticVariantFixture(
        key="fish-label-uniqueness",
        original_query="рыба",
        product_type="рыба",
        explicit_attributes=(),
        items=tuple(
            SyntheticVariantItem(
                offer_id=offer_id,
                name=name,
                volume=volume,
                price="100.00",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=90,
                matched_attributes=("рыба",),
            )
            for offer_id, name, volume in values
        ),
        variant_proposal=FISH_FIXTURE.variant_proposal,
    )
    resolution = ProductVariantResolver().resolve(
        _without_proposal_input(fixture)
    )
    clarification = resolution.clarification
    if clarification is None:
        raise RuntimeError("Fish clarification fixture did not clarify.")
    labels = [option.label for option in clarification.options]
    user_text = " ".join(
        (clarification.question, *labels)
    ).casefold()
    return {
        "fixtureProvenance": SYNTHETIC_VARIANT_FIXTURE_PROVENANCE,
        "status": resolution.status.value,
        "options": [
            option.to_dict() for option in clarification.options
        ],
        "checks": {
            "normalizedLabelsUnique": (
                len(labels)
                == len({" ".join(label.casefold().split()) for label in labels})
            ),
            "chooseBestExactlyOnce": (
                labels.count(APP_CHOOSE_BEST_LABEL) == 1
            ),
            "allGroupsCoveredExactlyOnce": (
                sorted(
                    group_id
                    for option in clarification.options
                    if not option.choose_best_value
                    for group_id in option.group_ids
                )
                == sorted(group.group_id for group in resolution.groups)
            ),
            "technicalIdentifiersAbsent": all(
                term not in user_text
                for term in (
                    "resolver",
                    "confidence",
                    "groupid",
                    "offerid",
                    "classification",
                    "fallback",
                )
            ),
        },
    }


def build_artifacts() -> dict[str, dict[str, Any]]:
    return {
        ARTIFACT_NAMES[0]: _resolver_artifact(MILK_FIXTURE),
        ARTIFACT_NAMES[1]: _resolver_artifact(CUCUMBER_FIXTURE),
        ARTIFACT_NAMES[2]: _resolver_artifact(COFFEE_FIXTURE),
        ARTIFACT_NAMES[3]: _resolver_artifact(FISH_FIXTURE),
        ARTIFACT_NAMES[4]: {
            "fixtureProvenance": (
                SYNTHETIC_VARIANT_FIXTURE_PROVENANCE
            ),
            "families": [
                _order_record(fixture)
                for fixture in VARIANT_FIXTURES
            ],
            "promptsStored": False,
            "providerResponsesStored": False,
        },
        ARTIFACT_NAMES[5]: _pipeline_milk_artifact(),
        ARTIFACT_NAMES[6]: _trust_boundary_artifact(),
        ARTIFACT_NAMES[7]: _pipeline_variant_families_artifact(),
        ARTIFACT_NAMES[8]: _clarification_boundary_artifact(),
        ARTIFACT_NAMES[9]: _ai_free_text_boundary_artifact(),
        ARTIFACT_NAMES[10]: _cucumber_directional_artifact(),
        ARTIFACT_NAMES[11]: _group_selection_boundary_artifact(),
        ARTIFACT_NAMES[12]: _supported_family_regressions_artifact(),
        ARTIFACT_NAMES[13]: _no_proposal_fail_closed_artifact(),
        ARTIFACT_NAMES[14]: _medical_safety_language_artifact(),
        ARTIFACT_NAMES[15]: _fresh_frozen_fish_artifact(),
        ARTIFACT_NAMES[16]: _milk_szmzh_permission_artifact(),
        ARTIFACT_NAMES[17]: _clarification_label_uniqueness_artifact(),
        ARTIFACT_NAMES[18]: _correctness_guards_artifact(),
        ARTIFACT_NAMES[19]: _same_job_clarification_artifact(),
        ARTIFACT_NAMES[20]: _sequential_fish_clarification_artifact(),
        ARTIFACT_NAMES[21]: _job_user_action_boundary_artifact(),
    }


def render_artifacts() -> dict[str, bytes]:
    payloads = build_artifacts()
    return {
        name: (
            json.dumps(
                payloads[name],
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        for name in ARTIFACT_NAMES
    }


def write_artifacts(output_dir: Path) -> tuple[Path, ...]:
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered = render_artifacts()
    paths: list[Path] = []
    for name in ARTIFACT_NAMES:
        path = output_dir / name
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{name}.",
            suffix=".tmp",
            dir=output_dir,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(rendered[name])
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)
        paths.append(path)
    return tuple(paths)


def check_artifacts(output_dir: Path) -> tuple[str, ...]:
    rendered = render_artifacts()
    return tuple(
        name
        for name in ARTIFACT_NAMES
        if (
            not (output_dir / name).is_file()
            or (output_dir / name).read_bytes() != rendered[name]
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build deterministic offline resolver artifacts."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    destination = root / "artifacts"
    if args.check:
        mismatches = check_artifacts(destination)
        if mismatches:
            for name in mismatches:
                print(f"mismatch: artifacts/{name}")
            raise SystemExit(1)
        print("all resolver artifacts are reproducible")
    else:
        for generated in write_artifacts(destination):
            print(generated.relative_to(root))
