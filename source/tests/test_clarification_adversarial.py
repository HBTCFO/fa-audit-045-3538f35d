from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_errors import MatcherValidationError
from kuper_browser_catalog.matcher_models import MatcherCandidate
from kuper_browser_catalog.matcher_models import MilkFatSubstitute
from kuper_browser_catalog.matcher_schemas import combined_matcher_schema
from kuper_browser_catalog.matcher_validation import MatcherOutputValidator
from kuper_browser_catalog.offline_milk_fixture import (
    GENERIC_QUERY,
    RETAILER_NAME,
    RETAILER_SLUG,
    matcher_payload,
    normalized_generic_offers,
)
from kuper_browser_catalog.recommendation_validation import (
    RecommendationValidationError,
)
from kuper_browser_catalog.variant_validation import VariantOutputValidator


QUERY = "кофе"


def _candidate(offer_id: str, name: str) -> MatcherCandidate:
    return MatcherCandidate(
        offer_id=offer_id,
        name=name,
        volume_raw=None,
        volume_from_name_raw=None,
        brand_candidate=None,
        candidate_signals=CandidateSignalExtractor().extract(name),
    )


CANDIDATES = (
    _candidate("coffee-instant", "Кофе растворимый"),
    _candidate("coffee-ground", "Кофе молотый"),
    _candidate("coffee-beans", "Кофе в зёрнах"),
)
EXPECTED_IDS = tuple(candidate.offer_id for candidate in CANDIDATES)


def _group(label: str, *offer_ids: str) -> dict[str, Any]:
    return {
        "label": label,
        "memberOfferIds": list(offer_ids),
        "differences": [],
    }


def _option(
    label: str,
    *offer_ids: str,
    choose_best: bool = False,
) -> dict[str, Any]:
    return {
        "label": label,
        "memberOfferIds": list(offer_ids),
        "chooseBestValue": choose_best,
    }


def _clarification() -> dict[str, Any]:
    return {
        "question": "Какой кофе вам нужен?",
        "options": [
            _option("Растворимый", "coffee-instant"),
            _option("Молотый", "coffee-ground"),
            _option("В зёрнах", "coffee-beans"),
            _option(
                "Неважно — выберите выгоднее",
                choose_best=True,
            ),
        ],
    }


def _variant_proposal(
    *,
    status: str = "clarification_required",
    selected_offer_id: str | None = None,
    clarification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "productFamily": "кофе",
        "groups": [
            _group("Растворимый кофе", "coffee-instant"),
            _group("Молотый кофе", "coffee-ground"),
            _group("Кофе в зёрнах", "coffee-beans"),
        ],
        "selectedOfferId": selected_offer_id,
        "status": status,
        "confidence": 0.6,
        "reasonCodes": ["coffee_form_is_ambiguous"],
        "clarification": (
            _clarification()
            if clarification is None
            and status == "clarification_required"
            else clarification
        ),
    }


def _match(offer_id: str) -> dict[str, Any]:
    return {
        "offerId": offer_id,
        "classification": "exact_match",
        "semanticScore": 80,
        "confidence": 0.8,
        "materialDifferences": [],
        "consumerWarnings": [],
        "matchedAttributes": ["кофе"],
        "differingAttributes": [],
        "substitutionChanges": [],
        "shortReason": "Относится к кофе.",
    }


def _combined_payload(
    *,
    intent_needs_clarification: bool = True,
    intent_question: str | None = "Какой кофе вам нужен?",
    proposal: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "shoppingIntent": {
            "originalQuery": QUERY,
            "productType": "кофе",
            "explicitAttributes": [],
            "preferences": [],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.6,
            "clarificationNeeded": intent_needs_clarification,
            "clarificationQuestion": intent_question,
        },
        "matches": [_match(offer_id) for offer_id in EXPECTED_IDS],
        "variantProposal": proposal or _variant_proposal(),
    }


def _validate_combined(payload: dict[str, Any]):
    return MatcherOutputValidator().validate_combined_with_variant(
        json.dumps(payload, ensure_ascii=False),
        original_query=QUERY,
        candidates=CANDIDATES,
    )


def _validate_proposal(payload: dict[str, Any]):
    return VariantOutputValidator().validate(
        payload,
        expected_offer_ids=EXPECTED_IDS,
    )


def _assert_proposal_error(
    payload: dict[str, Any],
    expected_fragment: str,
) -> None:
    with pytest.raises(MatcherValidationError) as error:
        _validate_proposal(payload)
    assert expected_fragment in str(error.value)


