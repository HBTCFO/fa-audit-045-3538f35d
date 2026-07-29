from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .basket_models import (
    BasketRecommendationResult,
    SelectedBasketLine,
)
from .display_projection import safe_product_display_name
from .models import decimal_to_json
from .recommendation_models import OptionalSubstitution
from .recommendation_policy import (
    compatibility_difference_warnings,
    compatibility_material_differences,
)


PWA_SCHEMA_VERSION_V1 = "foodagent-pwa-basket-plan-v1"
PWA_SCHEMA_VERSION_V11 = "foodagent-pwa-basket-plan-v1.1"
PWA_SCHEMA_VERSION = PWA_SCHEMA_VERSION_V11
PRODUCT_PATH = re.compile(r"^/product/[a-z0-9]+(?:-[a-z0-9]+)*$")
RETAILER_PATH = re.compile(r"^/[a-z0-9_]+$")
MAX_ECONOMIC_SUBSTITUTIONS = 3


class PwaExportValidationError(RuntimeError):
    code = "pwa_export_validation_error"


def _validate_kuper_url(
    value: str,
    *,
    store_id: str,
    expected_path: str | None = None,
    product: bool = False,
) -> str:
    parsed = urlsplit(value)
    valid_path = (
        PRODUCT_PATH.fullmatch(parsed.path) is not None
        if product
        else parsed.path == expected_path
    )
    if (
        parsed.scheme != "https"
        or parsed.hostname != "web.kuper.ru"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
        or parsed.fragment
        or not valid_path
        or parse_qsl(parsed.query, keep_blank_values=True)
        != [("sid", store_id)]
        or "checkout" in parsed.path.casefold()
        or "payment" in parsed.path.casefold()
    ):
        raise PwaExportValidationError(
            "URL violates the strict Kuper PWA export contract."
        )
    return value


def _validate_timestamp(value: str) -> str:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise PwaExportValidationError(
            "Catalog timestamp must be ISO-8601 UTC ending in Z."
        )
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise PwaExportValidationError(
            "Catalog timestamp is invalid."
        ) from exc
    return value


