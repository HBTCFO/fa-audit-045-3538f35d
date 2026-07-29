from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from kuper_browser_catalog.basket_pipeline import _matcher_run_payload
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.clarification_models import UserVariantDecision
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_variant_fixtures import (
    RETAILER_NAME,
    RETAILER_SLUG,
    SyntheticSemanticDecisionProvider,
    SyntheticVariantFixture,
    SyntheticVariantItem,
)
from kuper_browser_catalog.product_variant_resolver import _group_id
from kuper_browser_catalog.semantic_trace import (
    SemanticDecisionTrace,
    TraceMeaningObservation,
    TraceValidationError,
    build_semantic_decision_trace,
)
from kuper_browser_catalog.variant_models import VariantResolutionStatus
from tests.test_semantic_decision_trace_v039 import (
    _resolved_trace,
    _unknown_trace,
)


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
    return {
        "offerId": offer_id,
        "comparableRank": 0,
        "unitPriceMissingRank": 0,
        "unitPriceRub": format(
            Decimal(candidate["packagePriceRub"])
            / Decimal(candidate["normalizedQuantity"]),
            "f",
        ),
        "packagePriceRub": candidate["packagePriceRub"],
        "semanticScore": provider_match["semanticScore"],
    }


def _ordered_primary_entries(
    payload: dict[str, Any],
    offer_ids: list[str],
) -> list[dict[str, Any]]:
    entries = [_ranking_entry(payload, offer_id) for offer_id in offer_ids]
    return sorted(
        entries,
        key=lambda item: (
            Decimal(item["unitPriceRub"]),
            Decimal(item["packagePriceRub"]),
            -Decimal(item["semanticScore"]),
            item["offerId"],
        ),
    )


def _finish_payload(
    payload: dict[str, Any],
    *,
    status: VariantResolutionStatus,
    selected_group_id: str | None,
    reason: str,
) -> dict[str, Any]:
    groups = payload["variantGroups"]
    selected_ids: list[str] = []
    if selected_group_id is not None:
        selected_ids = next(
            list(group["memberOfferIds"])
            for group in groups
            if group["groupId"] == selected_group_id
        )
    primary_ids = [
        offer_id
        for offer_id in selected_ids
        if next(
            match
            for match in payload["providerDecision"]["matches"]
            if match["offerId"] == offer_id
        )["classification"]
        == CandidateClassification.EXACT_MATCH.value
    ]
    payload["variantStatus"] = status.value
    payload["selectedGroupId"] = selected_group_id
    payload["variantReasonCodes"] = [reason]
    payload["semanticEligibleOfferIds"] = selected_ids
    payload["primaryEligibleOfferIds"] = primary_ids
    payload["substitutionEligibleOfferIds"] = []
    payload["rejectedCandidates"] = []
    for group in groups:
        for offer_id in group["memberOfferIds"]:
            if offer_id in selected_ids:
                continue
            rejection_codes = list(group["rejectionCodes"])
            if not rejection_codes:
                rejection_codes = [
                    (
                        "clarification_required"
                        if status
                        == VariantResolutionStatus.CLARIFICATION_REQUIRED
                        else "variant_group_not_selected"
                    )
                ]
            payload["rejectedCandidates"].append(
                {
                    "offerId": offer_id,
                    "reasonCodes": rejection_codes,
                }
            )
    if selected_group_id is not None:
        entries = _ordered_primary_entries(payload, primary_ids)
        assert entries
        payload["rankingPools"] = [
            {"stage": "primary", "entries": entries}
        ]
        payload["winnerOfferId"] = entries[0]["offerId"]
        payload["completionStage"] = "ranked"
        payload["unresolvedReason"] = None
    else:
        payload["rankingPools"] = []
        payload["winnerOfferId"] = None
        if status == VariantResolutionStatus.CLARIFICATION_REQUIRED:
            payload["completionStage"] = "awaiting_clarification"
            payload["unresolvedReason"] = "clarification_required"
        else:
            payload["completionStage"] = "terminal_unresolved"
            payload["unresolvedReason"] = (
                "critical_variant_meaning_unresolved"
                if reason == "critical_variant_meaning_unresolved"
                else "no_suitable_product"
            )
    return payload


