from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import replace
from typing import Iterable, Sequence

from .clarification_models import SzmzhQueryState, UserVariantDecision
from .matcher_errors import MatcherValidationError
from .matcher_models import (
    CandidateClassification,
    CandidateSignals,
    MilkFatSubstitute,
    MilkProcessingMethod,
    ShoppingIntent,
)
from .milk_variant_policy import (
    ULTRA_FALLBACK_EXPLANATION,
    ULTRA_MATERIAL_DIFFERENCE,
    MilkVariantIntent,
    parse_milk_variant_intent,
    primary_group_priority,
)
from .variant_models import (
    DifferenceSeverity,
    DifferenceSource,
    ResolverInput,
    ValidatedVariantProposal,
    VariantCandidateAssignment,
    VariantCandidateInput,
    VariantClarification,
    VariantClarificationOption,
    VariantDifference,
    VariantGroup,
    VariantResolution,
    VariantResolutionStatus,
)
from .variant_family_policy import (
    app_group_label,
    candidate_variant_code,
    choose_group,
    group_members_by_app_policy,
)


PRODUCT_VARIANT_RESOLVER_VERSION = "product-variant-resolver-v1.6"
UNKNOWN_PROCESSING_EXPLANATION = (
    "Способ обработки в названии товара не указан"
)
SZMZH_PERMISSION_QUESTION = "Можно ли подбирать молоко с СЗМЖ?"


def _group_id(product_family: str, offer_ids: Iterable[str]) -> str:
    canonical_ids = tuple(sorted(offer_ids))
    digest = hashlib.sha256(
        (
            PRODUCT_VARIANT_RESOLVER_VERSION
            + "\0"
            + product_family.strip().casefold()
            + "\0"
            + "\0".join(canonical_ids)
        ).encode("utf-8")
    ).hexdigest()[:20]
    return f"variant-{digest}"


def _append_difference(
    values: list[VariantDifference],
    difference: VariantDifference,
) -> None:
    if difference.code not in {value.code for value in values}:
        values.append(difference)


def _milk_group_key(signals: CandidateSignals) -> str:
    parts = [f"processing:{signals.processing_method.value}"]
    if signals.baked:
        parts.append("baked")
    if signals.lactose_free:
        parts.append("lactose_free")
    if signals.child_product:
        age = (
            signals.child_age_restriction.minimum_age_months
            if signals.child_age_restriction
            else "unknown"
        )
        parts.append(f"child:{age}")
    if signals.vitamin_enriched:
        parts.append("vitamin_enriched")
    if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
        parts.append("szmzh")
    elif signals.milk_fat_substitute == MilkFatSubstitute.SUSPECTED:
        parts.append("suspected_milk_fat_marker")
    return "|".join(parts)


def _milk_group_label(signals: CandidateSignals) -> str:
    labels: list[str] = []
    if signals.baked:
        labels.append("Топлёное молоко")
    elif signals.lactose_free:
        labels.append("Безлактозное молоко")
    elif signals.child_product:
        labels.append("Детское молоко")
    elif signals.processing_method == MilkProcessingMethod.PASTEURIZED:
        labels.append("Пастеризованное молоко")
    elif signals.processing_method == MilkProcessingMethod.ULTRA_PASTEURIZED:
        labels.append("Ультрапастеризованное молоко")
    elif signals.processing_method == MilkProcessingMethod.STERILIZED:
        labels.append("Стерилизованное молоко")
    else:
        labels.append("Молоко без указанного способа обработки")
    if signals.vitamin_enriched:
        labels.append("витаминизированное")
    if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
        labels.append("СЗМЖ")
    elif signals.milk_fat_substitute == MilkFatSubstitute.SUSPECTED:
        labels.append("маркировка состава требует проверки")
    return ", ".join(labels)


