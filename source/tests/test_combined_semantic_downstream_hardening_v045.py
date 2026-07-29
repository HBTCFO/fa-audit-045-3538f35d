from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import unicodedata

import pytest

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
    BasketValidationError,
)
from kuper_browser_catalog.clarification_models import UserVariantDecision
from kuper_browser_catalog.family_role_policy import (
    CucumberBaseProductRole,
    classify_cucumber_title_semantics,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_milk_fixture import (
    CREATED_AT,
    RETAILER_NAME,
    RETAILER_SLUG,
    STORE_ID,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.variant_family_policy import (
    candidate_variant_code,
    requested_variant_constraints,
)
from kuper_browser_catalog.variant_models import (
    VariantIntentStatus,
    VariantResolutionStatus,
)
from tests.test_combined_cucumber_hardening_v044 import (
    _basket,
    _matcher_payload,
    _offer,
    _recommend,
)


@pytest.mark.parametrize(
    ("query", "excluded_codes"),
    (
        ("без свежих огурцов", ("fresh",)),
        ("без маринованных огурцов", ("pickled",)),
        ("никаких маринованных огурцов", ("pickled",)),
        ("не хочу маринованные огурцы", ("pickled",)),
        ("не нужно маринованные огурцы", ("pickled",)),
        ("не предлагать маринованные огурцы", ("pickled",)),
        ("избегать маринованных огурцов", ("pickled",)),
        ("исключить все маринованные огурцы", ("pickled",)),
        ("маринованные огурцы не предлагать", ("pickled",)),
        ("маринованные огурцы нельзя", ("pickled",)),
        ("огурцы без маринада", ("pickled",)),
        ("огурцы без рассола", ("salted", "brined")),
        ("огурцы не квашеные", ("fermented",)),
        (
            "огурцы кроме свежих и маринованных",
            ("fresh", "pickled"),
        ),
        (
            "огурцы не свежие и не маринованные",
            ("fresh", "pickled"),
        ),
        (
            "огурцы ни свежие ни маринованные",
            ("fresh", "pickled"),
        ),
    ),
)
def test_m01_compositional_negative_scopes(
    query: str,
    excluded_codes: tuple[str, ...],
) -> None:
    constraints = requested_variant_constraints("огурцы", query)

    assert constraints.status is VariantIntentStatus.RESOLVED
    assert constraints.required_variant_codes == ()
    assert set(excluded_codes) <= set(
        constraints.excluded_variant_codes
    )

    names = {
        "fresh": "Огурцы свежие 500 г",
        "pickled": "Огурцы маринованные 500 г",
        "salted": "Огурцы солёные 500 г",
        "brined": "Огурцы в рассоле 500 г",
        "fermented": "Огурцы квашеные 500 г",
    }
    for code in excluded_codes:
        result = _recommend(
            (_offer(code, names[code], query=query, price="1"),),
            query=query,
        )
        assert result.recommended is None
        assert result.variant_resolution is not None
        assert result.variant_resolution.selected_offer_ids() == ()


@pytest.mark.parametrize(
    ("query", "matching_name", "expected_code"),
    (
        ("квашеные огурцы", "Огурцы квашеные 500 г", "fermented"),
        (
            "консервированные огурцы",
            "Огурцы консервированные 500 г",
            "canned",
        ),
        ("бочковые огурцы", "Огурцы бочковые 500 г", "barrel"),
        ("огурцы в рассоле", "Огурцы в рассоле 500 г", "brined"),
        (
            "малосольные огурцы",
            "Огурцы малосольные 500 г",
            "lightly_salted",
        ),
    ),
)
def test_m02_positive_processing_intent_is_exact(
    query: str,
    matching_name: str,
    expected_code: str,
) -> None:
    wrong = {
        "fermented": "Огурцы маринованные 500 г",
        "canned": "Огурцы солёные 500 г",
        "barrel": "Огурцы маринованные 500 г",
        "brined": "Огурцы маринованные 500 г",
        "lightly_salted": "Огурцы солёные 500 г",
    }[expected_code]
    result = _recommend(
        (
            _offer("wrong", wrong, query=query, price="1"),
            _offer("right", matching_name, query=query, price="50"),
        ),
        query=query,
    )

    assert candidate_variant_code("огурцы", matching_name) == expected_code
    assert result.recommended is not None
    assert result.recommended.offer_id == "right"


def test_m02_purpose_for_pickling_fails_closed() -> None:
    query = "огурцы для засола"
    constraints = requested_variant_constraints("огурцы", query)
    result = _recommend(
        (_offer("fresh", "Огурцы свежие 500 г", query=query),),
        query=query,
    )

    assert constraints.status is VariantIntentStatus.UNRESOLVED
    assert result.recommended is None


def test_m03_typed_clarification_answer_resolves_original_ambiguity() -> None:
    query = "свежие или маринованные огурцы"
    offers = (
        _offer("fresh", "Огурцы свежие 500 г", query=query, price="50"),
        _offer(
            "pickled",
            "Огурцы маринованные 500 г",
            query=query,
            price="40",
        ),
    )
    payload = _matcher_payload(offers, query=query)
    engine = SingleItemRecommendationEngine()
    initial = engine.recommend(
        normalized_products=offers,
        matcher_payload=payload,
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    assert initial.variant_resolution is not None
    assert initial.variant_resolution.status is (
        VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    group_by_offer = {
        assignment.offer_id: assignment.group_id
        for assignment in initial.variant_resolution.candidate_assignments
    }

    for chosen_offer in ("fresh", "pickled"):
        answered = engine.recommend(
            normalized_products=offers,
            matcher_payload=payload,
            retailer_name=RETAILER_NAME,
            retailer_slug=RETAILER_SLUG,
            user_decision=UserVariantDecision(
                allowed_group_ids=(group_by_offer[chosen_offer],),
                choose_best=False,
            ),
        )
        assert answered.variant_resolution is not None
        assert answered.variant_resolution.status is (
            VariantResolutionStatus.RESOLVED
        )
        assert answered.recommended is not None
        assert answered.recommended.offer_id == chosen_offer


@pytest.mark.parametrize(
    "second_product",
    (
        "редис",
        "дайкон",
        "сельдерей",
        "брокколи",
        "кукуруза",
        "горошек",
        "фасоль",
        "тыква",
        "репа",
        "авокадо",
        "зелень",
        "укроп",
        "петрушка",
        "яблоки",
        "лимоны",
        "оливки",
        "маслины",
        "патиссоны",
    ),
)
@pytest.mark.parametrize("processing", ("маринованные", "солёные"))
def test_m04_unknown_intermediate_product_is_not_a_brand(
    second_product: str,
    processing: str,
) -> None:
    query = f"{processing} огурцы"
    name = f"Огурцы {second_product} {processing} 500 г"
    semantics = classify_cucumber_title_semantics(name)
    result = _recommend(
        (_offer("bad", name, query=query, price="1"),),
        query=query,
    )

    assert semantics.base_product_role is not (
        CucumberBaseProductRole.STANDALONE_CUCUMBER
    )
    assert result.recommended is None


def _recommend_two_fresh():
    query = "свежие огурцы"
    return _recommend(
        (
            _offer("good", "Огурцы свежие 500 г", query=query, price="50"),
            _offer(
                "bad",
                "Огурцы тепличные свежие 500 г",
                query=query,
                price="1",
            ),
        ),
        query=query,
    )


@pytest.mark.parametrize(
    "changes",
    (
        {
            "classification": CandidateClassification.IRRELEVANT,
            "primary_eligible": False,
            "primary_exclusion_reasons": (
                "classification_not_allowed_for_primary",
            ),
        },
        {
            "classification": (
                CandidateClassification.ACCEPTABLE_SUBSTITUTE
            ),
            "primary_eligible": False,
            "primary_exclusion_reasons": (
                "classification_not_allowed_for_primary",
            ),
        },
        {
            "comparable_for_primary": False,
            "primary_eligible": False,
            "primary_exclusion_reasons": (
                "quantity_not_comparable",
            ),
        },
        {
            "available": False,
            "primary_eligible": False,
            "primary_exclusion_reasons": ("unavailable",),
        },
    ),
)
def test_m05_basket_rejects_unauthorized_primary(
    changes: dict[str, object],
) -> None:
    result = _recommend_two_fresh()
    evaluated = {
        candidate.offer_id: candidate
        for candidate in result.evaluated_candidates
    }
    forged_candidate = replace(evaluated["bad"], **changes)
    forged_recommended = (
        SingleItemRecommendationEngine._recommended_item(
            forged_candidate,
            baseline_comparison=None,
            variant_reasons=result.variant_resolution.reason_codes,
        )
    )
    forged = replace(
        result,
        evaluated_candidates=tuple(
            forged_candidate if candidate.offer_id == "bad" else candidate
            for candidate in result.evaluated_candidates
        ),
        recommended=forged_recommended,
    )

    with pytest.raises(
        BasketValidationError,
        match="primary selection authorization",
    ):
        _basket(forged)


def test_m05_basket_replays_required_variant_authorization() -> None:
    query = "свежие огурцы"
    result = _recommend(
        (
            _offer("fresh", "Огурцы свежие 500 г", query=query, price="50"),
            _offer(
                "pickled",
                "Огурцы маринованные 500 г",
                query=query,
                price="1",
            ),
        ),
        query=query,
    )
    evaluated = {
        candidate.offer_id: candidate
        for candidate in result.evaluated_candidates
    }
    resolution = result.variant_resolution
    assert resolution is not None
    pickled_group = next(
        assignment.group_id
        for assignment in resolution.candidate_assignments
        if assignment.offer_id == "pickled"
    )
    forged_resolution = replace(
        resolution,
        status=VariantResolutionStatus.RESOLVED,
        selected_group_id=pickled_group,
        reason_codes=("typed_user_variant_decision_applied",),
        clarification=None,
    )
    forged_recommended = (
        SingleItemRecommendationEngine._recommended_item(
            evaluated["pickled"],
            baseline_comparison=None,
            variant_reasons=forged_resolution.reason_codes,
        )
    )
    forged = replace(
        result,
        recommended=forged_recommended,
        variant_resolution=forged_resolution,
        variant_selection_reason_codes=forged_resolution.reason_codes,
    )

    with pytest.raises(
        BasketValidationError,
        match="primary selection authorization",
    ):
        _basket(forged)


def test_m06_unavailable_substitution_is_not_exported() -> None:
    query = "свежие огурцы"
    result = _recommend(
        (
            _offer(
                "primary",
                "Огурцы свежие 500 г",
                query=query,
                price="50",
            ),
            _offer(
                "sub",
                "Огурцы тепличные свежие 500 г",
                query=query,
                price="60",
            ),
        ),
        query=query,
        classifications={
            "primary": CandidateClassification.EXACT_MATCH,
            "sub": CandidateClassification.ACCEPTABLE_SUBSTITUTE,
        },
    )
    candidates = {
        candidate.offer_id: candidate
        for candidate in result.evaluated_candidates
    }
    unavailable = replace(
        candidates["sub"],
        available=False,
        primary_eligible=False,
        primary_exclusion_reasons=("unavailable",),
    )
    substitution = SingleItemRecommendationEngine._optional_substitution(
        unavailable,
        recommended=candidates["primary"],
        assumption=result.quantity_assumption,
    )
    forged = replace(
        result,
        evaluated_candidates=tuple(
            unavailable if candidate.offer_id == "sub" else candidate
            for candidate in result.evaluated_candidates
        ),
        economically_useful_substitutions=(substitution,),
        other_acceptable_substitutions=(substitution,),
    )

    basket = _basket(forged)
    selected = basket.selected_lines[0]
    assert selected.economically_useful_substitutions == ()
    assert selected.other_acceptable_substitution_count == 0


@pytest.mark.parametrize(
    "displayed",
    (
        "маринованные огурцы",
        "не свежие огурцы",
        "помидоры",
    ),
)
def test_m07_basket_line_text_is_bound_to_item_intent(
    displayed: str,
) -> None:
    result = _recommend(
        (
            _offer(
                "fresh",
                "Огурцы свежие 500 г",
                query="свежие огурцы",
            ),
        ),
        query="свежие огурцы",
    )

    with pytest.raises(BasketValidationError, match="item intent"):
        BasketRecommendationEngine().build(
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            created_at=CREATED_AT,
            lines=(
                BasketLineInput(
                    line_id="line",
                    original_text=displayed,
                    requested_packages=1,
                    item_result=result,
                    processing_key="line",
                ),
            ),
        )


def _long_cucumber_title(length: int) -> str:
    prefix = "Огурцы свежие "
    suffix = " 500 г"
    body_length = length - len(prefix) - len(suffix)
    assert body_length >= 1
    value = prefix + ("1" * body_length) + suffix
    assert len(value) == length
    return value


@pytest.mark.parametrize("length", (320, 321, 500, 999, 1000))
def test_m08_full_title_has_bounded_deterministic_pwa_projection(
    length: int,
) -> None:
    name = _long_cucumber_title(length)
    result = _recommend(
        (_offer("long", name, query="огурцы", price="50"),),
        query="огурцы",
    )
    basket = _basket(result)

    assert basket.selected_lines[0].name == name
    first = PwaBasketPlanExporter().export(basket)
    second = PwaBasketPlanExporter().export(basket)

    assert first == second
    assert len(first["items"][0]["name"]) <= 320
    if length <= 320:
        assert first["items"][0]["name"] == name
    else:
        assert first["items"][0]["name"] != name
    validate_pwa_plan_v11(first)


def test_m08_short_title_is_not_changed() -> None:
    result = _recommend(
        (
            _offer(
                "short",
                "Огурцы свежие 500 г",
                query="огурцы",
                price="50",
            ),
        ),
        query="огурцы",
    )
    plan = PwaBasketPlanExporter().export(_basket(result))

    assert plan["items"][0]["name"] == "Огурцы свежие 500 г"
    assert Decimal(plan["items"][0]["packagePriceRub"]) == Decimal("50")


def test_m08_nfkc_expansion_is_display_only() -> None:
    result = _recommend(
        (
            _offer(
                "short",
                "Огурцы свежие 500 г",
                query="огурцы",
                price="50",
            ),
        ),
        query="огурцы",
    )
    basket = _basket(result)
    raw_name = "Огурцы свежие " + ("\ufdfa" * 10) + " 500 г"
    projected_basket = replace(
        basket,
        selected_lines=(
            replace(basket.selected_lines[0], name=raw_name),
        ),
    )

    plan = PwaBasketPlanExporter().export(projected_basket)

    assert projected_basket.selected_lines[0].name == raw_name
    assert plan["items"][0]["name"] == unicodedata.normalize(
        "NFKC",
        raw_name,
    )
    assert plan["items"][0]["name"] != raw_name
    validate_pwa_plan_v11(plan)
