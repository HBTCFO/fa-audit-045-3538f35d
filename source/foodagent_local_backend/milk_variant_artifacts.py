from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.offline_milk_fixture import (
    CREATED_AT,
    EXPLICIT_ULTRA_QUERY,
    GENERIC_QUERY,
    RETAILER_NAME,
    RETAILER_SLUG,
    STORE_ID,
    SYNTHETIC_FIXTURE_PROVENANCE,
    make_offer,
    matcher_payload,
    normalized_generic_offers,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter


ARTIFACT_NAMES = (
    "generic-milk-variant-recommendation-v1.2.json",
    "explicit-ultra-milk-recommendation-v1.2.json",
    "generic-milk-source-order-diff.json",
    "generic-milk-basket-plan-v1.1.json",
)


def _recommend(offers, *, query: str):
    return SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=matcher_payload(offers, query=query),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )


def _substitution_signature(result) -> list[dict[str, Any]]:
    return [
        {
            "offerId": item.offer_id,
            "packagePriceDeltaRub": float(
                item.package_price_delta_rub
            ),
            "unitPriceDeltaRub": (
                float(item.unit_price_delta_rub)
                if item.unit_price_delta_rub is not None
                else None
            ),
            "referenceQuantityCostDeltaRub": (
                float(item.reference_quantity_cost_delta_rub)
                if item.reference_quantity_cost_delta_rub is not None
                else None
            ),
        }
        for item in result.economically_useful_substitutions
    ]


def build_artifacts() -> dict[str, dict[str, Any]]:
    direct_offers = normalized_generic_offers()
    reverse_offers = normalized_generic_offers(reverse=True)
    direct = _recommend(direct_offers, query=GENERIC_QUERY)
    reverse = _recommend(reverse_offers, query=GENERIC_QUERY)

    explicit_offers = (
        make_offer(
            "1000000001",
            query=EXPLICIT_ULTRA_QUERY,
            name=(
                "Молоко пастеризованное «Простоквашино» 2,5% "
                "БЗМЖ охлажденное 930 мл"
            ),
            price="79.89",
            volume="930 мл",
        ),
        make_offer(
            "1000000002",
            query=EXPLICIT_ULTRA_QUERY,
            name=(
                "Молоко 2,5% ультрапастеризованное 800 мл "
                "Моя цена БЗМЖ"
            ),
            price="49.99",
            volume="800 мл",
        ),
    )
    explicit = _recommend(
        explicit_offers,
        query=EXPLICIT_ULTRA_QUERY,
    )

    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="milk-1",
                original_text=GENERIC_QUERY,
                requested_packages=1,
                item_result=direct,
            ),
        ),
    )
    basket = replace(
        basket,
        limitations=(
            *basket.limitations,
            (
                "План построен из явно синтетического offline regression "
                "fixture; данные не являются свежим каталогом."
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)

    direct_signature = {
        "recommendedOfferId": direct.recommended.offer_id,
        "economicallyUsefulSubstitutions": _substitution_signature(
            direct
        ),
    }
    reverse_signature = {
        "recommendedOfferId": reverse.recommended.offer_id,
        "economicallyUsefulSubstitutions": _substitution_signature(
            reverse
        ),
    }
    order_diff = {
        "fixtureProvenance": SYNTHETIC_FIXTURE_PROVENANCE,
        "directSourceOrder": [
            offer.offer_id for offer in direct_offers
        ],
        "reverseSourceOrder": [
            offer.offer_id for offer in reverse_offers
        ],
        "directDecision": direct_signature,
        "reverseDecision": reverse_signature,
        "checks": {
            "recommendedOfferIdEqual": (
                direct_signature["recommendedOfferId"]
                == reverse_signature["recommendedOfferId"]
            ),
            "substitutionOfferIdsAndMoneyEqual": (
                direct_signature["economicallyUsefulSubstitutions"]
                == reverse_signature[
                    "economicallyUsefulSubstitutions"
                ]
            ),
            "sourceOrderUsedForDecision": False,
            "stableTieBreaker": "offerId",
        },
    }

    return {
        ARTIFACT_NAMES[0]: {
            "fixtureProvenance": SYNTHETIC_FIXTURE_PROVENANCE,
            "sourceCandidateOrder": [
                offer.offer_id for offer in direct_offers
            ],
            "recommendation": direct.to_dict(),
        },
        ARTIFACT_NAMES[1]: {
            "fixtureProvenance": SYNTHETIC_FIXTURE_PROVENANCE,
            "sourceCandidateOrder": [
                offer.offer_id for offer in explicit_offers
            ],
            "recommendation": explicit.to_dict(),
        },
        ARTIFACT_NAMES[2]: order_diff,
        ARTIFACT_NAMES[3]: plan,
    }


def write_artifacts(output_dir: Path) -> tuple[Path, ...]:
    output_dir.mkdir(parents=True, exist_ok=True)
    payloads = build_artifacts()
    paths: list[Path] = []
    for name in ARTIFACT_NAMES:
        path = output_dir / name
        path.write_text(
            json.dumps(
                payloads[name],
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        paths.append(path)
    return tuple(paths)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    for generated in write_artifacts(root / "artifacts"):
        print(generated.relative_to(root))
