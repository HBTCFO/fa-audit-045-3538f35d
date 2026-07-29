from __future__ import annotations

import json
import socket
import subprocess
from decimal import Decimal

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog import (
    BasketRecommendationEngine,
    CandidateClassification,
    CandidateSignalExtractor,
    CatalogSearchResult,
    FoodAgentBasketPipeline,
    NeuralCandidateMatcher,
    OptimizationPolicy,
    PipelineMode,
    PwaBasketPlanExporter,
    ShoppingListLineRequest,
    ShoppingListRequest,
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.cdp import StdlibCdpBackend
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.offline_milk_fixture import (
    CREATED_AT,
    FETCHED_AT,
    GENERIC_QUERY,
    RETAILER_NAME,
    RETAILER_SLUG,
    STORE_ID,
    make_offer,
    matcher_payload,
    normalized_generic_offers,
)


def _recommend(offers, payload):
    return SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=payload,
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )


def test_lower_unit_price_wins_inside_same_group_before_semantic_score() -> None:
    offers = (
        make_offer(
            "10",
            query=GENERIC_QUERY,
            name="Молоко пастеризованное 2,5% 1 л",
            price="60",
            volume="1 л",
        ),
        make_offer(
            "20",
            query=GENERIC_QUERY,
            name="Молоко пастеризованное 2,5% 1 л",
            price="90",
            volume="1 л",
        ),
    )
    payload = matcher_payload(offers, query=GENERIC_QUERY)
    payload["matches"][0]["semanticScore"] = 99
    payload["matches"][1]["semanticScore"] = 100

    result = _recommend(offers, payload)

    assert result.recommended is not None
    assert result.recommended.offer_id == "10"
    assert result.recommended.normalized_unit_price_rub == Decimal("60.00")
    assert any(
        "минимальная нормализованная стоимость" in reason
        for reason in result.recommended.recommendation_reasons
    )


def test_best_unit_price_reason_is_not_claimed_for_quantity_fallback() -> None:
    offers = (
        make_offer(
            "10",
            query=GENERIC_QUERY,
            name="Молоко пастеризованное 2,5% упаковка",
            price="60",
            volume="упаковка",
        ),
    )
    result = _recommend(
        offers,
        matcher_payload(offers, query=GENERIC_QUERY),
    )

    assert result.recommended is not None
    assert result.recommended.normalized_unit_price_rub is None
    assert not any(
        "минимальная нормализованная стоимость" in reason
        for reason in result.recommended.recommendation_reasons
    )


def test_universal_variant_group_is_selected_before_money() -> None:
    query = "огурцы"
    offers = (
        make_offer(
            "10",
            query=query,
            name="Огурцы свежие среднеплодные 1 кг",
            price="60",
            volume="1 кг",
        ),
        make_offer(
            "20",
            query=query,
            name="Огурцы свежие короткоплодные 1 кг",
            price="90",
            volume="1 кг",
        ),
        make_offer(
            "30",
            query=query,
            name="Огурцы маринованные 1 кг",
            price="20",
            volume="1 кг",
        ),
    )
    extractor = CandidateSignalExtractor()
    payload = {
        "shoppingIntent": {
            "originalQuery": query,
            "productType": "огурцы",
            "explicitAttributes": [],
            "preferences": [],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.95,
            "clarificationNeeded": False,
            "clarificationQuestion": None,
        },
        "matches": [
            {
                "offerId": offer.offer_id,
                "candidateSignals": extractor.extract(
                    offer.name
                ).to_dict(),
                "materialDifferences": [],
                "consumerWarnings": [],
                "classification": "exact_match",
                "semanticScore": 99 if offer.offer_id == "10" else 100,
                "confidence": 0.95,
                "matchedAttributes": ["огурцы"],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Synthetic offline fixture.",
            }
            for offer in offers
        ],
        "variantProposal": {
            "productFamily": "огурцы",
            "groups": [
                {
                    "label": "Свежие",
                    "memberOfferIds": ["10", "20"],
                    "differences": [],
                },
                {
                    "label": "Маринованные",
                    "memberOfferIds": ["30"],
                    "differences": [
                        {
                            "code": "pickled",
                            "description": "маринованные вместо свежих",
                            "severity": "notable",
                            "consentRequired": False,
                        }
                    ],
                },
            ],
            "selectedOfferId": "10",
            "status": "resolved",
            "confidence": 0.95,
            "reasonCodes": ["ordinary_cucumber_meaning_selected"],
            "clarification": None,
        },
    }

    result = _recommend(offers, payload)

    assert result.recommended is None
    assert result.variant_resolution is not None
    assert result.variant_resolution.status.value == (
        "clarification_required"
    )
    assert result.variant_resolution.selected_offer_ids() == ()


def test_unknown_milk_processing_never_claims_ordinary_pasteurized() -> None:
    offers = (
        make_offer(
            "10",
            query=GENERIC_QUERY,
            name="Молоко 2,5% 900 мл",
            price="60",
            volume="900 мл",
        ),
    )

    result = _recommend(
        offers,
        matcher_payload(offers, query=GENERIC_QUERY),
    )

    assert result.recommended is not None
    assert result.recommended.offer_id == "10"
    assert "generic_milk_prefers_ordinary_processing" not in (
        result.variant_selection_reason_codes
    )
    assert result.variant_user_explanation == (
        "Способ обработки в названии товара не указан."
    )


