from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
    BasketValidationError,
)
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_milk_fixture import (
    CREATED_AT,
    RETAILER_NAME,
    RETAILER_SLUG,
    STORE_ID,
    make_offer,
)
from kuper_browser_catalog.provider_category_evidence import (
    ProviderCategoryEvidenceError,
    provider_offer_identity_sha256,
)
from kuper_browser_catalog.variant_family_policy import (
    candidate_variant_code,
    provider_category_claim_conflicts,
    requested_variant_constraints,
)
from kuper_browser_catalog.variant_models import (
    VariantIntentStatus,
    VariantResolutionStatus,
)


def _offer(
    offer_id: str,
    name: str,
    *,
    query: str,
    price: str = "50",
):
    return make_offer(
        offer_id,
        query=query,
        name=name,
        price=price,
        volume="500 г",
    )


def _matcher_payload(
    offers,
    *,
    query: str,
    classifications: dict[str, CandidateClassification] | None = None,
    explicit_attributes: tuple[str, ...] = (),
) -> dict[str, object]:
    extractor = CandidateSignalExtractor()
    classification_by_id = classifications or {}
    return {
        "shoppingIntent": {
            "originalQuery": query,
            "productType": "огурцы",
            "explicitAttributes": list(explicit_attributes),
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
                "classification": classification_by_id.get(
                    offer.offer_id,
                    CandidateClassification.EXACT_MATCH,
                ).value,
                "semanticScore": 99,
                "confidence": 0.98,
                "matchedAttributes": ["огурцы"],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Synthetic offline fixture.",
            }
            for offer in offers
        ],
    }


def _recommend(
    offers,
    *,
    query: str,
    classifications: dict[str, CandidateClassification] | None = None,
    explicit_attributes: tuple[str, ...] = (),
):
    normalized = tuple(
        replace(offer, query=query) if offer.query != query else offer
        for offer in offers
    )
    return SingleItemRecommendationEngine().recommend(
        normalized_products=normalized,
        matcher_payload=_matcher_payload(
            normalized,
            query=query,
            classifications=classifications,
            explicit_attributes=explicit_attributes,
        ),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )


@pytest.mark.parametrize(
    ("query", "name"),
    (
        ("маринованные огурцы", "Соус с маринованными огурцами 500 г"),
        ("солёные огурцы", "Закуска с солёными огурцами 500 г"),
        (
            "маринованные огурцы",
            "Набор маринованных овощей с огурцами 500 г",
        ),
        (
            "маринованные огурцы",
            "Огурцы и помидоры маринованные 680 г",
        ),
        ("маринованные огурцы", "Помидоры маринованные 500 г"),
        ("солёные огурцы", "Грибы солёные 500 г"),
        ("маринованные огурцы", "Капуста маринованная 500 г"),
    ),
)
def test_m01_processing_marker_never_proves_cucumber_family(
    query: str,
    name: str,
) -> None:
    result = _recommend(
        (_offer("1000888888", name, query=query, price="1"),),
        query=query,
    )

    assert result.recommended is None
    assert result.variant_resolution is not None
    assert result.variant_resolution.selected_offer_ids() == ()


@pytest.mark.parametrize(
    "name",
    (
        "Огурцы свежемаринованные 500 г",
        "Огурцы свежесолёные 500 г",
        "Огурцы свежеквашеные 500 г",
        "Огурцы свежиетоматы 500 г",
        "Огурцы отборныепомидоры 500 г",
        "Огурцы фермерскиетоматы 500 г",
        "Огурцы пакетпомидоров 500 г",
        "Огурцы партияпомидоры 500 г",
    ),
)
def test_m02_compound_tokens_fail_closed(name: str) -> None:
    result = _recommend(
        (_offer("1000888888", name, query="огурцы", price="1"),),
        query="огурцы",
    )

    assert candidate_variant_code("огурцы", name) != "fresh"
    assert result.recommended is None
    assert result.variant_resolution is not None
    assert result.variant_resolution.selected_offer_ids() == ()
    assert provider_category_claim_conflicts(
        family="огурцы",
        name=name,
        claimed_variant_code="fresh",
    )


@pytest.mark.parametrize(
    "second_product",
    (
        "помидоры",
        "перцы",
        "капуста",
        "грибы",
        "морковь",
        "чеснок",
        "кабачки",
        "баклажаны",
        "свёкла",
    ),
)
@pytest.mark.parametrize(
    "processing",
    ("маринованные", "солёные", "квашеные"),
)
def test_generated_second_product_corpus_never_becomes_cucumber(
    second_product: str,
    processing: str,
) -> None:
    name = f"Огурцы и {second_product} {processing} 500 г"
    query = f"{processing} огурцы"
    result = _recommend(
        (_offer("1000888888", name, query=query, price="1"),),
        query=query,
    )

    assert candidate_variant_code("огурцы", name) == "unknown"
    assert result.recommended is None


