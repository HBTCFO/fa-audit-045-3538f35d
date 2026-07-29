from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from .models import (
    Confidence,
    NormalizedCatalogOffer,
    NormalizedUnit,
    QuantityCandidate,
    QuantityStatus,
    SelectedQuantity,
)
from .normalization import normalize_products
from .pipeline_models import normalized_query_key


def _decimal(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _normalized_offer_from_dict(
    payload: Mapping[str, Any],
) -> NormalizedCatalogOffer:
    candidates = tuple(
        QuantityCandidate(
            source=item["source"],
            raw=item["raw"],
            source_quantity=_decimal(item.get("sourceQuantity")),
            source_unit=item.get("sourceUnit"),
            normalized_quantity=_decimal(
                item.get("normalizedQuantity")
            ),
            normalized_unit=(
                NormalizedUnit(item["normalizedUnit"])
                if item.get("normalizedUnit")
                else None
            ),
        )
        for item in payload["quantityCandidates"]
    )
    selected_raw = payload.get("selectedQuantity")
    selected = (
        SelectedQuantity(
            quantity=Decimal(str(selected_raw["quantity"])),
            unit=NormalizedUnit(selected_raw["unit"]),
            source=selected_raw["source"],
        )
        if selected_raw
        else None
    )
    brand_confidence = payload.get("brandCandidateConfidence")
    return NormalizedCatalogOffer(
        source=payload["source"],
        store_id=str(payload["storeId"]),
        retailer_slug=payload["retailerSlug"],
        query=payload["query"],
        fetched_at=payload["fetchedAt"],
        offer_id=str(payload["offerId"]),
        sku=str(payload["sku"]),
        name=payload["name"],
        brand_raw=payload.get("brandRaw"),
        brand_candidate=payload.get("brandCandidate"),
        brand_candidate_confidence=(
            Confidence(brand_confidence)
            if brand_confidence is not None
            else None
        ),
        volume_raw=payload.get("volumeRaw"),
        volume_from_name_raw=payload.get("volumeFromNameRaw"),
        normalized_quantity=_decimal(
            payload.get("normalizedQuantity")
        ),
        normalized_unit=(
            NormalizedUnit(payload["normalizedUnit"])
            if payload.get("normalizedUnit")
            else None
        ),
        quantity_status=QuantityStatus(payload["quantityStatus"]),
        quantity_confidence=Confidence(
            payload["quantityConfidence"]
        ),
        quantity_conflict=bool(payload["quantityConflict"]),
        normalization_warnings=tuple(
            payload["normalizationWarnings"]
        ),
        quantity_candidates=candidates,
        selected_quantity=selected,
        current_price_rub=Decimal(
            str(payload["currentPriceRub"])
        ),
        original_price_rub=Decimal(
            str(payload["originalPriceRub"])
        ),
        discount_amount_rub=Decimal(
            str(payload["discountAmountRub"])
        ),
        discount_percent=Decimal(
            str(payload["discountPercent"])
        ),
        api_unit_price_raw=_decimal(payload.get("apiUnitPriceRaw")),
        computed_unit_price_rub=_decimal(
            payload.get("computedUnitPriceRub")
        ),
        computed_unit_basis=(
            NormalizedUnit(payload["computedUnitBasis"])
            if payload.get("computedUnitBasis")
            else None
        ),
        available=bool(payload["available"]),
        source_permalink=payload.get("sourcePermalink"),
        candidate_web_url=payload.get("candidateWebUrl"),
        first_image=payload.get("firstImage"),
    )


@dataclass(frozen=True)
class ReplayArtifactBinding:
    query: str
    catalog_path: Path
    matcher_path: Path
    catalog_format: str
    fallback_fetched_at: str | None = None


@dataclass(frozen=True)
class ReplayLineSnapshot:
    normalized_products: tuple[NormalizedCatalogOffer, ...]
    matcher_payload: Mapping[str, Any]
    retailer_name: str


class ReplayArtifactRepository:
    """Read-only source of sanitized replay fixtures."""

    def __init__(
        self,
        bindings: tuple[ReplayArtifactBinding, ...],
        *,
        retailer_name: str = "Магнит Экспресс",
    ) -> None:
        self._bindings = {
            normalized_query_key(binding.query): binding
            for binding in bindings
        }
        if len(self._bindings) != len(bindings):
            raise ValueError("Replay bindings contain duplicate queries.")
        self.retailer_name = retailer_name
        self.load_count_by_query: dict[str, int] = {}

    def load(
        self,
        *,
        store_id: str,
        retailer_slug: str,
        query: str,
    ) -> ReplayLineSnapshot:
        key = normalized_query_key(query)
        binding = self._bindings.get(key)
        if binding is None:
            raise KeyError("replay_artifact_not_found")
        self.load_count_by_query[key] = (
            self.load_count_by_query.get(key, 0) + 1
        )
        catalog_payload = json.loads(
            binding.catalog_path.read_text(encoding="utf-8")
        )
        matcher_payload = json.loads(
            binding.matcher_path.read_text(encoding="utf-8")
        )
        if binding.catalog_format == "normalized_catalog":
            if (
                str(catalog_payload.get("storeId")) != store_id
                or catalog_payload.get("retailerSlug")
                != retailer_slug
                or normalized_query_key(catalog_payload.get("query", ""))
                != key
            ):
                raise ValueError("replay_catalog_identity_mismatch")
            offers = tuple(
                _normalized_offer_from_dict(item)
                for item in catalog_payload["offers"]
            )
        elif binding.catalog_format == "probe_products":
            if binding.fallback_fetched_at is None:
                raise ValueError("replay_fetched_at_missing")
            offers = normalize_products(
                catalog_payload["products"],
                store_id=store_id,
                retailer_slug=retailer_slug,
                query=binding.query,
                fetched_at=binding.fallback_fetched_at,
            )
        else:
            raise ValueError("unsupported_replay_catalog_format")
        return ReplayLineSnapshot(
            normalized_products=offers,
            matcher_payload=matcher_payload,
            retailer_name=self.retailer_name,
        )


def default_replay_repository(
    project_root: Path,
) -> ReplayArtifactRepository:
    artifacts = project_root / "artifacts"
    return ReplayArtifactRepository(
        (
            ReplayArtifactBinding(
                query="молоко 2,5%",
                catalog_path=(
                    artifacts / "browser-session-milk-probe.json"
                ),
                matcher_path=(
                    artifacts / "milk-candidate-matches-v2.json"
                ),
                catalog_format="probe_products",
                fallback_fetched_at="2026-07-23T00:00:00Z",
            ),
            ReplayArtifactBinding(
                query=(
                    "Сосиски Сибагро Молочные По-сибирски "
                    "вареные 400 г"
                ),
                catalog_path=(
                    artifacts / "sausage-browser-catalog.json"
                ),
                matcher_path=(
                    artifacts / "sausage-candidate-matches.json"
                ),
                catalog_format="normalized_catalog",
            ),
            ReplayArtifactBinding(
                query=(
                    "Каша ФрутоНяня пшеничная молочная с 6 "
                    "месяцев 200 мл"
                ),
                catalog_path=(
                    artifacts / "porridge-browser-catalog.json"
                ),
                matcher_path=(
                    artifacts / "porridge-candidate-matches.json"
                ),
                catalog_format="normalized_catalog",
            ),
        )
    )
