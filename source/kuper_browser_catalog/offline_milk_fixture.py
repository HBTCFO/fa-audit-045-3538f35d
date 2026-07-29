from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from .candidate_signals import CandidateSignalExtractor
from .matcher_models import CandidateClassification
from .normalization import normalize_product


SYNTHETIC_FIXTURE_PROVENANCE = {
    "kind": "synthetic_regression_fixture",
    "basis": (
        "Безопасные поля сохранённого live-плана и ранее подтверждённая "
        "нормализованная схема; fixture не является одновременно полученным "
        "каталогом Купера."
    ),
    "networkCalls": 0,
    "aiCalls": 0,
}
GENERIC_QUERY = "молоко 2,5%"
EXPLICIT_ULTRA_QUERY = "молоко ультрапастеризованное 2,5%"
STORE_ID = "6659"
RETAILER_SLUG = "magnit_express"
RETAILER_NAME = "Магнит Экспресс"
FETCHED_AT = "2026-07-25T00:00:00Z"
CREATED_AT = "2026-07-25T00:01:00Z"


def _raw_product(
    offer_id: str,
    *,
    name: str,
    price: str,
    volume: str,
    original_price: str | None = None,
    available: bool = True,
) -> dict[str, object]:
    sku = f"9{offer_id}"
    original = Decimal(original_price or price)
    current = Decimal(price)
    return {
        "id": offer_id,
        "sku": sku,
        "name": name,
        "price": str(current),
        "originalPrice": str(original),
        "discount": str(max(original - current, Decimal("0"))),
        "volume": volume,
        "available": available,
        "permalink": (
            f"https://sbermarket.ru/products/{sku}-synthetic-milk-"
            f"{offer_id}"
        ),
        "firstImage": (
            f"https://imgproxy.kuper.ru/synthetic/{offer_id}.jpg"
        ),
        "unit_price": str(current),
    }


def generic_products() -> tuple[dict[str, object], ...]:
    return (
        _raw_product(
            "1000000001",
            name=(
                "Молоко пастеризованное «Простоквашино» 2,5% "
                "БЗМЖ охлажденное 930 мл"
            ),
            price="79.89",
            volume="930 мл",
            original_price="89.99",
        ),
        _raw_product(
            "1000000002",
            name=(
                "Молоко 2,5% ультрапастеризованное 800 мл "
                "Моя цена БЗМЖ"
            ),
            price="49.99",
            volume="800 мл",
        ),
        _raw_product(
            "1000000003",
            name="Молоко 2,5% БЗМЖ 970 мл",
            price="95.00",
            volume="970 мл",
        ),
        _raw_product(
            "1000000004",
            name="Молоко пастеризованное 2,5% БЗМЖ 950 мл",
            price="99.99",
            volume="950 мл",
        ),
        _raw_product(
            "1000000005",
            name="Молоко пастеризованное 2,5% СЗМЖ 1 л",
            price="48.00",
            volume="1 л",
        ),
        _raw_product(
            "1000000006",
            name="Молоко 2,5% БЗМЖ 900 мл",
            price="40.00",
            volume="1 л",
        ),
    )


def normalized_generic_offers(*, reverse: bool = False):
    products: Sequence[dict[str, object]] = generic_products()
    if reverse:
        products = tuple(reversed(products))
    return tuple(
        normalize_product(
            product,
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            query=GENERIC_QUERY,
            fetched_at=FETCHED_AT,
        )
        for product in products
    )


def _intent(query: str) -> dict[str, object]:
    explicit: list[str] = []
    folded = query.casefold()
    if "2,5%" in folded:
        explicit.append("жирность 2,5%")
    for marker in (
        "ультрапастеризованное",
        "пастеризованное",
        "стерилизованное",
        "топлёное",
        "безлактозное",
        "детское",
        "БЗМЖ",
        "СЗМЖ",
    ):
        if marker.casefold() in folded:
            explicit.append(marker)
    return {
        "originalQuery": query,
        "productType": "молоко",
        "explicitAttributes": explicit,
        "preferences": [],
        "safetyConstraints": [],
        "requestedQuantity": None,
        "substitutionPolicy": "unspecified",
        "interpretationConfidence": 0.99,
        "clarificationNeeded": False,
        "clarificationQuestion": None,
    }


def matcher_payload(
    offers,
    *,
    query: str,
    classifications: dict[str, CandidateClassification] | None = None,
) -> dict[str, object]:
    extractor = CandidateSignalExtractor()
    overrides = classifications or {}
    return {
        "shoppingIntent": _intent(query),
        "matches": [
            {
                "offerId": offer.offer_id,
                "name": offer.name,
                "candidateSignals": extractor.extract(
                    offer.name
                ).to_dict(),
                "materialDifferences": [],
                "consumerWarnings": [],
                "classification": overrides.get(
                    offer.offer_id,
                    CandidateClassification.EXACT_MATCH,
                ).value,
                "semanticScore": 98,
                "confidence": 0.95,
                "matchedAttributes": ["молоко", "жирность 2,5%"],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Синтетический офлайн fixture.",
            }
            for offer in offers
        ],
    }


def make_offer(
    offer_id: str,
    *,
    query: str,
    name: str,
    price: str = "80.00",
    volume: str = "1 л",
):
    return normalize_product(
        _raw_product(
            offer_id,
            name=name,
            price=price,
            volume=volume,
        ),
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        query=query,
        fetched_at=FETCHED_AT,
    )
