from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any

import pytest

from kuper_browser_catalog.semantic_trace import (
    SemanticDecisionTrace,
    TraceValidationError,
    semantic_trace_schema,
)
from tests.test_semantic_decision_trace_v039 import (
    _resolved_trace,
    _unknown_trace,
)
from tests.test_semantic_trace_artifacts_v039 import _milk_trace


def _ranking_entry(
    payload: dict[str, Any],
    offer_id: str,
) -> dict[str, Any]:
    candidate = next(
        item
        for item in payload["candidates"]
        if item["offerId"] == offer_id
    )
    provider_match = next(
        item
        for item in payload["providerDecision"]["matches"]
        if item["offerId"] == offer_id
    )
    exact_unit_price = (
        Decimal(candidate["packagePriceRub"])
        / Decimal(candidate["normalizedQuantity"])
    )
    return {
        "offerId": offer_id,
        "comparableRank": 0,
        "unitPriceMissingRank": 0,
        "unitPriceRub": format(exact_unit_price, "f"),
        "packagePriceRub": candidate["packagePriceRub"],
        "semanticScore": provider_match["semanticScore"],
    }


def _inferred_winner_flip_payload() -> dict[str, Any]:
    payload = _resolved_trace().to_dict()
    payload["quantityContext"] = {
        "kind": "inferred_typical_pack",
        "referenceQuantity": "0.6",
        "referenceUnit": "kilogram",
        "comparableMinimum": "0.6",
        "comparableMaximum": "0.6",
        "comparableUnit": "kilogram",
    }
    payload["primaryEligibleOfferIds"] = ["fresh-2"]
    fresh_two = next(
        item
        for item in payload["rankingPools"][0]["entries"]
        if item["offerId"] == "fresh-2"
    )
    payload["rankingPools"][0]["entries"] = [fresh_two]
    payload["winnerOfferId"] = "fresh-2"
    return payload


def _unknown_family_automatic_resolution_payload() -> dict[str, Any]:
    payload = _resolved_trace().to_dict()
    offer_ids = sorted(
        item["offerId"] for item in payload["candidates"]
    )
    selected_offer_id, rejected_offer_id = offer_ids
    selected_group_id = "app-group-one"
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [selected_offer_id]},
        {"memberOfferIds": [rejected_offer_id]},
    ]
    for observation in payload["meaningObservations"]:
        observation.update(
            {
                "family": "other",
                "variantCode": "unknown",
                "criticalMeaningStatus": "not_applicable",
            }
        )
    payload["variantGroups"] = [
        {
            "groupId": selected_group_id,
            "memberOfferIds": [selected_offer_id],
            "variantCode": "unknown",
            "criticalMeaningStatus": "not_applicable",
            "semanticUsable": True,
            "rejectionCodes": [],
        },
        {
            "groupId": "app-group-two",
            "memberOfferIds": [rejected_offer_id],
            "variantCode": "unknown",
            "criticalMeaningStatus": "not_applicable",
            "semanticUsable": True,
            "rejectionCodes": [],
        },
    ]
    payload["variantStatus"] = "resolved"
    payload["selectedGroupId"] = selected_group_id
    payload["variantReasonCodes"] = ["single_suitable_group_selected"]
    payload["semanticEligibleOfferIds"] = [selected_offer_id]
    payload["primaryEligibleOfferIds"] = [selected_offer_id]
    payload["substitutionEligibleOfferIds"] = []
    payload["rejectedCandidates"] = [
        {
            "offerId": rejected_offer_id,
            "reasonCodes": ["variant_group_not_selected"],
        }
    ]
    payload["rankingPools"] = [
        {
            "stage": "primary",
            "entries": [
                _ranking_entry(payload, selected_offer_id),
            ],
        }
    ]
    payload["winnerOfferId"] = selected_offer_id
    payload["unresolvedReason"] = None
    return payload


def _exact_match_substitution_payload() -> dict[str, Any]:
    trace, _recommendation = _milk_trace()
    payload = trace.to_dict()
    exact_alternative_id = "2103"
    old_substitution_id = "2102"
    assert next(
        item
        for item in payload["providerDecision"]["matches"]
        if item["offerId"] == exact_alternative_id
    )["classification"] == "exact_match"
    payload["semanticEligibleOfferIds"] = [
        payload["winnerOfferId"],
        exact_alternative_id,
    ]
    payload["substitutionEligibleOfferIds"] = [exact_alternative_id]
    payload["rejectedCandidates"] = [
        {
            "offerId": old_substitution_id,
            "reasonCodes": ["variant_group_not_selected"],
        }
    ]
    substitution_pool = next(
        pool
        for pool in payload["rankingPools"]
        if pool["stage"] == "substitution"
    )
    substitution_pool["entries"] = [
        _ranking_entry(payload, exact_alternative_id)
    ]
    return payload


def test_inferred_quantity_context_is_reconstructed_before_replay() -> None:
    payload = _inferred_winner_flip_payload()

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "quantity_context_replay_invalid" in raised.value.issue_codes


def test_unknown_family_two_groups_without_answer_cannot_resolve() -> None:
    payload = _unknown_family_automatic_resolution_payload()

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_status_invalid" in raised.value.issue_codes


def test_exact_match_cannot_be_relabelled_as_substitution() -> None:
    payload = _exact_match_substitution_payload()

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "substitution_policy_invalid" in raised.value.issue_codes


def test_terminal_unresolved_reason_is_reconstructed() -> None:
    payload = _unknown_trace().to_dict()
    payload["unresolvedReason"] = "no_suitable_product"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "unresolved_reason_invalid" in raised.value.issue_codes


def test_allowlisted_variant_reason_must_match_actual_outcome() -> None:
    trace, _recommendation = _milk_trace()
    payload = trace.to_dict()
    payload["variantReasonCodes"].append(
        "ordinary_milk_unavailable_ultra_fallback"
    )

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_reason_outcome_invalid" in raised.value.issue_codes


def test_schema_declares_upper_bounds_for_all_persisted_collections() -> None:
    schema = semantic_trace_schema()
    root = schema["properties"]

    assert root["candidates"]["maxItems"] == 24
    assert root["providerDecision"]["properties"]["matches"][
        "maxItems"
    ] == 24
    assert root["providerDecision"]["properties"]["groups"][
        "maxItems"
    ] == 24
    assert root["meaningObservations"]["maxItems"] == 24
    assert root["variantGroups"]["maxItems"] == 24
    assert root["semanticEligibleOfferIds"]["maxItems"] == 24
    assert root["primaryEligibleOfferIds"]["maxItems"] == 24
    assert root["substitutionEligibleOfferIds"]["maxItems"] == 5
    assert root["rejectedCandidates"]["maxItems"] == 24
    assert root["rankingPools"]["maxItems"] == 2
    assert root["rankingPools"]["items"]["properties"]["entries"][
        "maxItems"
    ] == 24


def test_runtime_rejects_oversized_collection_before_bijection_work() -> None:
    payload = _resolved_trace().to_dict()
    payload["candidates"] = [
        *payload["candidates"],
        *(
            deepcopy(payload["candidates"][0])
            for _index in range(23)
        ),
    ]
    assert len(payload["candidates"]) == 25

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert raised.value.issue_codes == ("collection_size_invalid",)
