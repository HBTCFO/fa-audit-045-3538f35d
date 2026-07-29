from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str, path: Path):
    specification = importlib.util.spec_from_file_location(name, path)
    assert specification is not None
    assert specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


audit = _load_script(
    "combined_audit_v045",
    ROOT
    / "scripts"
    / "combined_semantic_downstream_hardening_audit_v045.py",
)
review = _load_script(
    "combined_review_v045",
    ROOT / "scripts" / "build_combined_review_v045.py",
)
requires_protected_baseline = pytest.mark.skipif(
    not review.review.BASELINE_ZIP.is_file(),
    reason="protected sibling 0.4.4 review ZIP is workspace-only",
)


def test_combined_artifacts_are_reproducible_and_committed() -> None:
    first = audit.render_artifacts()
    second = audit.render_artifacts()

    assert first == second
    assert audit.check_artifacts() == ()
    for name, payload in first.items():
        assert (
            ROOT / "artifacts" / "review" / name
        ).read_bytes() == payload


def test_combined_regressions_close_exactly_m01_through_m08() -> None:
    artifact = json.loads(
        (
            ROOT
            / "artifacts"
            / "review"
            / "combined-hardening-regressions-v045.json"
        ).read_text()
    )

    assert artifact["release"] == "0.4.5"
    assert [finding["id"] for finding in artifact["findings"]] == [
        "M-01",
        "M-02",
        "M-03",
        "M-04",
        "M-05",
        "M-06",
        "M-07",
        "M-08",
    ]
    assert sum(
        finding["caseCount"] for finding in artifact["findings"]
    ) == 75
    assert {finding["result"] for finding in artifact["findings"]} == {
        "PASS"
    }
    assert set(artifact["externalActivity"].values()) == {0}


def test_combined_matrix_covers_engine_basket_substitution_and_pwa() -> None:
    artifact = json.loads(
        (
            ROOT
            / "artifacts"
            / "review"
            / "combined-hardening-boundary-matrix-v045.json"
        ).read_text()
    )

    assert artifact["result"] == "PASS"
    assert artifact["normalUserPathMediumFindingsRemaining"] == 0
    assert artifact["dimensions"]["downstreamStage"] == [
        "engine",
        "basket",
        "substitution",
        "pwa_v1_1",
    ]
    assert artifact["dimensions"]["displayIdentityLength"] == [
        320,
        321,
        500,
        999,
        1000,
    ]


@requires_protected_baseline
def test_combined_review_is_bound_to_exact_protected_044_zip() -> None:
    assert review.review.CURRENT_VERSION == "0.4.5"
    assert review.review.BASELINE_VERSION == "0.4.4"
    assert review.review.BASELINE_ZIP_SHA256 == (
        "171ef137fa4bdd32aa8d087a895b57808d8ee39cf5045ccb6f12210e204b3e04"
    )
    assert review.review.sha256_file(review.review.BASELINE_ZIP) == (
        review.review.BASELINE_ZIP_SHA256
    )


@requires_protected_baseline
def test_review_source_snapshot_contains_combined_evidence() -> None:
    snapshot = review.review.snapshot_source()
    names = {path.as_posix() for path in snapshot}

    for required in (
        "kuper_browser_catalog/semantic_authorization.py",
        "kuper_browser_catalog/display_projection.py",
        "tests/test_combined_semantic_downstream_hardening_v045.py",
        "scripts/combined_semantic_downstream_hardening_audit_v045.py",
        "artifacts/review/combined-hardening-regressions-v045.json",
        "artifacts/review/combined-hardening-boundary-matrix-v045.json",
        "artifacts/review/combined-hardening-invariants-v045.json",
    ):
        assert required in names