def _derived_quantity_payload() -> dict[str, Any]:
    payload = _resolved_trace().to_dict()
    payload["quantityContext"] = {
        "kind": "inferred_typical_pack",
        "referenceQuantity": "0.55",
        "referenceUnit": "kilogram",
        "comparableMinimum": "0.4125",
        "comparableMaximum": "0.6875",
        "comparableUnit": "kilogram",
    }
    return payload


def _known_cucumber_payload(
    *,
    names_by_id: dict[str, str],
    provider_status: VariantResolutionStatus,
    outcome_status: VariantResolutionStatus,
    reason: str,
    selected_variant: str | None = None,
    requested_variant: str | None = None,
    allowed_variant: str | None = None,
) -> dict[str, Any]:
    payload = _resolved_trace().to_dict()
    candidate_by_id = {
        item["offerId"]: item for item in payload["candidates"]
    }
    assert set(candidate_by_id) == set(names_by_id)
    for offer_id, name in names_by_id.items():
        candidate_by_id[offer_id]["name"] = name
    observations = [
        TraceMeaningObservation.from_app_policy(
            family="огурцы",
            offer_id=offer_id,
            name=names_by_id[offer_id],
        )
        for offer_id in sorted(names_by_id)
    ]
    payload["meaningObservations"] = [
        observation.to_dict() for observation in observations
    ]
    members_by_variant: dict[str, list[str]] = {}
    for observation in observations:
        members_by_variant.setdefault(
            observation.variant_code,
            [],
        ).append(observation.offer_id)
    group_by_variant: dict[str, str] = {}
    payload["variantGroups"] = []
    payload["providerDecision"]["groups"] = []
    for variant_code, member_ids in sorted(members_by_variant.items()):
        group_id = _group_id("огурцы", member_ids)
        group_by_variant[variant_code] = group_id
        critical_status = next(
            observation.critical_meaning_status.value
            for observation in observations
            if observation.variant_code == variant_code
        )
        rejection_codes = (
            ["critical_variant_meaning_unresolved"]
            if critical_status == "unresolved_critical"
            else []
        )
        payload["providerDecision"]["groups"].append(
            {"memberOfferIds": sorted(member_ids)}
        )
        payload["variantGroups"].append(
            {
                "groupId": group_id,
                "memberOfferIds": sorted(member_ids),
                "variantCode": variant_code,
                "criticalMeaningStatus": critical_status,
                "semanticUsable": not rejection_codes,
                "rejectionCodes": rejection_codes,
            }
        )
    payload["providerDecision"]["status"] = provider_status.value
    payload["decisionContext"]["requestedVariantCode"] = requested_variant
    payload["decisionContext"]["allowedGroupIds"] = (
        [group_by_variant[allowed_variant]]
        if allowed_variant is not None
        else []
    )
    selected_group_id = (
        group_by_variant[selected_variant]
        if selected_variant is not None
        else None
    )
    return _finish_payload(
        payload,
        status=outcome_status,
        selected_group_id=selected_group_id,
        reason=reason,
    )


