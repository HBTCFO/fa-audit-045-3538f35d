from __future__ import annotations

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from kuper_browser_catalog.acquisition import (
    CUCUMBER_CATEGORY_PERMALINK,
    KuperAcquisitionAdapter,
    KuperAcquisitionResult,
    build_category_runtime_expression,
)
from kuper_browser_catalog.basket_pipeline import (
    FoodAgentBasketPipeline,
    LiveCatalogAcquisition,
)
from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.clarification_models import UserVariantDecision
from kuper_browser_catalog.cdp import PageTarget
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.errors import (
    HttpForbiddenError,
    InvalidJsonStructureError,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.models import CatalogSearchResult
from kuper_browser_catalog.offline_milk_fixture import make_offer
from kuper_browser_catalog.provider_category_evidence import (
    ProviderCategoryEvidenceError,
    ProviderFamilyRole,
    build_live_provider_category_membership_evidence,
    classify_provider_category_family_role,
    provider_category_title_matches_family,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.variant_family_policy import (
    candidate_variant_code,
    has_resolved_critical_variant_meaning,
)
from kuper_browser_catalog.variant_models import VariantResolutionStatus


STORE_ID = "6659"
RETAILER_SLUG = "magnit_express"
TARGET = PageTarget(
    target_id="page-1",
    url=(
        "https://web.kuper.ru/magnit_express/search/"
        "?sid=6659&q=%D0%BE%D0%B3%D1%83%D1%86%D1%8B"
    ),
    websocket_url="ws://127.0.0.1:9223/devtools/page/page-1",
)


def _base_result(**extra):
    result = {
        "resultType": "json_success",
        "status": 200,
        "contentType": "application/json; charset=utf-8",
        "redirected": False,
        "responseHostname": "web.kuper.ru",
        "responsePathname": "/api/v3/entities",
    }
    result.update(extra)
    return result


def _product(
    offer_id: str,
    sku: str,
    name: str,
    price: str,
    volume: str,
):
    return {
        "id": offer_id,
        "sku": sku,
        "name": name,
        "price": price,
        "originalPrice": price,
        "discount": "0",
        "volume": volume,
        "available": True,
        "permalink": f"/products/test-product-{offer_id}",
        "firstImage": None,
    }


SEARCH_PRODUCTS = [
    _product(
        "1000143746",
        "15177219",
        "Огурцы короткоплодные пупырчатые",
        "49.50",
        "500 г",
    ),
    _product(
        "1000227406",
        "15169413",
        "Огурцы короткоплодные тепличные 450 г",
        "95",
        "450 г",
    ),
    _product(
        "1000300000",
        "15160000",
        "Огурцы маринованные 680 г",
        "20",
        "680 г",
    ),
]


def _category_members():
    return [
        {
            "id": item["id"],
            "sku": item["sku"],
            "name": item["name"],
        }
        for item in SEARCH_PRODUCTS
    ]


class FakeCdpBackend:
    def __init__(self, results) -> None:
        self.results = list(results)
        self.expressions: list[str] = []
        self.list_count = 0

    def list_pages(self, _endpoint):
        self.list_count += 1
        return (TARGET,)

    def evaluate(self, target, expression, *, timeout):
        assert target == TARGET
        assert timeout == 20.0
        self.expressions.append(expression)
        if not self.results:
            raise AssertionError("unexpected CDP evaluation")
        return self.results.pop(0)


def _adapter(results):
    backend = FakeCdpBackend(results)
    client = KuperBrowserCatalogClient(
        cdp_endpoint="http://127.0.0.1:9223",
        backend=backend,
    )
    return KuperAcquisitionAdapter(client), backend


def _search_result(*, products=None):
    return _base_result(
        products=SEARCH_PRODUCTS if products is None else products
    )


def _category_result(*, members=None, **meta):
    summary = {
        "current_page": "1",
        "per_page": "24",
        "total_count": "29",
        "total_pages": "2",
    }
    summary.update(meta)
    return _base_result(
        members=_category_members() if members is None else members,
        meta=summary,
    )


def _matcher_payload(offers):
    extractor = CandidateSignalExtractor()
    return {
        "shoppingIntent": {
            "originalQuery": "огурцы",
            "productType": "огурцы",
            "explicitAttributes": [],
            "preferences": [],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.98,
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
                "semanticScore": 99,
                "confidence": 0.98,
                "matchedAttributes": ["огурцы"],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Synthetic adapter contract fixture.",
            }
            for offer in offers
        ],
    }


def test_category_expression_is_one_fixed_read_only_request() -> None:
    expression = build_category_runtime_expression(store_id=STORE_ID)

    assert expression.count('fetch("/api/v3/entities"') == 1
    assert CUCUMBER_CATEGORY_PERMALINK in expression
    assert '"q":""' in expression
    assert '"filter":[]' in expression
    assert '"page":"1"' in expression
    assert '"per_page":"24"' in expression
    for forbidden in (
        "Network.getAllCookies",
        "document.cookie",
        "localStorage",
        "sessionStorage",
        "Authorization",
        "ads_identity",
        "checkout",
    ):
        assert forbidden not in expression


def test_bare_cucumber_acquires_search_and_category_evidence() -> None:
    adapter, backend = _adapter([_search_result(), _category_result()])

    acquired = adapter.acquire(
        store_id=STORE_ID,
        query="огурцы",
    )

    assert acquired.provider_request_count == 2
    assert acquired.retries == 0
    assert len(backend.expressions) == 2
    assert acquired.provider_category_evidence is not None
    assert acquired.provider_category_evidence.member_offer_ids == (
        "1000143746",
        "1000227406",
    )


def test_live_evidence_enables_fresh_choice_before_price() -> None:
    adapter, _backend = _adapter([_search_result(), _category_result()])
    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")

    engine = SingleItemRecommendationEngine()
    first = engine.recommend(
        normalized_products=acquired.catalog.offers,
        matcher_payload=_matcher_payload(acquired.catalog.offers),
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        provider_category_evidence=(
            acquired.provider_category_evidence
        ),
    )

    assert first.variant_resolution is not None
    assert (
        first.variant_resolution.status
        == VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    fresh = next(
        option
        for option in first.variant_resolution.clarification.options
        if option.label == "Свежие"
    )
    result = engine.recommend(
        normalized_products=acquired.catalog.offers,
        matcher_payload=_matcher_payload(acquired.catalog.offers),
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=fresh.group_ids,
        ),
        provider_category_evidence=(
            acquired.provider_category_evidence
        ),
    )

    assert (
        result.variant_resolution.status
        == VariantResolutionStatus.RESOLVED
    )
    assert result.recommended is not None
    assert result.recommended.offer_id == "1000143746"
    assert result.recommended.package_price_rub == 49.50


@pytest.mark.parametrize("query", ("молоко", "огурцы свежие", "кофе"))
def test_unsupported_queries_use_one_search_without_category(query) -> None:
    adapter, backend = _adapter([_search_result()])

    acquired = adapter.acquire(store_id=STORE_ID, query=query)

    assert acquired.provider_request_count == 1
    assert acquired.provider_category_evidence is None
    assert len(backend.expressions) == 1


def test_query_matching_is_case_and_space_normalized() -> None:
    adapter, backend = _adapter([_search_result(), _category_result()])

    acquired = adapter.acquire(
        store_id=STORE_ID,
        query="  Огурцы  ",
    )

    assert acquired.provider_request_count == 2
    assert len(backend.expressions) == 2
    assert acquired.provider_category_evidence is not None


def test_absent_search_offer_never_becomes_negative_evidence() -> None:
    members = _category_members() + [
        {
            "id": "1000999999",
            "sku": "15199999",
            "name": "Огурцы среднеплодные",
        }
    ]
    adapter, _backend = _adapter(
        [_search_result(), _category_result(members=members)]
    )

    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")

    assert acquired.provider_category_evidence is not None
    assert "1000999999" not in (
        acquired.provider_category_evidence.member_offer_ids
    )


def test_identity_drift_is_not_promoted() -> None:
    members = _category_members()
    members[0] = {**members[0], "sku": "different-sku"}
    adapter, _backend = _adapter(
        [_search_result(), _category_result(members=members)]
    )

    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")

    assert acquired.provider_category_evidence is not None
    assert acquired.provider_category_evidence.member_offer_ids == (
        "1000227406",
    )


def test_all_identity_drift_returns_catalog_without_evidence() -> None:
    members = [
        {**member, "sku": f"drift-{index}"}
        for index, member in enumerate(_category_members())
    ]
    adapter, _backend = _adapter(
        [_search_result(), _category_result(members=members)]
    )

    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")

    assert acquired.provider_category_evidence is None
    assert len(acquired.catalog.offers) == 3


def test_other_fresh_vegetable_is_not_promoted_as_cucumber() -> None:
    tomato = _product(
        "1000888888",
        "15188888",
        "Помидоры розовые 500 г",
        "80",
        "500 г",
    )
    members = _category_members() + [
        {
            "id": tomato["id"],
            "sku": tomato["sku"],
            "name": tomato["name"],
        }
    ]
    adapter, _backend = _adapter(
        [
            _search_result(products=[*SEARCH_PRODUCTS, tomato]),
            _category_result(members=members),
        ]
    )

    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")

    assert acquired.provider_category_evidence is not None
    assert tomato["id"] not in (
        acquired.provider_category_evidence.member_offer_ids
    )


@pytest.mark.parametrize(
    "name",
    (
        "Набор овощной для салата с огурцами 500 г",
        "Салат овощной с огурцами 500 г",
        "Смесь овощная с огурцами 500 г",
        "Соус с огурцом",
        "Закуска с огурцами",
        "Огурцы и помидоры, овощной набор 500 г",
        "Огурцы и помидоры 500 г",
        "Огурцы с помидорами 500 г",
        "Огурцы + томаты 500 г",
        "Огурцы микс 500 г",
        "Огурцы дуэт с томатами 500 г",
        "Огурцы томаты 500 г",
        "Огурцы и помидоры свежие 500 г",
        "Огурцы томаты свежие 500 г",
        "Набор свежих овощей с огурцами 500 г",
        "ОгурцыПомидоры свежие 500 г",
    ),
)
def test_composite_cucumber_mentions_are_not_standalone_family(
    name,
) -> None:
    assert not provider_category_title_matches_family(
        family="огурцы",
        name=name,
    )


@pytest.mark.parametrize(
    "name",
    (
        "Огурцы короткоплодные пупырчатые",
        "Огурцы короткоплодные тепличные 450 г",
        "Огурцы, короткоплодные тепличные 450 г",
        "Огурцы свежие короткоплодные 500 г",
    ),
)
def test_observed_cucumbers_are_standalone_family(name) -> None:
    assert provider_category_title_matches_family(
        family="огурцы",
        name=name,
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    (
        (
            "Огурцы короткоплодные пупырчатые",
            ProviderFamilyRole.STANDALONE,
        ),
        ("Огурцы и помидоры 500 г", ProviderFamilyRole.COMPOSITE),
        ("Огурцы с помидорами 500 г", ProviderFamilyRole.COMPOSITE),
        ("Огурцы + томаты 500 г", ProviderFamilyRole.COMPOSITE),
        ("Огурцы микс 500 г", ProviderFamilyRole.COMPOSITE),
        (
            "Огурцы дуэт с томатами 500 г",
            ProviderFamilyRole.COMPOSITE,
        ),
        ("Огурцы томаты 500 г", ProviderFamilyRole.COMPOSITE),
        (
            "Огурцы и помидоры свежие 500 г",
            ProviderFamilyRole.COMPOSITE,
        ),
        (
            "Набор свежих овощей с огурцами 500 г",
            ProviderFamilyRole.COMPOSITE,
        ),
        (
            "ОгурцыПомидоры свежие 500 г",
            ProviderFamilyRole.UNKNOWN,
        ),
        ("Томаты 500 г", ProviderFamilyRole.UNKNOWN),
    ),
)
def test_cucumber_family_role_is_positive_and_fail_closed(
    name,
    expected,
) -> None:
    assert (
        classify_provider_category_family_role(
            family="огурцы",
            name=name,
        )
        is expected
    )


@pytest.mark.parametrize(
    "name",
    (
        "Огурцы и помидоры свежие 500 г",
        "Огурцы томаты свежие 500 г",
        "Набор свежих овощей с огурцами 500 г",
        "ОгурцыПомидоры свежие 500 г",
    ),
)
def test_title_fresh_cannot_resolve_non_standalone_family(name) -> None:
    assert candidate_variant_code("огурцы", name) == "unknown"
    assert not has_resolved_critical_variant_meaning(
        family="огурцы",
        name=name,
    )


def test_title_fresh_resolves_positive_standalone_family() -> None:
    name = "Огурцы свежие короткоплодные 500 г"

    assert candidate_variant_code("огурцы", name) == "fresh"
    assert has_resolved_critical_variant_meaning(
        family="огурцы",
        name=name,
    )


@pytest.mark.parametrize(
    "classification",
    ("irrelevant", "exact_match"),
)
@pytest.mark.parametrize("reverse_products", (False, True))
@pytest.mark.parametrize(
    "composite_name",
    (
        "Набор овощной для салата с огурцами 500 г",
        "Огурцы и помидоры 500 г",
        "Огурцы с помидорами 500 г",
        "Огурцы + томаты 500 г",
        "Огурцы микс 500 г",
        "Огурцы дуэт с томатами 500 г",
        "Огурцы томаты 500 г",
        "Огурцы и помидоры свежие 500 г",
        "Огурцы томаты свежие 500 г",
        "Набор свежих овощей с огурцами 500 г",
        "ОгурцыПомидоры свежие 500 г",
    ),
)
def test_composite_cucumber_cannot_reach_ranking_basket_or_pwa(
    classification,
    reverse_products,
    composite_name,
) -> None:
    composite = _product(
        "1000888888",
        "15188888",
        composite_name,
        "1",
        "500 г",
    )
    products = [*SEARCH_PRODUCTS, composite]
    if reverse_products:
        products.reverse()
    members = [
        {
            "id": product["id"],
            "sku": product["sku"],
            "name": product["name"],
        }
        for product in products
    ]
    adapter, _backend = _adapter(
        [
            _search_result(products=products),
            _category_result(members=members),
        ]
    )

    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")

    assert acquired.provider_category_evidence is not None
    assert composite["id"] not in (
        acquired.provider_category_evidence.member_offer_ids
    )
    offers = tuple(
        replace(
            offer,
            candidate_web_url=(
                "https://web.kuper.ru/product/test-product"
                f"?sid={STORE_ID}"
            ),
        )
        for offer in acquired.catalog.offers
    )
    payload = _matcher_payload(offers)
    for match in payload["matches"]:
        if match["offerId"] == composite["id"]:
            match["classification"] = classification
            match["semanticScore"] = (
                0 if classification == "irrelevant" else 99
            )
            match["confidence"] = (
                0 if classification == "irrelevant" else 0.98
            )
    engine = SingleItemRecommendationEngine()
    first = engine.recommend(
        normalized_products=offers,
        matcher_payload=payload,
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        provider_category_evidence=(
            acquired.provider_category_evidence
        ),
    )
    fresh = next(
        option
        for option in first.variant_resolution.clarification.options
        if option.label == "Свежие"
    )
    result = engine.recommend(
        normalized_products=offers,
        matcher_payload=payload,
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=fresh.group_ids,
        ),
        provider_category_evidence=(
            acquired.provider_category_evidence
        ),
    )

    assert result.recommended is not None
    assert result.recommended.offer_id == "1000143746"
    assert composite["id"] not in {
        item.offer_id for item in result.evaluated_candidates
        if item.primary_eligible
    }
    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at="2026-07-29T00:00:00Z",
        lines=(
            BasketLineInput(
                line_id="line-cucumber",
                original_text="огурцы",
                requested_packages=1,
                item_result=result,
                processing_key="огурцы",
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)

    assert basket.selected_lines[0].offer_id == "1000143746"
    assert plan["items"][0]["offerId"] == "1000143746"
    assert composite["id"] not in {
        item["offerId"] for item in plan["items"]
    }


def test_provider_cannot_veto_identity_bound_evidence() -> None:
    fresh_products = SEARCH_PRODUCTS[:2]
    adapter, _backend = _adapter(
        [
            _search_result(products=fresh_products),
            _category_result(members=_category_members()[:2]),
        ]
    )
    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")
    payload = _matcher_payload(acquired.catalog.offers)
    payload["variantProposal"] = {
        "productFamily": "огурцы",
        "groups": [
            {
                "label": "Подходящих вариантов нет",
                "memberOfferIds": [
                    offer.offer_id for offer in acquired.catalog.offers
                ],
                "differences": [],
            }
        ],
        "selectedOfferId": None,
        "status": "no_suitable_group",
        "confidence": 0,
        "reasonCodes": ["provider_found_no_match"],
        "clarification": None,
    }

    result = SingleItemRecommendationEngine().recommend(
        normalized_products=acquired.catalog.offers,
        matcher_payload=payload,
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        provider_category_evidence=(
            acquired.provider_category_evidence
        ),
    )

    assert (
        result.variant_resolution.status
        == VariantResolutionStatus.RESOLVED
    )
    assert result.variant_resolution.reason_codes == (
        "single_suitable_group_selected",
    )
    assert result.recommended is not None
    assert result.recommended.offer_id == "1000143746"


def test_category_evidence_does_not_upgrade_irrelevant_member() -> None:
    fresh_products = SEARCH_PRODUCTS[:2]
    adapter, _backend = _adapter(
        [
            _search_result(products=fresh_products),
            _category_result(members=_category_members()[:2]),
        ]
    )
    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")
    payload = _matcher_payload(acquired.catalog.offers)
    first_match = next(
        match
        for match in payload["matches"]
        if match["offerId"] == "1000143746"
    )
    first_match["classification"] = "irrelevant"
    first_match["semanticScore"] = 0
    first_match["confidence"] = 0

    result = SingleItemRecommendationEngine().recommend(
        normalized_products=acquired.catalog.offers,
        matcher_payload=payload,
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        provider_category_evidence=(
            acquired.provider_category_evidence
        ),
    )

    assert result.recommended is not None
    assert result.recommended.offer_id == "1000227406"
    evaluated = {
        item.offer_id: item for item in result.evaluated_candidates
    }
    assert not evaluated["1000143746"].primary_eligible
    assert evaluated["1000143746"].meaning_evidence is not None


def test_basket_preserves_identity_bound_category_evidence() -> None:
    fresh_products = SEARCH_PRODUCTS[:2]
    adapter, _backend = _adapter(
        [
            _search_result(products=fresh_products),
            _category_result(members=_category_members()[:2]),
        ]
    )
    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")
    offers = tuple(
        replace(
            offer,
            candidate_web_url=(
                "https://web.kuper.ru/product/test-product"
                f"?sid={STORE_ID}"
            ),
        )
        for offer in acquired.catalog.offers
    )
    payload = _matcher_payload(offers)
    payload.pop("variantProposal", None)
    result = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=payload,
        retailer_name="Магнит Экспресс",
        retailer_slug=RETAILER_SLUG,
        provider_category_evidence=(
            acquired.provider_category_evidence
        ),
    )

    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at="2026-07-29T00:00:00Z",
        lines=(
            BasketLineInput(
                line_id="line-cucumber",
                original_text="огурцы",
                requested_packages=1,
                item_result=result,
                processing_key="огурцы",
            ),
        ),
    )

    assert basket.unresolved_lines == ()
    assert len(basket.selected_lines) == 1
    assert basket.selected_lines[0].offer_id == "1000143746"


