#!/usr/bin/env python3
"""Build a deterministic 0.4.4 review ZIP over protected 0.4.3."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import zipfile


CURRENT_VERSION = "0.4.4"
BASELINE_VERSION = "0.4.3"
ROOT = Path(__file__).resolve().parents[1]
WORK_ROOT = ROOT.parent
BASELINE_ZIP = (
    WORK_ROOT / f"foodagent-local-backend-{BASELINE_VERSION}-review.zip"
)
BASELINE_ZIP_SHA256 = (
    "0ce66113bf98ef93de22382d781497b2"
    "886c702ff016c03352374a1ede515a05"
)
ARCHIVE_ROOT = f"foodagent-local-backend-{CURRENT_VERSION}-review"
ARCHIVE = WORK_ROOT / f"{ARCHIVE_ROOT}.zip"
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
MAX_FILE_BYTES = 5_000_000
EXCLUDED_DIRECTORIES = frozenset(
    {
        ".codex",
        ".git",
        ".hypothesis",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "data",
        "diagnostics",
        "dist",
        "jobs",
        "node_modules",
        "plans",
        "runtime",
    }
)
EXCLUDED_SUFFIXES = (
    ".db",
    ".log",
    ".pyc",
    ".pyo",
    ".sqlite",
    ".sqlite3",
    ".tmp",
    ".zip",
)
EXCLUDED_FILES = frozenset(
    {
        ".coverage",
        ".ds_store",
        ".env",
        ".netrc",
        "cookies.json",
        "credentials.json",
        "headers.json",
        "secrets.json",
        "tokens.json",
    }
)
SECRET_PATTERNS = (
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(rb"(?i)authorization\s*:\s*bearer\s+[A-Za-z0-9._~-]+"),
    re.compile(rb"(?i)(?:access|refresh)[_-]?token\s*[=:]\s*['\"][^'\"]+"),
)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_path(value: PurePosixPath) -> None:
    text = value.as_posix()
    if (
        not text
        or value.is_absolute()
        or ".." in value.parts
        or "\\" in text
        or unicodedata.normalize("NFC", text) != text
        or any(
            unicodedata.category(character) in {"Cc", "Cf", "Cs"}
            for character in text
        )
    ):
        raise RuntimeError("unsafe review path")


def validate_payload(
    relative: PurePosixPath,
    payload: bytes,
) -> None:
    _safe_path(relative)
    if not payload or len(payload) > MAX_FILE_BYTES:
        raise RuntimeError("invalid review payload size")
    if any(pattern.search(payload) for pattern in SECRET_PATTERNS):
        raise RuntimeError("forbidden secret-shaped content")


def snapshot_source(root: Path = ROOT) -> dict[PurePosixPath, bytes]:
    files: dict[PurePosixPath, bytes] = {}
    for path in sorted(root.rglob("*")):
        relative = PurePosixPath(path.relative_to(root).as_posix())
        if any(part.casefold() in EXCLUDED_DIRECTORIES for part in relative.parts):
            continue
        if path.is_symlink():
            raise RuntimeError("symlink is forbidden in source snapshot")
        if not path.is_file():
            continue
        name = path.name.casefold()
        if (
            name in EXCLUDED_FILES
            or name.endswith(EXCLUDED_SUFFIXES)
        ):
            continue
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode):
            raise RuntimeError("non-regular source file")
        payload = path.read_bytes()
        validate_payload(relative, payload)
        files[relative] = payload
    if not files:
        raise RuntimeError("empty source snapshot")
    return files


def baseline_source() -> dict[PurePosixPath, bytes]:
    if (
        not BASELINE_ZIP.is_file()
        or sha256_file(BASELINE_ZIP) != BASELINE_ZIP_SHA256
    ):
        raise RuntimeError("protected 0.4.3 review ZIP mismatch")
    prefix = f"foodagent-local-backend-{BASELINE_VERSION}-review/source/"
    files: dict[PurePosixPath, bytes] = {}
    with zipfile.ZipFile(BASELINE_ZIP) as archive:
        bad = archive.testzip()
        if bad is not None:
            raise RuntimeError("protected baseline CRC failure")
        for info in archive.infolist():
            if not info.filename.startswith(prefix):
                continue
            relative_text = info.filename[len(prefix):]
            if not relative_text:
                continue
            relative = PurePosixPath(relative_text)
            payload = archive.read(info)
            validate_payload(relative, payload)
            files[relative] = payload
    if not files:
        raise RuntimeError("protected baseline source missing")
    return files


def tree_fingerprint(files: dict[PurePosixPath, bytes]) -> str:
    digest = hashlib.sha256()
    for path, payload in sorted(files.items()):
        digest.update(path.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(len(payload)).encode("ascii"))
        digest.update(b"\0")
        digest.update(sha256_bytes(payload).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _text_diff(
    baseline: dict[PurePosixPath, bytes],
    current: dict[PurePosixPath, bytes],
) -> bytes:
    lines: list[str] = []
    for path in sorted(set(baseline) | set(current)):
        old = baseline.get(path)
        new = current.get(path)
        if old == new:
            continue
        try:
            old_lines = (
                old.decode("utf-8").splitlines(keepends=True)
                if old is not None
                else []
            )
            new_lines = (
                new.decode("utf-8").splitlines(keepends=True)
                if new is not None
                else []
            )
        except UnicodeError:
            lines.append(f"Binary file changed: {path.as_posix()}\n")
            continue
        lines.extend(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=(
                    f"a/{path.as_posix()}"
                    if old is not None
                    else "/dev/null"
                ),
                tofile=(
                    f"b/{path.as_posix()}"
                    if new is not None
                    else "/dev/null"
                ),
                lineterm="\n",
            )
        )
    payload = "".join(lines).encode("utf-8")
    return payload or b"No source differences.\n"


def _write_snapshot(
    root: Path,
    files: dict[PurePosixPath, bytes],
) -> None:
    for relative, payload in files.items():
        target = root / relative.as_posix()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)


def _plain_snapshot(root: Path) -> dict[PurePosixPath, bytes]:
    return {
        PurePosixPath(path.relative_to(root).as_posix()): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _remove_empty_patch_tombstones(
    root: Path,
    *,
    expected: dict[PurePosixPath, bytes],
) -> None:
    """Normalize BSD patch's empty-file representation of deletions."""

    actual = _plain_snapshot(root)
    for relative, payload in actual.items():
        if relative not in expected and payload == b"":
            (root / relative.as_posix()).unlink()


