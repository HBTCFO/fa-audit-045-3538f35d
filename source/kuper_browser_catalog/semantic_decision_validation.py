from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import replace
from typing import Any, Mapping, Sequence

from .matcher_errors import MatcherValidationError
from .matcher_models import (
    CandidateClassification,
    CandidateMatch,
    MatcherCandidate,
    ShoppingIntent,
)
from .trusted_attributes import TrustedIntentBuilder
from .variant_family_policy import (
    APP_CLARIFICATION_QUESTION,
    app_group_label,
    candidate_variant_code,
)
from .variant_models import (
    ValidatedVariantProposal,
    VariantProposalClarification,
    VariantProposalGroup,
    VariantProposalOption,
    VariantResolutionStatus,
)


MATCH_FIELDS_V2 = frozenset(
    {
        "offerId",
        "classification",
        "semanticScore",
        "confidence",
    }
)
VARIANT_DECISION_FIELDS_V2 = frozenset(
    {
        "groups",
        "status",
        "confidence",
    }
)
VARIANT_GROUP_FIELDS_V2 = frozenset({"memberOfferIds"})


def _is_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _raise_validation(
    *,
    stage: str,
    errors: list[str],
    issue_codes: list[str],
) -> None:
    if not errors:
        return
    raise MatcherValidationError(
        errors,
        stage=stage,
        issue_codes=issue_codes,
        issue_count=len(errors),
    )


def _parse_root(
    raw_output: str,
    *,
    expected_fields: frozenset[str],
) -> Mapping[str, Any]:
    if not isinstance(raw_output, str) or not raw_output.strip():
        raise MatcherValidationError(
            ["Semantic decision output is empty."],
            stage="root_shape",
            issue_codes=("root_fields_invalid",),
            issue_count=1,
        )
    try:
        payload = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        raise MatcherValidationError(
            ["Semantic decision output is not valid JSON."],
            stage="root_shape",
            issue_codes=("root_fields_invalid",),
            issue_count=1,
        ) from exc
    if not isinstance(payload, Mapping) or set(payload) != expected_fields:
        raise MatcherValidationError(
            ["Semantic decision root has invalid fields."],
            stage="root_shape",
            issue_codes=("root_fields_invalid",),
            issue_count=1,
        )
    return payload


def _validate_matches(
    payload: object,
    *,
    candidates: Sequence[MatcherCandidate],
) -> tuple[CandidateMatch, ...]:
    expected_ids = tuple(
        sorted(candidate.offer_id for candidate in candidates)
    )
    expected_set = set(expected_ids)
    candidate_by_id = {
        candidate.offer_id: candidate for candidate in candidates
    }
    errors: list[str] = []
    issue_codes: list[str] = []
    if not isinstance(payload, list):
        _raise_validation(
            stage="matches_validation",
            errors=["matches must be an array."],
            issue_codes=["match_count_invalid"],
        )
    assert isinstance(payload, list)
    if len(payload) != len(expected_ids):
        errors.append("Match count differs from the candidate count.")
        issue_codes.append("match_count_invalid")

    output_ids: list[str] = []
    parsed_by_id: dict[str, CandidateMatch] = {}
    for index, item in enumerate(payload):
        prefix = f"matches[{index}]"
        if not isinstance(item, Mapping):
            errors.append(f"{prefix} must be an object.")
            issue_codes.append("match_fields_invalid")
            continue
        if set(item) != MATCH_FIELDS_V2:
            errors.append(f"{prefix} has invalid fields.")
            issue_codes.append("match_fields_invalid")

        offer_id = item.get("offerId")
        if not isinstance(offer_id, str) or not offer_id:
            errors.append(f"{prefix}.offerId is invalid.")
            issue_codes.append("match_offer_bijection_invalid")
            continue
        output_ids.append(offer_id)

        try:
            classification = CandidateClassification(
                item.get("classification")
            )
        except (TypeError, ValueError):
            errors.append(f"{prefix}.classification is invalid.")
            issue_codes.append("match_classification_invalid")
            classification = CandidateClassification.IRRELEVANT

        semantic_score_raw = item.get("semanticScore")
        if (
            not _is_number(semantic_score_raw)
            or not 0 <= float(semantic_score_raw) <= 100
        ):
            errors.append(f"{prefix}.semanticScore is outside 0..100.")
            issue_codes.append("match_score_out_of_range")
            semantic_score = 0.0
        else:
            semantic_score = float(semantic_score_raw)

        confidence_raw = item.get("confidence")
        if (
            not _is_number(confidence_raw)
            or not 0 <= float(confidence_raw) <= 1
        ):
            errors.append(f"{prefix}.confidence is outside 0..1.")
            issue_codes.append("match_confidence_out_of_range")
            confidence = 0.0
        else:
            confidence = float(confidence_raw)

        candidate = candidate_by_id.get(offer_id)
        if candidate is None:
            continue
        parsed_by_id[offer_id] = CandidateMatch(
            offer_id=offer_id,
            candidate_signals=candidate.candidate_signals,
            material_differences=(),
            consumer_warnings=(),
            classification=classification,
            semantic_score=semantic_score,
            confidence=confidence,
            matched_attributes=(),
            differing_attributes=(),
            substitution_changes=(),
            short_reason="semantic_classification",
        )

    counts = Counter(output_ids)
    if (
        any(count != 1 for count in counts.values())
        or set(output_ids) != expected_set
        or len(output_ids) != len(expected_ids)
    ):
        errors.append(
            "Match offerId values must be an exact candidate bijection."
        )
        issue_codes.append("match_offer_bijection_invalid")
    _raise_validation(
        stage="matches_validation",
        errors=errors,
        issue_codes=issue_codes,
    )
    return tuple(parsed_by_id[offer_id] for offer_id in expected_ids)


