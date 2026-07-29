from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import replace
from typing import Any, Mapping, Sequence

from .clarification_models import (
    SzmzhQueryState,
    parse_szmzh_query_state,
)
from .matcher_errors import MatcherValidationError
from .matcher_models import (
    CandidateClassification,
    CandidateMatch,
    MatcherCandidate,
    MilkFatSubstitute,
    RequestedQuantity,
    ShoppingIntent,
    SubstitutionPolicy,
)
from .trusted_attributes import TrustedIntentBuilder
from .variant_family_policy import (
    APP_CHOOSE_BEST_LABEL,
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
from .variant_validation import (
    VariantOutputValidator,
    contains_technical_user_text,
    normalize_user_text,
)


INTENT_KEYS = {
    "originalQuery",
    "productType",
    "explicitAttributes",
    "preferences",
    "safetyConstraints",
    "requestedQuantity",
    "substitutionPolicy",
    "interpretationConfidence",
    "clarificationNeeded",
    "clarificationQuestion",
}
MATCH_KEYS = {
    "offerId",
    "classification",
    "semanticScore",
    "confidence",
    "materialDifferences",
    "consumerWarnings",
    "matchedAttributes",
    "differingAttributes",
    "substitutionChanges",
    "shortReason",
}

def validate_intent_variant_consistency(
    intent: ShoppingIntent,
    proposal: ValidatedVariantProposal | None,
) -> None:
    """Enforce one clarification state across every internal entry point."""

    proposal_requires_clarification = bool(
        proposal is not None
        and proposal.status
        == VariantResolutionStatus.CLARIFICATION_REQUIRED
    )
    if intent.clarification_needed != proposal_requires_clarification:
        raise MatcherValidationError(
            [
                "ShoppingIntent clarificationNeeded must correspond "
                "exactly to variantProposal.status."
            ]
        )
    if not proposal_requires_clarification:
        return
    proposal_question = (
        proposal.clarification.question
        if proposal is not None
        and proposal.clarification is not None
        else None
    )
    if (
        intent.clarification_question is None
        or proposal_question is None
        or normalize_user_text(intent.clarification_question)
        != normalize_user_text(proposal_question)
    ):
        raise MatcherValidationError(
            [
                "ShoppingIntent clarification must match "
                "variantProposal clarification."
            ]
        )


def _is_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _validate_string_list(
    value: object,
    *,
    field: str,
    errors: list[str],
) -> tuple[str, ...]:
    if not isinstance(value, list):
        errors.append(f"{field} must be an array.")
        return ()
    if len(value) > 50:
        errors.append(f"{field} contains too many values.")
        return ()
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{field}[{index}] must be a non-empty string.")
        elif len(item) > 300:
            errors.append(f"{field}[{index}] is too long.")
        else:
            result.append(item.strip())
    return tuple(result)


def _explicitly_allows_milk_fat_substitute(
    intent: ShoppingIntent | None,
) -> bool:
    if intent is None:
        return False
    text = " ".join(
        (
            intent.original_query,
            *intent.explicit_attributes,
            *intent.preferences,
        )
    )
    return parse_szmzh_query_state(text) in {
        SzmzhQueryState.PERMITTED,
        SzmzhQueryState.REQUIRED,
    }


def _unknown_markers(candidate: MatcherCandidate) -> tuple[str, ...]:
    prefix = "unknown_marker:"
    return tuple(
        warning[len(prefix) :]
        for warning in candidate.candidate_signals.signal_warnings
        if warning.startswith(prefix)
    )


def _unknown_marker_is_safely_referenced(marker: str, text: str) -> bool:
    folded = text.casefold()
    marker_folded = marker.casefold()
    if marker_folded not in folded:
        return True
    if text.strip().casefold() == marker_folded:
        return True
    safe_phrases = (
        "неизвестн",
        "не интерпрет",
        "без интерпретац",
        "без расшифров",
        "значение не определ",
        "значение неизвест",
    )
    if any(phrase in folded for phrase in safe_phrases):
        return True
    invented_meaning_cues = (
        "означает",
        "расшифров",
        "то есть",
        "— это",
        "- это",
        "=",
        "заменител",
        "растительн",
    )
    return not any(cue in folded for cue in invented_meaning_cues)


def _trusted_intent(
    *,
    original_query: str,
    provider_intent: ShoppingIntent,
) -> ShoppingIntent:
    """Discard provider prose while retaining a machine clarification flag."""

    trusted = TrustedIntentBuilder().build(original_query)
    if not provider_intent.clarification_needed:
        return trusted
    return replace(
        trusted,
        clarification_needed=True,
        clarification_question=APP_CLARIFICATION_QUESTION,
    )


def sanitize_variant_proposal(
    *,
    proposal: ValidatedVariantProposal,
    intent: ShoppingIntent,
    candidates: Sequence[MatcherCandidate],
) -> ValidatedVariantProposal:
    """Retain membership/enums/numbers and drop every provider-authored string."""

    by_id = {candidate.offer_id: candidate for candidate in candidates}
    groups: list[VariantProposalGroup] = []
    for proposed in proposal.groups:
        members = tuple(sorted(proposed.member_offer_ids))
        representative = by_id[members[0]]
        codes = {
            candidate_variant_code(intent.product_type, by_id[offer_id].name)
            for offer_id in members
        }
        code = next(iter(codes)) if len(codes) == 1 else "unknown"
        groups.append(
            VariantProposalGroup(
                label=app_group_label(
                    intent.product_type,
                    code,
                    representative.name,
                ),
                member_offer_ids=members,
                differences=(),
            )
        )
    groups_tuple = tuple(
        sorted(groups, key=lambda group: group.member_offer_ids)
    )
    clarification: VariantProposalClarification | None = None
    if proposal.status == VariantResolutionStatus.CLARIFICATION_REQUIRED:
        options = [
            VariantProposalOption(
                label=group.label,
                member_offer_ids=group.member_offer_ids,
                choose_best_value=False,
            )
            for group in groups_tuple
        ]
        options.append(
            VariantProposalOption(
                label=APP_CHOOSE_BEST_LABEL,
                member_offer_ids=(),
                choose_best_value=True,
            )
        )
        clarification = VariantProposalClarification(
            question=APP_CLARIFICATION_QUESTION,
            options=tuple(options),
        )
    return ValidatedVariantProposal(
        product_family=intent.product_type,
        groups=groups_tuple,
        # Retained only for schema/replay compatibility. The resolver never
        # consults this field when selecting an application group.
        selected_offer_id=proposal.selected_offer_id,
        status=proposal.status,
        confidence=proposal.confidence,
        reason_codes=(),
        clarification=clarification,
    )


class MatcherOutputValidator:
    """Deterministic trust boundary for all model-generated output."""

    @staticmethod
    def parse_json(raw_output: str) -> Mapping[str, Any]:
        if not isinstance(raw_output, str) or not raw_output.strip():
            raise MatcherValidationError(["AI output is empty."])
        try:
            payload = json.loads(raw_output)
        except json.JSONDecodeError as exc:
            raise MatcherValidationError(
                [f"AI output is not valid JSON: {exc.msg}."]
            ) from exc
        if not isinstance(payload, Mapping):
            raise MatcherValidationError(
                ["AI output root must be a JSON object."]
            )
        return payload

    def _validate_provider_intent(
        self,
        payload: object,
        *,
        original_query: str,
    ) -> ShoppingIntent:
        errors: list[str] = []
        if not isinstance(payload, Mapping):
            raise MatcherValidationError(
                ["shoppingIntent must be a JSON object."]
            )

        unknown = set(payload) - INTENT_KEYS
        missing = INTENT_KEYS - set(payload)
        if unknown:
            errors.append(
                "shoppingIntent has unknown fields: "
                + ", ".join(sorted(unknown))
                + "."
            )
        if missing:
            errors.append(
                "shoppingIntent is missing fields: "
                + ", ".join(sorted(missing))
                + "."
            )

        returned_query = payload.get("originalQuery")
        if returned_query != original_query:
            errors.append("shoppingIntent.originalQuery was changed.")

        product_type = payload.get("productType")
        if (
            not isinstance(product_type, str)
            or not product_type.strip()
            or len(product_type) > 200
        ):
            errors.append(
                "shoppingIntent.productType must be a non-empty string."
            )
            product_type = ""

        explicit_attributes = _validate_string_list(
            payload.get("explicitAttributes"),
            field="shoppingIntent.explicitAttributes",
            errors=errors,
        )
        preferences = _validate_string_list(
            payload.get("preferences"),
            field="shoppingIntent.preferences",
            errors=errors,
        )
        safety_constraints = _validate_string_list(
            payload.get("safetyConstraints"),
            field="shoppingIntent.safetyConstraints",
            errors=errors,
        )

        requested_payload = payload.get("requestedQuantity")
        requested_quantity: RequestedQuantity | None = None
        if requested_payload is not None:
            if not isinstance(requested_payload, Mapping):
                errors.append(
                    "shoppingIntent.requestedQuantity must be null or an object."
                )
            else:
                expected_quantity_keys = {"raw", "quantity", "unit"}
                if set(requested_payload) != expected_quantity_keys:
                    errors.append(
                        "shoppingIntent.requestedQuantity has invalid fields."
                    )
                raw = requested_payload.get("raw")
                quantity = requested_payload.get("quantity")
                unit = requested_payload.get("unit")
                if not isinstance(raw, str) or not raw.strip():
                    errors.append(
                        "shoppingIntent.requestedQuantity.raw is invalid."
                    )
                if not _is_number(quantity) or float(quantity) <= 0:
                    errors.append(
                        "shoppingIntent.requestedQuantity.quantity is invalid."
                    )
                if not isinstance(unit, str) or not unit.strip():
                    errors.append(
                        "shoppingIntent.requestedQuantity.unit is invalid."
                    )
                if (
                    isinstance(raw, str)
                    and raw.strip()
                    and _is_number(quantity)
                    and float(quantity) > 0
                    and isinstance(unit, str)
                    and unit.strip()
                ):
                    requested_quantity = RequestedQuantity(
                        raw=raw.strip(),
                        quantity=float(quantity),
                        unit=unit.strip(),
                    )

        policy_raw = payload.get("substitutionPolicy")
        try:
            substitution_policy = SubstitutionPolicy(policy_raw)
        except (TypeError, ValueError):
            errors.append("shoppingIntent.substitutionPolicy is unknown.")
            substitution_policy = SubstitutionPolicy.UNSPECIFIED

        interpretation_confidence = payload.get("interpretationConfidence")
        if (
            not _is_number(interpretation_confidence)
            or not 0 <= float(interpretation_confidence) <= 1
        ):
            errors.append(
                "shoppingIntent.interpretationConfidence must be from 0 to 1."
            )
            interpretation_confidence = 0.0

        clarification_needed = payload.get("clarificationNeeded")
        if not isinstance(clarification_needed, bool):
            errors.append(
                "shoppingIntent.clarificationNeeded must be boolean."
            )
            clarification_needed = False

        clarification_question = payload.get("clarificationQuestion")
        if clarification_needed:
            if (
                not isinstance(clarification_question, str)
                or not clarification_question.strip()
                or len(clarification_question) > 300
            ):
                errors.append(
                    "clarificationQuestion must be non-empty when clarification "
                    "is needed."
                )
            elif contains_technical_user_text(clarification_question):
                errors.append(
                    "clarificationQuestion contains technical language."
                )
        elif clarification_question is not None:
            errors.append(
                "clarificationQuestion must be null when clarification is not "
                "needed."
            )

        if errors:
            raise MatcherValidationError(errors)

        return ShoppingIntent(
            original_query=original_query,
            product_type=product_type.strip(),
            explicit_attributes=explicit_attributes,
            preferences=preferences,
            safety_constraints=safety_constraints,
            requested_quantity=requested_quantity,
            substitution_policy=substitution_policy,
            interpretation_confidence=float(interpretation_confidence),
            clarification_needed=clarification_needed,
            clarification_question=(
                clarification_question.strip()
                if isinstance(clarification_question, str)
                else None
            ),
        )

    def validate_intent(
        self,
        payload: object,
        *,
        original_query: str,
    ) -> ShoppingIntent:
        provider_intent = self._validate_provider_intent(
            payload,
            original_query=original_query,
        )
        return _trusted_intent(
            original_query=original_query,
            provider_intent=provider_intent,
        )

    def validate_matches(
        self,
        payload: object,
        *,
        candidates: Sequence[MatcherCandidate],
        intent: ShoppingIntent | None = None,
    ) -> tuple[CandidateMatch, ...]:
        errors: list[str] = []
        if not isinstance(payload, list):
            raise MatcherValidationError(["matches must be a JSON array."])

        expected_ids = [candidate.offer_id for candidate in candidates]
        expected_set = set(expected_ids)
        candidate_by_id = {
            candidate.offer_id: candidate for candidate in candidates
        }
        if len(expected_set) != len(expected_ids):
            raise MatcherValidationError(
                ["Input candidates contain duplicate offerId values."]
            )

        output_ids: list[str] = []
        parsed_by_id: dict[str, CandidateMatch] = {}
        for index, item in enumerate(payload):
            prefix = f"matches[{index}]"
            if not isinstance(item, Mapping):
                errors.append(f"{prefix} must be an object.")
                continue

            unknown_fields = set(item) - MATCH_KEYS
            missing_fields = MATCH_KEYS - set(item)
            if unknown_fields:
                errors.append(
                    f"{prefix} has unknown fields: "
                    + ", ".join(sorted(unknown_fields))
                    + "."
                )
            if missing_fields:
                errors.append(
                    f"{prefix} is missing fields: "
                    + ", ".join(sorted(missing_fields))
                    + "."
                )

            offer_id = item.get("offerId")
            if not isinstance(offer_id, str) or not offer_id:
                errors.append(f"{prefix}.offerId is invalid.")
                continue
            output_ids.append(offer_id)

            classification_raw = item.get("classification")
            try:
                classification = CandidateClassification(classification_raw)
            except (TypeError, ValueError):
                errors.append(f"{prefix}.classification is unknown.")
                classification = CandidateClassification.IRRELEVANT

            semantic_score = item.get("semanticScore")
            if (
                not _is_number(semantic_score)
                or not 0 <= float(semantic_score) <= 100
            ):
                errors.append(
                    f"{prefix}.semanticScore must be from 0 to 100."
                )
                semantic_score = 0.0

            confidence = item.get("confidence")
            if (
                not _is_number(confidence)
                or not 0 <= float(confidence) <= 1
            ):
                errors.append(f"{prefix}.confidence must be from 0 to 1.")
                confidence = 0.0

            material_differences = _validate_string_list(
                item.get("materialDifferences"),
                field=f"{prefix}.materialDifferences",
                errors=errors,
            )
            consumer_warnings = _validate_string_list(
                item.get("consumerWarnings"),
                field=f"{prefix}.consumerWarnings",
                errors=errors,
            )
            matched_attributes = _validate_string_list(
                item.get("matchedAttributes"),
                field=f"{prefix}.matchedAttributes",
                errors=errors,
            )
            differing_attributes = _validate_string_list(
                item.get("differingAttributes"),
                field=f"{prefix}.differingAttributes",
                errors=errors,
            )
            substitution_changes = _validate_string_list(
                item.get("substitutionChanges"),
                field=f"{prefix}.substitutionChanges",
                errors=errors,
            )

            short_reason = item.get("shortReason")
            if (
                not isinstance(short_reason, str)
                or not short_reason.strip()
                or len(short_reason) > 500
            ):
                errors.append(
                    f"{prefix}.shortReason must be a non-empty short string."
                )
                short_reason = ""

            candidate = candidate_by_id.get(offer_id)
            if candidate is None:
                continue

            generated_text = (
                *material_differences,
                *consumer_warnings,
                *matched_attributes,
                *differing_attributes,
                *substitution_changes,
                short_reason,
            )
            for marker in _unknown_markers(candidate):
                for text in generated_text:
                    if not _unknown_marker_is_safely_referenced(marker, text):
                        errors.append(
                            f"{prefix} invents a meaning for unknown marker "
                            f"{marker}."
                        )
                        break

            signals = candidate.candidate_signals
            if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
                if (
                    classification == CandidateClassification.EXACT_MATCH
                    and not _explicitly_allows_milk_fat_substitute(intent)
                ):
                    errors.append(
                        f"{prefix} with СЗМЖ cannot be exact_match unless the "
                        "user explicitly requests or allows a milk-fat "
                        "substitute."
                    )

            parsed_by_id[offer_id] = CandidateMatch(
                offer_id=offer_id,
                candidate_signals=signals,
                # Free-form provider prose is accepted only for legacy schema
                # validation and is discarded at this trust boundary.
                material_differences=(),
                consumer_warnings=(),
                classification=classification,
                semantic_score=float(semantic_score),
                confidence=float(confidence),
                matched_attributes=(),
                differing_attributes=(),
                substitution_changes=(),
                short_reason="semantic_classification",
            )

        counts = Counter(output_ids)
        duplicates = sorted(
            offer_id for offer_id, count in counts.items() if count != 1
        )
        unknown_ids = sorted(set(output_ids) - expected_set)
        missing_ids = sorted(expected_set - set(output_ids))
        if duplicates:
            errors.append("Duplicate offerId values: " + ", ".join(duplicates) + ".")
        if unknown_ids:
            errors.append("Unknown offerId values: " + ", ".join(unknown_ids) + ".")
        if missing_ids:
            errors.append("Missing offerId values: " + ", ".join(missing_ids) + ".")
        if len(payload) != len(candidates):
            errors.append(
                "Match count does not equal the input candidate count."
            )

        if errors:
            raise MatcherValidationError(errors)

        return tuple(parsed_by_id[offer_id] for offer_id in expected_ids)

    def validate_combined(
        self,
        raw_output: str,
        *,
        original_query: str,
        candidates: Sequence[MatcherCandidate],
    ) -> tuple[ShoppingIntent, tuple[CandidateMatch, ...]]:
        payload = self.parse_json(raw_output)
        expected_keys = {"shoppingIntent", "matches"}
        if set(payload) != expected_keys:
            unknown = sorted(set(payload) - expected_keys)
            missing = sorted(expected_keys - set(payload))
            errors: list[str] = []
            if unknown:
                errors.append(
                    "AI output has unknown fields: " + ", ".join(unknown) + "."
                )
            if missing:
                errors.append(
                    "AI output is missing fields: " + ", ".join(missing) + "."
                )
            raise MatcherValidationError(errors)

        provider_intent = self._validate_provider_intent(
            payload["shoppingIntent"],
            original_query=original_query,
        )
        intent = _trusted_intent(
            original_query=original_query,
            provider_intent=provider_intent,
        )
        matches = self.validate_matches(
            payload["matches"],
            candidates=candidates,
            intent=intent,
        )
        return intent, matches

    def validate_combined_with_variant(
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
        payload = self.parse_json(raw_output)
        expected_keys = {
            "shoppingIntent",
            "matches",
            "variantProposal",
        }
        if set(payload) != expected_keys:
            unknown = sorted(set(payload) - expected_keys)
            missing = sorted(expected_keys - set(payload))
            errors: list[str] = []
            if unknown:
                errors.append(
                    "AI output has unknown fields: "
                    + ", ".join(unknown)
                    + "."
                )
            if missing:
                errors.append(
                    "AI output is missing fields: "
                    + ", ".join(missing)
                    + "."
                )
            raise MatcherValidationError(errors)

        provider_intent = self._validate_provider_intent(
            payload["shoppingIntent"],
            original_query=original_query,
        )
        intent = _trusted_intent(
            original_query=original_query,
            provider_intent=provider_intent,
        )
        matches = self.validate_matches(
            payload["matches"],
            candidates=candidates,
            intent=intent,
        )
        provider_proposal = VariantOutputValidator().validate(
            payload["variantProposal"],
            expected_offer_ids=[
                candidate.offer_id for candidate in candidates
            ],
        )
        validate_intent_variant_consistency(
            provider_intent,
            provider_proposal,
        )
        proposal = sanitize_variant_proposal(
            proposal=provider_proposal,
            intent=intent,
            candidates=candidates,
        )
        return intent, matches, proposal

    def validate_semantic_matches_v2(
        self,
        raw_output: str,
        *,
        candidates: Sequence[MatcherCandidate],
    ) -> tuple[CandidateMatch, ...]:
        from .semantic_decision_validation import (
            SemanticDecisionV2Validator,
        )

        return SemanticDecisionV2Validator().validate_matches_only(
            raw_output,
            candidates=candidates,
        )

    def validate_semantic_decision_v2(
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
        from .semantic_decision_validation import (
            SemanticDecisionV2Validator,
        )

        return SemanticDecisionV2Validator().validate(
            raw_output,
            original_query=original_query,
            candidates=candidates,
        )
