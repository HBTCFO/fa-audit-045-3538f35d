from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_provider_category_review.py"
SPEC = importlib.util.spec_from_file_location("review_044", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)
pytestmark = pytest.mark.skipif(
    not review.BASELINE_ZIP.is_file(),
    reason="protected sibling 0.4.3 review ZIP is workspace-only",
)


def test_review_targets_044_over_immutable_043() -> None:
    assert review.CURRENT_VERSION == "0.4.4"
    assert review.BASELINE_VERSION == "0.4.3"
    assert review.BASELINE_ZIP_SHA256 == (
        "0ce66113bf98ef93de22382d781497b2"
        "886c702ff016c03352374a1ede515a05"
    )
    assert review.sha256_file(review.BASELINE_ZIP) == (
        review.BASELINE_ZIP_SHA256
    )


def test_current_snapshot_excludes_runtime_and_contains_policy() -> None:
    snapshot = review.snapshot_source()
    names = {path.as_posix() for path in snapshot}

    assert (
        Path("kuper_browser_catalog/family_role_policy.py").as_posix()
        in names
    )
    assert (
        Path("kuper_browser_catalog/provider_category_evidence.py")
        .as_posix()
        in names
    )
    assert (
        Path("kuper_browser_catalog/variant_family_policy.py").as_posix()
        in names
    )
    assert (
        Path("kuper_browser_catalog/basket_recommendation_engine.py")
        .as_posix()
        in names
    )
    assert (
        Path("docs/KUPER-CUCUMBER-SEMANTIC-HARDENING-0.4.4.md")
        .as_posix()
        in names
    )
    assert (
        Path("docs/CHATGPT-PRO-HANDOFF-0.4.4.md").as_posix()
        in names
    )
    for required in (
        "docs/reviews/CUCUMBER-SEMANTIC-BOUNDARY-MAP-0.4.4.md",
        "docs/reviews/CUCUMBER-SEMANTIC-COVERAGE-0.4.4.md",
        "artifacts/review/cucumber-semantic-invariants-v1.json",
        "artifacts/review/cucumber-semantic-matrix-v1.json",
        "artifacts/review/cucumber-semantic-hardening-regressions-v1.json",
        "artifacts/review/cucumber-semantic-invariants-v2.json",
        "artifacts/review/cucumber-semantic-matrix-v2.json",
        "scripts/cucumber_semantic_audit.py",
        "scripts/cucumber_semantic_hardening_audit.py",
        "tests/test_cucumber_semantic_audit_v043.py",
        "tests/test_combined_cucumber_hardening_v044.py",
    ):
        assert Path(required).as_posix() in names
    assert all(
        ".pytest_cache" not in path.parts
        and "__pycache__" not in path.parts
        for path in snapshot
    )


def test_review_zip_is_reproducible_and_self_verifying(
    tmp_path: Path,
) -> None:
    first = review.build_review_zip(tmp_path / "first.zip")
    second = review.build_review_zip(tmp_path / "second.zip")

    assert first.read_bytes() == second.read_bytes()
    review.verify_review_zip(first)


def test_review_manifest_covers_every_non_manifest_member(
    tmp_path: Path,
) -> None:
    archive_path = review.build_review_zip(tmp_path / "review.zip")
    with zipfile.ZipFile(archive_path) as archive:
        prefix = f"{review.ARCHIVE_ROOT}/"
        manifest = json.loads(
            archive.read(f"{prefix}REVIEW-MANIFEST.json")
        )
        expected = {
            f"{prefix}{name}" for name in manifest["payloads"]
        }
        actual = {
            name
            for name in archive.namelist()
            if name != f"{prefix}REVIEW-MANIFEST.json"
        }

    assert actual == expected


def test_sanitized_observation_is_exactly_preserved_in_package(
    tmp_path: Path,
) -> None:
    archive_path = review.build_review_zip(tmp_path / "review.zip")
    relative = "artifacts/provider-category-membership-v1.json"
    source = (ROOT / relative).read_bytes()
    with zipfile.ZipFile(archive_path) as archive:
        packaged = archive.read(
            f"{review.ARCHIVE_ROOT}/source/{relative}"
        )

    assert packaged == source
    assert review.sha256_bytes(packaged) == (
        "c7d72a5d707d79765c80e0fe9cc0ebbf"
        "9e467373287102e49a912cdb18740843"
    )


def test_identity_binding_is_exactly_preserved_in_package(
    tmp_path: Path,
) -> None:
    archive_path = review.build_review_zip(tmp_path / "review.zip")
    relative = "artifacts/provider-category-member-identities-v1.json"
    source = (ROOT / relative).read_bytes()
    with zipfile.ZipFile(archive_path) as archive:
        packaged = archive.read(
            f"{review.ARCHIVE_ROOT}/source/{relative}"
        )

    assert packaged == source
    assert review.sha256_bytes(packaged) == (
        "d2beb796eb8ec2755a370f04cfed19ec"
        "1ce54c07a2f2615f18086ad406d34afa"
    )
