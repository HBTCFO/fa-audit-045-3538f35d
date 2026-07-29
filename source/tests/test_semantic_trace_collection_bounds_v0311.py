from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from typing import Any, Callable

import pytest

from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.offline_variant_fixtures import (
    MILK_FIXTURE,
    SyntheticSemanticDecisionProvider,
)
from kuper_browser_catalog.product_variant_resolver import _group_id
from kuper_browser_catalog.semantic_trace import (
    CriticalMeaningStatus,
    ProviderMachineGroup,
    RankingKeyTrace,
    RankingPoolTrace,
    RankingStage,
    RejectedCandidateTrace,
    SemanticDecisionTrace,
    TraceDecisionContext,
    TraceMeaningObservation,
    TraceValidationError,
    TraceVariantGroup,
    build_semantic_decision_trace,
    semantic_trace_schema,
)
from kuper_browser_catalog.variant_models import VariantResolutionStatus
from tests.test_semantic_decision_trace_v039 import (
    CRITICAL_REASON,
    _candidate,
    _resolved_trace,
    _unknown_trace,
)
from tests.test_semantic_trace_artifacts_v039 import (
    RETAILER_NAME,
    RETAILER_SLUG,
    _matcher_run_payload,
)


MAX_CANDIDATES = 24
MAX_GROUPS = 24
MAX_SUBSTITUTIONS = 5
MAX_RANKING_POOLS = 2
MAX_VARIANT_REASONS = 8
MAX_REJECTION_REASONS = 4
MAX_EVIDENCE_SOURCES = 1


def _fresh_candidates(count: int) -> tuple[Any, ...]:
    return tuple(
        _candidate(
            f"fresh-{index:02d}",
            name=f"Огурцы свежие 500 г партия {index:02d}",
            package_price=str(50 + index),
            unit_price=str(100 + (2 * index)),
        )
        for index in range(count)
    )


def _unknown_candidates(count: int) -> tuple[Any, ...]:
    return tuple(
        _candidate(
            f"unknown-{index:02d}",
            name=f"Огурцы короткоплодные пупырчатые партия {index:02d}",
            package_price=str(50 + index),
            unit_price=str(100 + (2 * index)),
        )
        for index in range(count)
    )


def _ranking_entries(count: int) -> tuple[RankingKeyTrace, ...]:
    return tuple(
        RankingKeyTrace(
            offer_id=f"rank-{index:02d}",
            comparable_rank=0,
            unit_price_missing_rank=0,
            unit_price_rub=Decimal(100 + index),
            package_price_rub=Decimal(50 + index),
            semantic_score=Decimal(90),
        )
        for index in range(count)
    )


def _five_substitution_trace() -> SemanticDecisionTrace:
    ultra_items = tuple(
        replace(
            MILK_FIXTURE.items[1],
            offer_id=f"ultra-{index}",
            price=str(50 + index),
        )
        for index in range(MAX_SUBSTITUTIONS)
    )
    fixture = replace(
        MILK_FIXTURE,
        key="semantic-trace-five-substitution-boundary",
        items=(MILK_FIXTURE.items[0], *ultra_items),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Synthetic pasteurized group",
                    "memberOfferIds": [MILK_FIXTURE.items[0].offer_id],
                    "differences": [],
                },
                {
                    "label": "Synthetic ultra group",
                    "memberOfferIds": [
                        item.offer_id for item in ultra_items
                    ],
                    "differences": [],
                },
            ],
            "selectedOfferId": MILK_FIXTURE.items[0].offer_id,
            "status": "resolved",
            "confidence": 0.99,
            "reasonCodes": [],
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
    return build_semantic_decision_trace(
        trace_id="trace-five-substitution-boundary",
        fixture_id="five-substitution-boundary",
        line_id="line-five-substitution-boundary",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )


def _maximum_unknown_trace() -> SemanticDecisionTrace:
    candidates = _unknown_candidates(MAX_CANDIDATES)
    offer_ids = [candidate.offer_id for candidate in candidates]
    payload = _unknown_trace(candidates=(candidates[0],)).to_dict()
    payload["candidates"] = [
        candidate.to_dict() for candidate in candidates
    ]
    provider_match = payload["providerDecision"]["matches"][0]
    payload["providerDecision"]["matches"] = [
        {**provider_match, "offerId": offer_id}
        for offer_id in offer_ids
    ]
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [offer_id]}
        for offer_id in offer_ids
    ]
    payload["meaningObservations"] = [
        TraceMeaningObservation.from_app_policy(
            family="огурцы",
            offer_id=candidate.offer_id,
            name=candidate.name,
        ).to_dict()
        for candidate in candidates
    ]
    payload["variantGroups"] = [
        {
            "groupId": _group_id("огурцы", offer_ids),
            "memberOfferIds": offer_ids,
            "variantCode": "unknown",
            "criticalMeaningStatus": "unresolved_critical",
            "semanticUsable": False,
            "rejectionCodes": [CRITICAL_REASON],
        }
    ]
    payload["rejectedCandidates"] = [
        {
            "offerId": offer_id,
            "reasonCodes": [CRITICAL_REASON],
        }
        for offer_id in offer_ids
    ]
    return SemanticDecisionTrace.from_dict(payload)


