from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any

from .clarification_models import SzmzhQueryState
from .matcher_models import (
    CandidateClassification,
    CandidateSignals,
    ShoppingIntent,
)
from .milk_variant_policy import MilkVariantIntent
from .models import (
    NormalizedUnit,
    QuantityCandidate,
    QuantityStatus,
    decimal_to_json,
)
from .variant_models import (
    VariantDifference,
    VariantIntentConstraints,
    VariantMeaningEvidence,
    VariantResolution,
)


class QuantityAssumptionKind(str, Enum):
    INFERRED_TYPICAL_PACK = "inferred_typical_pack"
    EXPLICIT_REQUESTED_QUANTITY = "explicit_requested_quantity"
    UNAVAILABLE = "unavailable"


class AssumptionConfidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class SzmzhStateSource(str, Enum):
    """Trusted source of the effective application-owned СЗМЖ state."""

    QUERY = "query"
    USER_ACTION = "user_action"
    NOT_APPLICABLE = "not_applicable"


class PrimarySelectionPath(str, Enum):
    """Authoritative reason a primary recommendation was permitted."""

    DIRECT_PRIMARY = "direct_primary"
    QUANTITY_FALLBACK = "quantity_fallback"
    TYPED_ACCEPTABLE_FALLBACK = "typed_acceptable_fallback"
    GENERIC_MILK_FALLBACK = "generic_milk_fallback"


@dataclass(frozen=True)
class PrimarySelectionAuthorization:
    """Typed handoff from item ranking to the basket trust boundary."""

    intent_sha256: str
    variant_intent_constraints: VariantIntentConstraints
    allowed_group_ids: tuple[str, ...]
    choose_best: bool
    selected_group_id: str
    offer_id: str
    candidate_identity_sha256: str
    classification: CandidateClassification
    available: bool
    comparable_for_primary: bool
    primary_eligible: bool
    primary_exclusion_reasons: tuple[str, ...]
    path: PrimarySelectionPath

    def __post_init__(self) -> None:
        if (
            len(self.intent_sha256) != 64
            or len(self.candidate_identity_sha256) != 64
            or not self.selected_group_id
            or not self.offer_id
            or len(self.allowed_group_ids)
            != len(set(self.allowed_group_ids))
            or not isinstance(self.choose_best, bool)
            or not self.available
        ):
            raise ValueError("primary_selection_authorization_invalid")


@dataclass(frozen=True)
class EffectiveDecisionContext:
    """Internal typed decision inputs retained for offline trace validation."""

    milk_intent: MilkVariantIntent | None
    szmzh_state_source: SzmzhStateSource
    requested_variant_code: str | None
    allowed_group_ids: tuple[str, ...]
    choose_best: bool
    variant_intent_constraints: VariantIntentConstraints | None = None

    def __post_init__(self) -> None:
        effective_szmzh_state = self.effective_szmzh_state
        if (
            self.szmzh_state_source == SzmzhStateSource.NOT_APPLICABLE
            and effective_szmzh_state is not None
        ) or (
            self.szmzh_state_source != SzmzhStateSource.NOT_APPLICABLE
            and effective_szmzh_state is None
        ):
            raise ValueError("Effective decision context is inconsistent.")
        if len(self.allowed_group_ids) != len(set(self.allowed_group_ids)):
            raise ValueError("Effective decision group IDs are duplicated.")
        if (
            self.szmzh_state_source == SzmzhStateSource.USER_ACTION
            and self.allowed_group_ids
        ):
            raise ValueError(
                "Effective decision context mixes unrelated answer types."
            )
        if not isinstance(self.choose_best, bool):
            raise ValueError("Effective choose-best flag is invalid.")
        if (
            self.variant_intent_constraints is not None
            and not isinstance(
                self.variant_intent_constraints,
                VariantIntentConstraints,
            )
        ):
            raise ValueError("Effective variant intent is invalid.")

    @property
    def effective_szmzh_state(self) -> SzmzhQueryState | None:
        return (
            self.milk_intent.szmzh_query_state
            if self.milk_intent is not None
            else None
        )


@dataclass(frozen=True)
class PurchaseQuantity:
    quantity: Decimal
    unit: NormalizedUnit

    def to_dict(self) -> dict[str, Any]:
        return {
            "quantity": decimal_to_json(self.quantity),
            "unit": self.unit.value,
        }


@dataclass(frozen=True)
class ComparableRange:
    minimum: Decimal
    maximum: Decimal
    unit: NormalizedUnit

    def to_dict(self) -> dict[str, Any]:
        return {
            "minimum": decimal_to_json(self.minimum),
            "maximum": decimal_to_json(self.maximum),
            "unit": self.unit.value,
        }


