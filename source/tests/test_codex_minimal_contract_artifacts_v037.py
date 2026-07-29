from __future__ import annotations

import json
from pathlib import Path

from foodagent_local_backend.codex_minimal_contract_artifacts import (
    ARTIFACT_NAMES,
    build_artifacts,
    check_artifacts,
    render_artifact,
)
from kuper_browser_catalog.matcher_errors import (
    MATCHER_VALIDATION_ISSUE_CODES,
    MATCHER_VALIDATION_STAGES,
)


ROOT = Path(__file__).resolve().parents[1]


def test_minimal_contract_artifacts_record_expected_boundaries() -> None:
    artifacts = build_artifacts()
    contract = artifacts[ARTIFACT_NAMES[0]]
    codes = artifacts[ARTIFACT_NAMES[1]]

    assert all(contract["checks"].values())
    assert all(codes["checks"].values())
    assert contract["contractVersion"] == "codex-semantic-decision-v2"
    assert contract["transportSchema"]["summary"]["rootFields"] == [
        "matches",
        "variantDecision",
    ]
    assert contract["transportSchema"]["removedProviderFieldsPresent"] == []
    assert contract["trustBoundary"]["externalPlanContract"] == (
        "foodagent-pwa-basket-plan-v1.1"
    )


def test_minimal_contract_artifacts_are_byte_reproducible() -> None:
    first = build_artifacts()
    second = build_artifacts()

    assert first == second
    assert check_artifacts(ROOT / "artifacts") == ()
    for name, payload in first.items():
        assert (ROOT / "artifacts" / name).read_bytes() == (
            render_artifact(payload)
        )


def test_application_validation_artifact_exports_only_safe_codes() -> None:
    artifact = build_artifacts()[ARTIFACT_NAMES[1]]

    assert set(artifact["safeStages"]) == MATCHER_VALIDATION_STAGES
    assert set(artifact["safeIssueCodes"]) == (
        MATCHER_VALIDATION_ISSUE_CODES
    )
    for case in artifact["caseResults"]:
        assert case["safeStage"] in MATCHER_VALIDATION_STAGES
        assert set(case["issueCodes"]) <= MATCHER_VALIDATION_ISSUE_CODES
        assert set(case) == {
            "caseId",
            "blocked",
            "safeStage",
            "issueCodes",
            "issueCount",
        }


def test_artifacts_exclude_sensitive_and_raw_provider_payloads() -> None:
    rendered = json.dumps(
        build_artifacts(),
        ensure_ascii=False,
        sort_keys=True,
    ).casefold()

    for forbidden in (
        '"prompt"',
        '"providerresponse"',
        '"rawresponse"',
        '"stdout"',
        '"stderr"',
        '"cookie"',
        '"storage"',
        '"token"',
        '"browserheaders"',
        '"cdppayload"',
        "/users/",
        "synthetic-invented",
    ):
        assert forbidden not in rendered
