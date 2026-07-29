from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from .errors import InvalidJsonStructureError, InvalidPermalinkError
from .models import (
    Confidence,
    NormalizedCatalogOffer,
    NormalizedUnit,
    QuantityCandidate,
    QuantityStatus,
    SelectedQuantity,
)


MONEY_QUANTUM = Decimal("0.01")
QUANTITY_PATTERN = re.compile(
    r"(?<![\d.,])(?P<number>\d+(?:[.,]\d+)?)\s*"
    r"(?P<unit>мл|кг|шт|л|г)(?=$|[\s,.;:)\]])",
    re.IGNORECASE,
)
QUOTED_BRAND_PATTERN = re.compile(r"«([^»]{2,80})»")
PERMALINK_PATH_PATTERN = re.compile(r"^/products/([^/]+)$")
SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class QuantityResolution:
    volume_from_name_raw: str | None
    candidates: tuple[QuantityCandidate, ...]
    selected: SelectedQuantity | None
    status: QuantityStatus
    confidence: Confidence
    warnings: tuple[str, ...]


def _decimal(value: Any, *, field: str, required: bool = False) -> Decimal | None:
    if value is None or value == "":
        if required:
            raise InvalidJsonStructureError(
                f"Missing numeric field: {field}",
                details={"field": field},
            )
        return None
    if isinstance(value, bool):
        raise InvalidJsonStructureError(
            f"Invalid numeric field: {field}",
            details={"field": field},
        )
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise InvalidJsonStructureError(
            f"Invalid numeric field: {field}",
            details={"field": field},
        ) from exc


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _candidate_from_match(
    *,
    source: str,
    raw: str,
    number: str,
    unit: str,
) -> QuantityCandidate:
    source_quantity = Decimal(number.replace(",", "."))
    source_unit = unit.casefold()

    if source_unit == "л":
        normalized_quantity = source_quantity
        normalized_unit = NormalizedUnit.LITER
    elif source_unit == "мл":
        normalized_quantity = source_quantity / Decimal("1000")
        normalized_unit = NormalizedUnit.LITER
    elif source_unit == "кг":
        normalized_quantity = source_quantity
        normalized_unit = NormalizedUnit.KILOGRAM
    elif source_unit == "г":
        normalized_quantity = source_quantity / Decimal("1000")
        normalized_unit = NormalizedUnit.KILOGRAM
    else:
        normalized_quantity = source_quantity
        normalized_unit = NormalizedUnit.ITEM

    return QuantityCandidate(
        source=source,
        raw=raw,
        source_quantity=source_quantity,
        source_unit=source_unit,
        normalized_quantity=normalized_quantity,
        normalized_unit=normalized_unit,
    )


def _unknown_candidate(*, source: str, raw: str) -> QuantityCandidate:
    return QuantityCandidate(
        source=source,
        raw=raw,
        source_quantity=None,
        source_unit=None,
        normalized_quantity=None,
        normalized_unit=None,
    )


def parse_api_quantity(raw: str | None) -> QuantityCandidate | None:
    if raw is None or not raw.strip():
        return None
    match = QUANTITY_PATTERN.search(raw)
    if not match:
        return _unknown_candidate(source="api_volume", raw=raw)
    return _candidate_from_match(
        source="api_volume",
        raw=match.group(0),
        number=match.group("number"),
        unit=match.group("unit"),
    )


def parse_name_quantities(name: str) -> tuple[QuantityCandidate, ...]:
    return tuple(
        _candidate_from_match(
            source="name",
            raw=match.group(0),
            number=match.group("number"),
            unit=match.group("unit"),
        )
        for match in QUANTITY_PATTERN.finditer(name)
    )


def _close_enough(left: Decimal, right: Decimal) -> bool:
    difference = abs(left - right)
    tolerance = max(Decimal("0.005"), max(abs(left), abs(right)) * Decimal("0.01"))
    return difference <= tolerance


def _select_name_candidate(
    api_candidate: QuantityCandidate | None,
    name_candidates: tuple[QuantityCandidate, ...],
) -> QuantityCandidate | None:
    if not name_candidates:
        return None
    if (
        api_candidate
        and api_candidate.normalized_quantity is not None
        and api_candidate.normalized_unit is not None
    ):
        comparable = [
            candidate
            for candidate in name_candidates
            if candidate.normalized_unit == api_candidate.normalized_unit
            and candidate.normalized_quantity is not None
        ]
        if comparable:
            return min(
                comparable,
                key=lambda candidate: abs(
                    candidate.normalized_quantity - api_candidate.normalized_quantity
                ),
            )
    return name_candidates[-1]


def _is_mass_volume_pair(
    left: QuantityCandidate,
    right: QuantityCandidate,
) -> bool:
    pair = {left.source_unit, right.source_unit}
    if pair not in ({"г", "мл"}, {"кг", "л"}):
        return False
    if left.source_quantity is None or right.source_quantity is None:
        return False
    return _close_enough(left.source_quantity, right.source_quantity)


