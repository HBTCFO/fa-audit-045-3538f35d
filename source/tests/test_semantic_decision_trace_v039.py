from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from kuper_browser_catalog.semantic_trace import (
    CriticalMeaningStatus,
    ProviderMachineDecision,
    ProviderMachineGroup,
    RankingKeyTrace,
    RankingPoolTrace,
    RankingStage,
    RejectedCandidateTrace,
    SemanticDecisionTrace,
    SemanticReplayResult,
    TraceCatalogCandidate,
    TraceCompletionStage,
    TraceDecisionContext,
    TraceMeaningObservation,
    TracePolicyVersions,
    TraceProviderMatch,
    TraceQuantityContext,
    TraceRuntimeCounters,
    TraceValidationError,
    TraceVariantGroup,
    replay_semantic_decision_trace,
)
from kuper_browser_catalog.recommendation_models import (
    QuantityAssumptionKind,
    SzmzhStateSource,
)
from kuper_browser_catalog.product_variant_resolver import _group_id
from kuper_browser_catalog.variant_family_policy import candidate_variant_code
from kuper_browser_catalog.variant_models import VariantResolutionStatus


REALISTIC_OFFER_ID = "1000143746"
REALISTIC_NAME = "Огурцы короткоплодные пупырчатые"
CRITICAL_REASON = "critical_variant_meaning_unresolved"


def _nonmilk_decision_context() -> TraceDecisionContext:
    return TraceDecisionContext(
        milk_intent=None,
        szmzh_state_source=SzmzhStateSource.NOT_APPLICABLE,
        requested_variant_code=None,
        allowed_group_ids=(),
        choose_best=False,
        allow_material_substitutions=False,
    )


def _candidate(
    offer_id: str = REALISTIC_OFFER_ID,
    *,
    name: str = REALISTIC_NAME,
    package_price: str = "53",
    unit_price: str | None = "106",
) -> TraceCatalogCandidate:
    return TraceCatalogCandidate(
        offer_id=offer_id,
        sku=f"sku-{offer_id}",
        name=name,
        brand_candidate=None,
        volume_raw="500 г",
        normalized_quantity=(
            Decimal(package_price) / Decimal(unit_price)
            if unit_price is not None
            else Decimal("0.5")
        ),
        normalized_unit="kilogram",
        quantity_status="exact",
        available=True,
        package_price_rub=Decimal(package_price),
        computed_unit_price_rub=(
            Decimal(unit_price) if unit_price is not None else None
        ),
        computed_unit_basis="kilogram",
    )


def _provider(
    candidates: tuple[TraceCatalogCandidate, ...],
    *,
    status: VariantResolutionStatus,
) -> ProviderMachineDecision:
    return ProviderMachineDecision(
        status=status,
        confidence=Decimal("0.94"),
        ai_call_count=1,
        matches=tuple(
            TraceProviderMatch(
                offer_id=candidate.offer_id,
                classification="exact_match",
                semantic_score=Decimal("94"),
                confidence=Decimal("0.95"),
            )
            for candidate in candidates
        ),
        groups=tuple(
            ProviderMachineGroup(member_offer_ids=(candidate.offer_id,))
            for candidate in candidates
        ),
    )


