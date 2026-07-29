from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .basket_models import BasketRecommendationResult
from .matcher_models import SubstitutionPolicy
from .recommendation_models import OptimizationPolicy


class PipelineMode(str, Enum):
    LIVE = "live"
    REPLAY = "replay"


def normalized_query_key(value: str) -> str:
    """Return the run-cache key without changing the user-visible query."""

    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"\s+", " ", normalized).strip().casefold()


@dataclass(frozen=True)
class ShoppingListLineRequest:
    line_id: str
    original_text: str
    requested_packages: int = 1
    substitution_policy: SubstitutionPolicy = (
        SubstitutionPolicy.UNSPECIFIED
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "lineId": self.line_id,
            "originalText": self.original_text,
            "requestedPackages": self.requested_packages,
            "substitutionPolicy": self.substitution_policy.value,
        }


@dataclass(frozen=True)
class ShoppingListRequest:
    store_id: str
    retailer_slug: str
    lines: tuple[ShoppingListLineRequest, ...]
    policy: OptimizationPolicy
    created_at: str

    def validate(self) -> None:
        errors: list[str] = []
        if not self.store_id or not self.store_id.isdecimal():
            errors.append("storeId is invalid.")
        if not re.fullmatch(r"[a-z0-9_]+", self.retailer_slug):
            errors.append("retailerSlug is invalid.")
        if not 1 <= len(self.lines) <= 50:
            errors.append("Shopping list must contain 1..50 lines.")
        seen: set[str] = set()
        for index, line in enumerate(self.lines):
            prefix = f"lines[{index}]"
            if not line.line_id or line.line_id in seen:
                errors.append(f"{prefix}.lineId is empty or duplicated.")
            seen.add(line.line_id)
            if not line.original_text.strip():
                errors.append(f"{prefix}.originalText is empty.")
            if (
                isinstance(line.requested_packages, bool)
                or not isinstance(line.requested_packages, int)
                or not 1 <= line.requested_packages <= 20
            ):
                errors.append(
                    f"{prefix}.requestedPackages must be within 1..20."
                )
            if not isinstance(
                line.substitution_policy, SubstitutionPolicy
            ):
                errors.append(
                    f"{prefix}.substitutionPolicy is invalid."
                )
        if not self.created_at:
            errors.append("createdAt is empty.")
        if errors:
            raise PipelineValidationError(errors)

    def to_dict(self) -> dict[str, Any]:
        return {
            "storeId": self.store_id,
            "retailerSlug": self.retailer_slug,
            "lines": [line.to_dict() for line in self.lines],
            "policy": self.policy.to_dict(),
            "createdAt": self.created_at,
        }


class PipelineValidationError(RuntimeError):
    code = "pipeline_validation_error"

    def __init__(self, errors: list[str] | tuple[str, ...]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class FoodAgentBasketPipelineResult:
    mode: PipelineMode
    basket: BasketRecommendationResult
    pwa_plan: dict[str, Any]
    unique_processed_query_count: int
    cache_hit_count: int
    api_call_count: int
    ai_call_count: int
    circuit_breaker_open: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "uniqueProcessedQueryCount": (
                self.unique_processed_query_count
            ),
            "cacheHitCount": self.cache_hit_count,
            "apiCallCount": self.api_call_count,
            "aiCallCount": self.ai_call_count,
            "circuitBreakerOpen": self.circuit_breaker_open,
            "basket": self.basket.to_dict(),
            "pwaPlan": self.pwa_plan,
        }
