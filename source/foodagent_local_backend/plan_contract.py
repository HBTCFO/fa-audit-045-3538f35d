from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import parse_qsl, urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from kuper_browser_catalog.basket_models import PUBLIC_UNRESOLVED_REASONS

from .config import EXPECTED_RETAILER_SLUG, EXPECTED_STORE_ID


PLAN_ID = re.compile(r"^plan-[a-f0-9]{24}$")
PRODUCT_PATH = re.compile(r"^/product/[a-z0-9]+(?:-[a-z0-9]+)*$")
FORBIDDEN_KEYS = {
    "prompt",
    "providerMetadata",
    "candidateSignals",
    "quantityCandidates",
    "cookies",
    "storage",
    "tokens",
    "cdp",
    "headers",
    "fullCatalog",
}


class PlanContractError(RuntimeError):
    pass


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


Money = Decimal
UnitBasis = Literal["liter", "kilogram", "item"]
ReasonCode = Literal[
    "exact_semantic_match",
    "best_comparable_unit_price",
    "exact_brand_match",
    "exact_variant_match",
    "exact_package_quantity",
    "requested_age_match",
    "quantity_conflict_preserved",
]


def _safe_image_url(value: str | None) -> bool:
    if value is None:
        return True
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname == "imgproxy.kuper.ru"
        and parsed.port is None
        and parsed.username is None
        and parsed.password is None
        and not parsed.fragment
    )


class _Freshness(_StrictModel):
    oldestCatalogFetchedAt: datetime | None
    newestCatalogFetchedAt: datetime | None
    generatedAt: datetime


class _Store(_StrictModel):
    storeId: StrictStr
    retailerSlug: StrictStr
    displayName: StrictStr = Field(min_length=1, max_length=120)
    storefrontUrl: StrictStr
    cartUrl: StrictStr

    @model_validator(mode="after")
    def validate_store(self) -> "_Store":
        if (
            self.storeId != EXPECTED_STORE_ID
            or self.retailerSlug != EXPECTED_RETAILER_SLUG
            or not _safe_kuper_url(
                self.storefrontUrl,
                expected_path=f"/{EXPECTED_RETAILER_SLUG}",
            )
            or not _safe_kuper_url(
                self.cartUrl,
                expected_path="/cart",
            )
        ):
            raise ValueError("invalid store")
        return self


class _Summary(_StrictModel):
    selectedLineCount: StrictInt = Field(ge=0)
    unresolvedLineCount: StrictInt = Field(ge=0)
    consentRequiredLineCount: StrictInt = Field(ge=0)
    totalPackages: StrictInt = Field(ge=0)
    productSubtotalRub: Money = Field(ge=0)


class _Substitution(_StrictModel):
    offerId: StrictStr = Field(min_length=1, max_length=160)
    sku: StrictStr = Field(min_length=1, max_length=160)
    name: StrictStr = Field(min_length=2, max_length=320)
    displayQuantity: StrictStr | None
    packagePriceRub: Money = Field(ge=0)
    originalPriceRub: Money = Field(ge=0)
    discountAmountRub: Money = Field(ge=0)
    discountPercent: Decimal = Field(ge=0, le=100)
    computedUnitPriceRub: Money | None = Field(default=None, ge=0)
    computedUnitBasis: UnitBasis | None
    packagePriceDeltaRub: Decimal
    unitPriceDeltaRub: Decimal | None
    unitPriceBasis: UnitBasis | None
    referenceQuantityCostDeltaRub: Decimal | None
    referenceQuantity: Decimal | None = Field(default=None, gt=0)
    materialDifferences: list[StrictStr] = Field(max_length=20)
    consumerWarnings: list[StrictStr] = Field(max_length=20)
    consentRequired: StrictBool
    imageUrl: StrictStr | None
    productUrl: StrictStr

    @field_validator("imageUrl")
    @classmethod
    def validate_image(cls, value: str | None) -> str | None:
        if not _safe_image_url(value):
            raise ValueError("invalid image")
        return value

    @model_validator(mode="after")
    def validate_substitution(self) -> "_Substitution":
        unit_pair = (
            self.computedUnitPriceRub is None
            and self.computedUnitBasis is None
        ) or (
            self.computedUnitPriceRub is not None
            and self.computedUnitBasis is not None
        )
        if not unit_pair:
            raise ValueError("invalid unit price")
        if self.materialDifferences and not self.consentRequired:
            raise ValueError("material difference requires consent")
        if not _safe_kuper_url(self.productUrl, product=True):
            raise ValueError("invalid product URL")
        return self