def _maximum_other_group_trace() -> SemanticDecisionTrace:
    candidates = _fresh_candidates(MAX_GROUPS)
    offer_ids = [candidate.offer_id for candidate in candidates]
    payload = _resolved_trace(candidates=candidates).to_dict()
    payload["completionStage"] = "awaiting_clarification"
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [offer_id]}
        for offer_id in offer_ids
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
            "groupId": f"other-group-{index:02d}",
            "memberOfferIds": [offer_id],
            "variantCode": "unknown",
            "criticalMeaningStatus": "not_applicable",
            "semanticUsable": True,
            "rejectionCodes": [],
        }
        for index, offer_id in enumerate(offer_ids)
    ]
    payload["variantStatus"] = "clarification_required"
    payload["selectedGroupId"] = None
    payload["variantReasonCodes"] = [
        "multiple_meanings_require_clarification"
    ]
    payload["semanticEligibleOfferIds"] = []
    payload["primaryEligibleOfferIds"] = []
    payload["substitutionEligibleOfferIds"] = []
    payload["rejectedCandidates"] = [
        {
            "offerId": offer_id,
            "reasonCodes": ["clarification_required"],
        }
        for offer_id in offer_ids
    ]
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["unresolvedReason"] = "clarification_required"
    return SemanticDecisionTrace.from_dict(payload)


def _assert_collection_size_failure(
    operation: Callable[[], object],
) -> None:
    with pytest.raises(TraceValidationError) as raised:
        operation()

    assert raised.value.issue_codes == ("collection_size_invalid",)


def _resolved_payload() -> dict[str, Any]:
    return _resolved_trace().to_dict()


def _milk_payload() -> dict[str, Any]:
    return _five_substitution_trace().to_dict()


def _append_copies(
    payload: dict[str, Any],
    path: tuple[str, ...],
    *,
    total: int,
) -> None:
    target: Any = payload
    for part in path:
        target = target[part]
    seed = deepcopy(target[0])
    target.extend(deepcopy(seed) for _index in range(total - len(target)))


def _oversized_root_payload(field: str, total: int) -> dict[str, Any]:
    payload = _resolved_payload()
    if field in {
        "semanticEligibleOfferIds",
        "primaryEligibleOfferIds",
        "substitutionEligibleOfferIds",
        "variantReasonCodes",
    }:
        seed = {
            "semanticEligibleOfferIds": "fresh-1",
            "primaryEligibleOfferIds": "fresh-1",
            "substitutionEligibleOfferIds": "fresh-1",
            "variantReasonCodes": "single_suitable_group_selected",
        }[field]
        payload[field] = [seed] * total
    else:
        seed = {
            "candidates": payload["candidates"][0],
            "meaningObservations": payload["meaningObservations"][0],
            "variantGroups": payload["variantGroups"][0],
            "rejectedCandidates": {
                "offerId": "fresh-1",
                "reasonCodes": ["variant_group_not_selected"],
            },
            "rankingPools": payload["rankingPools"][0],
        }[field]
        payload[field] = [deepcopy(seed) for _index in range(total)]
    return payload


