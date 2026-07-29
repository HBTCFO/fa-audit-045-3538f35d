from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from .candidate_signals import CandidateSignalExtractor
from .matcher_models import (
    CandidateClassification,
    CandidateSignals,
    MatcherCandidate,
    ShoppingIntent,
)
from .matcher_errors import MatcherValidationError
from .matcher_validation import (
    MatcherOutputValidator,
    sanitize_variant_proposal,
    validate_intent_variant_consistency,
)
from .models import NormalizedCatalogOffer
from .variant_models import ValidatedVariantProposal
from .variant_validation import VariantOutputValidator


class RecommendationValidationError(RuntimeError):
    code = "recommendation_input_validation_error"

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class RecommendationMatchRecord:
    offer_id: str
    classification: CandidateClassification
    semantic_score: Decimal
    confidence: Decimal
    candidate_signals: CandidateSignals
    material_differences: tuple[str, ...]
    consumer_warnings: tuple[str, ...]
    matched_attributes: tuple[str, ...]
    differing_attributes: tuple[str, ...]
    substitution_changes: tuple[str, ...]
    short_reason: str


@dataclass(frozen=True)
class JoinedRecommendationCandidate:
    offer: NormalizedCatalogOffer
    match: RecommendationMatchRecord
    source_index: int


@dataclass(frozen=True)
class ValidatedRecommendationInput:
    intent: ShoppingIntent
    candidates: tuple[JoinedRecommendationCandidate, ...]
    variant_proposal: ValidatedVariantProposal | None


