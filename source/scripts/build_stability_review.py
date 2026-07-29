#!/usr/bin/env python3
"""Build and verify the allowlisted backend 0.3.7 review archive."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from canonical_tree_hash import canonical_tree_hash


BACKEND_ROOT = Path(__file__).resolve().parents[1]
WORK_ROOT = BACKEND_ROOT.parent
ARCHIVE = WORK_ROOT / "foodagent-local-backend-0.3.7-review.zip"
ARCHIVE_ROOT = "foodagent-local-backend-0.3.7-review"
VERIFICATION = (
    BACKEND_ROOT
    / "docs"
    / "STABILITY-VERIFICATION-0.3.7.md"
)

FORBIDDEN_PARTS = frozenset(
    {
        ".codex",
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "data",
        "diagnostics",
        "dist",
        "jobs",
        "node_modules",
        "output",
        "plans",
        "runtime",
    }
)
FORBIDDEN_NAMES = frozenset(
    {
        ".DS_Store",
        ".env",
        "cookies.json",
        "headers.json",
        "localstorage.json",
        "sessionstorage.json",
    }
)
FORBIDDEN_SUFFIXES = (".log", ".pyc", ".pyo", ".tmp")
ALLOWED_TREE_SUFFIXES = {
    "foodagent_local_backend": frozenset({".py"}),
    "kuper_browser_catalog": frozenset({".py"}),
    "tests": frozenset({".py", ".json"}),
    "artifacts": frozenset({".json"}),
    "docs": frozenset({".md"}),
    "scripts": frozenset({".py", ".sh"}),
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_regular(path: Path, *, relative: Path | None = None) -> bool:
    parts = (relative or path).parts
    lowered_name = path.name.casefold()
    return (
        path.is_file()
        and not path.is_symlink()
        and path.name not in FORBIDDEN_NAMES
        and not lowered_name.startswith(".env.")
        and not any(
            marker in lowered_name
            for marker in (
                "cookie",
                "localstorage",
                "sessionstorage",
                "browser-storage",
                "browser_storage",
            )
        )
        and not path.name.endswith(FORBIDDEN_SUFFIXES)
        and not any(part in FORBIDDEN_PARTS for part in parts)
    )


def recursive_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for directory, directory_names, file_names in os.walk(
        root,
        topdown=True,
    ):
        directory_path = Path(directory)
        for name in (*directory_names, *file_names):
            path = directory_path / name
            if path.is_symlink():
                raise RuntimeError(
                    "Symbolic link in selected source tree: "
                    f"{path.relative_to(root)}"
                )
        directory_names[:] = sorted(
            name
            for name in directory_names
            if name not in FORBIDDEN_PARTS
        )
        for name in sorted(file_names):
            path = directory_path / name
            if safe_regular(path, relative=path.relative_to(root)):
                files.append(path)
    return files


def within_source_root_without_symlinks(path: Path, root: Path) -> bool:
    absolute_path = path.absolute()
    absolute_root = root.absolute()
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError:
        return False
    cursor = absolute_root
    if cursor.is_symlink():
        return False
    for part in relative.parts:
        cursor /= part
        if cursor.is_symlink():
            return False
    try:
        return path.resolve(strict=True).is_relative_to(
            root.resolve(strict=True)
        )
    except (FileNotFoundError, RuntimeError):
        return False


def add_tree(
    payloads: dict[PurePosixPath, Path],
    source_root: Path,
    destination_root: PurePosixPath,
    *,
    allowed_suffixes: frozenset[str],
) -> None:
    if not source_root.is_dir() or source_root.is_symlink():
        raise RuntimeError(f"Missing or unsafe source directory: {source_root}")
    for source in recursive_files(source_root):
        if source.suffix.casefold() not in allowed_suffixes:
            raise RuntimeError(
                "Unexpected file type in selected source tree: "
                f"{source.relative_to(source_root)}"
            )
        relative = source.relative_to(source_root)
        payloads[
            destination_root / PurePosixPath(relative.as_posix())
        ] = source


def selected_payloads() -> dict[PurePosixPath, Path]:
    payloads: dict[PurePosixPath, Path] = {}
    for name in (
        ".gitignore",
        "README.md",
        "TRUST-BOUNDARY.md",
        "PRODUCT-VARIANT-RESOLVER.md",
        "MILK-VARIANT-POLICY.md",
        "requirements.txt",
        "pyproject.toml",
        "foodagent_local.py",
    ):
        payloads[PurePosixPath("backend") / name] = BACKEND_ROOT / name
    for directory in (
        "foodagent_local_backend",
        "kuper_browser_catalog",
        "tests",
        "artifacts",
        "docs",
        "scripts",
    ):
        add_tree(
            payloads,
            BACKEND_ROOT / directory,
            PurePosixPath("backend") / directory,
            allowed_suffixes=ALLOWED_TREE_SUFFIXES[directory],
        )

    for destination, source in payloads.items():
        if destination.is_absolute() or ".." in destination.parts:
            raise RuntimeError(f"Unsafe archive destination: {destination}")
        if (
            not source.is_file()
            or source.is_symlink()
            or source.name in FORBIDDEN_NAMES
            or source.name.endswith(FORBIDDEN_SUFFIXES)
        ):
            raise RuntimeError(f"Missing or unsafe payload: {source}")
        if not within_source_root_without_symlinks(source, BACKEND_ROOT):
            raise RuntimeError(
                f"Payload escapes the backend source tree: {source}"
            )
    return dict(
        sorted(payloads.items(), key=lambda item: item[0].as_posix())
    )


def write_manifest(
    stage_root: Path,
    inventory: list[tuple[str, int, str]],
    backend_hash: tuple[int, str],
    _legacy_unused_hash: tuple[int, str] | None = None,
) -> None:
    verification = VERIFICATION.read_text(encoding="utf-8").strip()
    source_date_epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    created_at = datetime.fromtimestamp(
        source_date_epoch,
        timezone.utc,
    ).isoformat(timespec="seconds")
    lines = [
        "# FoodAgent Local Backend 0.3.7 — review manifest",
        "",
        f"Created (UTC, SOURCE_DATE_EPOCH): {created_at}",
        "",
        "## Source tree",
        "",
        (
            f"- Backend 0.3.7: {backend_hash[0]} files, "
            f"SHA-256 `{backend_hash[1]}`"
        ),
        "",
        "The hash is reproducible with "
        "`python backend/scripts/canonical_tree_hash.py backend`. Runtime and "
        "cache directories plus symbolic links are excluded.",
        "",
        "## Confirmed verification",
        "",
        verification,
        "",
        "## Payload inventory",
        "",
        "`REVIEW-MANIFEST.md` is excluded from its own recursive digest. "
        "Every other archive file is listed below.",
        "",
        "| Path | Bytes | SHA-256 |",
        "|---|---:|---|",
    ]
    lines.extend(
        f"| `{path}` | {size} | `{digest}` |"
        for path, size, digest in inventory
    )
    lines.extend(
        [
            "",
            "## Exclusions",
            "",
            "No virtual environment, caches, runtime job/plan data, "
            "diagnostics, cookies, browser storage, tokens, CDP/browser "
            "session data, full real catalogs, captured prompts or raw AI "
            "responses are included.",
            "",
        ]
    )
    (stage_root / "REVIEW-MANIFEST.md").write_text(
        "\n".join(lines),
        encoding="utf-8",
    )


def deterministic_zip(source_root: Path, destination: Path) -> None:
    if destination.is_symlink():
        raise RuntimeError(
            "Refusing to replace a symbolic-link archive destination"
        )
    if destination.exists() and not destination.is_file():
        raise RuntimeError(
            "Archive destination exists and is not a regular file"
        )
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(
            temporary,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as bundle:
            for source in sorted(source_root.rglob("*")):
                if not source.is_file():
                    continue
                relative = PurePosixPath(ARCHIVE_ROOT) / PurePosixPath(
                    source.relative_to(source_root).as_posix()
                )
                info = zipfile.ZipInfo(relative.as_posix())
                info.date_time = (1980, 1, 1, 0, 0, 0)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                bundle.writestr(
                    info,
                    source.read_bytes(),
                    compresslevel=9,
                )
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def verify_archive(
    archive: Path,
    expected: dict[str, tuple[int, str]],
) -> None:
    expected_names = {
        f"{ARCHIVE_ROOT}/{relative}" for relative in expected
    } | {f"{ARCHIVE_ROOT}/REVIEW-MANIFEST.md"}
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if len(names) != len(set(names)) or set(names) != expected_names:
            raise RuntimeError("ZIP allowlist mismatch")
        for info in bundle.infolist():
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts:
                raise RuntimeError(f"Unsafe ZIP path: {path}")
            if any(part in FORBIDDEN_PARTS for part in path.parts):
                raise RuntimeError(f"Forbidden ZIP path: {path}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise RuntimeError(f"Symbolic link in ZIP: {path}")
        if bundle.testzip() is not None:
            raise RuntimeError("ZIP CRC validation failed")

        manifest = bundle.read(
            f"{ARCHIVE_ROOT}/REVIEW-MANIFEST.md"
        ).decode("utf-8")
        for relative, (size, digest) in expected.items():
            row = f"| `{relative}` | {size} | `{digest}` |"
            if row not in manifest:
                raise RuntimeError(
                    f"Manifest inventory is incomplete: {relative}"
                )

    with tempfile.TemporaryDirectory(
        prefix="foodagent-backend-037-verify-"
    ) as temp:
        extraction = Path(temp)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(extraction)
        extracted_root = extraction / ARCHIVE_ROOT
        for relative, (size, digest) in expected.items():
            path = extracted_root / relative
            if (
                not path.is_file()
                or path.is_symlink()
                or path.stat().st_size != size
                or sha256(path) != digest
            ):
                raise RuntimeError(
                    f"Extracted payload mismatch: {relative}"
                )
        absolute_path_patterns = (
            re.compile(rb"/(?:Users|home)/[^/\x00\r\n]+/"),
            re.compile(rb"/private/var/(?:folders|tmp)/"),
            re.compile(rb"[A-Za-z]:\\(?:Users|Documents)\\"),
        )
        for path in recursive_files(extracted_root):
            payload = path.read_bytes()
            if any(pattern.search(payload) for pattern in absolute_path_patterns):
                raise RuntimeError(
                    f"Absolute local path found in {path}"
                )
        if canonical_tree_hash(extracted_root / "backend") != (
            len(expected),
            canonical_tree_hash(BACKEND_ROOT)[1],
        ):
            raise RuntimeError(
                "Extracted canonical source hash does not match the backend."
            )


def main() -> None:
    if not VERIFICATION.is_file():
        raise RuntimeError("Verified command report is missing.")
    payloads = selected_payloads()
    backend_hash = canonical_tree_hash(BACKEND_ROOT)

    with tempfile.TemporaryDirectory(
        prefix="foodagent-backend-037-stage-"
    ) as temp:
        stage_root = Path(temp) / ARCHIVE_ROOT
        stage_root.mkdir(parents=True)
        for destination, source in payloads.items():
            target = stage_root / destination.as_posix()
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        inventory = [
            (
                destination.as_posix(),
                (stage_root / destination.as_posix()).stat().st_size,
                sha256(stage_root / destination.as_posix()),
            )
            for destination in payloads
        ]
        write_manifest(stage_root, inventory, backend_hash)
        deterministic_zip(stage_root, ARCHIVE)

    expected = {
        destination.as_posix(): (
            source.stat().st_size,
            sha256(source),
        )
        for destination, source in payloads.items()
    }
    verify_archive(ARCHIVE, expected)
    if canonical_tree_hash(BACKEND_ROOT) != backend_hash:
        raise RuntimeError(
            "Backend source tree changed during packaging."
        )
    print(f"archive={ARCHIVE}")
    print(f"files={len(expected) + 1}")
    print(f"bytes={ARCHIVE.stat().st_size}")
    print(f"sha256={sha256(ARCHIVE)}")


if __name__ == "__main__":
    main()