def test_duplicate_category_member_fails_closed() -> None:
    members = _category_members()
    members.append(dict(members[0]))
    adapter, _backend = _adapter(
        [_search_result(), _category_result(members=members)]
    )

    with pytest.raises(InvalidJsonStructureError):
        adapter.acquire(store_id=STORE_ID, query="огурцы")


@pytest.mark.parametrize(
    "meta",
    (
        {"current_page": "2"},
        {"per_page": "12"},
        {"total_count": "1"},
        {"total_pages": "0"},
    ),
)
def test_category_pagination_mismatch_fails_closed(meta) -> None:
    adapter, _backend = _adapter(
        [_search_result(), _category_result(**meta)]
    )

    with pytest.raises(InvalidJsonStructureError):
        adapter.acquire(store_id=STORE_ID, query="огурцы")


def test_category_403_stops_without_retry() -> None:
    adapter, backend = _adapter(
        [
            _search_result(),
            _base_result(
                resultType="non_json_response",
                status=403,
                contentType="text/html",
            ),
        ]
    )

    with pytest.raises(HttpForbiddenError):
        adapter.acquire(store_id=STORE_ID, query="огурцы")
    assert len(backend.expressions) == 2


def test_factory_rejects_untrusted_context() -> None:
    offers = (
        make_offer(
            "1000143746",
            query="огурцы",
            name="Огурцы короткоплодные пупырчатые",
            price="49.50",
            volume="500 г",
        ),
    )
    offers = (replace(offers[0], store_id="9999"),)

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_live_context_invalid",
    ):
        build_live_provider_category_membership_evidence(
            offers=offers,
            category_members=(
                (
                    offers[0].offer_id,
                    offers[0].sku,
                    offers[0].name,
                ),
            ),
            category_fetched_at="2026-07-29T00:00:00Z",
            current_page=1,
            per_page=24,
            total_count=1,
            total_pages=1,
        )