def _unknown_trace(
    *,
    candidates: tuple[TraceCatalogCandidate, ...] | None = None,
) -> SemanticDecisionTrace:
    candidates = candidates or (_candidate(),)
    observations = tuple(
        TraceMeaningObservation.from_app_policy(
            family="огурцы",
            offer_id=candidate.offer_id,
            name=candidate.name,
        )
        for candidate in candidates
    )
    groups = tuple(
        TraceVariantGroup(
            group_id=_group_id("огурцы", (candidate.offer_id,)),
            member_offer_ids=(candidate.offer_id,),
            variant_code=observation.variant_code,
            critical_meaning_status=observation.critical_meaning_status,
            semantic_usable=False,
            rejection_codes=(CRITICAL_REASON,),
        )
        for candidate, observation in zip(
            candidates,
            observations,
            strict=True,
        )
    )
    return SemanticDecisionTrace(
        trace_id="trace-bare-cucumber",
        fixture_id="bare-cucumber-live-title",
        query_hash=(
            "f4d90a9824f60ca31a774219040eea2012919ed7e55155277abb49aa9e09292c"
        ),
        line_id="line-1",
        completion_stage=TraceCompletionStage.TERMINAL_UNRESOLVED,
        catalog_fetched_at="2026-07-26T00:00:00Z",
        candidates=candidates,
        quantity_context=TraceQuantityContext(
            kind=QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY,
            reference_quantity=Decimal("0.5"),
            reference_unit="kilogram",
            comparable_minimum=Decimal("0.5"),
            comparable_maximum=Decimal("0.5"),
            comparable_unit="kilogram",
        ),
        decision_context=_nonmilk_decision_context(),
        provider_decision=_provider(
            candidates,
            status=VariantResolutionStatus.RESOLVED,
        ),
        meaning_observations=observations,
        variant_groups=groups,
        variant_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        selected_group_id=None,
        variant_reason_codes=(CRITICAL_REASON,),
        semantic_eligible_offer_ids=(),
        primary_eligible_offer_ids=(),
        substitution_eligible_offer_ids=(),
        rejected_candidates=tuple(
            RejectedCandidateTrace(
                offer_id=candidate.offer_id,
                reason_codes=(CRITICAL_REASON,),
            )
            for candidate in candidates
        ),
        ranking_pools=(),
        winner_offer_id=None,
        unresolved_reason=CRITICAL_REASON,
        policy_versions=TracePolicyVersions(
            matcher_contract="codex-semantic-decision-v2",
            variant_policy="product-variant-resolver-v1.6",
            recommendation_calculation="single-item-recommendation-v1.8",
        ),
        runtime_counters=TraceRuntimeCounters(
            catalog_request_count=1,
            catalog_retries=0,
            provider_call_count=1,
            provider_retries=0,
        ),
    )


def _resolved_trace(
    *,
    candidates: tuple[TraceCatalogCandidate, ...] | None = None,
) -> SemanticDecisionTrace:
    candidates = candidates or (
        _candidate(
            "fresh-2",
            name="Огурцы свежие 600 г",
            package_price="72",
            unit_price="120",
        ),
        _candidate(
            "fresh-1",
            name="Огурцы свежие 500 г",
            package_price="55",
            unit_price="110",
        ),
    )
    observations = tuple(
        TraceMeaningObservation.from_app_policy(
            family="огурцы",
            offer_id=candidate.offer_id,
            name=candidate.name,
        )
        for candidate in candidates
    )
    offer_ids = tuple(candidate.offer_id for candidate in candidates)
    fresh_group_id = _group_id("огурцы", offer_ids)
    pool = RankingPoolTrace(
        stage=RankingStage.PRIMARY,
        entries=tuple(
            RankingKeyTrace(
                offer_id=candidate.offer_id,
                comparable_rank=0,
                unit_price_missing_rank=0,
                unit_price_rub=(
                    candidate.package_price_rub
                    / candidate.normalized_quantity
                ),
                package_price_rub=candidate.package_price_rub,
                semantic_score=Decimal("94"),
            )
            for candidate in candidates
        ),
    )
    return SemanticDecisionTrace(
        trace_id="trace-fresh-cucumber",
        fixture_id="fresh-cucumber",
        query_hash=(
            "f4d90a9824f60ca31a774219040eea2012919ed7e55155277abb49aa9e09292c"
        ),
        line_id="line-1",
        completion_stage=TraceCompletionStage.RANKED,
        catalog_fetched_at="2026-07-26T00:00:00Z",
        candidates=candidates,
        quantity_context=TraceQuantityContext(
            kind=QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY,
            reference_quantity=Decimal("0.5"),
            reference_unit="kilogram",
            comparable_minimum=Decimal("0.5"),
            comparable_maximum=Decimal("0.5"),
            comparable_unit="kilogram",
        ),
        decision_context=_nonmilk_decision_context(),
        provider_decision=ProviderMachineDecision(
            status=VariantResolutionStatus.RESOLVED,
            confidence=Decimal("0.94"),
            ai_call_count=1,
            matches=tuple(
                TraceProviderMatch(
                    offer_id=candidate.offer_id,
                    classification="exact_match",
                    semantic_score=Decimal("94"),
                    confidence=Decimal("0.95"),
                )
                for candidate in candidates
            ),
            groups=(ProviderMachineGroup(member_offer_ids=offer_ids),),
        ),
        meaning_observations=observations,
        variant_groups=(
            TraceVariantGroup(
                group_id=fresh_group_id,
                member_offer_ids=offer_ids,
                variant_code="fresh",
                critical_meaning_status=CriticalMeaningStatus.RESOLVED,
                semantic_usable=True,
                rejection_codes=(),
            ),
        ),
        variant_status=VariantResolutionStatus.RESOLVED,
        selected_group_id=fresh_group_id,
        variant_reason_codes=("single_suitable_group_selected",),
        semantic_eligible_offer_ids=offer_ids,
        primary_eligible_offer_ids=offer_ids,
        substitution_eligible_offer_ids=(),
        rejected_candidates=(),
        ranking_pools=(pool,),
        winner_offer_id=pool.entries[0].offer_id,
        unresolved_reason=None,
        policy_versions=TracePolicyVersions(
            matcher_contract="codex-semantic-decision-v2",
            variant_policy="product-variant-resolver-v1.6",
            recommendation_calculation="single-item-recommendation-v1.8",
        ),
        runtime_counters=TraceRuntimeCounters(
            catalog_request_count=1,
            catalog_retries=0,
            provider_call_count=1,
            provider_retries=0,
        ),
    )