def test_schema_declares_every_runtime_collection_ceiling() -> None:
    root = semantic_trace_schema()["properties"]
    provider = root["providerDecision"]["properties"]
    meaning = root["meaningObservations"]["items"]["properties"]
    variant_group = root["variantGroups"]["items"]["properties"]
    rejected = root["rejectedCandidates"]["items"]["properties"]
    ranking_pool = root["rankingPools"]["items"]

    assert root["candidates"]["maxItems"] == MAX_CANDIDATES
    assert provider["matches"]["maxItems"] == MAX_CANDIDATES
    assert provider["groups"]["maxItems"] == MAX_GROUPS
    assert provider["groups"]["items"]["properties"]["memberOfferIds"][
        "maxItems"
    ] == MAX_CANDIDATES
    assert root["meaningObservations"]["maxItems"] == MAX_CANDIDATES
    assert meaning["evidenceSources"]["maxItems"] == MAX_EVIDENCE_SOURCES
    assert root["variantGroups"]["maxItems"] == MAX_GROUPS
    assert variant_group["memberOfferIds"]["maxItems"] == MAX_CANDIDATES
    assert variant_group["rejectionCodes"]["maxItems"] == (
        MAX_REJECTION_REASONS
    )
    assert root["decisionContext"]["properties"]["allowedGroupIds"][
        "maxItems"
    ] == MAX_GROUPS
    assert root["variantReasonCodes"]["maxItems"] == MAX_VARIANT_REASONS
    assert root["semanticEligibleOfferIds"]["maxItems"] == MAX_CANDIDATES
    assert root["primaryEligibleOfferIds"]["maxItems"] == MAX_CANDIDATES
    assert root["substitutionEligibleOfferIds"]["maxItems"] == (
        MAX_SUBSTITUTIONS
    )
    assert root["rejectedCandidates"]["maxItems"] == MAX_CANDIDATES
    assert rejected["reasonCodes"]["maxItems"] == MAX_REJECTION_REASONS
    assert root["rankingPools"]["maxItems"] == MAX_RANKING_POOLS
    assert ranking_pool["properties"]["entries"]["maxItems"] == (
        MAX_CANDIDATES
    )
    substitution_rule = ranking_pool["allOf"][0]
    assert substitution_rule["if"]["properties"]["stage"] == {
        "const": RankingStage.SUBSTITUTION.value,
    }
    assert substitution_rule["then"]["properties"]["entries"][
        "maxItems"
    ] == MAX_SUBSTITUTIONS


def test_runtime_accepts_candidate_group_and_ranking_maxima() -> None:
    resolved = _resolved_trace(
        candidates=_fresh_candidates(MAX_CANDIDATES)
    )
    unknown = _maximum_unknown_trace()
    other = _maximum_other_group_trace()

    assert len(resolved.candidates) == MAX_CANDIDATES
    assert len(resolved.provider_decision.matches) == MAX_CANDIDATES
    assert len(resolved.provider_decision.groups[0].member_offer_ids) == (
        MAX_CANDIDATES
    )
    assert len(resolved.meaning_observations) == MAX_CANDIDATES
    assert len(resolved.semantic_eligible_offer_ids) == MAX_CANDIDATES
    assert len(resolved.primary_eligible_offer_ids) == MAX_CANDIDATES
    assert len(resolved.ranking_pools[0].entries) == MAX_CANDIDATES
    assert len(unknown.provider_decision.groups) == MAX_GROUPS
    assert len(unknown.rejected_candidates) == MAX_CANDIDATES
    assert len(other.variant_groups) == MAX_GROUPS
    assert SemanticDecisionTrace.from_dict(resolved.to_dict()) == resolved
    assert SemanticDecisionTrace.from_dict(unknown.to_dict()) == unknown
    assert SemanticDecisionTrace.from_dict(other.to_dict()) == other


def test_runtime_accepts_substitution_and_ranking_pool_maxima() -> None:
    trace = _five_substitution_trace()

    assert len(trace.substitution_eligible_offer_ids) == MAX_SUBSTITUTIONS
    assert len(trace.ranking_pools) == MAX_RANKING_POOLS
    substitution_pool = next(
        pool
        for pool in trace.ranking_pools
        if pool.stage == RankingStage.SUBSTITUTION
    )
    assert len(substitution_pool.entries) == MAX_SUBSTITUTIONS
    assert SemanticDecisionTrace.from_dict(trace.to_dict()) == trace


def test_runtime_accepts_nested_collection_maxima() -> None:
    offer_ids = tuple(
        f"member-{index:02d}" for index in range(MAX_CANDIDATES)
    )
    all_rejection_codes = (
        CRITICAL_REASON,
        "clarification_required",
        "classification_not_usable",
        "variant_group_not_selected",
    )

    assert len(ProviderMachineGroup(offer_ids).member_offer_ids) == (
        MAX_CANDIDATES
    )
    context = TraceDecisionContext.from_dict(
        {
            "milkIntent": None,
            "szmzhStateSource": "not_applicable",
            "requestedVariantCode": None,
            "allowedGroupIds": [
                f"group-{index:02d}" for index in range(MAX_GROUPS)
            ],
            "chooseBest": False,
            "allowMaterialSubstitutions": False,
        }
    )
    assert len(context.allowed_group_ids) == MAX_GROUPS
    observation = TraceMeaningObservation.from_app_policy(
        family="огурцы",
        offer_id="observation-1",
        name="Огурцы свежие 500 г",
    )
    assert len(observation.evidence_sources) == MAX_EVIDENCE_SOURCES
    group = TraceVariantGroup(
        group_id="group-maximum",
        member_offer_ids=offer_ids,
        variant_code="fresh",
        critical_meaning_status=CriticalMeaningStatus.RESOLVED,
        semantic_usable=False,
        rejection_codes=all_rejection_codes,
    )
    assert len(group.member_offer_ids) == MAX_CANDIDATES
    assert len(group.rejection_codes) == MAX_REJECTION_REASONS
    rejected = RejectedCandidateTrace(
        offer_id="rejected-1",
        reason_codes=all_rejection_codes,
    )
    assert len(rejected.reason_codes) == MAX_REJECTION_REASONS
    assert len(
        RankingPoolTrace(
            stage=RankingStage.PRIMARY,
            entries=_ranking_entries(MAX_CANDIDATES),
        ).entries
    ) == MAX_CANDIDATES
    assert len(
        RankingPoolTrace(
            stage=RankingStage.SUBSTITUTION,
            entries=_ranking_entries(MAX_SUBSTITUTIONS),
        ).entries
    ) == MAX_SUBSTITUTIONS


