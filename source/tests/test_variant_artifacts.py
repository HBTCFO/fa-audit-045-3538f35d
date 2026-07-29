from __future__ import annotations

import json
from pathlib import Path

from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from foodagent_local_backend.variant_artifacts import (
    ARTIFACT_NAMES,
    PROVIDER_FREE_TEXT_SENTINEL,
    build_artifacts,
    check_artifacts,
    render_artifacts,
)


ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / "artifacts"
FORBIDDEN_KEYS = {
    "prompt",
    "providerMetadata",
    "fullProviderResponse",
    "cookies",
    "storage",
    "tokens",
    "cdpPayload",
    "browserHeaders",
}
RESOLVER_PRICE_KEYS = {
    "price",
    "currentPriceRub",
    "originalPriceRub",
    "discountAmountRub",
    "discountPercent",
    "unitPrice",
    "candidateWebUrl",
    "firstImage",
    "sourceIndex",
}


def _keys(value: object) -> set[str]:
    result: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            result.add(str(key))
            result.update(_keys(child))
    elif isinstance(value, list):
        for child in value:
            result.update(_keys(child))
    return result


def test_artifacts_are_byte_reproducible_and_committed() -> None:
    first = render_artifacts()
    second = render_artifacts()

    assert first == second
    assert tuple(first) == ARTIFACT_NAMES
    assert check_artifacts(ARTIFACT_DIR) == ()
    for name, expected in first.items():
        assert (ARTIFACT_DIR / name).read_bytes() == expected


def test_v023_blocker_artifacts_record_fail_closed_checks() -> None:
    artifacts = build_artifacts()
    assert artifacts["no-proposal-fail-closed-v1.json"]["checks"] == {
        "genericCucumberClarificationRequired": True,
        "explicitPickledHasNoFreshSubstitution": True,
        "genericCoffeeClarificationRequired": True,
        "explicitGroundSelected": True,
        "fishFilletExcludesWholeSubstitution": True,
        "unknownFamilyFailsClosed": True,
    }
    assert artifacts["medical-safety-language-v1.json"]["checks"][
        "allBlockedBeforeCatalog"
    ] is True
    assert artifacts["fresh-frozen-fish-v1.json"]["checks"] == {
        "allFrozen": True,
        "selectedFrozenOfferId": True,
        "chilledSeparateGroup": True,
    }
    assert artifacts["milk-szmzh-permission-v1.json"]["checks"] == {
        "permissionKeepsOrdinaryPrimary": True,
        "permissionKeepsDisclosedMaterialSubstitution": True,
        "requirementSelectsSzmzh": True,
    }
    uniqueness = artifacts["clarification-label-uniqueness-v1.json"][
        "checks"
    ]
    assert uniqueness == {
        "normalizedLabelsUnique": True,
        "chooseBestExactlyOnce": True,
        "allGroupsCoveredExactlyOnce": True,
        "technicalIdentifiersAbsent": True,
    }


def test_v023_artifacts_exclude_sensitive_fields_and_absolute_paths() -> None:
    artifacts = build_artifacts()
    names = ARTIFACT_NAMES[-5:]
    for name in names:
        artifact = artifacts[name]
        assert FORBIDDEN_KEYS.isdisjoint(_keys(artifact))
        serialized = json.dumps(
            artifact,
            ensure_ascii=False,
            sort_keys=True,
        )
        assert "/Users/" not in serialized
        assert PROVIDER_FREE_TEXT_SENTINEL not in serialized


def test_resolver_artifacts_exclude_prices_and_sensitive_fields() -> None:
    artifacts = build_artifacts()
    for name in ARTIFACT_NAMES[:4]:
        artifact = artifacts[name]
        assert FORBIDDEN_KEYS.isdisjoint(_keys(artifact))
        assert RESOLVER_PRICE_KEYS.isdisjoint(
            _keys(artifact["semanticInput"])
        )
        assert artifact["checks"]["pricesAbsentFromSemanticInput"] is True
        assert artifact["checks"]["allOfferIdsPreserved"] is True