@dataclass(frozen=True)
class QuantityAssumption:
    kind: QuantityAssumptionKind
    reference_quantity: Decimal | None
    reference_unit: NormalizedUnit | None
    comparable_range: ComparableRange | None
    calculation_confidence: AssumptionConfidence
    user_intent_confidence: AssumptionConfidence
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "quantityAssumption": self.kind.value,
            "referenceQuantity": decimal_to_json(
                self.reference_quantity
            ),
            "referenceUnit": (
                self.reference_unit.value
                if self.reference_unit
                else None
            ),
            "comparableRange": (
                self.comparable_range.to_dict()
                if self.comparable_range
                else None
            ),
            "calculationConfidence": self.calculation_confidence.value,
            "userIntentConfidence": self.user_intent_confidence.value,
            "explanation": self.explanation,
        }


@dataclass(frozen=True)
class OptimizationPolicy:
    primary_classifications: tuple[CandidateClassification, ...] = (
        CandidateClassification.EXACT_MATCH,
    )
    substitution_classifications: tuple[CandidateClassification, ...] = (
        CandidateClassification.ACCEPTABLE_SUBSTITUTE,
    )
    allow_material_substitutions: bool = False
    comparable_quantity_tolerance_percent: Decimal = Decimal("25")
    preferred_unit_basis: NormalizedUnit | None = None
    requested_quantity: PurchaseQuantity | None = None
    baseline_offer_id: str | None = None
    maximum_alternatives: int = 5
    deterministic_tie_breaking: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "primaryClassifications": [
                value.value for value in self.primary_classifications
            ],
            "substitutionClassifications": [
                value.value for value in self.substitution_classifications
            ],
            "allowMaterialSubstitutions": (
                self.allow_material_substitutions
            ),
            "comparableQuantityTolerancePercent": decimal_to_json(
                self.comparable_quantity_tolerance_percent
            ),
            "preferredUnitBasis": (
                self.preferred_unit_basis.value
                if self.preferred_unit_basis
                else None
            ),
            "requestedQuantity": (
                self.requested_quantity.to_dict()
                if self.requested_quantity
                else None
            ),
            "baselineOfferId": self.baseline_offer_id,
            "maximumAlternatives": self.maximum_alternatives,
            "deterministicTieBreaking": (
                self.deterministic_tie_breaking
            ),
        }


@dataclass(frozen=True)
class OptimizationScope:
    retailer_name: str
    retailer_slug: str
    original_query: str
    candidate_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "retailerName": self.retailer_name,
            "retailerSlug": self.retailer_slug,
            "originalQuery": self.original_query,
            "candidateCount": self.candidate_count,
            "singleItem": True,
            "singleRetailer": True,
        }


@dataclass(frozen=True)
class PurchasePlan:
    packages_to_buy: int
    acquired_quantity: Decimal
    surplus_quantity: Decimal
    unit: NormalizedUnit
    total_price_rub: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "packagesToBuy": self.packages_to_buy,
            "acquiredQuantity": decimal_to_json(
                self.acquired_quantity
            ),
            "surplusQuantity": decimal_to_json(self.surplus_quantity),
            "unit": self.unit.value,
            "totalPriceRub": decimal_to_json(self.total_price_rub),
        }


@dataclass(frozen=True)
class BaselineComparison:
    baseline_offer_id: str
    comparable_volume_cost_delta_rub: Decimal | None
    package_price_delta_rub: Decimal
    savings_against_baseline_rub: Decimal | None
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "baselineOfferId": self.baseline_offer_id,
            "comparableVolumeCostDeltaRub": decimal_to_json(
                self.comparable_volume_cost_delta_rub
            ),
            "packagePriceDeltaRub": decimal_to_json(
                self.package_price_delta_rub
            ),
            "savingsAgainstBaselineRub": decimal_to_json(
                self.savings_against_baseline_rub
            ),
            "explanation": self.explanation,
        }