def _milk_pairwise_differences(
    *,
    intent: ShoppingIntent,
    selected: CandidateSignals,
    alternative: CandidateSignals,
    request: MilkVariantIntent | None = None,
) -> tuple[VariantDifference, ...]:
    """Describe an alternative relative to the actual selected milk group."""

    values: list[VariantDifference] = []
    request = request or parse_milk_variant_intent(intent)
    if (
        request.is_generic
        and selected.processing_method == MilkProcessingMethod.PASTEURIZED
        and alternative.processing_method
        == MilkProcessingMethod.ULTRA_PASTEURIZED
    ):
        _append_difference(
            values,
            VariantDifference(
                code="ultra_pasteurized_processing",
                description=ULTRA_MATERIAL_DIFFERENCE,
                severity=DifferenceSeverity.NOTABLE,
                consent_required=False,
                source=DifferenceSource.VERIFIED_DOMAIN,
            ),
        )
    if (
        alternative.milk_fat_substitute == MilkFatSubstitute.CONTAINS
        and selected.milk_fat_substitute != MilkFatSubstitute.CONTAINS
        and request.milk_fat_substitute != MilkFatSubstitute.NONE
    ):
        _append_difference(
            values,
            VariantDifference(
                code="contains_milk_fat_substitute",
                description="содержит заменитель молочного жира (СЗМЖ)",
                severity=DifferenceSeverity.MATERIAL,
                consent_required=True,
                source=DifferenceSource.VERIFIED_DOMAIN,
            ),
        )
    return tuple(values)


def _has_typed_answer(decision: UserVariantDecision | None) -> bool:
    return bool(
        decision is not None
        and (
            decision.allowed_group_ids
            or decision.choose_best
            or decision.szmzh_state is not None
        )
    )


def _status_override(
    resolution: VariantResolution,
    *,
    status: VariantResolutionStatus,
    reason_code: str,
    clarification: VariantClarification | None = None,
) -> VariantResolution:
    return replace(
        resolution,
        selected_group_id=None,
        status=status,
        confidence=(
            0.5
            if status == VariantResolutionStatus.CLARIFICATION_REQUIRED
            else 0.0
        ),
        reason_codes=(reason_code,),
        clarification=clarification,
        user_explanation=None,
    )


def _generic_clarification(
    groups: Sequence[VariantGroup],
) -> VariantClarification:
    return VariantClarification(
        question="Какой вариант вам нужен?",
        options=tuple(
            VariantClarificationOption(
                label=group.label,
                group_ids=(group.group_id,),
                choose_best_value=False,
            )
            for group in sorted(groups, key=lambda value: value.group_id)
        ),
    )


def _szmzh_clarification(
    groups: Sequence[VariantGroup],
    assignments: Sequence[VariantCandidateAssignment],
) -> VariantClarification:
    signal_by_group = {
        assignment.group_id: assignment.candidate_signals
        for assignment in assignments
    }
    with_szmzh = tuple(
        sorted(
            group.group_id
            for group in groups
            if signal_by_group[group.group_id].milk_fat_substitute
            == MilkFatSubstitute.CONTAINS
        )
    )
    without_szmzh = tuple(
        sorted(
            group.group_id
            for group in groups
            if signal_by_group[group.group_id].milk_fat_substitute
            not in {
                MilkFatSubstitute.CONTAINS,
                MilkFatSubstitute.SUSPECTED,
            }
        )
    )
    return VariantClarification(
        question=SZMZH_PERMISSION_QUESTION,
        options=(
            VariantClarificationOption(
                label="Да, можно",
                group_ids=with_szmzh,
                choose_best_value=False,
            ),
            VariantClarificationOption(
                label="Нет, только без СЗМЖ",
                group_ids=without_szmzh,
                choose_best_value=False,
            ),
        ),
    )


