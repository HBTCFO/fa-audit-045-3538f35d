"""Build deterministic offline artifacts for provider category evidence."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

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
from kuper_browser_catalog.provider_category_evidence import (
    ProviderCategoryMembershipEvidence,
    load_provider_category_membership_evidence,
)
from kuper_browser_catalog.provider_category_trace import (
    build_provider_category_decision_trace,
    provider_category_decision_trace_schema,
)


ARTIFACT_SHA256 = (
    "c7d72a5d707d79765c80e0fe9cc0ebbf"
    "9e467373287102e49a912cdb18740843"
)
IDENTITY_ARTIFACT_SHA256 = (
    "d2beb796eb8ec2755a370f04cfed19ec"
    "1ce54c07a2f2615f18086ad406d34afa"
)


def _source_artifact() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "artifacts"
        / "provider-category-membership-v1.json"
    )


def _identity_artifact() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "artifacts"
        / "provider-category-member-identities-v1.json"
    )


def _offers():
    return (
        replace(
            make_offer(
                "1000143746",
                query="огурцы",
                name="Огурцы короткоплодные пупырчатые",
                price="49.50",
                volume="500 г",
            ),
            sku="15177219",
        ),
        replace(
            make_offer(
                "1000227406",
                query="огурцы",
                name="Огурцы короткоплодные тепличные 450 г",
                price="95",
                volume="450 г",
            ),
            sku="15169413",
        ),
    )


def _matcher_payload(offers) -> dict[str, object]:
    extractor = CandidateSignalExtractor()
    return {
        "shoppingIntent": {
            "originalQuery": "огурцы",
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
                "offerId": offer.offer_id,
                "candidateSignals": extractor.extract(
                    offer.name
                ).to_dict(),
                "materialDifferences": [],
                "consumerWarnings": [],
                "classification": (
                    CandidateClassification.EXACT_MATCH.value
                ),
                "semanticScore": 99,
                "confidence": 0.98,
                "matchedAttributes": ["огурцы"],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Deterministic offline fixture.",
            }
            for offer in offers
        ],
    }


def load_evidence() -> ProviderCategoryMembershipEvidence:
    source = _source_artifact().read_bytes()
    return load_provider_category_membership_evidence(
        source,
        expected_sha256=ARTIFACT_SHA256,
        identity_raw=_identity_artifact().read_bytes(),
        expected_identity_sha256=IDENTITY_ARTIFACT_SHA256,
    )


def build_artifacts() -> dict[str, dict[str, Any]]:
    evidence = load_evidence()
    offers = _offers()
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_payload(offers),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        provider_category_evidence=evidence,
    )
    trace = build_provider_category_decision_trace(
        normalized_products=offers,
        recommendation=recommendation,
        evidence=evidence,
    )
    return {
        "provider-category-decision-trace-v1.1.json": trace,
        "provider-category-decision-trace-v1.1.schema.json": (
            provider_category_decision_trace_schema()
        ),
    }


__all__ = [
    "ARTIFACT_SHA256",
    "IDENTITY_ARTIFACT_SHA256",
    "build_artifacts",
    "load_evidence",
]