def _unknown_family_payload(
    *,
    provider_status: VariantResolutionStatus,
    provider_groups: tuple[tuple[str, ...], ...],
    classifications: dict[str, CandidateClassification],
    outcome_status: VariantResolutionStatus,
    reason: str,
    selected_group_index: int | None = None,
    typed_group_index: int | None = None,
) -> dict[str, Any]:
    payload = _resolved_trace().to_dict()
    catalog_ids = sorted(
        item["offerId"] for item in payload["candidates"]
    )
    assert sorted(
        offer_id for group in provider_groups for offer_id in group
    ) == catalog_ids
    for match in payload["providerDecision"]["matches"]:
        match["classification"] = classifications[match["offerId"]].value
    payload["providerDecision"]["status"] = provider_status.value
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": sorted(group)}
        for group in provider_groups
    ]
    payload["meaningObservations"] = [
        TraceMeaningObservation.from_app_policy(
            family="other",
            offer_id=candidate["offerId"],
            name=candidate["name"],
        ).to_dict()
        for candidate in payload["candidates"]
    ]
    app_groups = (
        (tuple(catalog_ids),)
        if provider_status == VariantResolutionStatus.NO_SUITABLE_GROUP
        else provider_groups
    )
    payload["variantGroups"] = []
    for index, member_ids in enumerate(app_groups):
        usable = any(
            classifications[offer_id]
            in {
                CandidateClassification.EXACT_MATCH,
                CandidateClassification.ACCEPTABLE_SUBSTITUTE,
            }
            for offer_id in member_ids
        )
        payload["variantGroups"].append(
            {
                "groupId": f"other-group-{index + 1}",
                "memberOfferIds": sorted(member_ids),
                "variantCode": "unknown",
                "criticalMeaningStatus": "not_applicable",
                "semanticUsable": usable,
                "rejectionCodes": (
                    [] if usable else ["classification_not_usable"]
                ),
            }
        )
    selected_group_id = (
        payload["variantGroups"][selected_group_index]["groupId"]
        if selected_group_index is not None
        else None
    )
    payload["decisionContext"]["allowedGroupIds"] = (
        [payload["variantGroups"][typed_group_index]["groupId"]]
        if typed_group_index is not None
        else []
    )
    return _finish_payload(
        payload,
        status=outcome_status,
        selected_group_id=selected_group_id,
        reason=reason,
    )


def _scoped_fish_trace() -> SemanticDecisionTrace:
    fixture = SyntheticVariantFixture(
        key="replay-matrix-scoped-fish",
        original_query="рыба охлаждённая",
        product_type="рыба",
        explicit_attributes=("охлаждённая",),
        items=(
            SyntheticVariantItem(
                offer_id="fish-chilled",
                name="Рыба охлаждённая филе 400 г",
                volume="400 г",
                price="90",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("рыба", "филе"),
            ),
            SyntheticVariantItem(
                offer_id="fish-frozen",
                name="Рыба замороженная филе 400 г",
                volume="400 г",
                price="70",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=94,
                matched_attributes=("рыба", "филе"),
            ),
        ),
        variant_proposal={
            "productFamily": "рыба",
            "groups": [
                {
                    "label": "Synthetic chilled fillet",
                    "memberOfferIds": ["fish-chilled"],
                    "differences": [],
                },
                {
                    "label": "Synthetic frozen fillet",
                    "memberOfferIds": ["fish-frozen"],
                    "differences": [],
                },
            ],
            "selectedOfferId": "fish-chilled",
            "status": "resolved",
            "confidence": 0.9,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    offers = fixture.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(fixture)
    ).analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    initial = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    assert initial.variant_resolution is not None
    allowed = tuple(
        group.group_id for group in initial.variant_resolution.groups
    )
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=allowed,
            choose_best=True,
        ),
    )
    return build_semantic_decision_trace(
        trace_id="trace-replay-matrix-scoped-fish-v0311",
        fixture_id="fixture-replay-matrix-scoped-fish-v0311",
        line_id="line-replay-matrix-scoped-fish-v0311",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )


@pytest.mark.parametrize(
    ("replacement", "case"),
    (
        (
            {
                "kind": "inferred_typical_pack",
                "referenceQuantity": "0.6",
                "referenceUnit": "kilogram",
                "comparableMinimum": "0.45",
                "comparableMaximum": "0.75",
                "comparableUnit": "kilogram",
            },
            "wrong_median",
        ),
        (
            {
                "kind": "inferred_typical_pack",
                "referenceQuantity": "0.55",
                "referenceUnit": "liter",
                "comparableMinimum": "0.4125",
                "comparableMaximum": "0.6875",
                "comparableUnit": "liter",
            },
            "wrong_reference_unit",
        ),
        (
            {
                "kind": "inferred_typical_pack",
                "referenceQuantity": "0.55",
                "referenceUnit": "kilogram",
                "comparableMinimum": "0.4",
                "comparableMaximum": "0.7",
                "comparableUnit": "kilogram",
            },
            "wrong_range",
        ),
        (
            {
                "kind": "inferred_typical_pack",
                "referenceQuantity": "0.55",
                "referenceUnit": "kilogram",
                "comparableMinimum": "0.44",
                "comparableMaximum": "0.66",
                "comparableUnit": "kilogram",
            },
            "wrong_tolerance",
        ),
        (
            {
                "kind": "unavailable",
                "referenceQuantity": None,
                "referenceUnit": None,
                "comparableMinimum": None,
                "comparableMaximum": None,
                "comparableUnit": None,
            },
            "forged_unavailable",
        ),
    ),
)
def test_f01_derived_quantity_context_is_exactly_reconstructed(
    replacement: dict[str, Any],
    case: str,
) -> None:
    valid = _derived_quantity_payload()
    assert SemanticDecisionTrace.from_dict(valid).quantity_context.kind.value == (
        "inferred_typical_pack"
    )
    valid["quantityContext"] = replacement

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(valid)

    assert "quantity_context_replay_invalid" in raised.value.issue_codes, case


