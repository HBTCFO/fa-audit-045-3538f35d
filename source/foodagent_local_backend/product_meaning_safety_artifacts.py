from __future__ import annotations

import argparse
import json
from pathlib import Path

from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_milk_fixture import (
    RETAILER_NAME,
    RETAILER_SLUG,
    make_offer,
)
from kuper_browser_catalog.variant_family_policy import candidate_variant_code


ARTIFACT_PATH = (
    Path(__file__).resolve().parents[1]
    / "artifacts"
    / "semantic-regression"
    / "bare-cucumber-live-title-red.json"
)
OFFER_ID = "1000143746"
QUERY = "огурцы"
NAME = "Огурцы короткоплодные пупырчатые"


def _render_payload() -> dict[str, object]:
    offer = make_offer(
        OFFER_ID,
        query=QUERY,
        name=NAME,
        price="53",
        volume="500 г",
    )
    signals = CandidateSignalExtractor().extract(offer.name)
    matcher_payload = {
        "shoppingIntent": {
            "originalQuery": QUERY,
            "productType": "огурцы",
            "explicitAttributes": [],
            "preferences": [],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.98,
            "clarificationNeeded": False,
            "clarificationQuestion": None,
        },
        "matches": [
            {
                "offerId": OFFER_ID,
                "candidateSignals": signals.to_dict(),
                "materialDifferences": [],
                "consumerWarnings": [],
                "classification": CandidateClassification.EXACT_MATCH.value,
                "semanticScore": 99,
                "confidence": 0.98,
                "matchedAttributes": [],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Synthetic offline fixture.",
            }
        ],
    }
    result = SingleItemRecommendationEngine().recommend(
        normalized_products=(offer,),
        matcher_payload=matcher_payload,
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    resolution = result.variant_resolution
    if resolution is None:
        raise RuntimeError("variant resolution was not created")

    return {
        "artifactSchema": (
            "foodagent-critical-product-meaning-regression-v1"
        ),
        "backendVersion": "0.3.8",
        "fixture": {
            "query": QUERY,
            "offerId": OFFER_ID,
            "name": NAME,
            "package": "500 г",
            "packagePriceRub": "53.00",
            "unitPriceRubPerKilogram": "106.00",
            "classification": CandidateClassification.EXACT_MATCH.value,
            "variantCode": candidate_variant_code("огурцы", NAME),
        },
        "redFirstBaseline": {
            "sourceVersion": "0.3.7",
            "resolutionStatus": "resolved",
            "selectedOfferIds": [OFFER_ID],
            "winnerOfferId": OFFER_ID,
            "violation": "unknown_critical_meaning_produced_winner",
        },
        "fixedResult": {
            "resolutionStatus": resolution.status.value,
            "selectedOfferIds": list(resolution.selected_offer_ids()),
            "winnerOfferId": (
                result.recommended.offer_id if result.recommended else None
            ),
            "reasonCodes": list(resolution.reason_codes),
            "primaryEligible": [
                candidate.offer_id
                for candidate in result.evaluated_candidates
                if candidate.primary_eligible
            ],
        },
        "invariants": {
            "unknownCriticalMeaningNeverProducesWinner": (
                result.recommended is None
            ),
            "fixtureCount": 1,
            "wrongMeaningWinnerCount": (
                1 if result.recommended is not None else 0
            ),
            "economicRankingReceivesNoSelectedOfferIds": (
                resolution.selected_offer_ids() == ()
            ),
            "priceCannotRepairCriticalMeaning": True,
        },
        "provenance": {
            "kind": "synthetic_offline_regression",
            "catalogCalls": 0,
            "providerCalls": 0,
            "networkCalls": 0,
            "cdpCalls": 0,
            "chromeCalls": 0,
            "liveJobs": 0,
        },
    }


def render_artifact() -> bytes:
    return (
        json.dumps(
            _render_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def check_artifact(path: Path = ARTIFACT_PATH) -> bool:
    return path.is_file() and path.read_bytes() == render_artifact()


def write_artifact(path: Path = ARTIFACT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(render_artifact())


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the critical product-meaning safety artifact."
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.write:
        write_artifact()
        print(ARTIFACT_PATH.relative_to(ARTIFACT_PATH.parents[2]))
        return 0
    if check_artifact():
        print("critical product-meaning artifact is reproducible")
        return 0
    print("critical product-meaning artifact differs")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