class _Item(_StrictModel):
    lineId: StrictStr = Field(min_length=1, max_length=160)
    originalText: StrictStr = Field(min_length=1, max_length=500)
    offerId: StrictStr = Field(min_length=1, max_length=160)
    sku: StrictStr = Field(min_length=1, max_length=160)
    name: StrictStr = Field(min_length=2, max_length=320)
    displayQuantity: StrictStr | None
    requestedPackages: StrictInt = Field(ge=1, le=20)
    packagePriceRub: Money = Field(ge=0)
    lineTotalRub: Money = Field(ge=0)
    imageUrl: StrictStr | None
    productUrl: StrictStr
    matchedAttributes: list[StrictStr] = Field(max_length=40)
    selectionReasonCodes: list[ReasonCode] = Field(max_length=20)
    consumerWarnings: list[StrictStr] = Field(max_length=20)
    consentRequired: StrictBool
    originalPriceRub: Money = Field(ge=0)
    discountAmountRub: Money = Field(ge=0)
    discountPercent: Decimal = Field(ge=0, le=100)
    computedUnitPriceRub: Money | None = Field(default=None, ge=0)
    computedUnitBasis: UnitBasis | None
    unitPriceAvailable: StrictBool
    available: StrictBool
    catalogFetchedAt: datetime
    economicallyUsefulSubstitutions: list[_Substitution] = Field(
        max_length=3
    )
    economicallyUsefulSubstitutionCount: StrictInt = Field(ge=0)
    otherAcceptableSubstitutionCount: StrictInt = Field(ge=0)

    @field_validator("imageUrl")
    @classmethod
    def validate_image(cls, value: str | None) -> str | None:
        if not _safe_image_url(value):
            raise ValueError("invalid image")
        return value

    @model_validator(mode="after")
    def validate_item(self) -> "_Item":
        if not _safe_kuper_url(self.productUrl, product=True):
            raise ValueError("invalid product URL")
        if self.lineTotalRub != (
            self.packagePriceRub * self.requestedPackages
        ).quantize(Decimal("0.01")):
            raise ValueError("invalid line total")
        unit_pair = (
            self.unitPriceAvailable
            and self.computedUnitPriceRub is not None
            and self.computedUnitBasis is not None
        ) or (
            not self.unitPriceAvailable
            and self.computedUnitPriceRub is None
            and self.computedUnitBasis is None
        )
        if not unit_pair:
            raise ValueError("invalid unit availability")
        if self.economicallyUsefulSubstitutionCount < len(
            self.economicallyUsefulSubstitutions
        ):
            raise ValueError("invalid substitution count")
        return self


class _UnresolvedLine(_StrictModel):
    lineId: StrictStr = Field(min_length=1, max_length=160)
    originalText: StrictStr = Field(min_length=1, max_length=500)
    requestedPackages: StrictInt = Field(ge=1, le=20)
    reason: StrictStr = Field(min_length=1, max_length=160)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        if value not in PUBLIC_UNRESOLVED_REASONS:
            raise ValueError("invalid unresolved reason")
        return value


class _ConsentLine(_StrictModel):
    lineId: StrictStr = Field(min_length=1, max_length=160)
    originalText: StrictStr = Field(min_length=1, max_length=500)
    requestedPackages: StrictInt = Field(ge=1, le=20)
    proposedOfferId: StrictStr = Field(min_length=1, max_length=160)
    proposedSku: StrictStr = Field(min_length=1, max_length=160)
    proposedName: StrictStr = Field(min_length=1, max_length=320)
    materialDifferences: list[StrictStr] = Field(max_length=20)
    consumerWarnings: list[StrictStr] = Field(max_length=20)
    consentRequired: Literal[True]


