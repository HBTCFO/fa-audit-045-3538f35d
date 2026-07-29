from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .matcher_models import CandidateClassification
from .models import NormalizedUnit, QuantityStatus, decimal_to_json
from .recommendation_models import (
    ItemRecommendationResult,
    OptionalSubstitution,
)
from .variant_models import (
    CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
    VariantDifference,
)


LINE_PROCESSING_FAILED_REASON = "line_processing_failed"
PUBLIC_UNRESOLVED_REASONS = frozenset(
    {
        LINE_PROCESSING_FAILED_REASON,
        "safety_constraint_requires_manual_check",
        CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
        "no_reliable_exact_recommendation",
        "material_difference_requires_consent",
        "browser_session_circuit_breaker_open",
        "cdp_unavailable",
        "no_matching_web_kuper_tab",
        "invalid_sid_or_store",
        "http_403",
        "captcha_or_challenge",
        "unexpected_content_type",
        "invalid_json_structure",
        "http_response_error",
        "matcher_error",
        "matcher_provider_error",
        "matcher_provider_timeout",
        "matcher_output_validation_error",
    }
)


@dataclass(frozen=True)
class BasketLineInput:
    line_id: str
    original_text: str
    requested_packages: int
    item_result: ItemRecommendationResult | None
    unresolved_reason: str | None = None
    processing_key: str | None = None


@dataclass(frozen=True)
class OriginalBasketLine:
    line_id: str
    original_text: str
    requested_packages: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "lineId": self.line_id,
            "originalText": self.original_text,
            "requestedPackages": self.requested_packages,
        }


@dataclass(frozen=True)
class SelectedBasketLine:
    line_id: str
    original_text: str
    offer_id: str
    sku: str
    name: str
    display_quantity: str | None
    volume_raw: str | None
    volume_from_name_raw: str | None
    quantity_status: QuantityStatus
    available: bool
    catalog_fetched_at: str
    matched_attributes: tuple[str, ...]
    selection_reason_codes: tuple[str, ...]
    requested_packages: int
    package_price_rub: Decimal
    original_price_rub: Decimal
    discount_amount_rub: Decimal
    discount_percent: Decimal
    computed_unit_price_rub: Decimal | None
    computed_unit_basis: NormalizedUnit | None
    economically_useful_substitutions: tuple[
        OptionalSubstitution, ...
    ]
    other_acceptable_substitution_count: int
    line_total_rub: Decimal
    classification: CandidateClassification
    confidence: Decimal
    material_differences: tuple[str, ...]
    consumer_warnings: tuple[str, ...]
    consent_required: bool
    trusted_differences: tuple[VariantDifference, ...]
    candidate_web_url: str
    first_image: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "lineId": self.line_id,
            "originalText": self.original_text,
            "offerId": self.offer_id,
            "sku": self.sku,
            "name": self.name,
            "displayQuantity": self.display_quantity,
            "volumeRaw": self.volume_raw,
            "volumeFromNameRaw": self.volume_from_name_raw,
            "quantityStatus": self.quantity_status.value,
            "available": self.available,
            "catalogFetchedAt": self.catalog_fetched_at,
            "matchedAttributes": list(self.matched_attributes),
            "selectionReasonCodes": list(
                self.selection_reason_codes
            ),
            "requestedPackages": self.requested_packages,
            "packagePriceRub": decimal_to_json(self.package_price_rub),
            "lineTotalRub": decimal_to_json(self.line_total_rub),
            "classification": self.classification.value,
            "confidence": decimal_to_json(self.confidence),
            "materialDifferences": list(self.material_differences),
            "consumerWarnings": list(self.consumer_warnings),
            "consentRequired": self.consent_required,
            "trustedDifferences": [
                difference.to_dict()
                for difference in self.trusted_differences
            ],
            "candidateWebUrl": self.candidate_web_url,
            "firstImage": self.first_image,
        }


@dataclass(frozen=True)
class UnresolvedBasketLine:
    line_id: str
    original_text: str
    requested_packages: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "lineId": self.line_id,
            "originalText": self.original_text,
            "requestedPackages": self.requested_packages,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ConsentRequiredBasketLine:
    line_id: str
    original_text: str
    requested_packages: int
    proposed_offer_id: str
    proposed_sku: str
    proposed_name: str
    classification: CandidateClassification
    confidence: Decimal
    material_differences: tuple[str, ...]
    consumer_warnings: tuple[str, ...]
    trusted_differences: tuple[VariantDifference, ...]
    candidate_web_url: str
    first_image: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "lineId": self.line_id,
            "originalText": self.original_text,
            "requestedPackages": self.requested_packages,
            "proposedOfferId": self.proposed_offer_id,
            "proposedSku": self.proposed_sku,
            "proposedName": self.proposed_name,
            "classification": self.classification.value,
            "confidence": decimal_to_json(self.confidence),
            "materialDifferences": list(self.material_differences),
            "consumerWarnings": list(self.consumer_warnings),
            "consentRequired": True,
            "trustedDifferences": [
                difference.to_dict()
                for difference in self.trusted_differences
            ],
            "candidateWebUrl": self.candidate_web_url,
            "firstImage": self.first_image,
        }


@dataclass(frozen=True)
class BasketOptimizationScope:
    selected_line_count: int
    unresolved_line_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "singleStore": True,
            "singleRetailer": True,
            "selectedLineCount": self.selected_line_count,
            "unresolvedLineCount": self.unresolved_line_count,
            "productSubtotalOnly": True,
            "includedCostComponents": [
                "текущая цена выбранных упаковок"
            ],
            "excludedCostComponents": [
                "доставка",
                "сервисные сборы",
                "минимальная сумма заказа",
                "скидки уровня корзины",
                "промокоды",
            ],
            "alternativeBasketBaselineUsed": False,
        }


@dataclass(frozen=True)
class BasketRecommendationResult:
    calculation_version: str
    store_id: str
    retailer_slug: str
    created_at: str
    original_user_lines: tuple[OriginalBasketLine, ...]
    selected_lines: tuple[SelectedBasketLine, ...]
    unresolved_lines: tuple[UnresolvedBasketLine, ...]
    consent_required_lines: tuple[ConsentRequiredBasketLine, ...]
    product_subtotal_rub: Decimal
    total_packages: int
    limitations: tuple[str, ...]
    optimization_scope: BasketOptimizationScope

    def to_dict(self) -> dict[str, Any]:
        return {
            "calculationVersion": self.calculation_version,
            "storeId": self.store_id,
            "retailerSlug": self.retailer_slug,
            "createdAt": self.created_at,
            "originalUserLines": [
                line.to_dict() for line in self.original_user_lines
            ],
            "selectedLines": [
                line.to_dict() for line in self.selected_lines
            ],
            "unresolvedLines": [
                line.to_dict() for line in self.unresolved_lines
            ],
            "consentRequiredLines": [
                line.to_dict() for line in self.consent_required_lines
            ],
            "productSubtotalRub": decimal_to_json(
                self.product_subtotal_rub
            ),
            "totalPackages": self.total_packages,
            "limitations": list(self.limitations),
            "optimizationScope": self.optimization_scope.to_dict(),
        }