def test_f01_explicit_quantity_is_bounded_trusted_input_fact() -> None:
    payload = _resolved_trace().to_dict()
    payload["quantityContext"] = {
        "kind": "explicit_requested_quantity",
        "referenceQuantity": "0.55",
        "referenceUnit": "kilogram",
        "comparableMinimum": "0.55",
        "comparableMaximum": "0.55",
        "comparableUnit": "kilogram",
    }
    trace = SemanticDecisionTrace.from_dict(payload)
    assert trace.quantity_context.reference_quantity == Decimal("0.55")

    payload["quantityContext"]["referenceQuantity"] = "1" * 129
    payload["quantityContext"]["comparableMinimum"] = "1" * 129
    payload["quantityContext"]["comparableMaximum"] = "1" * 129
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)
    assert raised.value.issue_codes == ("quantity_context_invalid",)


def test_f01_explicit_quantity_remains_bound_to_ranking_facts() -> None:
    payload = _resolved_trace().to_dict()
    payload["rankingPools"][0]["entries"][0]["comparableRank"] = 1

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_key_source_mismatch" in raised.value.issue_codes


@pytest.mark.parametrize(
    (
        "provider_groups",
        "classifications",
        "outcome_status",
        "reason",
        "selected_group_index",
        "typed_group_index",
    ),
    (
        (
            (("fresh-1",), ("fresh-2",)),
            {
                "fresh-1": CandidateClassification.IRRELEVANT,
                "fresh-2": CandidateClassification.IRRELEVANT,
            },
            VariantResolutionStatus.NO_SUITABLE_GROUP,
            "no_suitable_semantic_group",
            None,
            None,
        ),
        (
            (("fresh-1", "fresh-2"),),
            {
                "fresh-1": CandidateClassification.EXACT_MATCH,
                "fresh-2": CandidateClassification.EXACT_MATCH,
            },
            VariantResolutionStatus.RESOLVED,
            "single_suitable_group_selected",
            0,
            None,
        ),
        (
            (("fresh-1",), ("fresh-2",)),
            {
                "fresh-1": CandidateClassification.EXACT_MATCH,
                "fresh-2": CandidateClassification.EXACT_MATCH,
            },
            VariantResolutionStatus.CLARIFICATION_REQUIRED,
            "multiple_meanings_require_clarification",
            None,
            None,
        ),
        (
            (("fresh-1",), ("fresh-2",)),
            {
                "fresh-1": CandidateClassification.EXACT_MATCH,
                "fresh-2": CandidateClassification.EXACT_MATCH,
            },
            VariantResolutionStatus.RESOLVED,
            "typed_user_variant_decision_applied",
            0,
            0,
        ),
    ),
)
def test_f02_unknown_family_resolved_outcome_matrix(
    provider_groups: tuple[tuple[str, ...], ...],
    classifications: dict[str, CandidateClassification],
    outcome_status: VariantResolutionStatus,
    reason: str,
    selected_group_index: int | None,
    typed_group_index: int | None,
) -> None:
    payload = _unknown_family_payload(
        provider_status=VariantResolutionStatus.RESOLVED,
        provider_groups=provider_groups,
        classifications=classifications,
        outcome_status=outcome_status,
        reason=reason,
        selected_group_index=selected_group_index,
        typed_group_index=typed_group_index,
    )

    trace = SemanticDecisionTrace.from_dict(payload)

    assert trace.variant_status == outcome_status
    assert trace.variant_reason_codes == (reason,)