def test_source_order_artifact_proves_all_four_canonical_boundaries() -> None:
    artifact = build_artifacts()[
        "variant-resolver-source-order-diff.json"
    ]

    assert len(artifact["families"]) == 4
    for family in artifact["families"]:
        assert family["checks"] == {
            "promptByteIdentical": True,
            "outputSchemaByteIdentical": True,
            "resolutionIdentical": True,
            "catalogPositionUsedForDecision": False,
        }
        assert (
            family["canonicalBoundaryHashes"]["directPromptSha256"]
            == family["canonicalBoundaryHashes"][
                "reversePromptSha256"
            ]
        )
        assert (
            family["canonicalBoundaryHashes"]["directSchemaSha256"]
            == family["canonicalBoundaryHashes"][
                "reverseSchemaSha256"
            ]
        )


def test_pipeline_artifact_uses_real_pipeline_and_valid_plan() -> None:
    artifact = build_artifacts()["pipeline-milk-integration-v1.json"]

    assert all(artifact["checks"].values())
    assert artifact["execution"] == {
        "catalogClientCalls": 1,
        "logicalMatcherCalls": 1,
        "pipelineApiCallCount": 1,
        "pipelineAiCallCount": 1,
        "networkCalls": 0,
        "cdpCalls": 0,
        "subprocessCalls": 0,
        "realAiCalls": 0,
        "retries": 0,
    }
    validate_pwa_plan_v11(artifact["result"]["plan"])
    assert artifact["result"]["selectedOfferId"] == "2101"
    assert "2102" in artifact["result"][
        "economicallyUsefulSubstitutionOfferIds"
    ]


def test_trust_boundary_artifact_records_only_safe_app_projection() -> None:
    artifact = build_artifacts()["trust-boundary-differences-v1.json"]

    assert artifact["checks"]["rawCandidateAdvisoryExported"] is False
    assert artifact["checks"]["providerAdvisoryCanRequireConsent"] is False
    assert artifact["checks"]["ultraPasteurizedConsentRequired"] is False
    assert artifact["checks"]["verifiedSzmzhConsentRequired"] is True
    assert artifact["checks"]["selectedLineBlockedByProviderText"] is False
    assert artifact["checks"]["externalEffects"] == {
        "networkCalls": 0,
        "cdpCalls": 0,
        "subprocessCalls": 0,
        "realAiCalls": 0,
    }
    assert FORBIDDEN_KEYS.isdisjoint(_keys(artifact))


def test_pipeline_family_artifact_covers_real_offline_flow() -> None:
    artifact = build_artifacts()["pipeline-variant-families-v1.json"]
    scenarios = {
        scenario["fixtureKey"]: scenario
        for scenario in artifact["scenarios"]
    }

    assert set(scenarios) == {
        "cucumber",
        "cucumber-pickled",
        "fish",
        "coffee-ground",
        "coffee",
    }
    assert all(
        scenario["execution"]["catalogCalls"] == 1
        and scenario["execution"]["combinedProviderCalls"] == 1
        and scenario["execution"]["networkCalls"] == 0
        and scenario["execution"]["cdpCalls"] == 0
        and scenario["execution"]["subprocessCalls"] == 0
        and scenario["execution"]["realAiCalls"] == 0
        for scenario in scenarios.values()
    )
    assert scenarios["coffee"]["status"] == "clarification_required"
    assert scenarios["coffee"]["selectedOfferId"] is None
    assert scenarios["coffee"]["plan"]["unresolvedLineCount"] == 1
    assert scenarios["cucumber"]["status"] == "clarification_required"
    assert scenarios["cucumber"]["selectedOfferId"] is None
    assert artifact["checks"] == {
        "oneCatalogAndCombinedProviderCallPerLine": True,
        "semanticGroupSelectedBeforeMoney": True,
        "typedDifferencesReachInternalRecommendation": True,
        "pwaPlanV11Validated": True,
        "externalEffectsBlockedByConstruction": True,
        "clarificationApiContinuationAvailable": True,
    }