def test_questions_match_after_safe_unicode_case_and_space_normalization() -> None:
    payload = _combined_payload(
        intent_question="  КАКОЙ\u00a0кофе   вам нужен?  ",
    )

    intent, _, proposal = _validate_combined(payload)

    assert intent.clarification_needed is True
    assert proposal.clarification is not None


@pytest.mark.parametrize("status", ["resolved", "no_suitable_group"])
def test_intent_cannot_request_clarification_for_other_status(
    status: str,
) -> None:
    payload = _combined_payload(
        proposal=_variant_proposal(
            status=status,
            selected_offer_id=(
                "coffee-ground" if status == "resolved" else None
            ),
            clarification=None,
        ),
    )

    with pytest.raises(MatcherValidationError, match="correspond exactly"):
        _validate_combined(payload)


def test_clarification_proposal_requires_matching_intent_flag() -> None:
    payload = _combined_payload(
        intent_needs_clarification=False,
        intent_question=None,
    )

    with pytest.raises(MatcherValidationError, match="correspond exactly"):
        _validate_combined(payload)


@pytest.mark.parametrize("status", ["resolved", "no_suitable_group"])
def test_non_clarification_status_requires_null_clarification(
    status: str,
) -> None:
    proposal = _variant_proposal(
        status=status,
        selected_offer_id=(
            "coffee-ground" if status == "resolved" else None
        ),
        clarification=_clarification(),
    )

    _assert_proposal_error(
        proposal,
        "clarification must be null unless clarification is required",
    )


def test_questions_must_match_beyond_safe_normalization() -> None:
    payload = _combined_payload(
        intent_question="Какой вид кофе выбрать?",
    )

    with pytest.raises(MatcherValidationError, match="must match"):
        _validate_combined(payload)


def test_intent_question_rejects_technical_language_before_cross_check() -> None:
    payload = _combined_payload(
        intent_question="Какой offerId выбрать?",
    )

    with pytest.raises(
        MatcherValidationError,
        match="clarificationQuestion contains technical language",
    ):
        _validate_combined(payload)


def test_option_labels_are_unique_ignoring_case_and_all_spaces() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[1]["label"] = "  Р А С Т В О Р И М Ы Й  "

    _assert_proposal_error(
        proposal,
        "labels must be unique regardless of case and spaces",
    )


def test_ordinary_options_cannot_overlap_one_semantic_group() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[1]["memberOfferIds"] = ["coffee-instant", "coffee-ground"]

    _assert_proposal_error(
        proposal,
        "ordinary options must not overlap semantic groups",
    )


def test_ordinary_options_cannot_omit_a_semantic_group() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    del options[2]

    _assert_proposal_error(
        proposal,
        "ordinary options must cover every semantic group",
    )


def test_ordinary_option_cannot_split_a_semantic_group() -> None:
    proposal = _variant_proposal()
    proposal["groups"] = [
        _group(
            "Кофе для заваривания",
            "coffee-ground",
            "coffee-beans",
        ),
        _group("Растворимый кофе", "coffee-instant"),
    ]
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    clarification["options"] = [
        _option("Молотый", "coffee-ground"),
        _option("В зёрнах", "coffee-beans"),
        _option("Растворимый", "coffee-instant"),
    ]

    _assert_proposal_error(
        proposal,
        "must contain complete semantic groups",
    )


def test_empty_members_are_allowed_only_for_choose_best_action() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[0]["memberOfferIds"] = []

    _assert_proposal_error(proposal, "must not be empty")


def test_choose_best_action_cannot_contain_candidate_members() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[-1]["memberOfferIds"] = ["coffee-ground"]

    _assert_proposal_error(
        proposal,
        "must be empty for chooseBestValue",
    )


def test_choose_best_action_may_appear_only_once() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options.append(
        _option("Выбери выгоднее", choose_best=True)
    )

    _assert_proposal_error(
        proposal,
        "at most one chooseBestValue option",
    )


def test_empty_choose_best_action_must_have_plain_value_label() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[-1]["label"] = "Неважно"

    _assert_proposal_error(
        proposal,
        "must clearly say «выберите выгоднее»",
    )


@pytest.mark.parametrize(
    "technical_text",
    [
        "resolver",
        "confidence",
        "groupId",
        "offerId",
        "classification",
        "fallback",
    ],
)
def test_technical_terms_are_forbidden_in_user_question(
    technical_text: str,
) -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    clarification["question"] = f"Выберите {technical_text}?"

    _assert_proposal_error(
        proposal,
        "question contains technical language",
    )