def _validate_variant_decision(
    payload: object,
    *,
    candidates: Sequence[MatcherCandidate],
) -> tuple[
    tuple[tuple[str, ...], ...],
    VariantResolutionStatus,
    float,
]:
    expected_ids = tuple(
        sorted(candidate.offer_id for candidate in candidates)
    )
    expected_set = set(expected_ids)
    if not isinstance(payload, Mapping):
        raise MatcherValidationError(
            ["variantDecision must be an object."],
            stage="variant_groups_validation",
            issue_codes=("variant_decision_fields_invalid",),
            issue_count=1,
        )
    if set(payload) != VARIANT_DECISION_FIELDS_V2:
        raise MatcherValidationError(
            ["variantDecision has invalid fields."],
            stage="variant_groups_validation",
            issue_codes=("variant_decision_fields_invalid",),
            issue_count=1,
        )

    group_errors: list[str] = []
    group_issue_codes: list[str] = []
    groups_payload = payload.get("groups")
    if not isinstance(groups_payload, list) or not groups_payload:
        group_errors.append("variantDecision.groups must not be empty.")
        group_issue_codes.append("variant_groups_empty")
        groups_payload = []

    all_members: list[str] = []
    parsed_groups: list[tuple[str, ...]] = []
    for index, group_payload in enumerate(groups_payload):
        prefix = f"variantDecision.groups[{index}]"
        if not isinstance(group_payload, Mapping):
            group_errors.append(f"{prefix} must be an object.")
            group_issue_codes.append("variant_group_fields_invalid")
            continue
        if set(group_payload) != VARIANT_GROUP_FIELDS_V2:
            group_errors.append(f"{prefix} has invalid fields.")
            group_issue_codes.append("variant_group_fields_invalid")
        members_payload = group_payload.get("memberOfferIds")
        if not isinstance(members_payload, list) or not members_payload:
            group_errors.append(f"{prefix}.memberOfferIds must not be empty.")
            group_issue_codes.append(
                "variant_group_offer_bijection_invalid"
            )
            continue
        members: list[str] = []
        for member in members_payload:
            if not isinstance(member, str) or member not in expected_set:
                group_errors.append(
                    f"{prefix}.memberOfferIds contains an unknown offerId."
                )
                group_issue_codes.append(
                    "variant_group_offer_bijection_invalid"
                )
                continue
            members.append(member)
            all_members.append(member)
        if len(members) != len(set(members)):
            group_errors.append(
                f"{prefix}.memberOfferIds contains duplicates."
            )
            group_issue_codes.extend(
                (
                    "variant_group_overlap",
                    "variant_group_offer_bijection_invalid",
                )
            )
        if members:
            parsed_groups.append(tuple(sorted(set(members))))

    counts = Counter(all_members)
    if any(count > 1 for count in counts.values()):
        group_errors.append("variantDecision groups overlap.")
        group_issue_codes.append("variant_group_overlap")
    if (
        set(all_members) != expected_set
        or len(all_members) != len(expected_ids)
    ):
        group_errors.append(
            "variantDecision groups must cover every candidate exactly once."
        )
        group_issue_codes.append(
            "variant_group_offer_bijection_invalid"
        )
    _raise_validation(
        stage="variant_groups_validation",
        errors=group_errors,
        issue_codes=group_issue_codes,
    )

    status_errors: list[str] = []
    status_issue_codes: list[str] = []
    try:
        status = VariantResolutionStatus(payload.get("status"))
    except (TypeError, ValueError):
        status_errors.append("variantDecision.status is invalid.")
        status_issue_codes.append("variant_status_invalid")
        status = VariantResolutionStatus.NO_SUITABLE_GROUP

    confidence_raw = payload.get("confidence")
    if (
        not _is_number(confidence_raw)
        or not 0 <= float(confidence_raw) <= 1
    ):
        status_errors.append(
            "variantDecision.confidence is outside 0..1."
        )
        status_issue_codes.append("variant_confidence_out_of_range")
        confidence = 0.0
    else:
        confidence = float(confidence_raw)

    canonical_groups = tuple(sorted(parsed_groups))
    if (
        status == VariantResolutionStatus.CLARIFICATION_REQUIRED
        and len(canonical_groups) < 2
    ):
        status_errors.append(
            "clarification_required needs at least two semantic groups."
        )
        status_issue_codes.append(
            "clarification_requires_multiple_groups"
        )
    _raise_validation(
        stage="variant_status_validation",
        errors=status_errors,
        issue_codes=status_issue_codes,
    )
    return canonical_groups, status, confidence


