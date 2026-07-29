from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any

from .models import (
    NormalizedCatalogOffer,
    NormalizedUnit,
    decimal_to_json,
)

if TYPE_CHECKING:
    from .variant_models import ValidatedVariantProposal


class SubstitutionPolicy(str, Enum):
    EXACT_ONLY = "exact_only"
    ALLOW_CLOSE_SUBSTITUTES = "allow_close_substitutes"
    ALLOW_DISTANT_ALTERNATIVES = "allow_distant_alternatives"
    UNSPECIFIED = "unspecified"


class CandidateClassification(str, Enum):
    EXACT_MATCH = "exact_match"
    ACCEPTABLE_SUBSTITUTE = "acceptable_substitute"
    DISTANT_ALTERNATIVE = "distant_alternative"
    IRRELEVANT = "irrelevant"


class MilkFatSubstitute(str, Enum):
    NONE = "none"
    CONTAINS = "contains"
    SUSPECTED = "suspected"
    UNKNOWN = "unknown"


class MilkProcessingMethod(str, Enum):
    PASTEURIZED = "pasteurized"
    ULTRA_PASTEURIZED = "ultra_pasteurized"
    STERILIZED = "sterilized"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ChildAgeRestriction:
    raw: str
    minimum_age_months: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "minimumAgeMonths": self.minimum_age_months,
        }


@dataclass(frozen=True)
class CandidateSignals:
    fat_percent: float | None
    milk_fat_substitute: MilkFatSubstitute
    processing_method: MilkProcessingMethod
    baked: bool
    lactose_free: bool
    child_product: bool
    vitamin_enriched: bool
    child_age_restriction: ChildAgeRestriction | None
    product_variant: tuple[str, ...]
    raw_markers: tuple[str, ...]
    signal_warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fatPercent": self.fat_percent,
            "milkFatSubstitute": self.milk_fat_substitute.value,
            "processingMethod": self.processing_method.value,
            "baked": self.baked,
            "lactoseFree": self.lactose_free,
            "childProduct": self.child_product,
            "vitaminEnriched": self.vitamin_enriched,
            "childAgeRestriction": (
                self.child_age_restriction.to_dict()
                if self.child_age_restriction
                else None
            ),
            "productVariant": list(self.product_variant),
            "rawMarkers": list(self.raw_markers),
            "signalWarnings": list(self.signal_warnings),
        }


@dataclass(frozen=True)
class RequestedQuantity:
    raw: str
    quantity: float
    unit: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "quantity": self.quantity,
            "unit": self.unit,
        }


@dataclass(frozen=True)
class ShoppingIntent:
    original_query: str
    product_type: str
    explicit_attributes: tuple[str, ...]
    preferences: tuple[str, ...]
    safety_constraints: tuple[str, ...]
    requested_quantity: RequestedQuantity | None
    substitution_policy: SubstitutionPolicy
    interpretation_confidence: float
    clarification_needed: bool
    clarification_question: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "originalQuery": self.original_query,
            "productType": self.product_type,
            "explicitAttributes": list(self.explicit_attributes),
            "preferences": list(self.preferences),
            "safetyConstraints": list(self.safety_constraints),
            "requestedQuantity": (
                self.requested_quantity.to_dict()
                if self.requested_quantity
                else None
            ),
            "substitutionPolicy": self.substitution_policy.value,
            "interpretationConfidence": self.interpretation_confidence,
            "clarificationNeeded": self.clarification_needed,
            "clarificationQuestion": self.clarification_question,
        }


@dataclass(frozen=True)
class MatcherCandidate:
    offer_id: str
    name: str
    volume_raw: str | None
    volume_from_name_raw: str | None
    brand_candidate: str | None
    candidate_signals: CandidateSignals
    normalized_quantity: Decimal | None = None
    normalized_unit: NormalizedUnit | None = None

    @classmethod
    def from_offer(cls, offer: NormalizedCatalogOffer) -> "MatcherCandidate":
        from .candidate_signals import CandidateSignalExtractor

        return cls(
            offer_id=offer.offer_id,
            name=offer.name,
            volume_raw=offer.volume_raw,
            volume_from_name_raw=offer.volume_from_name_raw,
            brand_candidate=offer.brand_candidate,
            candidate_signals=CandidateSignalExtractor().extract(offer.name),
            normalized_quantity=offer.normalized_quantity,
            normalized_unit=offer.normalized_unit,
        )

    def to_provider_dict(self) -> dict[str, Any]:
        """Return the complete and exclusive data boundary sent to the model."""

        return {
            "offerId": self.offer_id,
            "name": self.name,
            "volumeRaw": self.volume_raw,
            "volumeFromNameRaw": self.volume_from_name_raw,
            "brandCandidate": self.brand_candidate,
            "normalizedQuantity": (
                {
                    "quantity": decimal_to_json(self.normalized_quantity),
                    "unit": self.normalized_unit.value,
                }
                if (
                    self.normalized_quantity is not None
                    and self.normalized_unit is not None
                )
                else None
            ),
            "candidateSignals": self.candidate_signals.to_dict(),
        }


@dataclass(frozen=True)
class CandidateMatch:
    offer_id: str
    candidate_signals: CandidateSignals
    material_differences: tuple[str, ...]
    consumer_warnings: tuple[str, ...]
    classification: CandidateClassification
    semantic_score: float
    confidence: float
    matched_attributes: tuple[str, ...]
    differing_attributes: tuple[str, ...]
    substitution_changes: tuple[str, ...]
    short_reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "candidateSignals": self.candidate_signals.to_dict(),
            "materialDifferences": list(self.material_differences),
            "consumerWarnings": list(self.consumer_warnings),
            "classification": self.classification.value,
            "semanticScore": self.semantic_score,
            "confidence": self.confidence,
            "matchedAttributes": list(self.matched_attributes),
            "differingAttributes": list(self.differing_attributes),
            "substitutionChanges": list(self.substitution_changes),
            "shortReason": self.short_reason,
        }


@dataclass(frozen=True)
class MatcherRun:
    shopping_intent: ShoppingIntent
    matches: tuple[CandidateMatch, ...]
    variant_proposal: "ValidatedVariantProposal | None"
    provider_name: str
    provider_version: str
    ai_call_count: int
    validation_errors: tuple[str, ...]
    duration_ms: int

    def sorted_by_semantic_score(self) -> tuple[CandidateMatch, ...]:
        return tuple(
            sorted(
                self.matches,
                key=lambda match: (-match.semantic_score, match.offer_id),
            )
        )
