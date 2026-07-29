from __future__ import annotations

import json
from pathlib import Path

from foodagent_local_backend.trust_safety_artifacts_v033 import (
    ARTIFACT_NAMES,
    PROVIDER_SENTINEL,
    build_artifacts,
    check_artifacts,
    render_artifact,
)


ROOT = Path(__file__).resolve().parents[1]


def test_v033_artifacts_record_expected_offline_boundaries() -> None:
    artifacts = build_artifacts()

    medical = artifacts[ARTIFACT_NAMES[0]]
    assert medical["checks"]["allMedicalCasesBlocked"] is True
    assert medical["checks"]["allOrdinaryCasesAllowed"] is True

    queries = artifacts[ARTIFACT_NAMES[1]]
    assert queries["checks"]["allNegationsForbidden"] is True

    disclosure = artifacts[ARTIFACT_NAMES[2]]
    assert disclosure["verifiedSignals"] == {
        "positivePhrase": "contains",
        "negativePhrase": "none",
        "suspiciousMarker": "suspected",
    }
    assert all(disclosure["checks"].values())
    assert (
        disclosure["confirmedSubstitute"]["sameResultForSourceOrder"]
        is True
    )
    assert disclosure["suspiciousMarker"]["silentUnsafePrimary"] is False


def test_v033_artifacts_are_byte_reproducible_and_committed() -> None:
    artifacts = build_artifacts()

    assert check_artifacts(ROOT / "artifacts") == ()
    for name, value in artifacts.items():
        expected = render_artifact(value)
        assert expected == render_artifact(build_artifacts()[name])
        assert (ROOT / "artifacts" / name).read_bytes() == expected


def test_v033_artifacts_exclude_sensitive_or_untrusted_payloads() -> None:
    artifacts = build_artifacts()
    serialized = json.dumps(
        artifacts,
        ensure_ascii=False,
        sort_keys=True,
    )
    folded = serialized.casefold()

    assert PROVIDER_SENTINEL not in serialized
    for forbidden in (
        '"prompt"',
        '"airesponse"',
        '"providerresponse"',
        '"cookie"',
        '"storage"',
        '"token"',
        '"cdppayload"',
        '"browserheaders"',
        "/users/",
    ):
        assert forbidden not in folded