def _unique_group_labels(
    *,
    family: str,
    groups: Sequence[tuple[str, ...]],
    candidates: Sequence[MatcherCandidate],
) -> tuple[str, ...]:
    by_id = {candidate.offer_id: candidate for candidate in candidates}
    bases: list[str] = []
    for members in groups:
        representative = by_id[members[0]]
        codes = {
            candidate_variant_code(family, by_id[offer_id].name)
            for offer_id in members
        }
        code = next(iter(codes)) if len(codes) == 1 else "unknown"
        bases.append(
            app_group_label(
                family,
                code,
                representative.name,
            )
        )
    totals = Counter(label.casefold() for label in bases)
    seen: Counter[str] = Counter()
    labels: list[str] = []
    for label in bases:
        folded = label.casefold()
        seen[folded] += 1
        if totals[folded] == 1:
            labels.append(label)
        else:
            labels.append(f"{label} — вариант {seen[folded]}")
    return tuple(labels)


def _trusted_adapter(
    *,
    original_query: str,
    candidates: Sequence[MatcherCandidate],
    groups: Sequence[tuple[str, ...]],
    status: VariantResolutionStatus,
    confidence: float,
) -> tuple[ShoppingIntent, ValidatedVariantProposal]:
    try:
        intent = TrustedIntentBuilder().build(original_query)
        labels = _unique_group_labels(
            family=intent.product_type,
            groups=groups,
            candidates=candidates,
        )
        proposal_groups = tuple(
            VariantProposalGroup(
                label=label,
                member_offer_ids=tuple(members),
                differences=(),
            )
            for label, members in zip(labels, groups, strict=True)
        )
        clarification: VariantProposalClarification | None = None
        if status == VariantResolutionStatus.CLARIFICATION_REQUIRED:
            if len(proposal_groups) > 6:
                raise ValueError(
                    "Too many app-owned clarification options."
                )
            clarification = VariantProposalClarification(
                question=APP_CLARIFICATION_QUESTION,
                options=tuple(
                    VariantProposalOption(
                        label=group.label,
                        member_offer_ids=group.member_offer_ids,
                        choose_best_value=False,
                    )
                    for group in proposal_groups
                ),
            )
            intent = replace(
                intent,
                clarification_needed=True,
                clarification_question=APP_CLARIFICATION_QUESTION,
            )
        # This stable compatibility value is application-created only so the
        # legacy internal/replay validator can revalidate the trusted payload.
        # ProductVariantResolver never consults it.
        compatibility_selected_offer_id = (
            groups[0][0]
            if status == VariantResolutionStatus.RESOLVED
            else None
        )
        proposal = ValidatedVariantProposal(
            product_family=intent.product_type,
            groups=proposal_groups,
            selected_offer_id=compatibility_selected_offer_id,
            status=status,
            confidence=confidence,
            reason_codes=(),
            clarification=clarification,
        )
        return intent, proposal
    except Exception as exc:
        if isinstance(exc, MatcherValidationError):
            raise
        raise MatcherValidationError(
            ["Trusted semantic decision adaptation failed."],
            stage="trusted_adapter",
            issue_codes=("trusted_adapter_failed",),
            issue_count=1,
        ) from exc


class SemanticDecisionV2Validator:
    """Validate minimal provider decisions and attach trusted app facts."""

    def validate_matches_only(
        self,
        raw_output: str,
        *,
        candidates: Sequence[MatcherCandidate],
    ) -> tuple[CandidateMatch, ...]:
        payload = _parse_root(
            raw_output,
            expected_fields=frozenset({"matches"}),
        )
        return _validate_matches(
            payload["matches"],
            candidates=candidates,
        )

    def validate(
        self,
        raw_output: str,
        *,
        original_query: str,
        candidates: Sequence[MatcherCandidate],
    ) -> tuple[
        ShoppingIntent,
        tuple[CandidateMatch, ...],
        ValidatedVariantProposal,
    ]:
        payload = _parse_root(
            raw_output,
            expected_fields=frozenset(
                {
                    "matches",
                    "variantDecision",
                }
            ),
        )
        matches = _validate_matches(
            payload["matches"],
            candidates=candidates,
        )
        groups, status, confidence = _validate_variant_decision(
            payload["variantDecision"],
            candidates=candidates,
        )
        intent, proposal = _trusted_adapter(
            original_query=original_query,
            candidates=candidates,
            groups=groups,
            status=status,
            confidence=confidence,
        )
        return intent, matches, proposal