def _decimal(value: object, *, field: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise RecommendationValidationError([f"{field} is invalid."])
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise RecommendationValidationError([f"{field} is invalid."]) from exc
    if not result.is_finite():
        raise RecommendationValidationError([f"{field} is invalid."])
    return result


def _string_tuple(value: object, *, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise RecommendationValidationError(
            [f"{field} must be an array."]
        )
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise RecommendationValidationError(
                [f"{field}[{index}] is invalid."]
            )
        result.append(item.strip())
    return tuple(result)


class RecommendationInputValidator:
    """Validate the complete offerId join before any optimization occurs."""

    def __init__(self) -> None:
        self.intent_validator = MatcherOutputValidator()
        self.signal_extractor = CandidateSignalExtractor()

    def validate(
        self,
        *,
        normalized_products: Sequence[NormalizedCatalogOffer],
        matcher_payload: Mapping[str, Any],
    ) -> ValidatedRecommendationInput:
        offers = tuple(normalized_products)
        offer_ids = [offer.offer_id for offer in offers]
        duplicate_offers = sorted(
            offer_id
            for offer_id, count in Counter(offer_ids).items()
            if count != 1
        )
        if duplicate_offers:
            raise RecommendationValidationError(
                [
                    "Duplicate normalized offerId values: "
                    + ", ".join(duplicate_offers)
                    + "."
                ]
            )
        if not offers:
            raise RecommendationValidationError(
                ["No normalized products were supplied."]
            )

        query = offers[0].query
        if any(offer.query != query for offer in offers):
            raise RecommendationValidationError(
                ["Normalized products contain different queries."]
            )
        intent_payload = matcher_payload.get("shoppingIntent")
        try:
            intent = self.intent_validator.validate_intent(
                intent_payload,
                original_query=query,
            )
        except MatcherValidationError as exc:
            raise RecommendationValidationError(
                [f"Invalid ShoppingIntent: {exc}"]
            ) from exc

        match_rows = matcher_payload.get("matches")
        if not isinstance(match_rows, list):
            raise RecommendationValidationError(
                ["matcher.matches must be an array."]
            )

        row_ids: list[str] = []
        rows_by_id: dict[str, RecommendationMatchRecord] = {}
        offer_by_id = {offer.offer_id: offer for offer in offers}
        errors: list[str] = []

        for index, row in enumerate(match_rows):
            prefix = f"matcher.matches[{index}]"
            if not isinstance(row, Mapping):
                errors.append(f"{prefix} must be an object.")
                continue
            offer_id = row.get("offerId")
            if not isinstance(offer_id, str) or not offer_id:
                errors.append(f"{prefix}.offerId is invalid.")
                continue
            row_ids.append(offer_id)
            offer = offer_by_id.get(offer_id)
            if offer is None:
                continue
            if "name" in row and row.get("name") != offer.name:
                errors.append(f"{prefix}.name differs from catalog data.")

            try:
                classification = CandidateClassification(
                    row.get("classification")
                )
            except (TypeError, ValueError):
                errors.append(f"{prefix}.classification is invalid.")
                continue

            try:
                semantic_score = _decimal(
                    row.get("semanticScore"),
                    field=f"{prefix}.semanticScore",
                )
                confidence = _decimal(
                    row.get("confidence"),
                    field=f"{prefix}.confidence",
                )
                if not Decimal("0") <= semantic_score <= Decimal("100"):
                    errors.append(
                        f"{prefix}.semanticScore is outside 0..100."
                    )
                if not Decimal("0") <= confidence <= Decimal("1"):
                    errors.append(
                        f"{prefix}.confidence is outside 0..1."
                    )
                material_differences = _string_tuple(
                    row.get("materialDifferences"),
                    field=f"{prefix}.materialDifferences",
                )
                consumer_warnings = _string_tuple(
                    row.get("consumerWarnings"),
                    field=f"{prefix}.consumerWarnings",
                )
                matched_attributes = _string_tuple(
                    row.get("matchedAttributes"),
                    field=f"{prefix}.matchedAttributes",
                )
                differing_attributes = _string_tuple(
                    row.get("differingAttributes"),
                    field=f"{prefix}.differingAttributes",
                )
                substitution_changes = _string_tuple(
                    row.get("substitutionChanges"),
                    field=f"{prefix}.substitutionChanges",
                )
            except RecommendationValidationError as exc:
                errors.extend(exc.errors)
                continue

            short_reason = row.get("shortReason")
            if not isinstance(short_reason, str) or not short_reason.strip():
                errors.append(f"{prefix}.shortReason is invalid.")
                continue

            signals = self.signal_extractor.extract(offer.name)
            if row.get("candidateSignals") != signals.to_dict():
                errors.append(
                    f"{prefix}.candidateSignals differs from deterministic "
                    "extraction."
                )
                continue

            rows_by_id[offer_id] = RecommendationMatchRecord(
                offer_id=offer_id,
                classification=classification,
                semantic_score=semantic_score,
                confidence=confidence,
                candidate_signals=signals,
                # Legacy provider prose is schema-validated above, then
                # discarded. Visible facts are rebuilt by the application.
                material_differences=(),
                consumer_warnings=(),
                matched_attributes=(),
                differing_attributes=(),
                substitution_changes=(),
                short_reason="semantic_classification",
            )

        counts = Counter(row_ids)
        duplicate_rows = sorted(
            offer_id for offer_id, count in counts.items() if count != 1
        )
        offer_set = set(offer_ids)
        row_set = set(row_ids)
        missing = sorted(offer_set - row_set)
        unknown = sorted(row_set - offer_set)
        if duplicate_rows:
            errors.append(
                "Duplicate matcher offerId values: "
                + ", ".join(duplicate_rows)
                + "."
            )
        if missing:
            errors.append(
                "Missing matcher offerId values: "
                + ", ".join(missing)
                + "."
            )
        if unknown:
            errors.append(
                "Unknown matcher offerId values: "
                + ", ".join(unknown)
                + "."
            )
        if len(match_rows) != len(offers):
            errors.append(
                "Matcher row count does not equal normalized product count."
            )
        if errors:
            raise RecommendationValidationError(errors)

        variant_proposal: ValidatedVariantProposal | None = None
        if "variantProposal" in matcher_payload:
            try:
                provider_proposal = VariantOutputValidator().validate(
                    matcher_payload.get("variantProposal"),
                    expected_offer_ids=offer_ids,
                )
                variant_proposal = sanitize_variant_proposal(
                    proposal=provider_proposal,
                    intent=intent,
                    candidates=tuple(
                        MatcherCandidate.from_offer(offer)
                        for offer in offers
                    ),
                )
            except MatcherValidationError as exc:
                raise RecommendationValidationError(
                    [f"Invalid variantProposal: {exc}"]
                ) from exc
        try:
            validate_intent_variant_consistency(
                intent,
                variant_proposal,
            )
        except MatcherValidationError as exc:
            raise RecommendationValidationError(
                [f"Invalid clarification contract: {exc}"]
            ) from exc

        return ValidatedRecommendationInput(
            intent=intent,
            candidates=tuple(
                JoinedRecommendationCandidate(
                    offer=offer,
                    match=rows_by_id[offer.offer_id],
                    source_index=index,
                )
                for index, offer in enumerate(offers)
            ),
            variant_proposal=variant_proposal,
        )