def test_realistic_unknown_cucumber_is_rejected_before_ranking() -> None:
    assert candidate_variant_code("огурцы", REALISTIC_NAME) == "unknown"

    trace = _unknown_trace()
    replay = replay_semantic_decision_trace(trace)

    assert trace.meaning_observations[0].critical_meaning_status == (
        CriticalMeaningStatus.UNRESOLVED_CRITICAL
    )
    assert trace.semantic_eligible_offer_ids == ()
    assert trace.ranking_pools == ()
    assert replay == SemanticReplayResult(
        variant_status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        selected_group_id=None,
        semantic_eligible_offer_ids=(),
        rejected_offer_ids=(REALISTIC_OFFER_ID,),
        winner_offer_id=None,
        winner_ranking_stage=None,
        unresolved_reason=CRITICAL_REASON,
    )


def test_price_cannot_repair_unknown_critical_meaning() -> None:
    trace = _unknown_trace(
        candidates=(
            _candidate(package_price="1", unit_price="2"),
        )
    )

    assert replay_semantic_decision_trace(trace).winner_offer_id is None
    assert trace.semantic_projection() == _unknown_trace().semantic_projection()


def test_trace_is_canonical_under_candidate_order_reversal() -> None:
    direct_candidates = (
        _candidate(
            "fresh-2",
            name="Огурцы свежие 600 г",
            package_price="72",
            unit_price="120",
        ),
        _candidate(
            "fresh-1",
            name="Огурцы свежие 500 г",
            package_price="55",
            unit_price="110",
        ),
    )
    direct = _resolved_trace(candidates=direct_candidates)
    reverse = _resolved_trace(candidates=tuple(reversed(direct_candidates)))

    assert direct.to_canonical_json_bytes() == reverse.to_canonical_json_bytes()


