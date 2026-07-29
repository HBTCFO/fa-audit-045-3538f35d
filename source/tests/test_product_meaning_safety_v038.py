from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

import kuper_browser_catalog.item_recommendation_engine as item_engine_module
from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.clarification_models import UserVariantDecision
from kuper_browser_catalog.matcher_errors import (
    MatcherProviderInfrastructureError,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.models import CatalogSearchResult
from kuper_browser_catalog.offline_milk_fixture import (
    CREATED_AT,
    FETCHED_AT,
    RETAILER_NAME,
    RETAILER_SLUG,
    STORE_ID,
    make_offer,
)
from kuper_browser_catalog.offline_variant_fixtures import (
    SyntheticCatalogClient,
    SyntheticSemanticDecisionProvider,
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
from kuper_browser_catalog.recommendation_validation import (
    RecommendationValidationError,
)
from kuper_browser_catalog.variant_family_policy import (
    candidate_variant_code,
)
from kuper_browser_catalog.variant_models import (
    VariantGroup,
    VariantResolution,
    VariantResolutionStatus,
)


REALISTIC_CUCUMBER_OFFER_ID = "1000143746"
REALISTIC_CUCUMBER_NAME = "Огурцы короткоплодные пупырчатые"
CUCUMBER_QUERY = "огурцы"


def _matcher_payload(
    offers,
    *,
    query: str = CUCUMBER_QUERY,
    product_type: str = "огурцы",
    classifications: dict[str, CandidateClassification] | None = None,
) -> dict[str, object]:
    extractor = CandidateSignalExtractor()
    classification_by_id = classifications or {}
    return {
        "shoppingIntent": {
            "originalQuery": query,
            "productType": product_type,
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


def _realistic_offer(*, price: str = "53"):
    return make_offer(
        REALISTIC_CUCUMBER_OFFER_ID,
        query=CUCUMBER_QUERY,
        name=REALISTIC_CUCUMBER_NAME,
        price=price,
        volume="500 г",
    )


def _recommend(
    offers,
    *,
    query: str = CUCUMBER_QUERY,
    product_type: str = "огурцы",
    classifications: dict[str, CandidateClassification] | None = None,
    user_decision: UserVariantDecision | None = None,
    policy: OptimizationPolicy | None = None,
):
    normalized_offers = tuple(
        replace(offer, query=query) if offer.query != query else offer
        for offer in offers
    )
    return SingleItemRecommendationEngine().recommend(
        normalized_products=normalized_offers,
        matcher_payload=_matcher_payload(
            normalized_offers,
            query=query,
            product_type=product_type,
            classifications=classifications,
        ),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        policy=policy,
        user_decision=user_decision,
    )


def test_realistic_unknown_critical_cucumber_cannot_become_winner() -> None:
    offer = _realistic_offer()

    assert "свеж" not in offer.name.casefold()
    assert candidate_variant_code("огурцы", offer.name) == "unknown"
    assert offer.current_price_rub == Decimal("53")
    assert offer.normalized_quantity == Decimal("0.5")

    result = _recommend((offer,))

    assert result.variant_resolution is not None
    assert result.variant_resolution.status == (
        VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert result.variant_resolution.selected_offer_ids() == ()
    assert "critical_variant_meaning_unresolved" in (
        result.variant_resolution.reason_codes
    )
    assert result.recommended is None


def test_one_ruble_price_cannot_repair_unknown_critical_meaning() -> None:
    result = _recommend((_realistic_offer(price="1"),))

    assert result.variant_resolution is not None
    assert result.variant_resolution.selected_offer_ids() == ()
    assert result.recommended is None
    assert all(
        not candidate.primary_eligible
        for candidate in result.evaluated_candidates
    )


def test_bare_cucumber_uses_proven_fresh_group_not_cheaper_unknown() -> None:
    unknown = _realistic_offer(price="1")
    fresh = make_offer(
        "proven-fresh",
        query=CUCUMBER_QUERY,
        name="Огурцы свежие 500 г",
        price="80",
        volume="500 г",
    )

    result = _recommend((unknown, fresh))

    assert result.variant_resolution.status == VariantResolutionStatus.RESOLVED
    assert result.variant_resolution.selected_offer_ids() == (fresh.offer_id,)
    assert result.recommended is not None
    assert result.recommended.offer_id == fresh.offer_id
    exported_substitution_ids = {
        substitution.offer_id
        for substitution in (
            *result.economically_useful_substitutions,
            *result.other_acceptable_substitutions,
        )
    }
    assert unknown.offer_id not in exported_substitution_ids


def test_unknown_offer_cannot_change_quantity_assumption_or_safe_winner() -> None:
    fresh_500 = make_offer(
        "fresh-500",
        query=CUCUMBER_QUERY,
        name="Огурцы свежие 500 г",
        price="100",
        volume="500 г",
    )
    fresh_1000 = make_offer(
        "fresh-1000",
        query=CUCUMBER_QUERY,
        name="Огурцы свежие 1 кг",
        price="150",
        volume="1 кг",
    )
    unknown = _realistic_offer(price="1")

    safe_only = _recommend((fresh_500, fresh_1000))
    with_unknown = _recommend((fresh_500, fresh_1000, unknown))

    assert safe_only.quantity_assumption == with_unknown.quantity_assumption
    assert safe_only.recommended is not None
    assert with_unknown.recommended is not None
    assert safe_only.recommended.offer_id == "fresh-1000"
    assert with_unknown.recommended.offer_id == "fresh-1000"


def test_unknown_offer_cannot_be_used_as_economic_baseline() -> None:
    fresh = make_offer(
        "fresh-primary",
        query=CUCUMBER_QUERY,
        name="Огурцы свежие 500 г",
        price="80",
        volume="500 г",
    )
    unknown = _realistic_offer(price="1")

    with pytest.raises(
        RecommendationValidationError,
        match="baselineOfferId is outside the selected semantic variant group",
    ):
        _recommend(
            (fresh, unknown),
            policy=OptimizationPolicy(
                baseline_offer_id=unknown.offer_id,
            ),
        )


def test_unknown_offer_does_not_enter_economic_sorting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranked_offer_ids: list[str] = []

    def record_primary(candidate):
        ranked_offer_ids.append(candidate.offer_id)
        return (candidate.offer_id,)

    def record_fallback(candidate):
        ranked_offer_ids.append(candidate.offer_id)
        return (candidate.offer_id,)

    def record_substitution(candidate):
        ranked_offer_ids.append(candidate.offer_id)
        return (candidate.offer_id,)

    monkeypatch.setattr(
        item_engine_module,
        "_primary_sort_key",
        record_primary,
    )
    monkeypatch.setattr(
        item_engine_module,
        "_fallback_primary_sort_key",
        record_fallback,
    )
    monkeypatch.setattr(
        item_engine_module,
        "_substitution_sort_key",
        record_substitution,
    )

    result = _recommend((_realistic_offer(price="1"),))

    assert result.recommended is None
    assert result.variant_resolution.selected_offer_ids() == ()
    assert ranked_offer_ids == []


@pytest.mark.parametrize(
    ("query", "name", "expected_code"),
    (
        ("огурцы свежие", "Огурцы свежие 500 г", "fresh"),
        (
            "огурцы маринованные",
            "Огурцы маринованные 680 г",
            "pickled",
        ),
        ("огурцы солёные", "Огурцы солёные 680 г", "salted"),
    ),
)
def test_explicit_known_cucumber_variants_remain_resolved(
    query: str,
    name: str,
    expected_code: str,
) -> None:
    offer = make_offer(
        f"known-{expected_code}",
        query=query,
        name=name,
        price="80",
        volume="500 г" if expected_code == "fresh" else "680 г",
    )

    result = _recommend((offer,), query=query)

    assert candidate_variant_code("огурцы", offer.name) == expected_code
    assert result.variant_resolution.status == VariantResolutionStatus.RESOLVED
    assert result.variant_resolution.selected_offer_ids() == (
        offer.offer_id,
    )
    assert result.recommended is not None
    assert result.recommended.offer_id == offer.offer_id


def test_unknown_resolution_is_candidate_order_invariant() -> None:
    realistic = _realistic_offer()
    generic_gherkin = make_offer(
        "unknown-gherkin",
        query=CUCUMBER_QUERY,
        name="Корнишоны хрустящие 350 г",
        price="200",
        volume="350 г",
    )
    direct = _recommend((realistic, generic_gherkin))
    reverse = _recommend((generic_gherkin, realistic))

    assert direct.variant_resolution.to_dict() == (
        reverse.variant_resolution.to_dict()
    )
    assert direct.variant_resolution.selected_offer_ids() == ()
    assert direct.recommended is None
    assert reverse.recommended is None


def test_irrelevant_cheap_candidate_does_not_change_unknown_result() -> None:
    realistic = _realistic_offer()
    shampoo = make_offer(
        "irrelevant-shampoo",
        query=CUCUMBER_QUERY,
        name="Шампунь огуречная свежесть 400 мл",
        price="0.01",
        volume="400 мл",
    )

    base = _recommend((realistic,))
    with_irrelevant = _recommend(
        (realistic, shampoo),
        classifications={
            shampoo.offer_id: CandidateClassification.IRRELEVANT,
        },
    )

    assert base.variant_resolution.status == (
        VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert with_irrelevant.variant_resolution.status == (
        VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert base.variant_resolution.reason_codes == (
        with_irrelevant.variant_resolution.reason_codes
    )
    assert base.recommended is None
    assert with_irrelevant.recommended is None


def test_unknown_critical_coffee_form_is_also_fail_closed() -> None:
    query = "кофе"
    offer = make_offer(
        "unknown-coffee",
        query=query,
        name="Кофе Северный аромат 250 г",
        price="1",
        volume="250 г",
    )

    result = _recommend((offer,), query=query, product_type="кофе")

    assert candidate_variant_code("кофе", offer.name) == "unknown"
    assert result.variant_resolution.status == (
        VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert result.variant_resolution.selected_offer_ids() == ()
    assert result.recommended is None


def test_single_unknown_group_is_not_resolved() -> None:
    result = _recommend((_realistic_offer(),))

    assert len(result.variant_resolution.groups) == 1
    assert result.variant_resolution.groups[0].label == "Вид не указан"
    assert result.variant_resolution.status == (
        VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert result.variant_resolution.selected_group_id is None


def test_unknown_group_is_not_offered_in_known_group_clarification() -> None:
    unknown = _realistic_offer(price="1")
    fresh = make_offer(
        "fresh-option",
        query=CUCUMBER_QUERY,
        name="Огурцы свежие 500 г",
        price="80",
        volume="500 г",
    )
    pickled = make_offer(
        "pickled-option",
        query=CUCUMBER_QUERY,
        name="Огурцы маринованные 680 г",
        price="90",
        volume="680 г",
    )

    result = _recommend((unknown, fresh, pickled))

    resolution = result.variant_resolution
    assert resolution.status == (
        VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    assert resolution.selected_offer_ids() == ()
    assert resolution.clarification is not None
    offered_group_ids = {
        group_id
        for option in resolution.clarification.options
        for group_id in option.group_ids
    }
    unknown_group_id = next(
        assignment.group_id
        for assignment in resolution.candidate_assignments
        if assignment.offer_id == unknown.offer_id
    )
    assert unknown_group_id not in offered_group_ids


def test_explicit_fresh_query_with_only_unknown_evidence_is_unresolved() -> None:
    result = _recommend(
        (_realistic_offer(),),
        query="огурцы свежие",
    )

    assert result.variant_resolution.status == (
        VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert result.variant_resolution.reason_codes == (
        "critical_variant_meaning_unresolved",
    )
    assert result.recommended is None


def test_stale_decision_cannot_authorize_unknown_group() -> None:
    initial = _recommend((_realistic_offer(),))
    unknown_group_id = initial.variant_resolution.groups[0].group_id

    answered = _recommend(
        (_realistic_offer(),),
        user_decision=UserVariantDecision(
            allowed_group_ids=(unknown_group_id,),
        ),
    )

    assert answered.variant_resolution.status == (
        VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert answered.variant_resolution.selected_offer_ids() == ()
    assert answered.recommended is None


def test_non_resolved_variant_resolution_never_exposes_selected_offer_ids() -> None:
    group = VariantGroup(
        group_id="legacy-inconsistent-group",
        label="Вид не указан",
        member_offer_ids=(REALISTIC_CUCUMBER_OFFER_ID,),
        differences=(),
    )
    resolution = VariantResolution(
        product_family="огурцы",
        groups=(group,),
        candidate_assignments=(),
        selected_group_id=group.group_id,
        status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        confidence=0.0,
        reason_codes=("critical_variant_meaning_unresolved",),
        group_differences=(),
        clarification=None,
        user_explanation=None,
        policy_version="synthetic-test",
    )

    assert resolution.selected_offer_ids() == ()


def test_basket_and_pwa_keep_critical_unknown_line_unresolved() -> None:
    item_result = _recommend((_realistic_offer(),))
    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="line-realistic-cucumber",
                original_text=CUCUMBER_QUERY,
                requested_packages=1,
                item_result=item_result,
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)

    validate_pwa_plan_v11(plan)
    assert basket.selected_lines == ()
    assert len(basket.unresolved_lines) == 1
    assert basket.unresolved_lines[0].reason == (
        "critical_variant_meaning_unresolved"
    )
    assert plan["items"] == []
    assert plan["unresolvedLines"][0]["reason"] == (
        "critical_variant_meaning_unresolved"
    )


def test_basket_rejects_inconsistent_unknown_recommendation_injection() -> None:
    safe_result = _recommend((_realistic_offer(),))
    injected_recommendation = (
        SingleItemRecommendationEngine._recommended_item(
            safe_result.evaluated_candidates[0],
            baseline_comparison=None,
        )
    )
    inconsistent_result = replace(
        safe_result,
        recommended=injected_recommendation,
    )

    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="line-injected-unknown",
                original_text=CUCUMBER_QUERY,
                requested_packages=1,
                item_result=inconsistent_result,
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)

    assert basket.selected_lines == ()
    assert basket.unresolved_lines[0].reason == (
        "critical_variant_meaning_unresolved"
    )
    assert plan["items"] == []


def test_basket_rechecks_critical_meaning_after_corrupt_resolved_state() -> None:
    safe_result = _recommend((_realistic_offer(),))
    injected_recommendation = (
        SingleItemRecommendationEngine._recommended_item(
            safe_result.evaluated_candidates[0],
            baseline_comparison=None,
        )
    )
    corrupt_resolution = replace(
        safe_result.variant_resolution,
        status=VariantResolutionStatus.RESOLVED,
        selected_group_id=safe_result.variant_resolution.groups[0].group_id,
        reason_codes=(),
    )
    inconsistent_result = replace(
        safe_result,
        recommended=injected_recommendation,
        variant_resolution=corrupt_resolution,
    )

    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="line-corrupt-resolved-unknown",
                original_text=CUCUMBER_QUERY,
                requested_packages=1,
                item_result=inconsistent_result,
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)

    assert basket.selected_lines == ()
    assert basket.unresolved_lines[0].reason == (
        "critical_variant_meaning_unresolved"
    )
    assert plan["items"] == []


def test_basket_filters_injected_unknown_substitution() -> None:
    unknown = _realistic_offer(price="1")
    fresh = make_offer(
        "safe-fresh-primary",
        query=CUCUMBER_QUERY,
        name="Огурцы свежие 500 г",
        price="80",
        volume="500 г",
    )
    safe_result = _recommend((unknown, fresh))
    evaluated_by_id = {
        candidate.offer_id: candidate
        for candidate in safe_result.evaluated_candidates
    }
    injected_substitution = (
        SingleItemRecommendationEngine._optional_substitution(
            evaluated_by_id[unknown.offer_id],
            recommended=evaluated_by_id[fresh.offer_id],
            assumption=safe_result.quantity_assumption,
        )
    )
    renamed_substitution = replace(
        injected_substitution,
        name="Огурцы свежие 500 г",
    )
    inconsistent_result = replace(
        safe_result,
        economically_useful_substitutions=(renamed_substitution,),
        other_acceptable_substitutions=(renamed_substitution,),
    )

    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="line-injected-substitution",
                original_text=CUCUMBER_QUERY,
                requested_packages=1,
                item_result=inconsistent_result,
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)

    assert len(basket.selected_lines) == 1
    assert basket.selected_lines[0].economically_useful_substitutions == ()
    assert basket.selected_lines[0].other_acceptable_substitution_count == 0
    assert plan["items"][0]["economicallyUsefulSubstitutions"] == []


def test_basket_rejects_spoofed_variant_family() -> None:
    fresh = make_offer(
        "fresh-family-check",
        query=CUCUMBER_QUERY,
        name="Огурцы свежие 500 г",
        price="80",
        volume="500 г",
    )
    safe_result = _recommend((fresh,))
    inconsistent_result = replace(
        safe_result,
        variant_resolution=replace(
            safe_result.variant_resolution,
            product_family="рыба",
        ),
    )

    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="line-spoofed-family",
                original_text=CUCUMBER_QUERY,
                requested_packages=1,
                item_result=inconsistent_result,
            ),
        ),
    )

    assert basket.selected_lines == ()
    assert basket.unresolved_lines[0].reason == (
        "no_reliable_exact_recommendation"
    )


class _OfflineCatalog:
    def __init__(self, offers) -> None:
        self.offers = tuple(offers)
        self.call_count = 0

    def search(self, *, store_id, query, page, per_page):
        self.call_count += 1
        assert (store_id, query, page, per_page) == (
            STORE_ID,
            CUCUMBER_QUERY,
            1,
            24,
        )
        return CatalogSearchResult(
            source="synthetic_offline_fixture",
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            query=query,
            fetched_at=FETCHED_AT,
            http_status=200,
            content_type="application/json",
            offers=self.offers,
            request_count=1,
            retries=0,
        )


class _UnavailableMatcher:
    def __init__(self) -> None:
        self.call_count = 0

    def analyze(self, *, original_query, candidates):
        del original_query, candidates
        self.call_count += 1
        raise MatcherProviderInfrastructureError("provider_configuration")


def test_provider_failure_never_falls_back_to_cheapest_catalog_offer() -> None:
    catalog = _OfflineCatalog((_realistic_offer(price="1"),))
    matcher = _UnavailableMatcher()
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
                line_id="line-provider-failure",
                original_text=CUCUMBER_QUERY,
                requested_packages=1,
            ),
        ),
        policy=OptimizationPolicy(),
        created_at=CREATED_AT,
    )

    result = pipeline.run(request, mode=PipelineMode.LIVE)

    assert catalog.call_count == 1
    assert matcher.call_count == 1
    assert result.basket.selected_lines == ()
    assert result.pwa_plan["items"] == []
    assert result.pwa_plan["unresolvedLines"][0]["reason"] == (
        "matcher_provider_error"
    )


def test_realistic_v2_full_pipeline_keeps_unknown_out_of_plan() -> None:
    fixture = SyntheticVariantFixture(
        key="realistic-unknown-cucumber",
        original_query=CUCUMBER_QUERY,
        product_type="огурцы",
        explicit_attributes=(),
        items=(
            SyntheticVariantItem(
                offer_id=REALISTIC_CUCUMBER_OFFER_ID,
                name=REALISTIC_CUCUMBER_NAME,
                volume="500 г",
                price="53",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=99,
                matched_attributes=("огурцы",),
            ),
        ),
        variant_proposal={
            "productFamily": "огурцы",
            "groups": [
                {
                    "label": "Provider group",
                    "memberOfferIds": [REALISTIC_CUCUMBER_OFFER_ID],
                    "differences": [],
                }
            ],
            "selectedOfferId": REALISTIC_CUCUMBER_OFFER_ID,
            "status": "resolved",
            "confidence": 0.98,
            "reasonCodes": ["provider_resolved"],
            "clarification": None,
        },
    )
    catalog = SyntheticCatalogClient(fixture)
    provider = SyntheticSemanticDecisionProvider(fixture)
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
                line_id="line-realistic-v2",
                original_text=CUCUMBER_QUERY,
                requested_packages=1,
            ),
        ),
        policy=OptimizationPolicy(),
        created_at=CREATED_AT,
    )

    result = pipeline.run(request, mode=PipelineMode.LIVE)

    assert catalog.call_count == 1
    assert provider.call_count == 1
    assert result.basket.selected_lines == ()
    assert result.basket.unresolved_lines[0].reason == (
        "critical_variant_meaning_unresolved"
    )
    assert result.pwa_plan["items"] == []
    assert result.pwa_plan["unresolvedLines"][0]["reason"] == (
        "critical_variant_meaning_unresolved"
    )