class _Plan(_StrictModel):
    schemaVersion: Literal["foodagent-pwa-basket-plan-v1.1"]
    planId: StrictStr
    generatedAt: datetime
    freshness: _Freshness
    store: _Store
    summary: _Summary
    items: list[_Item] = Field(max_length=50)
    unresolvedLines: list[_UnresolvedLine] = Field(max_length=50)
    consentRequiredLines: list[_ConsentLine] = Field(max_length=50)
    limitations: list[StrictStr] = Field(max_length=30)

    @field_validator("planId")
    @classmethod
    def validate_plan_id(cls, value: str) -> str:
        if PLAN_ID.fullmatch(value) is None:
            raise ValueError("invalid planId")
        return value

    @model_validator(mode="after")
    def validate_plan(self) -> "_Plan":
        if self.generatedAt != self.freshness.generatedAt:
            raise ValueError("generated time mismatch")
        if self.summary.selectedLineCount != len(self.items):
            raise ValueError("selected count mismatch")
        if self.summary.unresolvedLineCount != len(self.unresolvedLines):
            raise ValueError("unresolved count mismatch")
        if self.summary.consentRequiredLineCount != len(
            self.consentRequiredLines
        ):
            raise ValueError("consent count mismatch")
        if self.summary.totalPackages != sum(
            item.requestedPackages for item in self.items
        ):
            raise ValueError("package count mismatch")
        subtotal = sum(
            (item.lineTotalRub for item in self.items),
            start=Decimal("0"),
        ).quantize(Decimal("0.01"))
        if self.summary.productSubtotalRub != subtotal:
            raise ValueError("subtotal mismatch")
        line_ids = [
            *(item.lineId for item in self.items),
            *(line.lineId for line in self.unresolvedLines),
        ]
        if len(line_ids) != len(set(line_ids)):
            raise ValueError("duplicate lineId")
        unresolved_by_id = {
            line.lineId: line for line in self.unresolvedLines
        }
        material_unresolved_ids = {
            line.lineId
            for line in self.unresolvedLines
            if line.reason == "material_difference_requires_consent"
        }
        consent_by_id = {
            line.lineId: line for line in self.consentRequiredLines
        }
        if len(consent_by_id) != len(self.consentRequiredLines):
            raise ValueError("duplicate consent lineId")
        if set(consent_by_id) != material_unresolved_ids:
            raise ValueError("consent and unresolved lines mismatch")
        for line_id, consent in consent_by_id.items():
            unresolved = unresolved_by_id[line_id]
            if (
                consent.originalText != unresolved.originalText
                or consent.requestedPackages
                != unresolved.requestedPackages
            ):
                raise ValueError("consent request fields mismatch")
        times = sorted(item.catalogFetchedAt for item in self.items)
        if times:
            if (
                self.freshness.oldestCatalogFetchedAt != times[0]
                or self.freshness.newestCatalogFetchedAt != times[-1]
            ):
                raise ValueError("freshness mismatch")
        elif (
            self.freshness.oldestCatalogFetchedAt is not None
            or self.freshness.newestCatalogFetchedAt is not None
        ):
            raise ValueError("freshness must be empty")
        return self


def _safe_kuper_url(
    value: object,
    *,
    product: bool = False,
    expected_path: str | None = None,
) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if expected_path is not None:
        path_valid = parsed.path == expected_path
    elif product:
        path_valid = PRODUCT_PATH.fullmatch(parsed.path) is not None
    else:
        path_valid = False
    return (
        parsed.scheme == "https"
        and parsed.hostname == "web.kuper.ru"
        and parsed.port is None
        and parsed.username is None
        and parsed.password is None
        and not parsed.fragment
        and path_valid
        and parse_qsl(parsed.query, keep_blank_values=True)
        == [("sid", EXPECTED_STORE_ID)]
        and "checkout" not in parsed.path
        and "payment" not in parsed.path
    )


def _walk_forbidden(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in FORBIDDEN_KEYS:
                raise PlanContractError("PWA plan contains an internal field.")
            _walk_forbidden(child)
    elif isinstance(value, list):
        for child in value:
            _walk_forbidden(child)


def validate_pwa_plan_v11(plan: object) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise PlanContractError("PWA plan must be an object.")
    _walk_forbidden(plan)
    try:
        _Plan.model_validate(plan)
    except (ValidationError, ValueError, TypeError) as exc:
        raise PlanContractError("PWA plan contract is invalid.") from exc
    return plan