@dataclass(frozen=True)
class RecommendedItem:
    store_id: str
    retailer_slug: str
    offer_id: str
    sku: str
    name: str
    classification: CandidateClassification
    semantic_score: Decimal
    confidence: Decimal
    material_differences: tuple[str, ...]
    candidate_signals: CandidateSignals
    volume_raw: str | None
    volume_from_name_raw: str | None
    quantity_status: QuantityStatus
    available: bool
    catalog_fetched_at: str
    matched_attributes: tuple[str, ...]
    package_price_rub: Decimal
    original_price_rub: Decimal
    package_quantity: PurchaseQuantity | None
    normalized_unit_price_rub: Decimal | None
    candidate_web_url: str | None
    first_image: str | None
    discount_amount_rub: Decimal
    discount_percent: Decimal
    recommendation_reasons: tuple[str, ...]
    consumer_warnings: tuple[str, ...]
    purchase_plan: PurchasePlan | None
    baseline_comparison: BaselineComparison | None
    trusted_differences: tuple[VariantDifference, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "name": self.name,
            "classification": self.classification.value,
            "semanticScore": decimal_to_json(self.semantic_score),
            "packagePriceRub": decimal_to_json(
                self.package_price_rub
            ),
            "packageQuantity": (
                self.package_quantity.to_dict()
                if self.package_quantity
                else None
            ),
            "normalizedUnitPriceRub": decimal_to_json(
                self.normalized_unit_price_rub
            ),
            "candidateWebUrl": self.candidate_web_url,
            "firstImage": self.first_image,
            "discountAmountRub": decimal_to_json(
                self.discount_amount_rub
            ),
            "discountPercent": decimal_to_json(self.discount_percent),
            "recommendationReasons": list(self.recommendation_reasons),
            "consumerWarnings": list(self.consumer_warnings),
            "trustedDifferences": [
                difference.to_dict()
                for difference in self.trusted_differences
            ],
            "purchasePlan": (
                self.purchase_plan.to_dict()
                if self.purchase_plan
                else None
            ),
            "baselineComparison": (
                self.baseline_comparison.to_dict()
                if self.baseline_comparison
                else None
            ),
        }


@dataclass(frozen=True)
class OptionalSubstitution:
    store_id: str
    retailer_slug: str
    offer_id: str
    sku: str
    name: str
    classification: CandidateClassification
    semantic_score: Decimal
    confidence: Decimal
    display_quantity: str | None
    package_price_rub: Decimal
    original_price_rub: Decimal
    discount_amount_rub: Decimal
    discount_percent: Decimal
    package_quantity: PurchaseQuantity | None
    normalized_unit_price_rub: Decimal | None
    comparable_for_primary: bool
    package_price_delta_rub: Decimal
    unit_price_delta_rub: Decimal | None
    unit_price_basis: NormalizedUnit | None
    reference_quantity_cost_delta_rub: Decimal | None
    reference_quantity: Decimal | None
    quantity_delta: Decimal | None
    quantity_delta_unit: NormalizedUnit | None
    consent_required: bool
    material_differences: tuple[str, ...]
    consumer_warnings: tuple[str, ...]
    what_user_gets_instead: tuple[str, ...]
    price_comparison_label: str
    candidate_web_url: str | None
    first_image: str | None
    trusted_differences: tuple[VariantDifference, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "name": self.name,
            "classification": self.classification.value,
            "semanticScore": decimal_to_json(self.semantic_score),
            "packagePriceRub": decimal_to_json(
                self.package_price_rub
            ),
            "packageQuantity": (
                self.package_quantity.to_dict()
                if self.package_quantity
                else None
            ),
            "normalizedUnitPriceRub": decimal_to_json(
                self.normalized_unit_price_rub
            ),
            "comparableForPrimary": self.comparable_for_primary,
            "packagePriceDeltaRub": decimal_to_json(
                self.package_price_delta_rub
            ),
            "unitPriceDeltaRub": decimal_to_json(
                self.unit_price_delta_rub
            ),
            "unitPriceBasis": (
                self.unit_price_basis.value
                if self.unit_price_basis
                else None
            ),
            "referenceQuantityCostDeltaRub": decimal_to_json(
                self.reference_quantity_cost_delta_rub
            ),
            "referenceQuantity": decimal_to_json(
                self.reference_quantity
            ),
            "quantityDelta": decimal_to_json(self.quantity_delta),
            "quantityDeltaUnit": (
                self.quantity_delta_unit.value
                if self.quantity_delta_unit
                else None
            ),
            "consentRequired": self.consent_required,
            "materialDifferences": list(self.material_differences),
            "consumerWarnings": list(self.consumer_warnings),
            "trustedDifferences": [
                difference.to_dict()
                for difference in self.trusted_differences
            ],
            "whatUserGetsInstead": list(self.what_user_gets_instead),
            "priceComparisonLabel": self.price_comparison_label,
        }