@pytest.mark.parametrize(
    "technical_text",
    [
        "resolver",
        "confidence",
        "groupId",
        "offerId",
        "classification",
        "fallback",
    ],
)
def test_technical_terms_are_forbidden_in_answer_labels(
    technical_text: str,
) -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[0]["label"] = f"Растворимый {technical_text}"

    _assert_proposal_error(
        proposal,
        "label contains technical language",
    )


def test_schema_encodes_null_and_empty_member_clarification_rules() -> None:
    schema = combined_matcher_schema(QUERY, CANDIDATES)
    intent_schema = schema["properties"]["shoppingIntent"]
    variant_schema = schema["properties"]["variantProposal"]
    option_schema = (
        variant_schema["properties"]["clarification"]["anyOf"][0]
        ["properties"]["options"]["items"]
    )

    assert intent_schema["allOf"][0]["else"]["properties"][
        "clarificationQuestion"
    ] == {"type": "null"}
    assert option_schema["allOf"][0]["then"]["properties"][
        "memberOfferIds"
    ] == {"maxItems": 0}
    assert variant_schema["allOf"][0]["else"]["properties"][
        "clarification"
    ] == {"type": "null"}
    assert variant_schema["allOf"][0]["then"]["properties"][
        "groups"
    ] == {"minItems": 2}


def test_clarification_requires_multiple_semantic_groups() -> None:
    proposal = _variant_proposal()
    proposal["groups"] = [
        _group("Кофе", *EXPECTED_IDS),
    ]
    proposal["clarification"] = {
        "question": "Какой кофе вам нужен?",
        "options": [
            _option("Кофе", *EXPECTED_IDS),
            _option(
                "Неважно — выберите выгоднее",
                choose_best=True,
            ),
        ],
    }

    _assert_proposal_error(
        proposal,
        "requires at least two semantic groups",
    )


def test_each_ordinary_answer_represents_one_semantic_group() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    clarification["options"] = [
        _option(
            "Растворимый или молотый",
            "coffee-instant",
            "coffee-ground",
        ),
        _option("В зёрнах", "coffee-beans"),
        _option(
            "Неважно — выберите выгоднее",
            choose_best=True,
        ),
    ]

    _assert_proposal_error(
        proposal,
        "must represent exactly one semantic group",
    )


def test_invisible_format_character_cannot_hide_technical_term() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    clarification["question"] = "Какой offer\u200bId выбрать?"

    with pytest.raises(MatcherValidationError) as captured:
        _validate_proposal(proposal)

    message = str(captured.value)
    assert "invisible formatting characters" in message
    assert "technical language" in message


def test_invisible_format_character_cannot_hide_duplicate_label() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[1]["label"] = "Раствори\u200bмый"

    with pytest.raises(MatcherValidationError) as captured:
        _validate_proposal(proposal)

    message = str(captured.value)
    assert "invisible formatting characters" in message
    assert "labels must be unique" in message


def test_recommendation_entrypoint_rechecks_clarification_symmetry() -> None:
    offers = normalized_generic_offers()
    payload = matcher_payload(offers, query=GENERIC_QUERY)
    payload["shoppingIntent"]["clarificationNeeded"] = True
    payload["shoppingIntent"]["clarificationQuestion"] = (
        "Какое молоко вам нужно?"
    )

    with pytest.raises(
        RecommendationValidationError,
        match="clarificationNeeded must correspond exactly",
    ):
        SingleItemRecommendationEngine().recommend(
            normalized_products=offers,
            matcher_payload=payload,
            retailer_name=RETAILER_NAME,
            retailer_slug=RETAILER_SLUG,
        )


def test_validation_does_not_mutate_adversarial_payload() -> None:
    proposal = _variant_proposal()
    clarification = proposal["clarification"]
    assert isinstance(clarification, dict)
    options = clarification["options"]
    assert isinstance(options, list)
    options[1]["memberOfferIds"] = ["coffee-instant", "coffee-ground"]
    original = copy.deepcopy(proposal)

    with pytest.raises(MatcherValidationError):
        _validate_proposal(proposal)

    assert proposal == original


def test_missing_ai_disclosure_does_not_hide_verified_szmzh_signal() -> None:
    candidate = _candidate(
        "milk-szmzh",
        "Молоко 2,5% СЗМЖ 1 л",
    )
    payload = _match(candidate.offer_id)
    payload["classification"] = "acceptable_substitute"
    payload["materialDifferences"] = []
    payload["consumerWarnings"] = []

    (validated,) = MatcherOutputValidator().validate_matches(
        [payload],
        candidates=(candidate,),
    )

    assert (
        validated.candidate_signals.milk_fat_substitute
        == MilkFatSubstitute.CONTAINS
    )
    assert validated.material_differences == ()
    assert validated.consumer_warnings == ()