def test_price_changes_only_economic_trace_sections() -> None:
    original = _resolved_trace()
    repriced = _resolved_trace(
        candidates=tuple(
            replace(
                candidate,
                package_price_rub=(
                    Decimal("1")
                    if candidate.offer_id == "fresh-2"
                    else Decimal("100")
                ),
                    computed_unit_price_rub=(
                        (
                            Decimal("1")
                            if candidate.offer_id == "fresh-2"
                            else Decimal("100")
                        )
                        / candidate.normalized_quantity
                    ).quantize(Decimal("0.01")),
            )
            for candidate in original.candidates
        )
    )

    assert original.semantic_projection() == repriced.semantic_projection()
    assert original.winner_offer_id == "fresh-1"
    assert repriced.winner_offer_id == "fresh-2"


def test_semantic_projection_excludes_availability_and_runtime_timing() -> None:
    trace = _resolved_trace()
    candidate = trace.candidates[0]
    provider = trace.provider_decision

    assert candidate.semantic_dict() == replace(
        candidate,
        available=not candidate.available,
    ).semantic_dict()
    assert provider.semantic_dict() == replace(
        provider,
        duration_ms=provider.duration_ms + 999,
        ai_call_count=provider.ai_call_count + 3,
    ).semantic_dict()


def test_provider_boundary_rejects_prose_selected_offer_and_sentinel() -> None:
    sentinel = "PROVIDER_PRIVATE_SENTINEL"
    payload = _resolved_trace().to_dict()
    payload["providerDecision"]["selectedOfferId"] = "fresh-2"
    payload["providerDecision"]["shortReason"] = sentinel

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert raised.value.issue_codes == ("extra_fields_invalid",)
    assert sentinel not in str(raised.value)
    assert sentinel not in repr(raised.value)
    assert "selectedOfferId" not in _resolved_trace().to_dict()[
        "providerDecision"
    ]
    assert sentinel.encode() not in _resolved_trace().to_canonical_json_bytes()


@pytest.mark.parametrize(
    "mutate, issue_code",
    [
        (
            lambda payload: payload["providerDecision"]["matches"].pop(),
            "offer_bijection_invalid",
        ),
        (
            lambda payload: payload["meaningObservations"].append(
                payload["meaningObservations"][0]
            ),
            "offer_bijection_invalid",
        ),
        (
            lambda payload: payload["variantGroups"][0][
                "memberOfferIds"
            ].append("fresh-1"),
            "variant_group_bijection_invalid",
        ),
        (
            lambda payload: payload["rejectedCandidates"].append(
                {
                        "offerId": "fresh-1",
                        "reasonCodes": ["variant_group_not_selected"],
                }
            ),
            "eligibility_partition_invalid",
        ),
    ],
)
def test_strict_bijections_are_validated(mutate, issue_code: str) -> None:
    payload = _resolved_trace().to_dict()
    mutate(payload)

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert issue_code in raised.value.issue_codes


def test_unresolved_critical_offer_cannot_enter_eligibility_or_ranking() -> None:
    unknown = _unknown_trace()
    payload = unknown.to_dict()
    payload["semanticEligibleOfferIds"] = [REALISTIC_OFFER_ID]
    payload["primaryEligibleOfferIds"] = [REALISTIC_OFFER_ID]
    payload["rejectedCandidates"] = []
    payload["rankingPools"] = [
        {
            "stage": "primary",
            "entries": [
                {
                    "offerId": REALISTIC_OFFER_ID,
                    "comparableRank": 0,
                    "unitPriceMissingRank": 0,
                    "unitPriceRub": "2",
                    "packagePriceRub": "1",
                    "semanticScore": "94",
                }
            ],
        }
    ]
    payload["winnerOfferId"] = REALISTIC_OFFER_ID
    payload["unresolvedReason"] = None

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "critical_meaning_eligibility_invalid" in raised.value.issue_codes