@pytest.mark.parametrize(
    ("field", "maximum"),
    [
        ("candidates", MAX_CANDIDATES),
        ("meaningObservations", MAX_CANDIDATES),
        ("variantGroups", MAX_GROUPS),
        ("semanticEligibleOfferIds", MAX_CANDIDATES),
        ("primaryEligibleOfferIds", MAX_CANDIDATES),
        ("substitutionEligibleOfferIds", MAX_SUBSTITUTIONS),
        ("rejectedCandidates", MAX_CANDIDATES),
        ("rankingPools", MAX_RANKING_POOLS),
        ("variantReasonCodes", MAX_VARIANT_REASONS),
    ],
)
def test_root_collection_n_plus_one_is_rejected_early(
    field: str,
    maximum: int,
) -> None:
    payload = _oversized_root_payload(field, maximum + 1)

    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(payload)
    )


@pytest.mark.parametrize(
    "path",
    [
        ("providerDecision", "matches"),
        ("providerDecision", "groups"),
    ],
)
def test_provider_collection_n_plus_one_is_rejected_early(
    path: tuple[str, ...],
) -> None:
    payload = _resolved_payload()
    _append_copies(payload, path, total=MAX_CANDIDATES + 1)

    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(payload)
    )


def test_provider_group_member_n_plus_one_is_rejected_early() -> None:
    payload = _resolved_payload()
    payload["providerDecision"]["groups"][0]["memberOfferIds"] = [
        f"member-{index:02d}"
        for index in range(MAX_CANDIDATES + 1)
    ]

    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(payload)
    )


def test_allowed_group_n_plus_one_is_rejected_early() -> None:
    payload = _resolved_payload()
    payload["decisionContext"]["allowedGroupIds"] = [
        f"group-{index:02d}" for index in range(MAX_GROUPS + 1)
    ]

    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(payload)
    )


def test_evidence_source_n_plus_one_is_rejected_early() -> None:
    payload = _resolved_payload()
    payload["meaningObservations"][0]["evidenceSources"] = [
        "app_owned_title_grammar",
        "app_owned_title_grammar",
    ]

    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(payload)
    )


def test_variant_group_nested_collections_n_plus_one_are_rejected_early(
) -> None:
    member_payload = _resolved_payload()
    member_payload["variantGroups"][0]["memberOfferIds"] = [
        f"member-{index:02d}"
        for index in range(MAX_CANDIDATES + 1)
    ]
    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(member_payload)
    )

    rejection_payload = _resolved_payload()
    rejection_payload["variantGroups"][0]["rejectionCodes"] = [
        "classification_not_usable"
    ] * (MAX_REJECTION_REASONS + 1)
    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(rejection_payload)
    )


def test_rejected_candidate_reason_n_plus_one_is_rejected_early() -> None:
    payload = _resolved_payload()
    payload["rejectedCandidates"] = [
        {
            "offerId": "fresh-1",
            "reasonCodes": [
                "classification_not_usable"
            ] * (MAX_REJECTION_REASONS + 1),
        }
    ]

    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(payload)
    )


@pytest.mark.parametrize(
    ("stage", "maximum"),
    [
        (RankingStage.PRIMARY.value, MAX_CANDIDATES),
        (RankingStage.SUBSTITUTION.value, MAX_SUBSTITUTIONS),
    ],
)
def test_ranking_entry_n_plus_one_is_rejected_early(
    stage: str,
    maximum: int,
) -> None:
    payload = (
        _milk_payload()
        if stage == RankingStage.SUBSTITUTION.value
        else _resolved_payload()
    )
    pool = next(
        item for item in payload["rankingPools"] if item["stage"] == stage
    )
    seed = deepcopy(pool["entries"][0])
    pool["entries"] = [
        deepcopy(seed) for _index in range(maximum + 1)
    ]

    _assert_collection_size_failure(
        lambda: SemanticDecisionTrace.from_dict(payload)
    )