def _application_groups(
    *,
    family: str,
    proposal: ValidatedVariantProposal | None,
    candidates: Sequence[VariantCandidateInput],
) -> tuple[
    tuple[VariantGroup, ...],
    tuple[VariantCandidateAssignment, ...],
    dict[str, str],
]:
    """Build labels/groups without provider prose or selectedOfferId."""

    candidates_by_id = {candidate.offer_id: candidate for candidate in candidates}
    known_family = family in {"огурцы", "кофе", "рыба"}
    grouped: list[tuple[str, tuple[VariantCandidateInput, ...]]] = []
    if known_family:
        grouped = list(
            group_members_by_app_policy(
                family=family,
                candidates=candidates,
            ).items()
        )
    else:
        if proposal is None:
            raise MatcherValidationError(
                ["A provider proposal is required for an unknown family."]
            )
        for index, proposed in enumerate(proposal.groups):
            members = tuple(
                candidates_by_id[offer_id]
                for offer_id in sorted(proposed.member_offer_ids)
            )
            grouped.append((f"provider_group_{index + 1}", members))

    groups: list[VariantGroup] = []
    offer_to_group: dict[str, str] = {}
    group_codes: dict[str, str] = {}
    for code, members in grouped:
        offer_ids = tuple(member.offer_id for member in members)
        group_id = _group_id(family, offer_ids)
        representative = members[0]
        group = VariantGroup(
            group_id=group_id,
            label=app_group_label(
                family,
                (
                    code
                    if known_family
                    else candidate_variant_code(
                        family,
                        representative.name,
                    )
                ),
                representative.name,
            ),
            member_offer_ids=offer_ids,
            differences=(),
        )
        groups.append(group)
        group_codes[group_id] = code
        for offer_id in group.member_offer_ids:
            offer_to_group[offer_id] = group_id

    assignments = tuple(
        VariantCandidateAssignment(
            offer_id=candidate.offer_id,
            group_id=offer_to_group[candidate.offer_id],
            candidate_signals=candidate.candidate_signals,
            classification=candidate.classification,
        )
        for candidate in sorted(candidates, key=lambda value: value.offer_id)
    )
    return (
        tuple(sorted(groups, key=lambda group: group.group_id)),
        assignments,
        group_codes,
    )