@pytest.mark.parametrize(
    "separator",
    ("-", "/", "+", "\u200b", "\u2060", "—"),
)
def test_generated_punctuation_and_unicode_boundaries_do_not_smuggle(
    separator: str,
) -> None:
    name = f"Огурцы свежие{separator}помидоры 500 г"
    result = _recommend(
        (_offer("1000888888", name, query="огурцы", price="1"),),
        query="огурцы",
    )

    assert candidate_variant_code("огурцы", name) != "fresh"
    assert result.recommended is None


@pytest.mark.parametrize(
    ("query", "excluded_offer_id"),
    (
        ("не маринованные огурцы", "pickled"),
        ("огурцы, но не маринованные", "pickled"),
        ("любые огурцы кроме маринованных", "pickled"),
        ("огурцы без соли, не солёные", "salted"),
        ("огурцы без соли", "salted"),
        ("не солёные огурцы", "salted"),
        ("не свежие огурцы", "fresh"),
    ),
)
def test_m03_negated_variant_is_never_selected(
    query: str,
    excluded_offer_id: str,
) -> None:
    offers = (
        _offer("fresh", "Огурцы свежие 500 г", query=query, price="30"),
        _offer(
            "pickled",
            "Огурцы маринованные 500 г",
            query=query,
            price="1",
        ),
        _offer(
            "salted",
            "Огурцы солёные 500 г",
            query=query,
            price="2",
        ),
    )
    result = _recommend(offers, query=query)

    assert (
        result.recommended is None
        or result.recommended.offer_id != excluded_offer_id
    )
    assert excluded_offer_id not in set(
        result.variant_resolution.selected_offer_ids()
    )
    assert result.effective_decision_context is not None
    assert (
        excluded_offer_id
        in result.effective_decision_context.variant_intent_constraints
        .excluded_variant_codes
    )


@pytest.mark.parametrize(
    "query",
    (
        "свежие или маринованные огурцы",
        "маринованные или солёные огурцы",
        "свежие либо солёные огурцы",
        "свежие и маринованные огурцы",
    ),
)
def test_m03_multiple_positive_variants_require_clarification(
    query: str,
) -> None:
    result = _recommend(
        (
            _offer("fresh", "Огурцы свежие 500 г", query=query),
            _offer(
                "pickled",
                "Огурцы маринованные 500 г",
                query=query,
            ),
            _offer("salted", "Огурцы солёные 500 г", query=query),
        ),
        query=query,
    )

    assert result.recommended is None
    assert result.variant_resolution.status == (
        VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    constraints = (
        result.effective_decision_context.variant_intent_constraints
    )
    assert constraints is not None
    assert (
        constraints.status
        is VariantIntentStatus.CLARIFICATION_REQUIRED
    )


def test_m03_structured_explicit_attribute_keeps_negative_polarity() -> None:
    query = "огурцы"
    constraints = requested_variant_constraints(
        "огурцы",
        query,
        ("не маринованные",),
    )

    assert constraints.status is VariantIntentStatus.RESOLVED
    assert constraints.required_variant_codes == ()
    assert constraints.excluded_variant_codes == ("pickled",)


@pytest.mark.parametrize(
    ("query", "name", "expected"),
    (
        (
            "маринованные огурцы",
            "Огурцы Green Ribbon маринованные 680 г",
            "pickled",
        ),
        (
            "солёные огурцы",
            "Огурцы Green Ribbon солёные 680 г",
            "salted",
        ),
        (
            "маринованные огурцы",
            "Корнишоны 6 соток маринованные 680 г",
            "pickled",
        ),
    ),
)
def test_m01_legitimate_processed_cucumber_still_resolves(
    query: str,
    name: str,
    expected: str,
) -> None:
    result = _recommend(
        (_offer("1000999999", name, query=query),),
        query=query,
    )

    assert candidate_variant_code("огурцы", name) == expected
    assert result.recommended is not None
    assert result.recommended.offer_id == "1000999999"


def test_m04_identity_uses_the_complete_accepted_title() -> None:
    prefix = "Огурцы " + ("а" * 293)
    category_name = prefix
    search_name = prefix + " и помидоры свежие 500 г"

    category_hash = provider_offer_identity_sha256(
        offer_id="1000143746",
        sku="1000143746",
        name=category_name,
    )
    search_hash = provider_offer_identity_sha256(
        offer_id="1000143746",
        sku="1000143746",
        name=search_name,
    )

    assert len(category_name) == 300
    assert search_hash != category_hash
    assert candidate_variant_code("огурцы", search_name) != "fresh"


@pytest.mark.parametrize("length", (999, 1000))
def test_m04_identity_accepts_full_title_at_boundary(length: int) -> None:
    name = "О" * length

    digest = provider_offer_identity_sha256(
        offer_id="1000143746",
        sku="1000143746",
        name=name,
    )

    assert len(digest) == 64


def test_m04_identity_rejects_title_above_boundary() -> None:
    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_identity_invalid",
    ):
        provider_offer_identity_sha256(
            offer_id="1000143746",
            sku="1000143746",
            name="О" * 1001,
        )