def test_clarification_artifact_is_honest_about_current_boundary() -> None:
    artifact = build_artifacts()["clarification-boundary-v1.json"]

    assert artifact["status"] == "clarification_required"
    assert artifact["checks"] == {
        "intentAndProposalAgree": True,
        "questionNormalizedAndMatched": True,
        "ordinaryOptionLabelsUnique": True,
        "chooseBestOptionCount": 1,
        "technicalTermsAbsent": True,
        "jobApiCanContinueClarification": True,
        "pwaV11CarriesClarification": False,
        "currentPlanHasUnresolvedLine": True,
    }
    assert FORBIDDEN_KEYS.isdisjoint(_keys(artifact))


def test_v030_correctness_and_same_job_artifacts_are_safe() -> None:
    artifacts = build_artifacts()
    correctness = artifacts["correctness-guards-v030.json"]
    same_job = artifacts["same-job-clarification-v1.json"]
    fish = artifacts["sequential-fish-clarification-v1.json"]
    boundary = artifacts["job-user-action-boundary-v1.json"]

    assert correctness["checks"] == {
        "noSuitableGroupAlwaysTerminal": True,
        "allMedicalPhrasesStopBeforeCatalog": True,
        "ordinaryProductPhrasesRemainAllowed": True,
        "catalogCalls": 0,
        "providerCalls": 0,
        "networkCalls": 0,
        "cdpCalls": 0,
        "realAiCalls": 0,
    }
    assert same_job["execution"]["catalogCallsBeforeAnswer"] == 1
    assert same_job["execution"]["providerCallsBeforeAnswer"] == 1
    assert same_job["execution"]["catalogCallsAfterAnswer"] == 1
    assert same_job["execution"]["providerCallsAfterAnswer"] == 1
    assert all(same_job["checks"].values())
    assert all(fish["checks"].values())
    assert len(fish["questions"]) == 2
    assert boundary["behavior"]["sameJobContinues"] is True
    assert boundary["behavior"]["restartResult"] == (
        "clarification_expired"
    )

    serialized = json.dumps(
        {
            name: artifacts[name]
            for name in ARTIFACT_NAMES[-4:]
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    assert PROVIDER_FREE_TEXT_SENTINEL not in serialized
    assert "/Users/" not in serialized
    assert FORBIDDEN_KEYS.isdisjoint(
        _keys({name: artifacts[name] for name in ARTIFACT_NAMES[-4:]})
    )


def test_every_artifact_is_valid_stable_json() -> None:
    for name in ARTIFACT_NAMES:
        payload = json.loads((ARTIFACT_DIR / name).read_text("utf-8"))
        assert json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )


def test_v22_free_text_and_directional_artifacts_are_safe() -> None:
    artifacts = build_artifacts()
    boundary = artifacts["ai-free-text-boundary-v1.json"]
    cucumber = artifacts["cucumber-directional-differences-v1.json"]
    selection = artifacts["group-selection-boundary-v1.json"]
    families = artifacts["supported-family-regressions-v1.json"]

    assert boundary["checks"]["providerFreeTextAbsent"] is True
    assert boundary["checks"]["matchedAttributesBuiltByApplication"] is True
    assert boundary["checks"]["providerWarningsDiscarded"] is True
    assert PROVIDER_FREE_TEXT_SENTINEL not in json.dumps(
        artifacts,
        ensure_ascii=False,
        sort_keys=True,
    )
    assert all(cucumber["checks"].values())
    assert selection["checks"] == {
        "providerSelectedOfferIdIgnored": True,
        "clarificationRequired": True,
        "noProductSilentlySelected": True,
        "pwaPlanByteEquivalent": True,
        "priceUsedForGroupSelection": False,
    }
    assert all(
        value is True or isinstance(value, dict)
        for value in families["checks"].values()
    )
    assert FORBIDDEN_KEYS.isdisjoint(_keys(boundary))


def test_new_artifacts_are_byte_reproducible() -> None:
    first = render_artifacts()
    second = render_artifacts()
    for name in (
        "ai-free-text-boundary-v1.json",
        "cucumber-directional-differences-v1.json",
        "group-selection-boundary-v1.json",
        "supported-family-regressions-v1.json",
    ):
        assert first[name] == second[name]
