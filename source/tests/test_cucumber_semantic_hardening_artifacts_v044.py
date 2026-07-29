from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HISTORICAL_ARTIFACT_SHA256 = {
    "cucumber-semantic-hardening-regressions-v1.json": (
        "ed1a006cdf9ca29aa4af4f4cb77fa4e5959828a7869bbae873eaca939b6dc31f"
    ),
    "cucumber-semantic-invariants-v2.json": (
        "22d12c9483c00857598b3d654fddb424a3bc433c8e3704f2c25fff9a2e1f869c"
    ),
    "cucumber-semantic-matrix-v2.json": (
        "f55b1c132c49a64bbb904078fc70d11c5976a64e87ef891cdb1bd2f34e7ed45d"
    ),
}


def test_historical_v044_hardening_artifacts_remain_byte_exact() -> None:
    """Keep audited 0.4.4 evidence immutable under later semantics.

    Re-running the old generator through the current release would silently
    relabel 0.4.5 behavior as 0.4.4 evidence.  The combined release has its own
    generator and artifacts; these historical files stay bound to their
    audited bytes instead.
    """

    for name, expected_sha256 in HISTORICAL_ARTIFACT_SHA256.items():
        payload = (ROOT / "artifacts" / "review" / name).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == expected_sha256


def test_exact_regressions_cover_all_six_findings() -> None:
    payload = json.loads(
        (
            ROOT
            / "artifacts"
            / "review"
            / "cucumber-semantic-hardening-regressions-v1.json"
        ).read_text()
    )

    assert payload["schemaVersion"] == (
        "cucumber-semantic-hardening-regressions-v1"
    )
    assert [finding["id"] for finding in payload["findings"]] == [
        "M-01",
        "M-02",
        "M-03",
        "M-04",
        "M-05",
        "M-06",
    ]
    assert all(
        case["result"] == "PASS"
        for finding in payload["findings"]
        for case in finding["cases"]
    )
    assert set(payload["externalActivity"].values()) == {0}


def test_v2_matrix_uses_required_orthogonal_dimensions() -> None:
    payload = json.loads(
        (
            ROOT
            / "artifacts"
            / "review"
            / "cucumber-semantic-matrix-v2.json"
        ).read_text()
    )

    assert set(payload["dimensions"]) == {
        "baseProductRole",
        "processingState",
        "queryConstraintPolarity",
        "matcherClassification",
        "semanticSource",
        "evidenceState",
        "identityLengthState",
        "priceState",
        "candidateOrdering",
        "basketProjectionState",
        "substitutionAuthorizationState",
    }
    assert payload["preUserActionOutcomePreserved"] is True
    assert payload["postUserActionOutcomeRecordedSeparately"] is True
    assert all(
        {
            "titleDerivedState",
            "providerEvidenceState",
            "effectiveProcessingState",
            "baseProductRole",
        }
        <= set(case)
        for case in payload["titleCases"]
    )


def test_v2_machine_invariants_are_all_passing() -> None:
    payload = json.loads(
        (
            ROOT
            / "artifacts"
            / "review"
            / "cucumber-semantic-invariants-v2.json"
        ).read_text()
    )

    assert payload["failed"] == 0
    assert payload["passed"] >= 12
    assert all(
        item["result"] == "PASS"
        for item in payload["invariants"]
    )
