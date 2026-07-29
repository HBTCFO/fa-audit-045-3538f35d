from __future__ import annotations

import json
from pathlib import Path

from foodagent_local_backend.trust_safety_artifacts_v034 import (
    ARTIFACT_NAMES,
    build_artifacts,
    check_artifacts,
    render_artifact,
)


ROOT = Path(__file__).resolve().parents[1]


def test_v034_artifacts_record_expected_boundaries() -> None:
    artifacts = build_artifacts()

    assert all(artifacts[ARTIFACT_NAMES[0]]["checks"].values())
    assert all(artifacts[ARTIFACT_NAMES[1]]["checks"].values())
    assert all(artifacts[ARTIFACT_NAMES[2]]["checks"].values())
    assert all(artifacts[ARTIFACT_NAMES[3]]["checks"].values())


def test_v034_artifacts_are_byte_reproducible_and_committed() -> None:
    artifacts = build_artifacts()

    assert check_artifacts(ROOT / "artifacts") == ()
    assert artifacts == build_artifacts()
    for name, value in artifacts.items():
        expected = render_artifact(value)
        assert expected == render_artifact(build_artifacts()[name])
        assert (ROOT / "artifacts" / name).read_bytes() == expected


def test_v034_artifacts_exclude_sensitive_and_provider_payloads() -> None:
    serialized = json.dumps(
        build_artifacts(),
        ensure_ascii=False,
        sort_keys=True,
    )
    folded = serialized.casefold()

    for forbidden in (
        "provider_private_sentinel",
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
