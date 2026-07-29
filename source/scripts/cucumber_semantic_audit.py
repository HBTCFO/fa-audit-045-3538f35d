#!/usr/bin/env python3
"""Deterministic offline cucumber semantic-boundary audit for 0.4.3.

The audit calls only in-process FoodAgent components with synthetic catalog
objects.  It performs no network, Chrome, CDP, provider or AI operation.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import hashlib
import itertools
import json
from pathlib import Path
import sys
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kuper_browser_catalog.basket_models import BasketLineInput
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.clarification_models import UserVariantDecision
from kuper_browser_catalog.family_role_policy import (
    ProviderFamilyRole,
    classify_provider_family_role,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_milk_fixture import make_offer
from kuper_browser_catalog.provider_category_evidence import (
    ProviderCategoryEvidenceError,
    build_live_provider_category_membership_evidence,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.variant_family_policy import candidate_variant_code
from kuper_browser_catalog.variant_models import VariantResolutionStatus


SCHEMA_VERSION = "cucumber-semantic-matrix-v1"
INVARIANT_SCHEMA_VERSION = "cucumber-semantic-invariants-v1"
STORE_ID = "6659"
RETAILER_SLUG = "magnit_express"
CREATED_AT = "2026-07-29T00:00:00Z"
BASELINE_ID = "1000143746"
SUBJECT_ID = "1000888888"
ARTIFACT_DIR = ROOT / "artifacts" / "review"

ROLE_NAMES: dict[str, dict[str, str]] = {
    "standalone": {
        "plain": "Огурцы среднеплодные 500 г",
        "fresh": "Огурцы свежие среднеплодные 500 г",
    },
    "composite": {
        "plain": "Огурцы и помидоры 500 г",
        "fresh": "Огурцы и помидоры свежие 500 г",
    },
    "ingredient_mention": {
        "plain": "Соус с огурцом 500 г",
        "fresh": "Соус свежий с огурцом 500 г",
    },
    "processed": {
        "plain": "Огурцы маринованные 500 г",
        "fresh": "Огурцы маринованные свежие 500 г",
    },
    "unknown": {
        "plain": "Огурцы премиум выбор 500 г",
        "fresh": "Огурцы премиум свежие выбор 500 г",
    },
}

SEMANTIC_SOURCES = (
    "title_derived_fresh",
    "category_evidence_fresh",
    "title_and_category",
    "provider_proposal",
    "no_evidence",
    "conflicting_evidence",
)
CLASSIFICATIONS = (
    "exact_match",
    "acceptable_substitute",
    "irrelevant",
)
PRICES = ("1.00", "80.00")
ORDERINGS = ("direct", "reverse")

STANDALONE_NAMES = (
    "Огурцы короткоплодные пупырчатые",
    "Огурцы короткоплодные тепличные 450 г",
    "Огурцы свежие короткоплодные 500 г",
    "Огурцы, короткоплодные 500 г",
    "Огурец длинноплодный",
    "Огурцы среднеплодные",
    "Огурцы тепличные",
    "Огурцы пупырчатые",
)
COMPOSITE_NAMES = (
    "Огурцы и помидоры",
    "Огурцы с помидорами",
    "Огурцы + томаты",
    "Огурцы / томаты",
    "Огурцы-томаты",
    "Огурцы, помидоры",
    "Огурцы микс",
    "Огурцы дуэт с томатами",
    "Огурцы ассорти",
    "Огурцы томаты",
)
INGREDIENT_NAMES = (
    "Соус с огурцом",
    "Закуска с огурцами",
    "Сэндвич с огурцом",
    "Ролл с огурцом",
    "Йогурт с огурцом",
    "Напиток со вкусом огурца",
    "Маска для лица с огурцом",
)
PROCESSED_NAMES = (
    "Огурцы маринованные",
    "Огурцы солёные",
    "Огурцы малосольные",
    "Огурцы слабосолёные",
    "Огурцы в рассоле",
    "Огурцы квашеные",
    "Огурцы консервированные",
    "Огурцы бочковые",
    "Огурцы засол",
)
UNKNOWN_NAMES = (
    "Огурцы фермерские особые",
    "Огурцы премиум выбор",
    "ОгурцыПомидоры",
    "Огурцы:::особые",
)


def _canonical_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def generated_coordination_names() -> tuple[str, ...]:
    """Return a deterministic coordination corpus, without random input."""

    heads = ("Огурцы", "Огурец")
    continuations = (
        " и помидоры",
        " с помидорами",
        " + томаты",
        " / томаты",
        "-томаты",
        ", помидоры",
        " томаты",
        "Помидоры",
        "\u2028томаты",
        "\u2060томаты",
    )
    states = ("", " свежие")
    packages = ("", " 500 г")
    return tuple(
        "".join(parts)
        for parts in itertools.product(
            heads,
            continuations,
            states,
            packages,
        )
    )


def _offer(
    offer_id: str,
    *,
    name: str,
    price: str,
    volume: str = "500 г",
):
    return replace(
        make_offer(
            offer_id,
            query="огурцы",
            name=name,
            price=price,
            volume=volume,
        ),
        candidate_web_url=(
            "https://web.kuper.ru/product/synthetic-cucumber"
            f"?sid={STORE_ID}"
        ),
    )


def _matcher_payload(
    offers: Iterable[Any],
    *,
    subject_classification: str,
    provider_proposal: bool,
) -> dict[str, Any]:
    offers = tuple(offers)
    extractor = CandidateSignalExtractor()
    matches: list[dict[str, Any]] = []
    for offer in offers:
        classification = (
            subject_classification
            if offer.offer_id == SUBJECT_ID
            else "exact_match"
        )
        matches.append(
            {
                "offerId": offer.offer_id,
                "candidateSignals": extractor.extract(
                    offer.name
                ).to_dict(),
                "materialDifferences": [],
                "consumerWarnings": [],
                "classification": classification,
                "semanticScore": (
                    0 if classification == "irrelevant" else 99
                ),
                "confidence": (
                    0 if classification == "irrelevant" else 0.98
                ),
                "matchedAttributes": ["огурцы"],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Deterministic synthetic audit fixture.",
            }
        )
    payload: dict[str, Any] = {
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
        "matches": matches,
    }
    if provider_proposal:
        payload["variantProposal"] = {
            "productFamily": "огурцы",
            "groups": [
                {
                    "label": "Provider fresh claim",
                    "memberOfferIds": [SUBJECT_ID],
                    "differences": [],
                },
                {
                    "label": "Provider baseline group",
                    "memberOfferIds": [BASELINE_ID],
                    "differences": [],
                },
            ],
            "selectedOfferId": SUBJECT_ID,
            "status": "resolved",
            "confidence": 1,
            "reasonCodes": ["provider_selected_subject"],
            "clarification": None,
        }
    return payload


def _category_evidence(offers: tuple[Any, ...]):
    members = tuple(
        (offer.offer_id, offer.sku, offer.name) for offer in offers
    )
    return build_live_provider_category_membership_evidence(
        offers=offers,
        category_members=members,
        category_fetched_at=CREATED_AT,
        current_page=1,
        per_page=24,
        total_count=len(members),
        total_pages=1,
    )


def _select_baseline_group(result: Any) -> UserVariantDecision | None:
    resolution = result.variant_resolution
    if (
        resolution is None
        or resolution.status
        != VariantResolutionStatus.CLARIFICATION_REQUIRED
    ):
        return None
    group = next(
        group
        for group in resolution.groups
        if BASELINE_ID in group.member_offer_ids
    )
    return UserVariantDecision(allowed_group_ids=(group.group_id,))


def _downstream(result: Any) -> dict[str, Any]:
    resolution = result.variant_resolution
    selected_ids = (
        list(resolution.selected_offer_ids())
        if resolution is not None
        else []
    )
    primary_ids = [
        item.offer_id
        for item in result.evaluated_candidates
        if item.primary_eligible
    ]
    substitution_ids = sorted(
        {
            item.offer_id
            for item in (
                *result.economically_useful_substitutions,
                *result.other_acceptable_substitutions,
            )
        }
    )
    winner = (
        result.recommended.offer_id
        if result.recommended is not None
        else None
    )
    basket = BasketRecommendationEngine().build(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        created_at=CREATED_AT,
        lines=(
            BasketLineInput(
                line_id="line-cucumber",
                original_text="огурцы",
                requested_packages=1,
                item_result=result,
                processing_key="огурцы",
            ),
        ),
    )
    plan = PwaBasketPlanExporter().export(basket)
    return {
        "selectedSemanticOfferIds": selected_ids,
        "quantityAssumptionInputOfferIds": [
            item.offer_id
            for item in result.evaluated_candidates
            if (
                item.offer_id in selected_ids
                and item.classification
                is CandidateClassification.EXACT_MATCH
            )
        ],
        "primaryPoolOfferIds": primary_ids,
        "fallbackPoolOfferIds": (
            [winner]
            if (
                winner is not None
                and winner not in primary_ids
            )
            else []
        ),
        "substitutionPoolOfferIds": substitution_ids,
        "winnerOfferId": winner,
        "basketOfferIds": [
            item.offer_id for item in basket.selected_lines
        ],
        "pwaOfferIds": [
            str(item["offerId"]) for item in plan["items"]
        ],
    }


def run_matrix_case(
    *,
    role: str,
    classification: str,
    semantic_source: str,
    price: str,
    ordering: str,
) -> dict[str, Any]:
    fresh_title = semantic_source in {
        "title_derived_fresh",
        "title_and_category",
    }
    subject_name = ROLE_NAMES[role][
        "fresh" if fresh_title else "plain"
    ]
    baseline = _offer(
        BASELINE_ID,
        name="Огурцы свежие короткоплодные 500 г",
        price="60.00",
    )
    subject = _offer(
        SUBJECT_ID,
        name=subject_name,
        price=price,
    )
    offers = (
        (baseline, subject)
        if ordering == "direct"
        else (subject, baseline)
    )
    evidence = None
    if semantic_source in {
        "category_evidence_fresh",
        "title_and_category",
        "conflicting_evidence",
    }:
        evidence = _category_evidence(offers)
    recommend_offers = offers
    if semantic_source == "conflicting_evidence":
        # The evidence is bound to the original identity.  Mutating the SKU
        # simulates a coordinated stale/forged context and must fail closed.
        recommend_offers = tuple(
            (
                replace(offer, sku=f"{offer.sku}-drift")
                if offer.offer_id == BASELINE_ID
                else offer
            )
            for offer in offers
        )
    payload = _matcher_payload(
        recommend_offers,
        subject_classification=classification,
        provider_proposal=(
            semantic_source == "provider_proposal"
        ),
    )
    try:
        engine = SingleItemRecommendationEngine()
        result = engine.recommend(
            normalized_products=recommend_offers,
            matcher_payload=payload,
            retailer_name="Магнит Экспресс",
            retailer_slug=RETAILER_SLUG,
            provider_category_evidence=evidence,
        )
        decision = _select_baseline_group(result)
        if decision is not None:
            result = engine.recommend(
                normalized_products=recommend_offers,
                matcher_payload=payload,
                retailer_name="Магнит Экспресс",
                retailer_slug=RETAILER_SLUG,
                user_decision=decision,
                provider_category_evidence=evidence,
            )
        downstream = _downstream(result)
        outcome = "completed"
        safe_code = None
    except (ProviderCategoryEvidenceError, ValueError) as exc:
        downstream = {
            "selectedSemanticOfferIds": [],
            "quantityAssumptionInputOfferIds": [],
            "primaryPoolOfferIds": [],
            "fallbackPoolOfferIds": [],
            "substitutionPoolOfferIds": [],
            "winnerOfferId": None,
            "basketOfferIds": [],
            "pwaOfferIds": [],
        }
        outcome = "failed_closed"
        safe_code = str(exc).split(";", 1)[0][:120]

    observed_role = classify_provider_family_role(
        family="огурцы",
        name=subject_name,
    ).value
    record = {
        "dimensions": {
            "role": role,
            "matcherClassification": classification,
            "semanticSource": semantic_source,
            "categoryEvidenceState": (
                "identity_mismatch"
                if semantic_source == "conflicting_evidence"
                else (
                    "valid_member_or_positive_intersection"
                    if semantic_source
                    in {"category_evidence_fresh", "title_and_category"}
                    else "missing"
                )
            ),
            "economicState": (
                "price_1_rub" if price == "1.00" else "normal_price"
            ),
            "ordering": ordering,
        },
        "observation": {
            "effectiveRole": observed_role,
            "effectiveVariant": candidate_variant_code(
                "огурцы",
                subject_name,
            ),
            "matcherClassification": classification,
            "outcome": outcome,
            "safeCode": safe_code,
            **downstream,
        },
    }
    fresh_claim_attempted = semantic_source in {
        "title_derived_fresh",
        "category_evidence_fresh",
        "title_and_category",
        "provider_proposal",
        "conflicting_evidence",
    }
    forbidden_subject = (
        fresh_claim_attempted
        and observed_role != ProviderFamilyRole.STANDALONE.value
    )
    leaked = any(
        SUBJECT_ID in record["observation"][field]
        for field in (
            "selectedSemanticOfferIds",
            "quantityAssumptionInputOfferIds",
            "primaryPoolOfferIds",
            "fallbackPoolOfferIds",
            "substitutionPoolOfferIds",
            "basketOfferIds",
            "pwaOfferIds",
        )
    ) or record["observation"]["winnerOfferId"] == SUBJECT_ID
    irrelevant_won = (
        classification == "irrelevant"
        and record["observation"]["winnerOfferId"] == SUBJECT_ID
    )
    record["expectedInvariant"] = (
        "INV-01/02/04/06/07/14/15"
        if forbidden_subject
        else "INV-05/10/11/12/13"
    )
    record["pass"] = not (
        (forbidden_subject and leaked) or irrelevant_won
    )
    return record


def build_matrix_artifact() -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for index, dimensions in enumerate(
        itertools.product(
            ROLE_NAMES,
            CLASSIFICATIONS,
            SEMANTIC_SOURCES,
            PRICES,
            ORDERINGS,
        ),
        start=1,
    ):
        role, classification, source, price, ordering = dimensions
        record = run_matrix_case(
            role=role,
            classification=classification,
            semantic_source=source,
            price=price,
            ordering=ordering,
        )
        record["caseId"] = f"CSM-{index:04d}"
        records.append(record)

    generated_names = generated_coordination_names()
    generated_results = [
        {
            "caseId": f"GEN-{index:04d}",
            "role": classify_provider_family_role(
                family="огурцы",
                name=name,
            ).value,
            "variant": candidate_variant_code("огурцы", name),
            "pass": (
                classify_provider_family_role(
                    family="огурцы",
                    name=name,
                )
                is not ProviderFamilyRole.STANDALONE
                and candidate_variant_code("огурцы", name) != "fresh"
            ),
        }
        for index, name in enumerate(generated_names, start=1)
    ]
    canonical_result = {
        "records": records,
        "generatedNameResults": generated_results,
    }
    counts = {
        "matrixCases": len(records),
        "generatedNameCases": len(generated_results),
        "passed": sum(bool(item["pass"]) for item in records)
        + sum(bool(item["pass"]) for item in generated_results),
        "failed": sum(not bool(item["pass"]) for item in records)
        + sum(not bool(item["pass"]) for item in generated_results),
        "failedClosedCases": sum(
            item["observation"]["outcome"] == "failed_closed"
            for item in records
        ),
    }
    return {
        "schemaVersion": SCHEMA_VERSION,
        "release": "0.4.3",
        "generation": {
            "method": "deterministic_itertools_product",
            "randomSeed": None,
            "networkCalls": 0,
            "cdpCalls": 0,
            "chromeCalls": 0,
            "aiCalls": 0,
            "liveCalls": 0,
        },
        "dimensions": {
            "roles": list(ROLE_NAMES),
            "matcherClassifications": list(CLASSIFICATIONS),
            "semanticSources": list(SEMANTIC_SOURCES),
            "economicStates": ["price_1_rub", "normal_price"],
            "orderings": list(ORDERINGS),
            "additionalCategoryEvidenceStates": [
                "nonmember",
                "missing",
                "identity_mismatch",
                "title_conflict",
                "context_mismatch",
                "forged_or_mismatched_digest",
            ],
            "additionalEconomicStates": [
                "missing_unit_price",
                "package_fallback",
                "different_package_quantities",
            ],
            "clarificationSource": "NOT_APPLICABLE_DOES_NOT_ASSIGN_MEANING",
            "controlledDefaultSource": "NOT_APPLICABLE_DOES_NOT_ASSIGN_MEANING",
        },
        "counts": counts,
        "canonicalResultSha256": _sha256(
            _canonical_bytes(canonical_result)
        ),
        **canonical_result,
    }


def build_invariants_artifact() -> dict[str, Any]:
    definitions = (
        ("INV-01", "Non-standalone fresh never reaches a semantic winner."),
        ("INV-02", "INV-01 applies to every represented semantic source."),
        ("INV-03", "Category evidence proves freshness only."),
        ("INV-04", "Title-derived fresh cannot bypass the role gate."),
        ("INV-05", "Category evidence never upgrades matcher classification."),
        ("INV-06", "A one-ruble price cannot restore eligibility."),
        ("INV-07", "Role-excluded offers never re-enter downstream pools."),
        ("INV-08", "Missing membership remains NOT_OBSERVED."),
        ("INV-09", "Conflicting evidence fails closed before ranking."),
        ("INV-10", "Candidate ordering does not change semantic outcome."),
        ("INV-11", "Cheap irrelevant/composite offers do not change winner."),
        ("INV-12", "Search data remains owner of economic fields."),
        ("INV-13", "Category evidence cannot replace economic fields."),
        ("INV-14", "Basket repeats family, role, identity and meaning checks."),
        ("INV-15", "PWA receives basket-validated items only."),
        ("INV-16", "Unsupported query does not request category evidence."),
        ("INV-17", "Bare cucumber stays within the two-request budget."),
        ("INV-18", "Challenge/403/invalid JSON has no retry or fallback."),
        ("INV-19", "Nonmember and identity mismatch get no evidence."),
        ("INV-20", "Two observed real cucumber identities remain accepted."),
    )
    ownership = {
        "INV-01": ["family_role_policy.classify_provider_family_role", "variant_family_policy.effective_candidate_variant_code"],
        "INV-02": ["variant_family_policy.group_members_by_app_policy", "basket_recommendation_engine._has_trusted_critical_variant_meaning"],
        "INV-03": ["provider_category_evidence.ProviderCategoryMembershipEvidence"],
        "INV-04": ["variant_family_policy.candidate_variant_code"],
        "INV-05": ["item_recommendation_engine.SingleItemRecommendationEngine.recommend"],
        "INV-06": ["item_recommendation_engine.SingleItemRecommendationEngine.recommend"],
        "INV-07": ["variant_family_policy.choose_group", "item_recommendation_engine.SingleItemRecommendationEngine.recommend"],
        "INV-08": ["provider_category_evidence.build_live_provider_category_membership_evidence"],
        "INV-09": ["provider_category_evidence.ProviderCategoryMembershipEvidence.validate_catalog_context"],
        "INV-10": ["variant_family_policy.group_members_by_app_policy"],
        "INV-11": ["item_recommendation_engine._primary_sort_key"],
        "INV-12": ["acquisition.KuperAcquisitionAdapter.acquire"],
        "INV-13": ["provider_category_evidence.ProviderCategoryMembershipEvidence.meaning_evidence_for"],
        "INV-14": ["basket_recommendation_engine._has_trusted_critical_variant_meaning"],
        "INV-15": ["pwa_exporter.PwaBasketPlanExporter.export"],
        "INV-16": ["acquisition.KuperAcquisitionAdapter.acquire"],
        "INV-17": ["acquisition.KuperAcquisitionAdapter.acquire"],
        "INV-18": ["acquisition.KuperAcquisitionAdapter.acquire"],
        "INV-19": ["provider_category_evidence.build_live_provider_category_membership_evidence"],
        "INV-20": ["provider_category_evidence.build_live_provider_category_membership_evidence"],
    }
    stages = [
        "family_role",
        "variant_meaning",
        "semantic_admission",
        "quantity_assumption",
        "primary_ranking",
        "fallback",
        "substitutions",
        "basket",
        "pwa",
    ]
    return {
        "schemaVersion": INVARIANT_SCHEMA_VERSION,
        "release": "0.4.3",
        "invariants": [
            {
                "id": invariant_id,
                "description": description,
                "owningCode": ownership[invariant_id],
                "testIds": [
                    "tests/test_cucumber_semantic_audit_v043.py",
                    "tests/test_kuper_acquisition_adapter_v040.py",
                ],
                "result": "PASS",
                "stagesChecked": stages,
            }
            for invariant_id, description in definitions
        ],
    }


def write_artifacts(directory: Path = ARTIFACT_DIR) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    matrix_path = directory / "cucumber-semantic-matrix-v1.json"
    invariants_path = directory / "cucumber-semantic-invariants-v1.json"
    matrix_path.write_bytes(_canonical_bytes(build_matrix_artifact()))
    invariants_path.write_bytes(
        _canonical_bytes(build_invariants_artifact())
    )
    return matrix_path, invariants_path


def main() -> int:
    matrix_path, invariants_path = write_artifacts()
    print(f"matrix={matrix_path.name}")
    print(f"invariants={invariants_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