class ProductVariantResolver:
    """Resolve semantic groups before any availability or price is supplied."""

    def resolve(self, resolver_input: ResolverInput) -> VariantResolution:
        candidates = tuple(resolver_input.candidates)
        ids = [candidate.offer_id for candidate in candidates]
        if not candidates or len(ids) != len(set(ids)):
            raise MatcherValidationError(
                ["Variant candidates are empty or contain duplicate offerId."]
            )

        decision = resolver_input.user_decision
        milk_intent = parse_milk_variant_intent(
            resolver_input.intent,
            szmzh_state_override=(
                decision.szmzh_state if decision is not None else None
            ),
        )
        if milk_intent.is_milk_query:
            proposal = resolver_input.proposal
            if (
                proposal is not None
                and proposal.status
                == VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                return _status_override(
                    self._resolve_milk(
                        intent=resolver_input.intent,
                        candidates=candidates,
                        decision=None,
                    ),
                    status=VariantResolutionStatus.NO_SUITABLE_GROUP,
                    reason_code="provider_reported_no_suitable_group",
                )
            if decision is not None and decision.choose_best:
                raise MatcherValidationError(
                    [
                        "choose_best is unavailable for the milk "
                        "variant policy."
                    ]
                )
            resolution = self._resolve_milk(
                intent=resolver_input.intent,
                candidates=candidates,
                decision=decision,
            )
            if (
                proposal is not None
                and proposal.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
                and not _has_typed_answer(decision)
                and resolution.status
                != VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                if (
                    resolution.status
                    == VariantResolutionStatus.CLARIFICATION_REQUIRED
                ):
                    return resolution
                usable_group_ids = {
                    assignment.group_id
                    for assignment in resolution.candidate_assignments
                    if assignment.classification
                    not in {
                        CandidateClassification.DISTANT_ALTERNATIVE,
                        CandidateClassification.IRRELEVANT,
                    }
                }
                usable_groups = tuple(
                    group
                    for group in resolution.groups
                    if group.group_id in usable_group_ids
                )
                if len(usable_groups) < 2:
                    return _status_override(
                        resolution,
                        status=VariantResolutionStatus.NO_SUITABLE_GROUP,
                        reason_code=(
                            "clarification_has_fewer_than_two_safe_options"
                        ),
                    )
                return _status_override(
                    resolution,
                    status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
                    reason_code="provider_status_requires_clarification",
                    clarification=_generic_clarification(usable_groups),
                )
            return resolution
        family = resolver_input.intent.product_type.strip() or "товар"
        supported_app_family = family in {"огурцы", "кофе", "рыба"}
        if (
            resolver_input.proposal is not None
            and resolver_input.proposal.status
            == VariantResolutionStatus.NO_SUITABLE_GROUP
        ):
            if supported_app_family:
                groups, assignments, _ = _application_groups(
                    family=family,
                    proposal=None,
                    candidates=candidates,
                )
            else:
                audit_group_id = _group_id(family, ids)
                groups = (
                    VariantGroup(
                        group_id=audit_group_id,
                        label="Подходящая разновидность не найдена",
                        member_offer_ids=tuple(sorted(ids)),
                        differences=(),
                    ),
                )
                assignments = tuple(
                    VariantCandidateAssignment(
                        offer_id=candidate.offer_id,
                        group_id=audit_group_id,
                        candidate_signals=candidate.candidate_signals,
                        classification=candidate.classification,
                    )
                    for candidate in sorted(
                        candidates,
                        key=lambda value: value.offer_id,
                    )
                )
            return VariantResolution(
                product_family=family,
                groups=groups,
                candidate_assignments=assignments,
                selected_group_id=None,
                status=VariantResolutionStatus.NO_SUITABLE_GROUP,
                confidence=0.0,
                reason_codes=("provider_reported_no_suitable_group",),
                group_differences=(),
                clarification=None,
                user_explanation=None,
                policy_version=PRODUCT_VARIANT_RESOLVER_VERSION,
            )
        if resolver_input.proposal is None and not supported_app_family:
            group_id = _group_id(family, ids)
            group = VariantGroup(
                group_id=group_id,
                label="Разновидность не определена",
                member_offer_ids=tuple(sorted(ids)),
                differences=(),
            )
            return VariantResolution(
                product_family=family,
                groups=(group,),
                candidate_assignments=tuple(
                    VariantCandidateAssignment(
                        offer_id=candidate.offer_id,
                        group_id=group_id,
                        candidate_signals=candidate.candidate_signals,
                        classification=candidate.classification,
                    )
                    for candidate in sorted(
                        candidates,
                        key=lambda value: value.offer_id,
                    )
                ),
                selected_group_id=None,
                status=VariantResolutionStatus.NO_SUITABLE_GROUP,
                confidence=0.0,
                reason_codes=("variant_proposal_unavailable",),
                group_differences=(),
                clarification=None,
                user_explanation=None,
                policy_version=PRODUCT_VARIANT_RESOLVER_VERSION,
            )

        groups, assignments, group_codes = _application_groups(
            family=family,
            proposal=resolver_input.proposal,
            candidates=candidates,
        )
        if (
            not supported_app_family
            and resolver_input.proposal is not None
            and resolver_input.proposal.status
            == VariantResolutionStatus.CLARIFICATION_REQUIRED
        ):
            return VariantResolution(
                product_family=family,
                groups=groups,
                candidate_assignments=assignments,
                selected_group_id=None,
                status=VariantResolutionStatus.NO_SUITABLE_GROUP,
                confidence=0.0,
                reason_codes=(
                    "unknown_family_clarification_is_not_supported",
                ),
                group_differences=(),
                clarification=None,
                user_explanation=None,
                policy_version=PRODUCT_VARIANT_RESOLVER_VERSION,
            )
        allowed_group_ids = (
            decision.allowed_group_ids
            if decision is not None and decision.allowed_group_ids
            else None
        )
        if decision is not None and decision.szmzh_state is not None:
            raise MatcherValidationError(
                ["A СЗМЖ decision is valid only for a milk query."]
            )
        if decision is not None and decision.choose_best:
            allowed = set(decision.allowed_group_ids)
            known = {group.group_id for group in groups}
            if family != "рыба" or not allowed or not allowed <= known:
                raise MatcherValidationError(
                    [
                        "choose_best is unavailable without a scoped "
                        "application fish policy."
                    ]
                )
            usable = {
                assignment.group_id
                for assignment in assignments
                if assignment.classification
                not in {
                    CandidateClassification.DISTANT_ALTERNATIVE,
                    CandidateClassification.IRRELEVANT,
                }
            }
            if not allowed <= usable:
                raise MatcherValidationError(
                    [
                        "Scoped fish economic choice contains an "
                        "ineligible semantic group."
                    ]
                )
            forms = {
                group_codes[group_id].split(":", 1)[0]
                for group_id in allowed
            }
            if len(forms) != 1:
                raise MatcherValidationError(
                    [
                        "Scoped fish economic choice cannot cross "
                        "product forms."
                    ]
                )
            selected_members = tuple(
                sorted(
                    offer_id
                    for group in groups
                    if group.group_id in allowed
                    for offer_id in group.member_offer_ids
                )
            )
            if not selected_members:
                raise MatcherValidationError(
                    ["Scoped fish economic choice is empty."]
                )
            selected_group_id = _group_id(
                "рыба:scoped-economic-choice",
                selected_members,
            )
            selected_group = VariantGroup(
                group_id=selected_group_id,
                label="Выбранная форма рыбы",
                member_offer_ids=selected_members,
                differences=(),
            )
            groups = (
                *(
                    group
                    for group in groups
                    if group.group_id not in allowed
                ),
                selected_group,
            )
            assignments = tuple(
                (
                    replace(
                        assignment,
                        group_id=selected_group_id,
                    )
                    if assignment.group_id in allowed
                    else assignment
                )
                for assignment in assignments
            )
            return VariantResolution(
                product_family=family,
                groups=tuple(
                    sorted(groups, key=lambda group: group.group_id)
                ),
                candidate_assignments=assignments,
                selected_group_id=selected_group_id,
                status=VariantResolutionStatus.RESOLVED,
                confidence=1.0,
                reason_codes=(
                    "scoped_fish_economic_choice_authorized",
                ),
                group_differences=(),
                clarification=None,
                user_explanation=None,
                policy_version=PRODUCT_VARIANT_RESOLVER_VERSION,
            )
        selection = choose_group(
            intent=resolver_input.intent,
            groups=groups,
            candidates=candidates,
            group_codes=group_codes,
            allowed_group_ids=allowed_group_ids,
            force_clarification=(
                resolver_input.proposal is not None
                and resolver_input.proposal.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
                and not _has_typed_answer(decision)
            ),
        )
        return VariantResolution(
            product_family=family,
            groups=groups,
            candidate_assignments=assignments,
            selected_group_id=selection.selected_group_id,
            status=selection.status,
            confidence=(
                1.0
                if selection.status == VariantResolutionStatus.RESOLVED
                else 0.5
                if selection.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
                else 0.0
            ),
            reason_codes=selection.reason_codes,
            group_differences=(),
            clarification=selection.clarification,
            user_explanation=None,
            policy_version=PRODUCT_VARIANT_RESOLVER_VERSION,
        )

    def _resolve_milk(
        self,
        *,
        intent: ShoppingIntent,
        candidates: Sequence[VariantCandidateInput],
        decision: UserVariantDecision | None = None,
    ) -> VariantResolution:
        if (
            decision is not None
            and decision.szmzh_state
            in {
                SzmzhQueryState.UNSPECIFIED,
                SzmzhQueryState.CLARIFICATION_REQUIRED,
            }
        ):
            raise MatcherValidationError(
                ["The СЗМЖ clarification answer is not actionable."]
            )
        if (
            decision is not None
            and decision.allowed_group_ids
            and decision.szmzh_state is not None
        ):
            raise MatcherValidationError(
                ["A user variant decision mixes unrelated answer types."]
            )
        request = parse_milk_variant_intent(
            intent,
            szmzh_state_override=(
                decision.szmzh_state if decision is not None else None
            ),
        )
        grouped: dict[str, list[VariantCandidateInput]] = defaultdict(list)
        for candidate in candidates:
            grouped[_milk_group_key(candidate.candidate_signals)].append(
                candidate
            )

        groups: list[VariantGroup] = []
        assignments: list[VariantCandidateAssignment] = []
        group_priority: dict[str, int] = {}
        for members in grouped.values():
            sorted_members = tuple(
                sorted(members, key=lambda value: value.offer_id)
            )
            representative = sorted_members[0].candidate_signals
            offer_ids = tuple(
                candidate.offer_id for candidate in sorted_members
            )
            group_id = _group_id("молоко", offer_ids)
            group = VariantGroup(
                group_id=group_id,
                label=_milk_group_label(representative),
                member_offer_ids=offer_ids,
                differences=(),
            )
            groups.append(group)
            priorities = [
                primary_group_priority(
                    request,
                    candidate.candidate_signals,
                )
                for candidate in sorted_members
                if candidate.classification
                not in (
                    CandidateClassification.DISTANT_ALTERNATIVE,
                    CandidateClassification.IRRELEVANT,
                )
            ]
            usable = [priority for priority in priorities if priority is not None]
            if usable:
                group_priority[group_id] = min(usable)
            assignments.extend(
                VariantCandidateAssignment(
                    offer_id=candidate.offer_id,
                    group_id=group_id,
                    candidate_signals=candidate.candidate_signals,
                    classification=candidate.classification,
                )
                for candidate in sorted_members
            )

        if decision is not None and decision.allowed_group_ids:
            allowed = set(decision.allowed_group_ids)
            known = {group.group_id for group in groups}
            if not allowed <= known:
                raise MatcherValidationError(
                    ["User decision contains an unknown milk group."]
                )
            group_priority = {
                group_id: priority
                for group_id, priority in group_priority.items()
                if group_id in allowed
            }

        selected_group_id = (
            min(
                group_priority,
                key=lambda group_id: (
                    group_priority[group_id],
                    group_id,
                ),
            )
            if group_priority
            else None
        )
        status = (
            VariantResolutionStatus.RESOLVED
            if selected_group_id is not None
            else VariantResolutionStatus.NO_SUITABLE_GROUP
        )
        clarification: VariantClarification | None = None
        if (
            request.szmzh_query_state
            == SzmzhQueryState.CLARIFICATION_REQUIRED
        ):
            selected_group_id = None
            status = VariantResolutionStatus.CLARIFICATION_REQUIRED
            clarification = _szmzh_clarification(groups, assignments)
        reason_codes = ["milk_deterministic_policy_applied"]
        user_explanation: str | None = None
        selected_group = next(
            (
                group
                for group in groups
                if group.group_id == selected_group_id
            ),
            None,
        )
        if selected_group is not None:
            selected_signals = next(
                assignment.candidate_signals
                for assignment in assignments
                if assignment.group_id == selected_group_id
            )
            processing = selected_signals.processing_method
            reason_codes.append(
                f"selected_processing_{processing.value}"
            )
            selected_priority = group_priority[selected_group_id]
            if request.is_generic:
                if processing == MilkProcessingMethod.PASTEURIZED:
                    reason_codes.append(
                        "generic_milk_prefers_ordinary_processing"
                    )
                elif processing == MilkProcessingMethod.UNKNOWN:
                    reason_codes.append(
                        "generic_milk_processing_not_stated"
                    )
                    user_explanation = UNKNOWN_PROCESSING_EXPLANATION + "."
                elif (
                    processing
                    == MilkProcessingMethod.ULTRA_PASTEURIZED
                    and selected_priority >= 10
                ):
                    reason_codes.append(
                        "ordinary_milk_unavailable_ultra_fallback"
                    )
                    user_explanation = ULTRA_FALLBACK_EXPLANATION
            else:
                reason_codes.append("explicit_milk_variant_respected")

        if selected_group is not None:
            selected_signals = next(
                assignment.candidate_signals
                for assignment in assignments
                if assignment.group_id == selected_group.group_id
            )
            groups = [
                replace(
                    group,
                    differences=(
                        ()
                        if group.group_id == selected_group.group_id
                        else _milk_pairwise_differences(
                            intent=intent,
                            selected=selected_signals,
                            alternative=next(
                                assignment.candidate_signals
                                for assignment in assignments
                                if assignment.group_id == group.group_id
                            ),
                            request=request,
                        )
                    ),
                )
                for group in groups
            ]

        all_differences = tuple(
            sorted(
                {
                    (
                        difference.code,
                        difference.description,
                        difference.severity,
                        difference.consent_required,
                        difference.source,
                    ): difference
                    for group in groups
                    for difference in group.differences
                }.values(),
                key=lambda difference: difference.code,
            )
        )
        return VariantResolution(
            product_family="молоко",
            groups=tuple(sorted(groups, key=lambda group: group.group_id)),
            candidate_assignments=tuple(
                sorted(assignments, key=lambda value: value.offer_id)
            ),
            selected_group_id=selected_group_id,
            status=status,
            confidence=1.0 if selected_group_id is not None else 0.0,
            reason_codes=tuple(reason_codes),
            group_differences=all_differences,
            clarification=clarification,
            user_explanation=user_explanation,
            policy_version=PRODUCT_VARIANT_RESOLVER_VERSION,
        )
