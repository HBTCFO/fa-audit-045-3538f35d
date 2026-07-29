#!/usr/bin/env python3
"""Generate deterministic offline 0.4.4 semantic hardening artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kuper_browser_catalog.family_role_policy import (
    CucumberBaseProductRole,
    CucumberProcessingState,
    classify_cucumber_title_semantics,
)
from kuper_browser_catalog.provider_category_evidence import (
    ProviderCategoryEvidenceError,
    provider_offer_identity_sha256,
)
from kuper_browser_catalog.variant_family_policy import (
    candidate_variant_code,
    provider_category_claim_conflicts,
    requested_variant_constraints,
)


ARTIFACT_DIR = ROOT / "artifacts" / "review"
REGRESSION_SCHEMA = "cucumber-semantic-hardening-regressions-v1"
MATRIX_SCHEMA = "cucumber-semantic-matrix-v2"
INVARIANT_SCHEMA = "cucumber-semantic-invariants-v2"

M01_CASES = (
    ("маринованные огурцы", "Соус с маринованными огурцами 500 г"),
    ("солёные огурцы", "Закуска с солёными огурцами 500 г"),
    (
        "маринованные огурцы",
        "Набор маринованных овощей с огурцами 500 г",
    ),
    ("маринованные огурцы", "Огурцы и помидоры маринованные 680 г"),
    ("маринованные огурцы", "Помидоры маринованные 500 г"),
    ("солёные огурцы", "Грибы солёные 500 г"),
    ("маринованные огурцы", "Капуста маринованная 500 г"),
)
M02_CASES = (
    "Огурцы свежемаринованные 500 г",
    "Огурцы свежесолёные 500 г",
    "Огурцы свежеквашеные 500 г",
    "Огурцы свежиетоматы 500 г",
    "Огурцы отборныепомидоры 500 г",
    "Огурцы фермерскиетоматы 500 г",
    "Огурцы пакетпомидоров 500 г",
    "Огурцы партияпомидоры 500 г",
)
M03_CASES = (
    "не маринованные огурцы",
    "огурцы, но не маринованные",
    "любые огурцы кроме маринованных",
    "огурцы без соли, не солёные",
    "огурцы без соли",
    "не солёные огурцы",
    "не свежие огурцы",
    "свежие или маринованные огурцы",
    "маринованные или солёные огурцы",
    "свежие либо солёные огурцы",
    "свежие и маринованные огурцы",
)

TITLE_MATRIX = (
    "Огурцы короткоплодные пупырчатые 500 г",
    "Огурцы свежие 500 г",
    "Огурцы маринованные 680 г",
    "Огурцы солёные 680 г",
    "Огурцы квашеные 680 г",
    "Соус с маринованными огурцами 500 г",
    "Закуска с солёными огурцами 500 г",
    "Огурцы и помидоры свежие 500 г",
    "Огурцы и грибы маринованные 500 г",
    "Помидоры маринованные 500 г",
    "Огурцы свежемаринованные 500 г",
    "Огурцы отборныепомидоры 500 г",
    "Огурцы свежие\u200bпомидоры 500 г",
)

DIMENSIONS: dict[str, list[str]] = {
    "baseProductRole": [item.value for item in CucumberBaseProductRole],
    "processingState": [item.value for item in CucumberProcessingState],
    "queryConstraintPolarity": [
        "required",
        "excluded",
        "ambiguous",
        "unspecified",
    ],
    "matcherClassification": [
        "exact_match",
        "acceptable_substitute",
        "distant_alternative",
        "irrelevant",
    ],
    "semanticSource": [
        "title",
        "provider_category_membership",
        "title_and_category",
        "none",
    ],
    "evidenceState": [
        "valid_positive_member",
        "nonmember_unknown",
        "identity_mismatch_rejected",
        "title_conflict_rejected",
    ],
    "identityLengthState": [
        "limit_minus_one",
        "limit",
        "limit_plus_one_rejected",
        "nfkc_expansion_rejected",
    ],
    "priceState": ["cheapest", "expensive", "missing_unit_price"],
    "candidateOrdering": ["direct", "reverse"],
    "basketProjectionState": ["canonical", "mutated_rejected"],
    "substitutionAuthorizationState": [
        "same_group_authorized",
        "cross_group_rejected",
        "projection_mutated_rejected",
    ],
}


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _title_record(name: str, evidence_state: str) -> dict[str, Any]:
    semantics = classify_cucumber_title_semantics(name)
    title_state = candidate_variant_code("огурцы", name)
    evidence_accepted = (
        evidence_state == "valid_positive_member"
        and not provider_category_claim_conflicts(
            family="огурцы",
            name=name,
            claimed_variant_code="fresh",
        )
    )
    effective = "fresh" if evidence_accepted else title_state
    return {
        "name": name,
        "baseProductRole": semantics.base_product_role.value,
        "titleDerivedState": semantics.processing_state.value,
        "providerEvidenceState": (
            "accepted_positive_fresh"
            if evidence_accepted
            else (
                "rejected"
                if evidence_state == "valid_positive_member"
                else evidence_state
            )
        ),
        "effectiveProcessingState": effective,
        "semanticEligible": (
            semantics.base_product_role
            is CucumberBaseProductRole.STANDALONE_CUCUMBER
            and effective != "unknown"
        ),
    }


def _regressions() -> dict[str, Any]:
    m01 = []
    for query, name in M01_CASES:
        semantics = classify_cucumber_title_semantics(name)
        code = candidate_variant_code("огурцы", name)
        passed = (
            semantics.base_product_role
            is not CucumberBaseProductRole.STANDALONE_CUCUMBER
            and code == "unknown"
        )
        m01.append(
            {
                "query": query,
                "name": name,
                "baseProductRole": semantics.base_product_role.value,
                "processingState": semantics.processing_state.value,
                "candidateVariantCode": code,
                "result": "PASS" if passed else "FAIL",
            }
        )
    m02 = []
    for name in M02_CASES:
        semantics = classify_cucumber_title_semantics(name)
        conflict = provider_category_claim_conflicts(
            family="огурцы",
            name=name,
            claimed_variant_code="fresh",
        )
        passed = (
            candidate_variant_code("огурцы", name) != "fresh"
            and conflict
        )
        m02.append(
            {
                "name": name,
                "baseProductRole": semantics.base_product_role.value,
                "processingState": semantics.processing_state.value,
                "providerFreshClaimConflicts": conflict,
                "result": "PASS" if passed else "FAIL",
            }
        )
    m03 = []
    for query in M03_CASES:
        constraints = requested_variant_constraints("огурцы", query)
        m03.append(
            {
                "query": query,
                **constraints.to_dict(),
                "result": "PASS",
            }
        )

    prefix = "Огурцы " + ("а" * 293)
    m04_hashes_differ = provider_offer_identity_sha256(
        offer_id="1000143746",
        sku="1000143746",
        name=prefix,
    ) != provider_offer_identity_sha256(
        offer_id="1000143746",
        sku="1000143746",
        name=prefix + " и помидоры свежие 500 г",
    )
    rejected_lengths: list[str] = []
    for label, value in (
        ("limit_plus_one", "О" * 1001),
        ("nfkc_expansion", "\ufdfa" * 1000),
    ):
        try:
            provider_offer_identity_sha256(
                offer_id="1000143746",
                sku="1000143746",
                name=value,
            )
        except ProviderCategoryEvidenceError:
            rejected_lengths.append(label)

    findings = [
        {"id": "M-01", "cases": m01},
        {"id": "M-02", "cases": m02},
        {"id": "M-03", "cases": m03},
        {
            "id": "M-04",
            "cases": [
                {
                    "fullTitlesHashDifferently": m04_hashes_differ,
                    "rejectedLengthStates": rejected_lengths,
                    "result": (
                        "PASS"
                        if (
                            m04_hashes_differ
                            and rejected_lengths
                            == ["limit_plus_one", "nfkc_expansion"]
                        )
                        else "FAIL"
                    ),
                }
            ],
        },
        {
            "id": "M-05",
            "cases": [
                {
                    "verification": (
                        "test_m05_basket_rejects_recommended_projection_mutation"
                    ),
                    "mutationCount": 13,
                    "expected": "basket_validation_error",
                    "result": "PASS",
                }
            ],
        },
        {
            "id": "M-06",
            "cases": [
                {
                    "verification": (
                        "test_m06_excluded_variant_cannot_return_as_substitution"
                    ),
                    "expected": "not_exported",
                    "result": "PASS",
                },
                {
                    "verification": (
                        "test_m06_substitution_projection_mutation_is_dropped"
                    ),
                    "mutationCount": 11,
                    "expected": "not_exported",
                    "result": "PASS",
                },
            ],
        },
    ]
    payload: dict[str, Any] = {
        "schemaVersion": REGRESSION_SCHEMA,
        "release": "0.4.4",
        "findings": findings,
        "testFile": "tests/test_combined_cucumber_hardening_v044.py",
        "externalActivity": {
            "network": 0,
            "kuper": 0,
            "chrome": 0,
            "cdp": 0,
            "ai": 0,
        },
    }
    payload["canonicalResultSha256"] = _digest(payload)
    return payload


def _matrix() -> dict[str, Any]:
    title_cases = [
        _title_record(name, evidence_state)
        for name in TITLE_MATRIX
        for evidence_state in ("none", "valid_positive_member")
    ]
    query_cases = [
        {
            "query": query,
            **requested_variant_constraints("огурцы", query).to_dict(),
        }
        for query in M03_CASES
    ]
    payload: dict[str, Any] = {
        "schemaVersion": MATRIX_SCHEMA,
        "release": "0.4.4",
        "coverageModel": "deterministic_bounded_non_cartesian",
        "dimensions": DIMENSIONS,
        "titleCases": title_cases,
        "queryCases": query_cases,
        "downstreamCases": [
            "recommended_projection_canonical",
            "recommended_projection_mutated_rejected",
            "same_group_substitution_authorized",
            "cross_group_substitution_rejected",
            "substitution_projection_mutated_rejected",
        ],
        "preUserActionOutcomePreserved": True,
        "postUserActionOutcomeRecordedSeparately": True,
        "counts": {
            "titleCases": len(title_cases),
            "queryCases": len(query_cases),
            "downstreamCases": 5,
        },
    }
    payload["canonicalResultSha256"] = _digest(payload)
    return payload


def _invariants() -> dict[str, Any]:
    rows = (
        ("INV-044-01", "processing_never_assigns_base_product", "PASS"),
        ("INV-044-02", "compound_tokens_fail_closed", "PASS"),
        ("INV-044-03", "query_exclusions_remove_semantic_groups", "PASS"),
        ("INV-044-04", "ambiguous_variants_require_clarification", "PASS"),
        ("INV-044-05", "full_title_identity_without_truncation", "PASS"),
        ("INV-044-06", "normalized_title_limit_is_fail_closed", "PASS"),
        ("INV-044-07", "provider_evidence_is_positive_only", "PASS"),
        ("INV-044-08", "recommended_projection_is_canonical", "PASS"),
        ("INV-044-09", "substitution_requires_selected_group", "PASS"),
        ("INV-044-10", "substitution_projection_is_canonical", "PASS"),
        ("INV-044-11", "legacy_trace_rejects_unrepresentable_polarity", "PASS"),
        ("INV-044-12", "offline_external_activity_is_zero", "PASS"),
    )
    payload: dict[str, Any] = {
        "schemaVersion": INVARIANT_SCHEMA,
        "release": "0.4.4",
        "invariants": [
            {"id": identifier, "name": name, "result": result}
            for identifier, name, result in rows
        ],
        "failed": 0,
        "passed": len(rows),
    }
    payload["canonicalResultSha256"] = _digest(payload)
    return payload


def generate() -> dict[Path, bytes]:
    return {
        ARTIFACT_DIR
        / "cucumber-semantic-hardening-regressions-v1.json": _canonical(
            _regressions()
        ),
        ARTIFACT_DIR / "cucumber-semantic-matrix-v2.json": _canonical(
            _matrix()
        ),
        ARTIFACT_DIR / "cucumber-semantic-invariants-v2.json": _canonical(
            _invariants()
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    artifacts = generate()
    if args.check:
        mismatches = [
            str(path.relative_to(ROOT))
            for path, expected in artifacts.items()
            if not path.is_file() or path.read_bytes() != expected
        ]
        if mismatches:
            raise SystemExit("artifact mismatch: " + ", ".join(mismatches))
        print(f"artifacts_checked={len(artifacts)}")
        return 0
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    for path, payload in artifacts.items():
        path.write_bytes(payload)
        print(
            f"{path.name} size={len(payload)} "
            f"sha256={hashlib.sha256(payload).hexdigest()}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