class _FakeCatalog:
    def __init__(self, offers) -> None:
        self.offers = tuple(offers)
        self.calls = 0

    def search(self, *, store_id, query, page, per_page):
        self.calls += 1
        assert (store_id, query, page, per_page) == (
            STORE_ID,
            GENERIC_QUERY,
            1,
            24,
        )
        return CatalogSearchResult(
            source="synthetic_offline_fixture",
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            query=GENERIC_QUERY,
            fetched_at=FETCHED_AT,
            http_status=200,
            content_type="application/json",
            offers=self.offers,
            request_count=1,
            retries=0,
        )


class _FakeCombinedProvider:
    name = "deterministic_fake"
    version = "offline-v1"

    def __init__(self, offers) -> None:
        self.offers = tuple(offers)
        self.call_count = 0
        self.prompts: list[str] = []
        self.schemas: list[dict] = []

    def generate(self, *, prompt, output_schema):
        self.call_count += 1
        self.prompts.append(prompt)
        self.schemas.append(output_schema)
        extractor = CandidateSignalExtractor()
        matches = []
        groups: dict[str, list[str]] = {}
        for offer in sorted(self.offers, key=lambda value: value.offer_id):
            signals = extractor.extract(offer.name)
            processing = signals.processing_method.value
            key = processing + (
                "-szmzh"
                if signals.milk_fat_substitute.value == "contains"
                else ""
            )
            groups.setdefault(key, []).append(offer.offer_id)
            contains = signals.milk_fat_substitute.value == "contains"
            matches.append(
                {
                    "offerId": offer.offer_id,
                    "classification": (
                        "acceptable_substitute" if contains else "exact_match"
                    ),
                    "semanticScore": 99,
                    "confidence": 0.98,
                    "materialDifferences": (
                        ["содержит заменитель молочного жира"]
                        if contains
                        else []
                    ),
                    "consumerWarnings": (
                        ["СЗМЖ: содержит заменитель молочного жира."]
                        if contains
                        else []
                    ),
                    "matchedAttributes": ["молоко", "жирность 2,5%"],
                    "differingAttributes": [],
                    "substitutionChanges": [],
                    "shortReason": "Безопасный synthetic fake.",
                }
            )
        variant_groups = []
        for key, offer_ids in sorted(groups.items()):
            differences = []
            if key.startswith("ultra_pasteurized"):
                differences = [
                    {
                        "code": "ultra_pasteurized_processing",
                        "description": (
                            "ультрапастеризованное вместо пастеризованного"
                        ),
                        "severity": "notable",
                        "consentRequired": False,
                    }
                ]
            if key.endswith("-szmzh"):
                differences.append(
                    {
                        "code": "contains_milk_fat_substitute",
                        "description": (
                            "содержит заменитель молочного жира (СЗМЖ)"
                        ),
                        "severity": "material",
                        "consentRequired": True,
                    }
                )
            variant_groups.append(
                {
                    "label": key,
                    "memberOfferIds": offer_ids,
                    "differences": differences,
                }
            )
        return json.dumps(
            {
                "shoppingIntent": {
                    "originalQuery": GENERIC_QUERY,
                    "productType": "молоко",
                    "explicitAttributes": ["жирность 2,5%"],
                    "preferences": [],
                    "safetyConstraints": [],
                    "requestedQuantity": None,
                    "substitutionPolicy": "unspecified",
                    "interpretationConfidence": 0.99,
                    "clarificationNeeded": False,
                    "clarificationQuestion": None,
                },
                "matches": matches,
                "variantProposal": {
                    "productFamily": "молоко",
                    "groups": variant_groups,
                    "selectedOfferId": "1000000001",
                    "status": "resolved",
                    "confidence": 0.99,
                    "reasonCodes": ["generic_household_milk"],
                    "clarification": None,
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )


def test_real_pipeline_offline_uses_one_combined_matcher_call(
    monkeypatch,
) -> None:
    offers = normalized_generic_offers()
    catalog = _FakeCatalog(offers)
    provider = _FakeCombinedProvider(offers)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("network/CDP/subprocess is forbidden")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(StdlibCdpBackend, "list_pages", forbidden)
    monkeypatch.setattr(
        KuperBrowserCatalogClient,
        "search",
        forbidden,
    )
    monkeypatch.setattr(
        CodexCliMatcherProvider,
        "generate",
        forbidden,
    )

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
                    line_id="milk-1",
                    original_text=GENERIC_QUERY,
                    requested_packages=1,
                ),
            ),
            policy=OptimizationPolicy(),
            created_at=CREATED_AT,
        ),
        mode=PipelineMode.LIVE,
    )

    assert catalog.calls == 1
    assert provider.call_count == 1
    assert result.api_call_count == 1
    assert result.ai_call_count == 1
    assert result.basket.selected_lines[0].offer_id == "1000000001"
    item_result = result.basket.selected_lines[0]
    assert any(
        item.offer_id == "1000000002"
        for item in item_result.economically_useful_substitutions
    )
    assert result.pwa_plan["schemaVersion"] == (
        "foodagent-pwa-basket-plan-v1.1"
    )
    validate_pwa_plan_v11(result.pwa_plan)
    assert result.pwa_plan["summary"]["unresolvedLineCount"] == 0
    prompt = provider.prompts[0]
    for forbidden_name in (
        "currentPriceRub",
        "discountAmountRub",
        "candidateWebUrl",
        "firstImage",
        "sourceIndex",
    ):
        assert forbidden_name not in prompt
