from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any


class QuantityStatus(str, Enum):
    EXACT = "exact"
    COMPATIBLE_APPROXIMATION = "compatible_approximation"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class NormalizedUnit(str, Enum):
    LITER = "liter"
    KILOGRAM = "kilogram"
    ITEM = "item"


def decimal_to_json(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


@dataclass(frozen=True)
class QuantityCandidate:
    source: str
    raw: str
    source_quantity: Decimal | None
    source_unit: str | None
    normalized_quantity: Decimal | None
    normalized_unit: NormalizedUnit | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "raw": self.raw,
            "sourceQuantity": decimal_to_json(self.source_quantity),
            "sourceUnit": self.source_unit,
            "normalizedQuantity": decimal_to_json(self.normalized_quantity),
            "normalizedUnit": (
                self.normalized_unit.value if self.normalized_unit else None
            ),
        }


@dataclass(frozen=True)
class SelectedQuantity:
    quantity: Decimal
    unit: NormalizedUnit
    source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "quantity": decimal_to_json(self.quantity),
            "unit": self.unit.value,
            "source": self.source,
        }


@dataclass(frozen=True)
class NormalizedCatalogOffer:
    source: str
    store_id: str
    retailer_slug: str
    query: str
    fetched_at: str
    offer_id: str
    sku: str
    name: str
    brand_raw: str | None
    brand_candidate: str | None
    brand_candidate_confidence: Confidence | None
    volume_raw: str | None
    volume_from_name_raw: str | None
    normalized_quantity: Decimal | None
    normalized_unit: NormalizedUnit | None
    quantity_status: QuantityStatus
    quantity_confidence: Confidence
    quantity_conflict: bool
    normalization_warnings: tuple[str, ...]
    quantity_candidates: tuple[QuantityCandidate, ...]
    selected_quantity: SelectedQuantity | None
    current_price_rub: Decimal
    original_price_rub: Decimal
    discount_amount_rub: Decimal
    discount_percent: Decimal
    api_unit_price_raw: Decimal | None
    computed_unit_price_rub: Decimal | None
    computed_unit_basis: NormalizedUnit | None
    available: bool
    source_permalink: str | None
    candidate_web_url: str | None
    first_image: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "storeId": self.store_id,
            "retailerSlug": self.retailer_slug,
            "query": self.query,
            "fetchedAt": self.fetched_at,
            "offerId": self.offer_id,
            "sku": self.sku,
            "name": self.name,
            "brandRaw": self.brand_raw,
            "brandCandidate": self.brand_candidate,
            "brandCandidateConfidence": (
                self.brand_candidate_confidence.value
                if self.brand_candidate_confidence
                else None
            ),
            "volumeRaw": self.volume_raw,
            "volumeFromNameRaw": self.volume_from_name_raw,
            "normalizedQuantity": decimal_to_json(self.normalized_quantity),
            "normalizedUnit": (
                self.normalized_unit.value if self.normalized_unit else None
            ),
            "quantityStatus": self.quantity_status.value,
            "quantityConfidence": self.quantity_confidence.value,
            "quantityConflict": self.quantity_conflict,
            "normalizationWarnings": list(self.normalization_warnings),
            "quantityCandidates": [
                candidate.to_dict() for candidate in self.quantity_candidates
            ],
            "selectedQuantity": (
                self.selected_quantity.to_dict() if self.selected_quantity else None
            ),
            "currentPriceRub": decimal_to_json(self.current_price_rub),
            "originalPriceRub": decimal_to_json(self.original_price_rub),
            "discountAmountRub": decimal_to_json(self.discount_amount_rub),
            "discountPercent": decimal_to_json(self.discount_percent),
            "apiUnitPriceRaw": decimal_to_json(self.api_unit_price_raw),
            "computedUnitPriceRub": decimal_to_json(
                self.computed_unit_price_rub
            ),
            "computedUnitBasis": (
                self.computed_unit_basis.value
                if self.computed_unit_basis
                else None
            ),
            "available": self.available,
            "sourcePermalink": self.source_permalink,
            "candidateWebUrl": self.candidate_web_url,
            "firstImage": self.first_image,
        }


@dataclass(frozen=True)
class CatalogSearchResult:
    source: str
    store_id: str
    retailer_slug: str
    query: str
    fetched_at: str
    http_status: int
    content_type: str
    offers: tuple[NormalizedCatalogOffer, ...] = field(default_factory=tuple)
    request_count: int = 1
    retries: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "storeId": self.store_id,
            "retailerSlug": self.retailer_slug,
            "query": self.query,
            "fetchedAt": self.fetched_at,
            "httpStatus": self.http_status,
            "contentType": self.content_type,
            "requestCount": self.request_count,
            "retries": self.retries,
            "offers": [offer.to_dict() for offer in self.offers],
        }