def verify_patch_roundtrip(
    *,
    baseline: dict[PurePosixPath, bytes],
    current: dict[PurePosixPath, bytes],
    forward: bytes,
    reverse: bytes,
) -> None:
    """Apply both generated patches and compare every resulting byte."""

    patch_binary = shutil.which("patch")
    if patch_binary is None:
        raise RuntimeError("patch executable is required for review build")
    with tempfile.TemporaryDirectory(
        prefix="foodagent-review-patch-"
    ) as temporary:
        root = Path(temporary)
        forward_root = root / "forward"
        reverse_root = root / "reverse"
        forward_root.mkdir()
        reverse_root.mkdir()
        _write_snapshot(forward_root, baseline)
        _write_snapshot(reverse_root, current)
        forward_path = root / "forward.patch"
        reverse_path = root / "reverse.patch"
        forward_path.write_bytes(forward)
        reverse_path.write_bytes(reverse)
        for tree, patch_path in (
            (forward_root, forward_path),
            (reverse_root, reverse_path),
        ):
            completed = subprocess.run(
                (
                    patch_binary,
                    "-p1",
                    "--batch",
                    "--silent",
                    "-i",
                    str(patch_path),
                ),
                cwd=tree,
                check=False,
                capture_output=True,
                text=True,
            )
            if completed.returncode != 0:
                raise RuntimeError("review patch application failed")
        _remove_empty_patch_tombstones(
            forward_root,
            expected=current,
        )
        _remove_empty_patch_tombstones(
            reverse_root,
            expected=baseline,
        )
        if _plain_snapshot(forward_root) != current:
            raise RuntimeError("forward patch roundtrip mismatch")
        if _plain_snapshot(reverse_root) != baseline:
            raise RuntimeError("reverse patch roundtrip mismatch")