def test_unknown_variant_cannot_be_relabelled_resolved_for_replay() -> None:
    payload = _unknown_trace().to_dict()
    payload["completionStage"] = "ranked"
    payload["meaningObservations"][0]["criticalMeaningStatus"] = "resolved"
    payload["variantGroups"][0].update(
        {
            "criticalMeaningStatus": "resolved",
            "semanticUsable": True,
            "rejectionCodes": [],
        }
    )
    payload["variantStatus"] = "resolved"
    payload["selectedGroupId"] = _group_id(
        "огурцы",
        (REALISTIC_OFFER_ID,),
    )
    payload["variantReasonCodes"] = ["single_suitable_group_selected"]
    payload["semanticEligibleOfferIds"] = [REALISTIC_OFFER_ID]
    payload["primaryEligibleOfferIds"] = [REALISTIC_OFFER_ID]
    payload["substitutionEligibleOfferIds"] = [REALISTIC_OFFER_ID]
    payload["rejectedCandidates"] = []
    payload["rankingPools"] = [
        {
            "stage": "primary",
            "entries": [
                {
                    "offerId": REALISTIC_OFFER_ID,
                    "comparableRank": 0,
                    "unitPriceMissingRank": 0,
                    "unitPriceRub": "106",
                    "packagePriceRub": "53",
                    "semanticScore": "94",
                }
            ],
        }
    ]
    payload["winnerOfferId"] = REALISTIC_OFFER_ID
    payload["unresolvedReason"] = None

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "critical_meaning_consistency_invalid" in raised.value.issue_codes


def test_ranking_keys_must_match_catalog_and_provider_sources() -> None:
    payload = _resolved_trace().to_dict()
    entries = payload["rankingPools"][0]["entries"]
    entries[1]["unitPriceRub"] = "1"
    entries[1]["packagePriceRub"] = "1"
    payload["winnerOfferId"] = "fresh-2"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_key_source_mismatch" in raised.value.issue_codes


@pytest.mark.parametrize(
    ("mutate", "issue_code"),
    [
        (
            lambda payload: payload["primaryEligibleOfferIds"].append(
                "fresh-1"
            ),
            "eligibility_bijection_invalid",
        ),
        (
            lambda payload: payload["rankingPools"].append(
                payload["rankingPools"][0]
            ),
            "ranking_stage_bijection_invalid",
        ),
        (
            lambda payload: payload.update(
                {"completionStage": "terminal_unresolved"}
            ),
            "completion_outcome_invalid",
        ),
        (
            lambda payload: payload["variantGroups"][0].update(
                {
                    "criticalMeaningStatus": "unresolved_critical",
                    "semanticUsable": True,
                    "rejectionCodes": [],
                }
            ),
            "variant_group_consistency_invalid",
        ),
        (
            lambda payload: payload["variantGroups"][0].update(
                {"semanticUsable": False}
            ),
            "selected_group_eligibility_invalid",
        ),
    ],
)
def test_trace_rejects_contradictory_runtime_states(
    mutate,
    issue_code: str,
) -> None:
    payload = _resolved_trace().to_dict()
    mutate(payload)

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert issue_code in raised.value.issue_codes


def test_replay_reconstructs_status_group_and_winner() -> None:
    trace = _resolved_trace()

    replay = replay_semantic_decision_trace(trace.to_dict())

    assert replay.variant_status == VariantResolutionStatus.RESOLVED
    assert replay.selected_group_id == _group_id(
        "огурцы",
        ("fresh-1", "fresh-2"),
    )
    assert replay.winner_offer_id == "fresh-1"
    assert replay.winner_ranking_stage == RankingStage.PRIMARY


def test_trace_root_rejects_extra_fields_and_raw_query() -> None:
    payload = _resolved_trace().to_dict()
    payload["originalQuery"] = "огурцы"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert raised.value.issue_codes == ("extra_fields_invalid",)
    assert "originalQuery" not in _resolved_trace().to_dict()
    assert "огурцы" not in _resolved_trace().to_canonical_json_bytes().decode()


def test_ranking_key_matches_primary_engine_order() -> None:
    trace = _resolved_trace()
    pool = trace.ranking_pools[0]

    assert tuple(entry.offer_id for entry in pool.entries) == (
        "fresh-1",
        "fresh-2",
    )
    assert pool.entries[0].sort_key(RankingStage.PRIMARY) == (
        Decimal("110"),
        Decimal("55"),
        Decimal("-94"),
        "fresh-1",
    )