@dataclass(frozen=True)
class EvaluatedCandidate:
    store_id: str
    retailer_slug: str
    offer_id: str
    sku: str
    name: str
    classification: CandidateClassification
    semantic_score: Decimal
    confidence: Decimal
    available: bool
    volume_raw: str | None
    volume_from_name_raw: str | None
    quantity_status: QuantityStatus
    quantity_conflict: bool
    quantity_candidates: tuple[QuantityCandidate, ...]
    normalization_warnings: tuple[str, ...]
    catalog_fetched_at: str
    matched_attributes: tuple[str, ...]
    package_price_rub: Decimal
    original_price_rub: Decimal
    discount_amount_rub: Decimal
    discount_percent: Decimal
    package_quantity: PurchaseQuantity | None
    normalized_unit_price_rub: Decimal | None
    unit_price_exact_rub: Decimal | None
    comparable_for_primary: bool
    primary_eligible: bool
    primary_exclusion_reasons: tuple[str, ...]
    candidate_signals: CandidateSignals
    material_differences: tuple[str, ...]
    consumer_warnings: tuple[str, ...]
    substitution_changes: tuple[str, ...]
    source_index: int
    candidate_web_url: str | None
    first_image: str | None
    purchase_plan: PurchasePlan | None
    trusted_differences: tuple[VariantDifference, ...] = ()
    meaning_evidence: VariantMeaningEvidence | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "name": self.name,
            "classification": self.classification.value,
            "semanticScore": decimal_to_json(self.semantic_score),
            "available": self.available,
            "packagePriceRub": decimal_to_json(
                self.package_price_rub
            ),
            "originalPriceRub": decimal_to_json(
                self.original_price_rub
            ),
            "discountAmountRub": decimal_to_json(
                self.discount_amount_rub
            ),
            "discountPercent": decimal_to_json(self.discount_percent),
            "volumeRaw": self.volume_raw,
            "volumeFromNameRaw": self.volume_from_name_raw,
            "quantityStatus": self.quantity_status.value,
            "quantityConflict": self.quantity_conflict,
            "quantityCandidates": [
                candidate.to_dict()
                for candidate in self.quantity_candidates
            ],
            "normalizationWarnings": list(
                self.normalization_warnings
            ),
            "packageQuantity": (
                self.package_quantity.to_dict()
                if self.package_quantity
                else None
            ),
            "normalizedUnitPriceRub": decimal_to_json(
                self.normalized_unit_price_rub
            ),
            "comparableForPrimary": self.comparable_for_primary,
            "primaryEligible": self.primary_eligible,
            "primaryExclusionReasons": list(
                self.primary_exclusion_reasons
            ),
            "candidateSignals": self.candidate_signals.to_dict(),
            "materialDifferences": list(self.material_differences),
            "consumerWarnings": list(self.consumer_warnings),
            "substitutionChanges": list(self.substitution_changes),
            "trustedDifferences": [
                difference.to_dict()
                for difference in self.trusted_differences
            ],
            "sourceIndex": self.source_index,
            "candidateWebUrl": self.candidate_web_url,
            "firstImage": self.first_image,
            "purchasePlan": (
                self.purchase_plan.to_dict()
                if self.purchase_plan
                else None
            ),
        }


@dataclass(frozen=True)
class ItemRecommendationResult:
    intent: ShoppingIntent
    optimization_scope: OptimizationScope
    policy: OptimizationPolicy
    quantity_assumption: QuantityAssumption
    recommended: RecommendedItem | None
    exact_alternatives: tuple[RecommendedItem, ...]
    economically_useful_substitutions: tuple[
        OptionalSubstitution, ...
    ]
    other_acceptable_substitutions: tuple[
        OptionalSubstitution, ...
    ]
    evaluated_candidates: tuple[EvaluatedCandidate, ...]
    limitations: tuple[str, ...]
    calculation_version: str
    effective_decision_context: EffectiveDecisionContext
    primary_selection_authorization: (
        PrimarySelectionAuthorization | None
    )
    variant_resolution: VariantResolution | None = None
    variant_policy_version: str | None = None
    variant_selection_reason_codes: tuple[str, ...] = ()
    variant_user_explanation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent.to_dict(),
            "optimizationScope": self.optimization_scope.to_dict(),
            "policy": self.policy.to_dict(),
            "quantityAssumption": self.quantity_assumption.to_dict(),
            "recommended": (
                self.recommended.to_dict()
                if self.recommended
                else None
            ),
            "exactAlternatives": [
                item.to_dict() for item in self.exact_alternatives
            ],
            "economicallyUsefulSubstitutions": [
                item.to_dict()
                for item in self.economically_useful_substitutions
            ],
            "otherAcceptableSubstitutions": [
                item.to_dict()
                for item in self.other_acceptable_substitutions
            ],
            "evaluatedCandidates": [
                item.to_dict() for item in self.evaluated_candidates
            ],
            "limitations": list(self.limitations),
            "calculationVersion": self.calculation_version,
            "variantResolution": (
                self.variant_resolution.to_dict()
                if self.variant_resolution is not None
                else None
            ),
            "variantPolicyVersion": self.variant_policy_version,
            "variantSelectionReasonCodes": list(
                self.variant_selection_reason_codes
            ),
            "variantUserExplanation": self.variant_user_explanation,
        }
