#!/usr/bin/env python3
"""Compute a reproducible SHA-256 digest for a FoodAgent source tree.

For every included file the script computes ``SHA256(file bytes)`` and emits a
canonical row ``<digest><two spaces><relative POSIX path>\\n``. The tree digest
is the SHA-256 of the UTF-8 encoded, path-sorted rows. Runtime data and
generated caches are excluded. Symbolic links are rejected rather than
followed.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path


EXCLUDED_DIRECTORY_NAMES = frozenset(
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
EXCLUDED_FILE_NAMES = frozenset(
    {
        ".DS_Store",
        ".env",
    }
)
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".log", ".tmp")


def included_files(root: Path) -> list[Path]:
    """Return included regular files in stable relative-path order."""

    files: list[Path] = []
    for directory, names, file_names in os.walk(root, topdown=True):
        directory_path = Path(directory)
        symbolic_directories = [
            name for name in names if (directory_path / name).is_symlink()
        ]
        if symbolic_directories:
            relative = (directory_path / symbolic_directories[0]).relative_to(root)
            raise ValueError(f"Symbolic links are not allowed: {relative}")
        names[:] = sorted(
            name
            for name in names
            if name not in EXCLUDED_DIRECTORY_NAMES
        )
        for name in sorted(file_names):
            if name in EXCLUDED_FILE_NAMES or name.endswith(EXCLUDED_SUFFIXES):
                continue
            path = directory_path / name
            if path.is_symlink():
                raise ValueError(
                    f"Symbolic links are not allowed: {path.relative_to(root)}"
                )
            if path.is_file():
                files.append(path)
    # Match pathlib's component-aware ordering: files inside ``fixtures/``
    # precede a sibling named ``fixtures.test.ts``.
    return sorted(files)


def canonical_tree_hash(root: Path) -> tuple[int, str]:
    """Return the included file count and canonical tree SHA-256."""

    if root.is_symlink():
        raise ValueError("The source tree root must not be a symbolic link")
    root = root.resolve(strict=True)
    files = included_files(root)
    rows: list[str] = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        file_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rows.append(f"{file_digest}  {relative}\n")
    tree_digest = hashlib.sha256("".join(rows).encode("utf-8")).hexdigest()
    return len(files), tree_digest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        type=Path,
        help="source tree to hash (default: current directory)",
    )
    args = parser.parse_args()
    count, digest = canonical_tree_hash(args.root)
    print(f"files={count}")
    print(f"sha256={digest}")


if __name__ == "__main__":
    main()