@pytest.mark.parametrize(
    ("reason", "provider_groups"),
    (
        (
            "provider_reported_no_suitable_group",
            (("fresh-1", "fresh-2"),),
        ),
        (
            "variant_proposal_unavailable",
            (("fresh-1",), ("fresh-2",)),
        ),
    ),
)
def test_f02_unknown_family_provider_no_suitable_is_fail_closed(
    reason: str,
    provider_groups: tuple[tuple[str, ...], ...],
) -> None:
    payload = _unknown_family_payload(
        provider_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        provider_groups=provider_groups,
        classifications={
            "fresh-1": CandidateClassification.EXACT_MATCH,
            "fresh-2": CandidateClassification.EXACT_MATCH,
        },
        outcome_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        reason=reason,
    )

    trace = SemanticDecisionTrace.from_dict(payload)

    assert trace.selected_group_id is None
    assert trace.semantic_eligible_offer_ids == ()
    assert trace.winner_offer_id is None


def test_f02_unknown_family_provider_clarification_is_fail_closed() -> None:
    payload = _unknown_family_payload(
        provider_status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
        provider_groups=(("fresh-1",), ("fresh-2",)),
        classifications={
            "fresh-1": CandidateClassification.EXACT_MATCH,
            "fresh-2": CandidateClassification.EXACT_MATCH,
        },
        outcome_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        reason="unknown_family_clarification_is_not_supported",
    )

    trace = SemanticDecisionTrace.from_dict(payload)

    assert trace.variant_status == VariantResolutionStatus.NO_SUITABLE_GROUP
    assert trace.selected_group_id is None
    assert trace.semantic_eligible_offer_ids == ()


@pytest.mark.parametrize(
    (
        "names_by_id",
        "provider_status",
        "outcome_status",
        "reason",
        "selected_variant",
        "requested_variant",
        "allowed_variant",
    ),
    (
        (
            {
                "fresh-1": "Огурцы свежие 500 г",
                "fresh-2": "Огурцы маринованные 600 г",
            },
            VariantResolutionStatus.RESOLVED,
            VariantResolutionStatus.RESOLVED,
            "explicit_variant_selected_by_application",
            "fresh",
            "fresh",
            None,
        ),
        (
            {
                "fresh-1": "Огурцы свежие 500 г",
                "fresh-2": "Огурцы маринованные 600 г",
            },
            VariantResolutionStatus.RESOLVED,
            VariantResolutionStatus.NO_SUITABLE_GROUP,
            "explicit_variant_not_found",
            None,
            "salted",
            None,
        ),
        (
            {
                "fresh-1": "Огурцы свежие 500 г",
                "fresh-2": "Огурцы маринованные 600 г",
            },
            VariantResolutionStatus.RESOLVED,
            VariantResolutionStatus.RESOLVED,
            "typed_user_variant_decision_applied",
            "pickled",
            None,
            "pickled",
        ),
        (
            {
                "fresh-1": "Огурцы свежие 500 г",
                "fresh-2": "Огурцы свежие 600 г",
            },
            VariantResolutionStatus.RESOLVED,
            VariantResolutionStatus.RESOLVED,
            "single_suitable_group_selected",
            "fresh",
            None,
            None,
        ),
        (
            {
                "fresh-1": "Огурцы свежие 500 г",
                "fresh-2": "Огурцы маринованные 600 г",
            },
            VariantResolutionStatus.RESOLVED,
            VariantResolutionStatus.CLARIFICATION_REQUIRED,
            "multiple_meanings_require_clarification",
            None,
            None,
            None,
        ),
        (
            {
                "fresh-1": "Огурцы свежие 500 г",
                "fresh-2": "Огурцы маринованные 600 г",
            },
            VariantResolutionStatus.NO_SUITABLE_GROUP,
            VariantResolutionStatus.NO_SUITABLE_GROUP,
            "provider_reported_no_suitable_group",
            None,
            None,
            None,
        ),
    ),
)
def test_f05_known_family_exact_reason_outcomes(
    names_by_id: dict[str, str],
    provider_status: VariantResolutionStatus,
    outcome_status: VariantResolutionStatus,
    reason: str,
    selected_variant: str | None,
    requested_variant: str | None,
    allowed_variant: str | None,
) -> None:
    payload = _known_cucumber_payload(
        names_by_id=names_by_id,
        provider_status=provider_status,
        outcome_status=outcome_status,
        reason=reason,
        selected_variant=selected_variant,
        requested_variant=requested_variant,
        allowed_variant=allowed_variant,
    )

    trace = SemanticDecisionTrace.from_dict(payload)

    assert trace.variant_status == outcome_status
    assert trace.variant_reason_codes == (reason,)


