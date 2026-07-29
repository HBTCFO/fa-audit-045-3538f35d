from __future__ import annotations

import sys
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_stability_review as review_builder  # noqa: E402
from canonical_tree_hash import canonical_tree_hash  # noqa: E402


def test_canonical_tree_hash_rejects_directory_symlinks(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    real = source / "real"
    real.mkdir(parents=True)
    (real / "payload.txt").write_text("safe", encoding="utf-8")
    (source / "linked").symlink_to(real, target_is_directory=True)

    with pytest.raises(ValueError, match="Symbolic links are not allowed"):
        canonical_tree_hash(source)


def test_deterministic_zip_refuses_a_dangling_destination_symlink(
    tmp_path: Path,
) -> None:
    source = tmp_path / "stage"
    source.mkdir()
    (source / "payload.txt").write_text("safe", encoding="utf-8")
    destination = tmp_path / "review.zip"
    destination.symlink_to(tmp_path / "missing-target.zip")

    with pytest.raises(RuntimeError, match="symbolic-link"):
        review_builder.deterministic_zip(source, destination)


def test_recursive_files_rejects_directory_symlinks(tmp_path: Path) -> None:
    source = tmp_path / "source"
    real = source / "real"
    real.mkdir(parents=True)
    (real / "payload.txt").write_text("safe", encoding="utf-8")
    (source / "linked").symlink_to(real, target_is_directory=True)

    with pytest.raises(RuntimeError, match="Symbolic link"):
        review_builder.recursive_files(source)


def test_source_containment_rejects_a_symlinked_parent(
    tmp_path: Path,
) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    payload = outside / "payload.txt"
    payload.write_text("private", encoding="utf-8")
    linked_parent = allowed / "linked"
    linked_parent.symlink_to(outside, target_is_directory=True)

    assert not review_builder.within_source_root_without_symlinks(
        linked_parent / payload.name,
        allowed,
    )


def test_deterministic_zip_and_manifest_are_reproducible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verification = tmp_path / "verification.md"
    verification.write_text("All offline checks passed.", encoding="utf-8")
    monkeypatch.setattr(review_builder, "VERIFICATION", verification)
    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)

    stages: list[Path] = []
    archives: list[Path] = []
    for index in range(2):
        stage = tmp_path / f"stage-{index}"
        stage.mkdir()
        (stage / "payload.txt").write_text("safe", encoding="utf-8")
        review_builder.write_manifest(
            stage,
            [("payload.txt", 4, "0" * 64)],
            (1, "1" * 64),
            (1, "2" * 64),
        )
        archive = tmp_path / f"review-{index}.zip"
        review_builder.deterministic_zip(stage, archive)
        stages.append(stage)
        archives.append(archive)

    assert (stages[0] / "REVIEW-MANIFEST.md").read_bytes() == (
        stages[1] / "REVIEW-MANIFEST.md"
    ).read_bytes()
    assert archives[0].read_bytes() == archives[1].read_bytes()
