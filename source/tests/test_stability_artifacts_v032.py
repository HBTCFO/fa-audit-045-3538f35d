from __future__ import annotations

from pathlib import Path

from foodagent_local_backend.stability_artifacts_v032 import (
    ARTIFACT_NAME,
    build_artifact,
    check_artifact,
    render_artifact,
)


ROOT = Path(__file__).resolve().parents[1]


def test_v032_artifact_records_only_safe_offline_outcomes() -> None:
    artifact = build_artifact()

    assert all(
        row["blockedBeforeCatalog"]
        for row in artifact["medicalBoundary"]
    )
    assert all(
        row["milkFatSubstitute"] == "contains"
        for row in artifact["catalogMilkFatBoundary"]
    )
    assert all(
        row["state"] == "forbidden"
        for row in artifact["queryMilkFatBoundary"]
    )
    assert artifact["provenance"] == {
        "kind": "synthetic_offline_regression",
        "networkCalls": 0,
        "cdpCalls": 0,
        "browserCalls": 0,
        "aiCalls": 0,
        "liveJobs": 0,
    }
    assert "prompt" not in str(artifact).casefold()
    assert "cookie" not in str(artifact).casefold()


def test_v032_artifact_is_byte_reproducible_and_committed() -> None:
    assert render_artifact() == render_artifact()
    assert check_artifact(ROOT / "artifacts") == ()
    assert (ROOT / "artifacts" / ARTIFACT_NAME).read_bytes() == (
        render_artifact()
    )