def resolve_quantity(
    *,
    name: str,
    volume_raw: str | None,
    allow_mass_volume_approximation: bool = False,
) -> QuantityResolution:
    api_candidate = parse_api_quantity(volume_raw)
    name_candidates = parse_name_quantities(name)
    selected_name = _select_name_candidate(api_candidate, name_candidates)
    all_candidates = tuple(
        candidate
        for candidate in (api_candidate, *name_candidates)
        if candidate is not None
    )
    warnings: list[str] = []

    valid_candidates = [
        candidate
        for candidate in (api_candidate, selected_name)
        if candidate is not None
        and candidate.normalized_quantity is not None
        and candidate.normalized_unit is not None
    ]

    if not valid_candidates:
        warnings.append("quantity_unknown")
        return QuantityResolution(
            volume_from_name_raw=selected_name.raw if selected_name else None,
            candidates=all_candidates,
            selected=None,
            status=QuantityStatus.UNKNOWN,
            confidence=Confidence.LOW,
            warnings=tuple(warnings),
        )

    if len(valid_candidates) == 1:
        candidate = valid_candidates[0]
        warnings.append("quantity_single_source")
        return QuantityResolution(
            volume_from_name_raw=selected_name.raw if selected_name else None,
            candidates=all_candidates,
            selected=SelectedQuantity(
                quantity=candidate.normalized_quantity,
                unit=candidate.normalized_unit,
                source=candidate.source,
            ),
            status=QuantityStatus.EXACT,
            confidence=Confidence.MEDIUM,
            warnings=tuple(warnings),
        )

    left, right = valid_candidates
    if (
        left.normalized_unit == right.normalized_unit
        and _close_enough(left.normalized_quantity, right.normalized_quantity)
    ):
        chosen = api_candidate or left
        return QuantityResolution(
            volume_from_name_raw=selected_name.raw if selected_name else None,
            candidates=all_candidates,
            selected=SelectedQuantity(
                quantity=chosen.normalized_quantity,
                unit=chosen.normalized_unit,
                source="api_volume+name",
            ),
            status=QuantityStatus.EXACT,
            confidence=Confidence.HIGH,
            warnings=tuple(warnings),
        )

    if allow_mass_volume_approximation and _is_mass_volume_pair(left, right):
        volume_candidate = next(
            (
                candidate
                for candidate in (left, right)
                if candidate.normalized_unit == NormalizedUnit.LITER
            ),
            left,
        )
        warnings.append("quantity_compatible_mass_volume_approximation")
        return QuantityResolution(
            volume_from_name_raw=selected_name.raw if selected_name else None,
            candidates=all_candidates,
            selected=SelectedQuantity(
                quantity=volume_candidate.normalized_quantity,
                unit=volume_candidate.normalized_unit,
                source="compatible_approximation",
            ),
            status=QuantityStatus.COMPATIBLE_APPROXIMATION,
            confidence=Confidence.MEDIUM,
            warnings=tuple(warnings),
        )

    warnings.append("quantity_conflict")
    return QuantityResolution(
        volume_from_name_raw=selected_name.raw if selected_name else None,
        candidates=all_candidates,
        selected=None,
        status=QuantityStatus.CONFLICT,
        confidence=Confidence.LOW,
        warnings=tuple(warnings),
    )


def build_candidate_web_url(
    source_permalink: str,
    *,
    sku: str,
    store_id: str,
) -> str:
    parsed = urlsplit(source_permalink)
    path_match = PERMALINK_PATH_PATTERN.fullmatch(parsed.path)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "sbermarket.ru"
        or parsed.port is not None
        or parsed.query
        or parsed.fragment
        or not path_match
    ):
        raise InvalidPermalinkError(
            "Source permalink does not match the strict SberMarket pattern."
        )

    segment = path_match.group(1)
    prefix = f"{sku}-"
    if not segment.startswith(prefix):
        raise InvalidPermalinkError(
            "Source permalink SKU prefix does not match the product SKU."
        )
    slug = segment[len(prefix) :]
    if not slug or not SLUG_PATTERN.fullmatch(slug):
        raise InvalidPermalinkError("Source permalink slug is invalid.")

    return f"https://web.kuper.ru/product/{slug}?sid={store_id}"


def _brand_raw(product: Mapping[str, Any]) -> str | None:
    value = product.get("brand")
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, Mapping):
        name = value.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def _brand_candidate(name: str) -> tuple[str | None, Confidence | None]:
    match = QUOTED_BRAND_PATTERN.search(name)
    if not match:
        return None, None
    return match.group(1).strip(), Confidence.HIGH