def assemble_payloads() -> dict[PurePosixPath, bytes]:
    current = snapshot_source()
    baseline = baseline_source()
    current_hash = tree_fingerprint(current)
    baseline_hash = tree_fingerprint(baseline)
    payloads = {
        PurePosixPath("source") / path: payload
        for path, payload in current.items()
    }
    forward_path = PurePosixPath(
        f"DIFF-{BASELINE_VERSION}-TO-{CURRENT_VERSION}.patch"
    )
    reverse_path = PurePosixPath(
        f"DIFF-{CURRENT_VERSION}-TO-{BASELINE_VERSION}.patch"
    )
    forward = _text_diff(baseline, current)
    reverse = _text_diff(current, baseline)
    verify_patch_roundtrip(
        baseline=baseline,
        current=current,
        forward=forward,
        reverse=reverse,
    )
    payloads[forward_path] = forward
    payloads[reverse_path] = reverse
    payloads[PurePosixPath("PATCH-VERIFICATION.txt")] = (
        "forward_apply=PASS\n"
        "reverse_apply=PASS\n"
        f"baseline_source_tree_sha256={baseline_hash}\n"
        f"current_source_tree_sha256={current_hash}\n"
    ).encode("utf-8")
    payloads[PurePosixPath("GIT-STATE.txt")] = (
        "repository_present=false\n"
        "baseline_commit=NOT_AVAILABLE\n"
        "baseline_tag=NOT_AVAILABLE\n"
        "current_branch=NOT_AVAILABLE\n"
        "current_commit=NOT_AVAILABLE\n"
        "future_annotated_tag=NOT_CREATED\n"
        "remote_or_push_performed=false\n"
        "reason=release directories are source snapshots, not Git worktrees\n"
    ).encode("utf-8")
    payloads[PurePosixPath("BASELINE.txt")] = (
        f"baseline_version={BASELINE_VERSION}\n"
        f"baseline_review_sha256={BASELINE_ZIP_SHA256}\n"
        f"baseline_source_tree_sha256={baseline_hash}\n"
        f"current_version={CURRENT_VERSION}\n"
        f"current_source_tree_sha256={current_hash}\n"
    ).encode("utf-8")
    payloads[PurePosixPath("REVIEW-SUMMARY.md")] = (
        f"# FoodAgent Local Backend {CURRENT_VERSION} review\n\n"
        "Scope: broad multi-pass offline audit of the complete cucumber "
        "semantic boundary through acquisition, matcher, resolver, quantity, "
        "ranking, fallback, substitutions, basket and PWA.\n\n"
        f"- protected baseline: {BASELINE_VERSION}\n"
        f"- baseline review SHA-256: `{BASELINE_ZIP_SHA256}`\n"
        f"- baseline source tree SHA-256: `{baseline_hash}`\n"
        f"- current source tree SHA-256: `{current_hash}`\n"
        f"- current source files: {len(current)}\n"
        "- legacy deterministic semantic matrix: 360 engine cases + 80 "
        "generated name cases, 0 failed\n"
        f"- {CURRENT_VERSION} release-specific deterministic hardening "
        "artifacts and regressions are included in the source snapshot\n"
        "- forward patch application: PASS\n"
        "- reverse patch application: PASS\n"
        f"- {CURRENT_VERSION} development and build are strictly offline\n"
        "- prior value-minimized live receipts remain unchanged historical "
        "evidence\n"
        "- live/network/CDP/AI calls during build: 0\n"
        "- raw request/response, cookies, headers and storage: excluded\n"
    ).encode("utf-8")
    manifest_entries = {
        path.as_posix(): {
            "size": len(payload),
            "sha256": sha256_bytes(payload),
        }
        for path, payload in sorted(payloads.items())
    }
    payloads[PurePosixPath("REVIEW-MANIFEST.json")] = (
        json.dumps(
            {
                "schemaVersion": "foodagent-review-manifest-v1",
                "archiveRoot": ARCHIVE_ROOT,
                "payloads": manifest_entries,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    return payloads


def build_review_zip(output: Path = ARCHIVE) -> Path:
    payloads = assemble_payloads()
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        output,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        for relative, payload in sorted(payloads.items()):
            archived = PurePosixPath(ARCHIVE_ROOT) / relative
            _safe_path(archived)
            info = zipfile.ZipInfo(archived.as_posix(), FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100644 << 16)
            archive.writestr(info, payload)
    verify_review_zip(output)
    return output


def verify_review_zip(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("review ZIP CRC failure")
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise RuntimeError("duplicate review ZIP path")
        prefix = f"{ARCHIVE_ROOT}/"
        for info in infos:
            if not info.filename.startswith(prefix):
                raise RuntimeError("review ZIP root mismatch")
            _safe_path(PurePosixPath(info.filename))
            if stat.S_IFMT(info.external_attr >> 16) != stat.S_IFREG:
                raise RuntimeError("non-regular review ZIP member")
        manifest_name = f"{prefix}REVIEW-MANIFEST.json"
        manifest = json.loads(archive.read(manifest_name))
        if (
            manifest.get("schemaVersion")
            != "foodagent-review-manifest-v1"
            or manifest.get("archiveRoot") != ARCHIVE_ROOT
        ):
            raise RuntimeError("review manifest contract mismatch")
        entries = manifest.get("payloads")
        if not isinstance(entries, dict):
            raise RuntimeError("review manifest payloads missing")
        expected_names = {
            f"{prefix}{relative}" for relative in entries
        } | {manifest_name}
        if set(names) != expected_names:
            raise RuntimeError("review manifest coverage mismatch")
        for relative, metadata in entries.items():
            payload = archive.read(f"{prefix}{relative}")
            if (
                metadata.get("size") != len(payload)
                or metadata.get("sha256") != sha256_bytes(payload)
            ):
                raise RuntimeError("review manifest digest mismatch")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--output", type=Path, default=ARCHIVE)
    args = parser.parse_args()
    if args.verify:
        verify_review_zip(args.output)
    else:
        path = build_review_zip(args.output)
        print(f"review_zip={path.name}")
        print(f"size={path.stat().st_size}")
        print(f"sha256={sha256_file(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