def test_f05_critical_reason_is_the_only_valid_critical_outcome() -> None:
    trace = SemanticDecisionTrace.from_dict(_unknown_trace().to_dict())

    assert trace.variant_reason_codes == (
        "critical_variant_meaning_unresolved",
    )
    assert trace.unresolved_reason == "critical_variant_meaning_unresolved"


def test_f05_scoped_fish_reason_is_reconstructed_exactly() -> None:
    trace = _scoped_fish_trace()
    reparsed = SemanticDecisionTrace.from_dict(trace.to_dict())

    assert reparsed.variant_reason_codes == (
        "scoped_fish_economic_choice_authorized",
    )
    assert reparsed.decision_context.choose_best is True


def test_f05_unknown_clarification_reason_is_reconstructed_exactly() -> None:
    payload = _unknown_family_payload(
        provider_status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
        provider_groups=(("fresh-1",), ("fresh-2",)),
        classifications={
            "fresh-1": CandidateClassification.EXACT_MATCH,
            "fresh-2": CandidateClassification.EXACT_MATCH,
        },
        outcome_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        reason="unknown_family_clarification_is_not_supported",
    )

    trace = SemanticDecisionTrace.from_dict(payload)

    assert trace.variant_reason_codes == (
        "unknown_family_clarification_is_not_supported",
    )