def test_pipeline_passes_acquired_evidence_to_item_engine() -> None:
    evidence = SimpleNamespace()
    catalog = CatalogSearchResult(
        source="kuper",
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        query="огурцы",
        fetched_at="2026-07-29T00:00:00Z",
        http_status=200,
        content_type="application/json",
        offers=(
            make_offer(
                "1000143746",
                query="огурцы",
                name="Огурцы короткоплодные пупырчатые",
                price="49.50",
                volume="500 г",
            ),
        ),
    )
    acquisition = LiveCatalogAcquisition(
        catalog=catalog,
        provider_category_evidence=evidence,
        provider_request_count=2,
        retries=0,
    )
    matcher_run = SimpleNamespace(
        shopping_intent=SimpleNamespace(
            to_dict=lambda: {
                "originalQuery": "огурцы",
                "productType": "огурцы",
            }
        ),
        matches=(
            SimpleNamespace(
                to_dict=lambda: {"offerId": "1000143746"}
            ),
        ),
        variant_proposal=None,
    )
    matcher = SimpleNamespace(
        analyze=lambda **_kwargs: matcher_run,
    )
    resolved = SimpleNamespace(
        variant_resolution=SimpleNamespace(
            status=VariantResolutionStatus.RESOLVED,
            product_family="огурцы",
        )
    )
    captured = {}

    class SpyItemEngine:
        def recommend(self, **kwargs):
            captured.update(kwargs)
            return resolved

    pipeline = FoodAgentBasketPipeline(
        catalog_client=None,
        acquisition_adapter=SimpleNamespace(),
        candidate_matcher=matcher,
        item_engine=SpyItemEngine(),
        basket_engine=SimpleNamespace(),
        exporter=SimpleNamespace(),
    )
    request = SimpleNamespace(
        retailer_slug=RETAILER_SLUG,
        policy=SimpleNamespace(),
    )

    result = pipeline._process_live_catalog(
        request,
        "line-1",
        "огурцы",
        acquisition,
        clarification_callback=None,
        cancel_check=None,
    )

    assert result is resolved
    assert captured["provider_category_evidence"] is evidence


def test_acquisition_result_is_value_minimized() -> None:
    adapter, _backend = _adapter([_search_result(), _category_result()])
    acquired = adapter.acquire(store_id=STORE_ID, query="огурцы")

    encoded = json.dumps(
        {
            "requests": acquired.provider_request_count,
            "members": list(
                acquired.provider_category_evidence.member_offer_ids
                if acquired.provider_category_evidence
                else ()
            ),
        }
    )
    for forbidden in (
        "cookie",
        "authorization",
        "search_session_uuid",
        "ads_identity",
    ):
        assert forbidden not in encoded.casefold()