def _first_value(product: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in product:
            return product[name]
    return None


def normalize_product(
    product: Mapping[str, Any],
    *,
    store_id: str,
    retailer_slug: str,
    query: str,
    fetched_at: str,
    allow_mass_volume_approximation: bool = False,
) -> NormalizedCatalogOffer:
    offer_id = str(_first_value(product, "id") or "").strip()
    sku = str(_first_value(product, "sku") or "").strip()
    name = str(_first_value(product, "name") or "").strip()
    if not offer_id or not sku or not name:
        raise InvalidJsonStructureError(
            "Product is missing id, sku, or name.",
            details={"fields": ["id", "sku", "name"]},
        )

    current_price = _decimal(
        _first_value(product, "price"),
        field="price",
        required=True,
    )
    original_price = _decimal(
        _first_value(product, "originalPrice", "original_price"),
        field="originalPrice",
    )
    if original_price is None:
        original_price = current_price
    discount_raw = _decimal(
        _first_value(product, "discount"),
        field="discount",
    )

    warnings: list[str] = []
    expected_discount = max(original_price - current_price, Decimal("0"))
    discount_amount = expected_discount if discount_raw is None else discount_raw
    if _money(discount_amount) != _money(expected_discount):
        warnings.append("discount_amount_mismatch")
    if original_price > 0:
        discount_percent = _money(
            expected_discount / original_price * Decimal("100")
        )
    else:
        discount_percent = Decimal("0.00")

    volume_raw_value = _first_value(product, "human_volume", "volume")
    volume_raw = (
        str(volume_raw_value).strip()
        if volume_raw_value is not None and str(volume_raw_value).strip()
        else None
    )
    quantity = resolve_quantity(
        name=name,
        volume_raw=volume_raw,
        allow_mass_volume_approximation=allow_mass_volume_approximation,
    )
    warnings.extend(quantity.warnings)

    brand_raw = _brand_raw(product)
    brand_candidate, brand_confidence = _brand_candidate(name)
    if brand_candidate:
        warnings.append("brand_candidate_from_name")

    source_permalink_value = _first_value(
        product,
        "permalink",
        "canonical_url",
    )
    source_permalink = (
        str(source_permalink_value).strip()
        if source_permalink_value is not None
        and str(source_permalink_value).strip()
        else None
    )
    candidate_web_url: str | None = None
    if source_permalink:
        try:
            candidate_web_url = build_candidate_web_url(
                source_permalink,
                sku=sku,
                store_id=store_id,
            )
        except InvalidPermalinkError:
            warnings.append("invalid_source_permalink")
    else:
        warnings.append("invalid_source_permalink")

    image_value = _first_value(product, "firstImage")
    if image_value is None:
        images = _first_value(product, "image_urls")
        if isinstance(images, list) and images:
            image_value = images[0]
    first_image = str(image_value) if image_value else None

    api_unit_price = _decimal(
        _first_value(product, "unit_price"),
        field="unit_price",
    )
    computed_unit_price: Decimal | None = None
    computed_basis: NormalizedUnit | None = None
    if (
        quantity.selected is not None
        and quantity.status
        in (QuantityStatus.EXACT, QuantityStatus.COMPATIBLE_APPROXIMATION)
        and quantity.selected.quantity > 0
    ):
        computed_unit_price = _money(
            current_price / quantity.selected.quantity
        )
        computed_basis = quantity.selected.unit

    return NormalizedCatalogOffer(
        source="kuper",
        store_id=store_id,
        retailer_slug=retailer_slug,
        query=query,
        fetched_at=fetched_at,
        offer_id=offer_id,
        sku=sku,
        name=name,
        brand_raw=brand_raw,
        brand_candidate=brand_candidate,
        brand_candidate_confidence=brand_confidence,
        volume_raw=volume_raw,
        volume_from_name_raw=quantity.volume_from_name_raw,
        normalized_quantity=(
            quantity.selected.quantity if quantity.selected else None
        ),
        normalized_unit=quantity.selected.unit if quantity.selected else None,
        quantity_status=quantity.status,
        quantity_confidence=quantity.confidence,
        quantity_conflict=quantity.status == QuantityStatus.CONFLICT,
        normalization_warnings=tuple(dict.fromkeys(warnings)),
        quantity_candidates=quantity.candidates,
        selected_quantity=quantity.selected,
        current_price_rub=_money(current_price),
        original_price_rub=_money(original_price),
        discount_amount_rub=_money(discount_amount),
        discount_percent=discount_percent,
        api_unit_price_raw=api_unit_price,
        computed_unit_price_rub=computed_unit_price,
        computed_unit_basis=computed_basis,
        available=bool(_first_value(product, "available")),
        source_permalink=source_permalink,
        candidate_web_url=candidate_web_url,
        first_image=first_image,
    )


def normalize_products(
    products: Iterable[Mapping[str, Any]],
    *,
    store_id: str,
    retailer_slug: str,
    query: str,
    fetched_at: str,
    allow_mass_volume_approximation: bool = False,
) -> tuple[NormalizedCatalogOffer, ...]:
    """Normalize every product in source order; no semantic filtering occurs."""

    return tuple(
        normalize_product(
            product,
            store_id=store_id,
            retailer_slug=retailer_slug,
            query=query,
            fetched_at=fetched_at,
            allow_mass_volume_approximation=allow_mass_volume_approximation,
        )
        for product in products
    )