def test_f05_classification_unusable_unknown_group_keeps_no_suitable_reason() -> None:
    fixture = SyntheticVariantFixture(
        key="replay-matrix-critical-but-classification-unusable",
        original_query="огурцы",
        product_type="огурцы",
        explicit_attributes=(),
        items=(
            SyntheticVariantItem(
                offer_id="unknown-cucumber",
                name="Огурцы короткоплодные пупырчатые 500 г",
                volume="500 г",
                price="53",
                classification=CandidateClassification.IRRELEVANT,
                semantic_score=20,
                matched_attributes=(),
            ),
        ),
        variant_proposal={
            "productFamily": "огурцы",
            "groups": [
                {
                    "label": "Synthetic unknown cucumber",
                    "memberOfferIds": ["unknown-cucumber"],
                    "differences": [],
                },
            ],
            "selectedOfferId": None,
            "status": "resolved",
            "confidence": 0.9,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    offers = fixture.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(fixture)
    ).analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    assert recommendation.variant_resolution is not None
    assert recommendation.variant_resolution.reason_codes == (
        "no_suitable_semantic_group",
    )

    trace = build_semantic_decision_trace(
        trace_id="trace-replay-matrix-classification-unusable-v0311",
        fixture_id="fixture-replay-matrix-classification-unusable-v0311",
        line_id="line-replay-matrix-classification-unusable-v0311",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert trace.variant_reason_codes == ("no_suitable_semantic_group",)
    assert trace.unresolved_reason == "no_suitable_product"


def test_f05_absent_proposal_app_clarification_reason_is_replayable() -> None:
    fixture = SyntheticVariantFixture(
        key="replay-matrix-absent-proposal-clarification",
        original_query="огурцы",
        product_type="огурцы",
        explicit_attributes=(),
        items=(
            SyntheticVariantItem(
                offer_id="fresh-cucumber",
                name="Огурцы свежие 500 г",
                volume="500 г",
                price="53",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("огурцы",),
            ),
            SyntheticVariantItem(
                offer_id="pickled-cucumber",
                name="Огурцы маринованные 680 г",
                volume="680 г",
                price="150",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=94,
                matched_attributes=("огурцы",),
            ),
        ),
        variant_proposal={
            "productFamily": "огурцы",
            "groups": [
                {
                    "label": "Synthetic fresh",
                    "memberOfferIds": ["fresh-cucumber"],
                    "differences": [],
                },
                {
                    "label": "Synthetic pickled",
                    "memberOfferIds": ["pickled-cucumber"],
                    "differences": [],
                },
            ],
            "selectedOfferId": None,
            "status": "resolved",
            "confidence": 0.9,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    offers = fixture.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(fixture)
    ).analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    matcher_run = replace(
        matcher_run,
        duration_ms=0,
        variant_proposal=None,
    )
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    assert recommendation.variant_resolution is not None
    assert recommendation.variant_resolution.reason_codes == (
        "multiple_meanings_require_clarification",
    )

    trace = build_semantic_decision_trace(
        trace_id="trace-replay-matrix-absent-proposal-v0311",
        fixture_id="fixture-replay-matrix-absent-proposal-v0311",
        line_id="line-replay-matrix-absent-proposal-v0311",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert trace.variant_reason_codes == (
        "multiple_meanings_require_clarification",
    )


def test_f05_non_singleton_provider_groups_prove_no_suitable_override() -> None:
    payload = _known_cucumber_payload(
        names_by_id={
            "fresh-1": "Огурцы короткоплодные пупырчатые 500 г",
            "fresh-2": "Огурцы гладкие 600 г",
        },
        provider_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        outcome_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        reason="provider_reported_no_suitable_group",
    )
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": ["fresh-1", "fresh-2"]}
    ]
    payload["variantReasonCodes"] = [
        "critical_variant_meaning_unresolved"
    ]
    payload["unresolvedReason"] = "critical_variant_meaning_unresolved"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_reason_outcome_invalid" in raised.value.issue_codes


def test_f05_unknown_non_singleton_groups_prove_provider_override() -> None:
    payload = _unknown_family_payload(
        provider_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        provider_groups=(("fresh-1", "fresh-2"),),
        classifications={
            "fresh-1": CandidateClassification.EXACT_MATCH,
            "fresh-2": CandidateClassification.EXACT_MATCH,
        },
        outcome_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        reason="provider_reported_no_suitable_group",
    )
    payload["variantReasonCodes"] = ["variant_proposal_unavailable"]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_reason_outcome_invalid" in raised.value.issue_codes


def test_f05_contradictory_allowlisted_reason_is_rejected() -> None:
    payload = _known_cucumber_payload(
        names_by_id={
            "fresh-1": "Огурцы свежие 500 г",
            "fresh-2": "Огурцы маринованные 600 г",
        },
        provider_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        outcome_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        reason="provider_reported_no_suitable_group",
    )
    payload["variantReasonCodes"] = ["variant_proposal_unavailable"]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_reason_outcome_invalid" in raised.value.issue_codes


def test_replay_matrix_is_invariant_to_direct_and_reverse_input_order() -> None:
    payload = _unknown_family_payload(
        provider_status=VariantResolutionStatus.RESOLVED,
        provider_groups=(("fresh-1",), ("fresh-2",)),
        classifications={
            "fresh-1": CandidateClassification.EXACT_MATCH,
            "fresh-2": CandidateClassification.EXACT_MATCH,
        },
        outcome_status=VariantResolutionStatus.RESOLVED,
        reason="typed_user_variant_decision_applied",
        selected_group_index=0,
        typed_group_index=0,
    )
    reverse = deepcopy(payload)
    for field in (
        "candidates",
        "meaningObservations",
        "variantGroups",
        "semanticEligibleOfferIds",
        "primaryEligibleOfferIds",
        "rejectedCandidates",
        "rankingPools",
    ):
        reverse[field].reverse()
    reverse["providerDecision"]["matches"].reverse()
    reverse["providerDecision"]["groups"].reverse()
    for group in reverse["providerDecision"]["groups"]:
        group["memberOfferIds"].reverse()
    for group in reverse["variantGroups"]:
        group["memberOfferIds"].reverse()
    for pool in reverse["rankingPools"]:
        pool["entries"].reverse()

    direct_trace = SemanticDecisionTrace.from_dict(payload)
    reverse_trace = SemanticDecisionTrace.from_dict(reverse)

    assert (
        direct_trace.to_canonical_json_bytes()
        == reverse_trace.to_canonical_json_bytes()
    )