def _stable_plan_id(payload_without_id: dict[str, Any]) -> str:
    canonical = json.dumps(
        payload_without_id,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "plan-" + hashlib.sha256(canonical).hexdigest()[:24]


def _with_plan_id(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "schemaVersion": body["schemaVersion"],
        "planId": _stable_plan_id(body),
        **{
            key: value
            for key, value in body.items()
            if key != "schemaVersion"
        },
    }


class PwaBasketPlanExporter:
    """Export a narrow, session-free PWA handoff.

    Version 1.1 is the default. The explicit legacy version remains available
    only so old immutable artifacts can be reproduced and verified.
    """

    DISPLAY_NAMES = {"magnit_express": "Магнит Экспресс"}

    def __init__(
        self,
        *,
        schema_version: str = PWA_SCHEMA_VERSION,
    ) -> None:
        if schema_version not in {
            PWA_SCHEMA_VERSION_V1,
            PWA_SCHEMA_VERSION_V11,
        }:
            raise PwaExportValidationError(
                "Unsupported PWA plan schema version."
            )
        self.schema_version = schema_version

    def _store(self, basket: BasketRecommendationResult) -> dict[str, Any]:
        store_id = basket.store_id
        retailer_slug = basket.retailer_slug
        if RETAILER_PATH.fullmatch(f"/{retailer_slug}") is None:
            raise PwaExportValidationError("retailerSlug is invalid.")
        return {
            "storeId": store_id,
            "retailerSlug": retailer_slug,
            "displayName": self.DISPLAY_NAMES.get(
                retailer_slug, retailer_slug
            ),
            "storefrontUrl": _validate_kuper_url(
                f"https://web.kuper.ru/{retailer_slug}?sid={store_id}",
                store_id=store_id,
                expected_path=f"/{retailer_slug}",
            ),
            "cartUrl": _validate_kuper_url(
                f"https://web.kuper.ru/cart?sid={store_id}",
                store_id=store_id,
                expected_path="/cart",
            ),
        }

    @staticmethod
    def _summary(
        basket: BasketRecommendationResult,
    ) -> dict[str, Any]:
        return {
            "selectedLineCount": len(basket.selected_lines),
            "unresolvedLineCount": len(basket.unresolved_lines),
            "consentRequiredLineCount": len(
                basket.consent_required_lines
            ),
            "totalPackages": basket.total_packages,
            "productSubtotalRub": decimal_to_json(
                basket.product_subtotal_rub
            ),
        }

    @staticmethod
    def _unresolved(
        basket: BasketRecommendationResult,
    ) -> list[dict[str, Any]]:
        return [line.to_dict() for line in basket.unresolved_lines]

    @staticmethod
    def _consent(
        basket: BasketRecommendationResult,
    ) -> list[dict[str, Any]]:
        return [
            {
                "lineId": line.line_id,
                "originalText": line.original_text,
                "requestedPackages": line.requested_packages,
                "proposedOfferId": line.proposed_offer_id,
                "proposedSku": line.proposed_sku,
                "proposedName": safe_product_display_name(
                    line.proposed_name
                ),
                "materialDifferences": list(
                    compatibility_material_differences(
                        line.trusted_differences
                    )
                ),
                "consumerWarnings": list(
                    compatibility_difference_warnings(
                        line.trusted_differences
                    )
                ),
                "consentRequired": True,
            }
            for line in basket.consent_required_lines
        ]

    @staticmethod
    def _legacy_item(
        line: SelectedBasketLine,
        *,
        store_id: str,
    ) -> dict[str, Any]:
        return {
            "lineId": line.line_id,
            "originalText": line.original_text,
            "offerId": line.offer_id,
            "sku": line.sku,
            "name": safe_product_display_name(line.name),
            "displayQuantity": line.display_quantity,
            "requestedPackages": line.requested_packages,
            "packagePriceRub": decimal_to_json(
                line.package_price_rub
            ),
            "lineTotalRub": decimal_to_json(line.line_total_rub),
            "imageUrl": line.first_image,
            "productUrl": _validate_kuper_url(
                line.candidate_web_url,
                store_id=store_id,
                product=True,
            ),
            "matchedAttributes": list(line.matched_attributes),
            "selectionReasonCodes": list(
                line.selection_reason_codes
            ),
            "consumerWarnings": list(
                compatibility_difference_warnings(
                    line.trusted_differences
                )
            ),
            "consentRequired": line.consent_required,
        }

    @staticmethod
    def _substitution(
        substitution: OptionalSubstitution,
        *,
        store_id: str,
    ) -> dict[str, Any]:
        product_url = _validate_kuper_url(
            substitution.candidate_web_url or "",
            store_id=store_id,
            product=True,
        )
        unit_basis = (
            substitution.package_quantity.unit
            if (
                substitution.normalized_unit_price_rub is not None
                and substitution.package_quantity is not None
            )
            else None
        )
        material_differences = list(
            compatibility_material_differences(
                substitution.trusted_differences
            )
        )
        consumer_warnings = list(
            compatibility_difference_warnings(
                substitution.trusted_differences
            )
        )
        return {
            "offerId": substitution.offer_id,
            "sku": substitution.sku,
            "name": safe_product_display_name(substitution.name),
            "displayQuantity": substitution.display_quantity,
            "packagePriceRub": decimal_to_json(
                substitution.package_price_rub
            ),
            "originalPriceRub": decimal_to_json(
                substitution.original_price_rub
            ),
            "discountAmountRub": decimal_to_json(
                substitution.discount_amount_rub
            ),
            "discountPercent": decimal_to_json(
                substitution.discount_percent
            ),
            "computedUnitPriceRub": decimal_to_json(
                substitution.normalized_unit_price_rub
            ),
            "computedUnitBasis": (
                unit_basis.value if unit_basis else None
            ),
            "packagePriceDeltaRub": decimal_to_json(
                substitution.package_price_delta_rub
            ),
            "unitPriceDeltaRub": decimal_to_json(
                substitution.unit_price_delta_rub
            ),
            "unitPriceBasis": (
                substitution.unit_price_basis.value
                if substitution.unit_price_basis
                else None
            ),
            "referenceQuantityCostDeltaRub": decimal_to_json(
                substitution.reference_quantity_cost_delta_rub
            ),
            "referenceQuantity": decimal_to_json(
                substitution.reference_quantity
            ),
            "materialDifferences": material_differences,
            "consumerWarnings": consumer_warnings,
            "consentRequired": substitution.consent_required,
            "imageUrl": substitution.first_image,
            "productUrl": product_url,
        }

    def _v11_item(
        self,
        line: SelectedBasketLine,
        *,
        store_id: str,
    ) -> dict[str, Any]:
        item = self._legacy_item(line, store_id=store_id)
        unit_price_available = (
            line.computed_unit_price_rub is not None
            and line.computed_unit_basis is not None
        )
        substitutions = line.economically_useful_substitutions
        item.update(
            {
                "originalPriceRub": decimal_to_json(
                    line.original_price_rub
                ),
                "discountAmountRub": decimal_to_json(
                    line.discount_amount_rub
                ),
                "discountPercent": decimal_to_json(
                    line.discount_percent
                ),
                "computedUnitPriceRub": decimal_to_json(
                    line.computed_unit_price_rub
                    if unit_price_available
                    else None
                ),
                "computedUnitBasis": (
                    line.computed_unit_basis.value
                    if unit_price_available
                    and line.computed_unit_basis is not None
                    else None
                ),
                "unitPriceAvailable": unit_price_available,
                "available": line.available,
                "catalogFetchedAt": _validate_timestamp(
                    line.catalog_fetched_at
                ),
                "economicallyUsefulSubstitutions": [
                    self._substitution(
                        substitution,
                        store_id=store_id,
                    )
                    for substitution in substitutions[
                        :MAX_ECONOMIC_SUBSTITUTIONS
                    ]
                ],
                "economicallyUsefulSubstitutionCount": len(
                    substitutions
                ),
                "otherAcceptableSubstitutionCount": (
                    line.other_acceptable_substitution_count
                ),
            }
        )
        return item

    def _export_v1(
        self,
        basket: BasketRecommendationResult,
    ) -> dict[str, Any]:
        source_times = [
            line.catalog_fetched_at for line in basket.selected_lines
        ]
        body: dict[str, Any] = {
            "schemaVersion": PWA_SCHEMA_VERSION_V1,
            "generatedAt": basket.created_at,
            "sourceCatalogFetchedAt": (
                max(source_times) if source_times else None
            ),
            "store": self._store(basket),
            "summary": self._summary(basket),
            "items": [
                self._legacy_item(line, store_id=basket.store_id)
                for line in basket.selected_lines
            ],
            "unresolvedLines": self._unresolved(basket),
            "consentRequiredLines": self._consent(basket),
            "limitations": list(basket.limitations),
        }
        return _with_plan_id(body)

    def _export_v11(
        self,
        basket: BasketRecommendationResult,
    ) -> dict[str, Any]:
        source_times = [
            _validate_timestamp(line.catalog_fetched_at)
            for line in basket.selected_lines
        ]
        body: dict[str, Any] = {
            "schemaVersion": PWA_SCHEMA_VERSION_V11,
            "generatedAt": basket.created_at,
            "freshness": {
                "oldestCatalogFetchedAt": (
                    min(source_times) if source_times else None
                ),
                "newestCatalogFetchedAt": (
                    max(source_times) if source_times else None
                ),
                "generatedAt": basket.created_at,
            },
            "store": self._store(basket),
            "summary": self._summary(basket),
            "items": [
                self._v11_item(line, store_id=basket.store_id)
                for line in basket.selected_lines
            ],
            "unresolvedLines": self._unresolved(basket),
            "consentRequiredLines": self._consent(basket),
            "limitations": list(basket.limitations),
        }
        return _with_plan_id(body)

    def export(
        self,
        basket: BasketRecommendationResult,
    ) -> dict[str, Any]:
        if self.schema_version == PWA_SCHEMA_VERSION_V1:
            return self._export_v1(basket)
        return self._export_v11(basket)


def build_pwa_plan_v1_v11_diff(
    legacy_plan: dict[str, Any],
    v11_plan: dict[str, Any],
) -> dict[str, Any]:
    """Return a safe deterministic contract diff without candidate payloads."""

    if legacy_plan.get("schemaVersion") != PWA_SCHEMA_VERSION_V1:
        raise PwaExportValidationError("legacy_plan is not PWA v1.")
    if v11_plan.get("schemaVersion") != PWA_SCHEMA_VERSION_V11:
        raise PwaExportValidationError("v11_plan is not PWA v1.1.")
    old_items = {
        item["lineId"]: item for item in legacy_plan.get("items", [])
    }
    new_items = {
        item["lineId"]: item for item in v11_plan.get("items", [])
    }
    if old_items.keys() != new_items.keys():
        raise PwaExportValidationError(
            "PWA plan line identities differ."
        )
    item_changes: list[dict[str, Any]] = []
    for old_item in legacy_plan["items"]:
        new_item = new_items[old_item["lineId"]]
        if old_item["offerId"] != new_item.get("offerId"):
            raise PwaExportValidationError(
                "PWA plan selected offer identities differ."
            )
        substitutions = new_item[
            "economicallyUsefulSubstitutions"
        ]
        item_changes.append(
            {
                "lineId": old_item["lineId"],
                "offerId": old_item["offerId"],
                "name": old_item["name"],
                "addedPriceFields": {
                    key: new_item[key]
                    for key in (
                        "originalPriceRub",
                        "discountAmountRub",
                        "discountPercent",
                        "computedUnitPriceRub",
                        "computedUnitBasis",
                        "unitPriceAvailable",
                    )
                },
                "available": new_item["available"],
                "catalogFetchedAt": new_item[
                    "catalogFetchedAt"
                ],
                "economicallyUsefulSubstitutionCount": new_item[
                    "economicallyUsefulSubstitutionCount"
                ],
                "exportedEconomicallyUsefulSubstitutionCount": len(
                    substitutions
                ),
                "economicallyUsefulSubstitutionOfferIds": [
                    item["offerId"] for item in substitutions
                ],
                "otherAcceptableSubstitutionCount": new_item[
                    "otherAcceptableSubstitutionCount"
                ],
            }
        )
    return {
        "fromSchemaVersion": PWA_SCHEMA_VERSION_V1,
        "toSchemaVersion": PWA_SCHEMA_VERSION_V11,
        "selectedOffersChanged": False,
        "removedTopLevelFields": ["sourceCatalogFetchedAt"],
        "addedTopLevelFields": ["freshness"],
        "freshness": v11_plan["freshness"],
        "itemChanges": item_changes,
        "safety": {
            "fullCatalogsExported": False,
            "exactAlternativesExported": False,
            "distantOrIrrelevantCandidatesExported": False,
            "aiOrBrowserSessionDataExported": False,
        },
    }