def test_m04_nfkc_expansion_is_checked_after_normalization() -> None:
    # U+FDFA expands under NFKC into a long Arabic phrase.
    raw = "\ufdfa" * 1000

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_identity_invalid",
    ):
        provider_offer_identity_sha256(
            offer_id="1000143746",
            sku="1000143746",
            name=raw,
        )


def _basket(result):
    return BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="line-cucumber",
                original_text=result.intent.original_query,
                requested_packages=1,
                item_result=result,
                processing_key="огурцы",
            ),
        ),
    )


@pytest.mark.parametrize(
    "mutation",
    (
        {"package_price_rub": Decimal("1")},
        {"original_price_rub": Decimal("2")},
        {"discount_amount_rub": Decimal("3")},
        {"discount_percent": Decimal("4")},
        {"sku": "FORGED-SKU"},
        {
            "classification": (
                CandidateClassification.ACCEPTABLE_SUBSTITUTE
            )
        },
        {"available": False},
        {"package_quantity": None},
        {"normalized_unit_price_rub": Decimal("0.01")},
        {"first_image": "https://example.invalid/forged.jpg"},
        {"store_id": "7777"},
        {"retailer_slug": "forged_retailer"},
        {
            "candidate_web_url": (
                "https://web.kuper.ru/product/forged-product?sid=6659"
            )
        },
    ),
)
def test_m05_basket_rejects_recommended_projection_mutation(
    mutation: dict[str, object],
) -> None:
    result = _recommend(
        (_offer("fresh", "Огурцы свежие 500 г", query="свежие огурцы"),),
        query="свежие огурцы",
    )
    assert result.recommended is not None
    inconsistent = replace(
        result,
        recommended=replace(result.recommended, **mutation),
    )

    with pytest.raises(
        BasketValidationError,
        match="trusted evaluated candidate",
    ):
        _basket(inconsistent)


def test_m06_excluded_variant_cannot_return_as_substitution() -> None:
    query = "свежие огурцы"
    result = _recommend(
        (
            _offer("fresh", "Огурцы свежие 500 г", query=query),
            _offer(
                "pickled",
                "Огурцы маринованные 500 г",
                query=query,
                price="1",
            ),
        ),
        query=query,
        classifications={
            "fresh": CandidateClassification.EXACT_MATCH,
            "pickled": CandidateClassification.ACCEPTABLE_SUBSTITUTE,
        },
    )
    evaluated = {
        candidate.offer_id: candidate
        for candidate in result.evaluated_candidates
    }
    forged = SingleItemRecommendationEngine._optional_substitution(
        evaluated["pickled"],
        recommended=evaluated["fresh"],
        assumption=result.quantity_assumption,
    )
    inconsistent = replace(
        result,
        economically_useful_substitutions=(forged,),
        other_acceptable_substitutions=(forged,),
    )

    basket = _basket(inconsistent)

    assert len(basket.selected_lines) == 1
    assert basket.selected_lines[0].economically_useful_substitutions == ()
    assert basket.selected_lines[0].other_acceptable_substitution_count == 0


@pytest.mark.parametrize(
    "mutation",
    (
        {"package_price_rub": Decimal("0.01")},
        {"display_quantity": "forged"},
        {"package_price_delta_rub": Decimal("-999")},
        {"unit_price_delta_rub": Decimal("-999")},
        {"reference_quantity_cost_delta_rub": Decimal("-999")},
        {"quantity_delta": Decimal("999")},
        {"consent_required": True},
        {"what_user_gets_instead": ("forged",)},
        {"price_comparison_label": "forged"},
        {"sku": "FORGED-SKU"},
        {
            "candidate_web_url": (
                "https://web.kuper.ru/product/forged-product?sid=6659"
            )
        },
    ),
)
def test_m06_substitution_projection_mutation_is_dropped(
    mutation: dict[str, object],
) -> None:
    query = "свежие огурцы"
    result = _recommend(
        (
            _offer(
                "fresh-primary",
                "Огурцы свежие 500 г",
                query=query,
                price="50",
            ),
            _offer(
                "fresh-substitution",
                "Огурцы тепличные свежие 500 г",
                query=query,
                price="60",
            ),
        ),
        query=query,
        classifications={
            "fresh-primary": CandidateClassification.EXACT_MATCH,
            "fresh-substitution": (
                CandidateClassification.ACCEPTABLE_SUBSTITUTE
            ),
        },
    )
    assert result.other_acceptable_substitutions
    forged = replace(
        result.other_acceptable_substitutions[0],
        **mutation,
    )
    inconsistent = replace(
        result,
        other_acceptable_substitutions=(forged,),
    )

    basket = _basket(inconsistent)

    assert len(basket.selected_lines) == 1
    assert basket.selected_lines[0].other_acceptable_substitution_count == 0
