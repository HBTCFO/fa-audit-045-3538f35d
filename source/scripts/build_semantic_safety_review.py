#!/usr/bin/env python3
"""Build and verify the deterministic backend 0.3.11 review ZIP.

The implementation is intentionally standard-library only.  It snapshots the
exact safe regular Git trees for release HEAD and the protected 0.3.10
tag/sibling, creates a deterministic unified diff, and verifies the finished
archive by CRC, manifest, safe-path, file-type, and extracted-byte checks.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import tomllib
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping


CURRENT_VERSION = "0.3.11"
BASELINE_VERSION = "0.3.10"
PROJECT_GIT_IDENTITY = "FoodAgent Local"
BACKEND_ROOT = Path(__file__).resolve().parents[1]
WORK_ROOT = BACKEND_ROOT.parent
BASELINE_ROOT = WORK_ROOT / f"foodagent-local-backend-{BASELINE_VERSION}"
ARCHIVE_ROOT = f"foodagent-local-backend-{CURRENT_VERSION}-review"
ARCHIVE = WORK_ROOT / f"{ARCHIVE_ROOT}.zip"
BASELINE_TAG_NAME = f"v{BASELINE_VERSION}-semantic-trace-hardening"
BASELINE_TAG_REF = f"refs/tags/{BASELINE_TAG_NAME}"
CURRENT_TAG_NAME = f"v{CURRENT_VERSION}-semantic-trace-replay-completeness"
CURRENT_TAG_REF = f"refs/tags/{CURRENT_TAG_NAME}"
RELEASE_BRANCH = "fix/semantic-trace-replay-completeness"
PROTECTED_BASELINE_COMMIT = (
    "fa77da332f473f70f0f8340859a63df2460a2f92"
)
RELEASE_REPORT_NAME = (
    f"SEMANTIC-TRACE-REPLAY-COMPLETENESS-{CURRENT_VERSION}.md"
)

SUMMARY_NAME = PurePosixPath("REVIEW-SUMMARY.md")
DIFF_NAME = PurePosixPath(
    f"DIFF-{BASELINE_VERSION}-TO-{CURRENT_VERSION}.patch"
)
GIT_STATE_NAME = PurePosixPath("GIT-STATE.txt")
MANIFEST_NAME = PurePosixPath("REVIEW-MANIFEST.md")
SOURCE_ROOT = PurePosixPath("source")

FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
PROTECTED_BASELINE_FINGERPRINT = (
    175,
    "9c77e4a2695403b1be8c01bb9a9351aba4787e9d29813e6c78e5119f4a8337d7",
)
SEMANTIC_TRACE_SCHEMA_VERSION = (
    "foodagent-semantic-decision-trace-v1.1"
)
CURRENT_SEMANTIC_TRACE_ARTIFACTS = (
    "semantic-decision-trace-v1.1.json",
    "semantic-decision-trace-v1.1.schema.json",
)
LEGACY_SEMANTIC_TRACE_ARTIFACT_SHA256 = {
    "semantic-decision-trace-v1.json": (
        "50a32772370d5531467ba7b0e476d99014b8aa5b102d2f2a9a59a6ca29d799c4"
    ),
    "semantic-decision-trace-v1.schema.json": (
        "60b1be07391d80c504ef121cb1e1898d7c307f95977302a5ffc902fbea35f1a1"
    ),
}

FORBIDDEN_DIRECTORY_NAMES = frozenset(
    {
        ".codex",
        ".git",
        ".gnupg",
        ".hypothesis",
        ".mypy_cache",
        ".nox",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        ".ssh",
        ".aws",
        "__pycache__",
        "build",
        "data",
        "diagnostics",
        "dist",
        "htmlcov",
        "jobs",
        "node_modules",
        "output",
        "plans",
        "runtime",
    }
)
FORBIDDEN_FILE_NAMES = frozenset(
    {
        ".coverage",
        ".ds_store",
        ".env",
        ".envrc",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "cookies.json",
        "credentials.json",
        "headers.json",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_rsa",
        "localstorage.json",
        "secrets.json",
        "sessionstorage.json",
        "token.json",
        "tokens.json",
    }
)
FORBIDDEN_FILE_SUFFIXES = (
    ".db",
    ".key",
    ".log",
    ".p12",
    ".pem",
    ".pfx",
    ".pyc",
    ".pyo",
    ".sqlite",
    ".sqlite3",
    ".tmp",
    ".zip",
)
SENSITIVE_NAME_MARKERS = (
    "browser-storage",
    "browser_storage",
    "cookie",
    "localstorage",
    "sessionstorage",
)
SENSITIVE_CAPTURE_NAME_MARKERS = (
    "ai-output",
    "ai-response",
    "ai_output",
    "ai_response",
    "output-last-message",
    "output_last_message",
    "provider-output",
    "provider-response",
    "provider_output",
    "provider_response",
    "raw-output",
    "raw-response",
    "raw_output",
    "raw_response",
    "stderr",
    "stdout",
)
SENSITIVE_CAPTURE_FILE_NAMES = frozenset(
    {
        "prompt.json",
        "prompt.txt",
        "response.json",
        "response.txt",
        "stderr",
        "stderr.txt",
        "stdout",
        "stdout.txt",
    }
)
DRIVE_PREFIX = re.compile(r"^[A-Za-z]:$")
WINDOWS_RESERVED_BASENAME = re.compile(
    r"^(?:con|prn|aux|nul|clock\$|conin\$|conout\$|"
    r"(?:com|lpt)[1-9¹²³])$",
    re.IGNORECASE,
)
MANIFEST_ROW = re.compile(
    r"^\| `([^`]+)` \| ([0-9]+) \| `([0-9a-f]{64})` \|$"
)
GIT_METADATA_EMAIL = re.compile(
    r"(?i)(?<![A-Z0-9.!#$%&'*+/=?^_`{|}~-])"
    r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"(?:[A-Z0-9-]+\.)+[A-Z]{2,63}"
    r"(?![A-Z0-9.-])"
)
GIT_METADATA_URL = re.compile(
    r"(?i)(?:\b(?:https?|ssh|git|file)://|\bgit@[A-Z0-9._-]+:)"
)
GIT_METADATA_CREDENTIAL = re.compile(
    r"(?i)(?:"
    r"\b(?:password|passwd|secret|token|api[ _-]?key|"
    r"access[ _-]?key|private[ _-]?key)\b\s*[:=]\s*\S+"
    r"|\bauthorization\b\s*:\s*\S+"
    r"|\bbearer\s+[A-Z0-9._~+/=-]{8,}"
    r")"
)
FORBIDDEN_CONTENT_PATTERNS = (
    re.compile(
        rb"/(?:Users|home|root)/(?:[A-Za-z0-9._-]|[\x80-\xff])"
        rb"[^\x00-\x1f\x7f/]*/"
    ),
    re.compile(rb"/(?:private/)?(?:var/folders|tmp)/"),
    re.compile(rb"[A-Za-z]:\\Users\\[^\\\r\n]+\\"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(rb"(?i)\bBearer[ \t]+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(rb"\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(rb"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(
        rb"(?i)\baws_secret_access_key\s*[:=]\s*"
        rb"[\"']?[A-Za-z0-9/+=]{32,}"
    ),
)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_payload_content(relative: PurePosixPath, payload: bytes) -> None:
    """Reject high-confidence local-path and credential material."""

    for pattern in FORBIDDEN_CONTENT_PATTERNS:
        if pattern.search(payload):
            raise RuntimeError(
                "Forbidden sensitive content in review payload: "
                f"{relative.as_posix()}"
            )


def validate_relative_path(path: PurePosixPath | str) -> PurePosixPath:
    """Return a canonical safe archive-relative path or raise."""

    raw = str(path)
    candidate = PurePosixPath(raw)
    unsafe_unicode = any(
        unicodedata.category(character) in {"Cc", "Cf"}
        for character in raw
    )
    unsafe_component = any(
        part.endswith((".", " "))
        or WINDOWS_RESERVED_BASENAME.fullmatch(
            part.partition(".")[0].rstrip(" .")
        )
        for part in candidate.parts
    )
    if (
        not raw
        or raw != candidate.as_posix()
        or unicodedata.normalize("NFC", raw) != raw
        or candidate.is_absolute()
        or any(part in {"", ".", ".."} for part in candidate.parts)
        or (candidate.parts and DRIVE_PREFIX.fullmatch(candidate.parts[0]))
        or "\\" in raw
        or any(character in raw for character in ":|`")
        or unsafe_unicode
        or unsafe_component
    ):
        raise RuntimeError(f"Unsafe relative path: {raw!r}")
    return candidate


def _forbidden_file_name(name: str) -> bool:
    lowered = name.casefold()
    return (
        lowered in FORBIDDEN_FILE_NAMES
        or lowered in SENSITIVE_CAPTURE_FILE_NAMES
        or lowered.startswith(".env.")
        or lowered.endswith(FORBIDDEN_FILE_SUFFIXES)
        or any(marker in lowered for marker in SENSITIVE_NAME_MARKERS)
        or any(
            marker in lowered
            for marker in SENSITIVE_CAPTURE_NAME_MARKERS
        )
    )


def _git_bytes(
    root: Path,
    *arguments: str,
    error_message: str = "Unable to read local Git state",
) -> bytes:
    completed = subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(error_message)
    return completed.stdout


def _git_repository_root(root: Path) -> Path:
    if not root.is_dir() or root.is_symlink():
        raise RuntimeError(f"Missing or unsafe source root: {root}")
    resolved = root.resolve(strict=True)
    try:
        repository_text = _git_bytes(
            resolved,
            "rev-parse",
            "--show-toplevel",
            error_message="Source root is not a Git worktree",
        ).decode("utf-8").rstrip("\n")
    except UnicodeDecodeError as error:
        raise RuntimeError("Git worktree root is not valid UTF-8") from error
    repository = Path(repository_text).resolve(strict=True)
    if repository != resolved:
        raise RuntimeError("Source root is not the Git worktree root")
    return resolved


def _validate_tracked_source_path(relative: PurePosixPath) -> None:
    forbidden_directory = next(
        (
            part
            for part in relative.parts[:-1]
            if part.casefold() in FORBIDDEN_DIRECTORY_NAMES
        ),
        None,
    )
    if forbidden_directory is not None or _forbidden_file_name(relative.name):
        raise RuntimeError(
            f"Forbidden tracked source path: {relative.as_posix()}"
        )


def snapshot_tree(
    root: Path,
    *,
    ref: str = "HEAD",
) -> dict[PurePosixPath, bytes]:
    """Snapshot exactly the safe regular blobs tracked by a Git tree."""

    repository = _git_repository_root(root)
    records = _git_bytes(
        repository,
        "ls-tree",
        "-r",
        "-z",
        "--full-tree",
        ref,
        error_message=f"Unable to resolve tracked source tree {ref!r}",
    )
    snapshot: dict[PurePosixPath, bytes] = {}
    for record in records.split(b"\x00"):
        if not record:
            continue
        try:
            metadata, encoded_path = record.split(b"\t", 1)
            mode, object_type, object_id = metadata.split(b" ", 2)
            decoded_path = encoded_path.decode("utf-8")
        except (UnicodeDecodeError, ValueError) as error:
            raise RuntimeError("Malformed or non-UTF-8 tracked source entry") from error
        relative = validate_relative_path(decoded_path)
        _validate_tracked_source_path(relative)
        if mode == b"120000":
            raise RuntimeError(
                f"Symbolic link in tracked source tree: {relative.as_posix()}"
            )
        if mode not in {b"100644", b"100755"} or object_type != b"blob":
            raise RuntimeError(
                f"Non-regular entry in tracked source tree: {relative.as_posix()}"
            )
        payload = _git_bytes(
            repository,
            "cat-file",
            "blob",
            object_id.decode("ascii"),
            error_message=(
                f"Unable to read tracked source blob: {relative.as_posix()}"
            ),
        )
        validate_payload_content(relative, payload)
        if relative in snapshot:
            raise RuntimeError(
                f"Duplicate tracked source path: {relative.as_posix()}"
            )
        snapshot[relative] = payload
    return dict(sorted(snapshot.items(), key=lambda item: item[0].as_posix()))


def tree_fingerprint(
    files: Mapping[PurePosixPath, bytes],
) -> tuple[int, str]:
    rows = "".join(
        f"{sha256_bytes(payload)}  {relative.as_posix()}\n"
        for relative, payload in sorted(
            files.items(),
            key=lambda item: item[0].as_posix(),
        )
    )
    return len(files), sha256_bytes(rows.encode("utf-8"))


def _git_output(
    root: Path,
    *arguments: str,
    error_message: str = "Unable to read local Git state",
) -> str:
    try:
        return _git_bytes(
            root,
            *arguments,
            error_message=error_message,
        ).decode("utf-8").rstrip("\n")
    except UnicodeDecodeError as error:
        raise RuntimeError("Local Git state is not valid UTF-8") from error


def _bounded_git_metadata(
    value: str,
    *,
    field: str,
    maximum_utf8_bytes: int,
) -> str:
    """Validate a bounded, single-line Git label before public projection."""

    if not value or len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise RuntimeError(f"Unsafe or oversized Git {field}")
    if any(
        unicodedata.category(character) in {"Cc", "Cf"}
        for character in value
    ):
        raise RuntimeError(f"Unsafe control character in Git {field}")
    return value


def _validate_git_subject_privacy(value: str) -> str:
    if any(
        pattern.search(value)
        for pattern in (
            GIT_METADATA_EMAIL,
            GIT_METADATA_URL,
            GIT_METADATA_CREDENTIAL,
        )
    ):
        raise RuntimeError("Unsafe sensitive Git commit subject")
    return value


def _annotated_tag_state(root: Path, target_commit: str) -> dict[str, str]:
    """Return sanitized current annotated-tag provenance without its message."""

    object_id = _git_output(
        root,
        "rev-parse",
        "--verify",
        CURRENT_TAG_REF,
        error_message="Current release tag is missing",
    )
    object_type = _git_output(
        root,
        "cat-file",
        "-t",
        object_id,
        error_message="Unable to inspect current release tag",
    )
    if object_type != "tag":
        raise RuntimeError("Current release tag must be annotated")
    resolved_target = _git_output(
        root,
        "rev-parse",
        "--verify",
        f"{CURRENT_TAG_REF}^{{commit}}",
        error_message="Unable to resolve current release tag target",
    )
    if resolved_target != target_commit:
        raise RuntimeError("Current release tag does not target Git HEAD")

    raw_tag = _git_bytes(
        root,
        "cat-file",
        "tag",
        object_id,
        error_message="Unable to read current annotated tag object",
    )
    header, separator, message = raw_tag.partition(b"\n\n")
    if not separator:
        raise RuntimeError("Current annotated tag object has no message")
    header_rows: dict[bytes, bytes] = {}
    for row in header.splitlines():
        key, delimiter, value = row.partition(b" ")
        if delimiter:
            header_rows.setdefault(key, value)
    try:
        embedded_target = header_rows[b"object"].decode("ascii")
        embedded_type = header_rows[b"type"].decode("ascii")
        embedded_name = header_rows[b"tag"].decode("utf-8")
    except (KeyError, UnicodeError) as error:
        raise RuntimeError("Current annotated tag metadata is invalid") from error
    if (
        embedded_target != target_commit
        or embedded_type != "commit"
        or embedded_name != CURRENT_TAG_NAME
    ):
        raise RuntimeError("Current annotated tag metadata is inconsistent")

    tagger_at = _git_output(
        root,
        "for-each-ref",
        "--format=%(taggerdate:iso-strict)",
        CURRENT_TAG_REF,
        error_message="Unable to resolve current tagger timestamp",
    )
    if not tagger_at:
        raise RuntimeError("Current annotated tag has no tagger timestamp")

    return {
        "messageSha256": sha256_bytes(message),
        "object": object_id,
        "ref": CURRENT_TAG_REF,
        "taggerAt": tagger_at,
        "targetCommit": resolved_target,
    }


def build_git_state(root: Path) -> bytes:
    """Return deterministic, URL-free provenance for the local worktree."""

    if not root.is_dir() or root.is_symlink():
        raise RuntimeError("Current source root is unavailable for Git state")
    resolved_root = root.resolve(strict=True)
    repository_root = Path(
        _git_output(
            resolved_root,
            "rev-parse",
            "--show-toplevel",
            error_message="Current source root is not a Git worktree",
        )
    ).resolve(strict=True)
    if repository_root != resolved_root:
        raise RuntimeError("Current source root is not the Git worktree root")

    metadata = _git_output(
        resolved_root,
        "show",
        "-s",
        "--format=%H%x00%T%x00%aI%x00%cI%x00%an%x00%cn%x00%s",
        "HEAD",
        error_message="Unable to resolve Git HEAD metadata",
    ).split("\x00")
    if len(metadata) != 7:
        raise RuntimeError("Unexpected Git HEAD metadata format")
    (
        commit,
        tree,
        authored_at,
        committed_at,
        author_name,
        committer_name,
        subject,
    ) = metadata
    author_name = _bounded_git_metadata(
        author_name,
        field="author name",
        maximum_utf8_bytes=128,
    )
    committer_name = _bounded_git_metadata(
        committer_name,
        field="committer name",
        maximum_utf8_bytes=128,
    )
    if (
        author_name != PROJECT_GIT_IDENTITY
        or committer_name != PROJECT_GIT_IDENTITY
    ):
        raise RuntimeError("Unexpected project-scoped Git identity")
    subject = _validate_git_subject_privacy(
        _bounded_git_metadata(
            subject,
            field="commit subject",
            maximum_utf8_bytes=200,
        )
    )

    branch_value = _git_output(
        resolved_root,
        "rev-parse",
        "--abbrev-ref",
        "HEAD",
        error_message="Unable to resolve Git branch",
    )
    branch = None if branch_value == "HEAD" else branch_value
    tags = sorted(
        filter(
            None,
            _git_output(
                resolved_root,
                "tag",
                "--points-at",
                "HEAD",
                "--sort=refname",
                error_message="Unable to resolve Git tags at HEAD",
            ).splitlines(),
        )
    )
    baseline_commit = _git_output(
        resolved_root,
        "rev-parse",
        "--verify",
        f"{BASELINE_TAG_REF}^{{commit}}",
        error_message=(
            "Protected baseline tag is missing or does not resolve to a commit"
        ),
    )
    status_rows = _git_output(
        resolved_root,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        error_message="Unable to resolve Git working-tree status",
    ).splitlines()
    remote_names = sorted(
        filter(
            None,
            _git_output(
                resolved_root,
                "remote",
                error_message="Unable to resolve Git remote names",
            ).splitlines(),
        )
    )

    state = {
        "baselineTag": {
            "commit": baseline_commit,
            "isAncestorOfHead": _git_is_ancestor(
                resolved_root,
                baseline_commit,
                commit,
            ),
            "pointsAtHead": baseline_commit == commit,
            "ref": BASELINE_TAG_REF,
        },
        "currentTag": _annotated_tag_state(resolved_root, commit),
        "formatVersion": "foodagent-git-state-v2",
        "head": {
            "authorName": author_name,
            "authoredAt": authored_at,
            "branch": branch,
            "commit": commit,
            "committerName": committer_name,
            "committedAt": committed_at,
            "subject": subject,
            "tags": tags,
            "tree": tree,
        },
        "remotes": {
            "count": len(remote_names),
            "names": remote_names,
            "urlsIncluded": False,
        },
        "workingTree": {
            "changeCount": len(status_rows),
            "dirty": bool(status_rows),
        },
    }
    payload = (
        json.dumps(
            state,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    validate_payload_content(GIT_STATE_NAME, payload)
    return payload


def _release_metadata_error(detail: str) -> RuntimeError:
    return RuntimeError(f"Review release metadata invalid: {detail}")


def _fastapi_versions(source: str) -> list[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        raise _release_metadata_error("backend app is not valid Python") from error
    versions: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if not (
            (isinstance(function, ast.Name) and function.id == "FastAPI")
            or (
                isinstance(function, ast.Attribute)
                and function.attr == "FastAPI"
            )
        ):
            continue
        for keyword in node.keywords:
            if (
                keyword.arg == "version"
                and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            ):
                versions.append(keyword.value.value)
    return versions


def validate_release_metadata(
    root: Path,
    *,
    source_files: Mapping[PurePosixPath, bytes] | None = None,
) -> None:
    """Fail closed when version-bearing source or review docs disagree."""

    required_files = {
        "pyproject.toml": (),
        "foodagent_local_backend/app.py": (),
        "README.md": (
            f"# FoodAgent Local Backend {CURRENT_VERSION}",
            SEMANTIC_TRACE_SCHEMA_VERSION,
            *CURRENT_SEMANTIC_TRACE_ARTIFACTS,
        ),
        "TRUST-BOUNDARY.md": (
            f"backend {CURRENT_VERSION}",
            SEMANTIC_TRACE_SCHEMA_VERSION,
        ),
        "docs/API.md": (
            f"# FoodAgent Local API v1 — backend {CURRENT_VERSION}",
        ),
        "docs/reviews/REVIEW-WORKFLOW.md": (
            RELEASE_BRANCH,
            BASELINE_TAG_NAME,
            CURRENT_TAG_NAME,
            SEMANTIC_TRACE_SCHEMA_VERSION,
        ),
        f"docs/reviews/{RELEASE_REPORT_NAME}": (
            f"Semantic trace replay completeness {CURRENT_VERSION}",
            CURRENT_TAG_NAME,
            SEMANTIC_TRACE_SCHEMA_VERSION,
            *CURRENT_SEMANTIC_TRACE_ARTIFACTS,
        ),
    }
    decoded: dict[str, str] = {}
    for relative, markers in required_files.items():
        if source_files is None:
            path = root / relative
            if not path.is_file() or path.is_symlink():
                raise _release_metadata_error(
                    f"missing required file {relative}"
                )
            try:
                payload = path.read_bytes()
            except OSError as error:
                raise _release_metadata_error(
                    f"required file is unreadable: {relative}"
                ) from error
        else:
            payload = source_files.get(PurePosixPath(relative))
            if payload is None:
                raise _release_metadata_error(
                    f"missing required file {relative}"
                )
        try:
            text = payload.decode("utf-8")
        except UnicodeError as error:
            raise _release_metadata_error(
                f"required file is not UTF-8: {relative}"
            ) from error
        if any(marker not in text for marker in markers):
            raise _release_metadata_error(
                f"required release marker is missing from {relative}"
            )
        decoded[relative] = text

    try:
        metadata = tomllib.loads(decoded["pyproject.toml"])
    except tomllib.TOMLDecodeError as error:
        raise _release_metadata_error("pyproject.toml is invalid") from error
    project = metadata.get("project")
    if not isinstance(project, dict) or project.get("version") != CURRENT_VERSION:
        raise _release_metadata_error("pyproject project.version mismatch")

    versions = _fastapi_versions(
        decoded["foodagent_local_backend/app.py"]
    )
    if versions != [CURRENT_VERSION]:
        raise _release_metadata_error("FastAPI application version mismatch")

    for name, expected_sha256 in (
        LEGACY_SEMANTIC_TRACE_ARTIFACT_SHA256.items()
    ):
        relative = PurePosixPath("artifacts") / name
        if source_files is None:
            path = root.joinpath(*relative.parts)
            payload = (
                path.read_bytes()
                if path.is_file() and not path.is_symlink()
                else None
            )
        else:
            payload = source_files.get(relative)
        if payload is None or sha256_bytes(payload) != expected_sha256:
            raise _release_metadata_error(
                "legacy semantic trace artifact mismatch"
            )

    for name, expected_field in (
        (CURRENT_SEMANTIC_TRACE_ARTIFACTS[0], "schemaVersion"),
        (CURRENT_SEMANTIC_TRACE_ARTIFACTS[1], "$id"),
    ):
        relative = PurePosixPath("artifacts") / name
        if source_files is None:
            path = root.joinpath(*relative.parts)
            payload_bytes = (
                path.read_bytes()
                if path.is_file() and not path.is_symlink()
                else None
            )
        else:
            payload_bytes = source_files.get(relative)
        try:
            if payload_bytes is None:
                raise ValueError("missing")
            payload = json.loads(payload_bytes.decode("utf-8"))
        except (UnicodeError, ValueError, json.JSONDecodeError) as error:
            raise _release_metadata_error(
                "current semantic trace artifact is invalid"
            ) from error
        if (
            not isinstance(payload, dict)
            or payload.get(expected_field)
            != SEMANTIC_TRACE_SCHEMA_VERSION
        ):
            raise _release_metadata_error(
                "current semantic trace schema version mismatch"
            )


def _git_is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    completed = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "merge-base",
            "--is-ancestor",
            ancestor,
            descendant,
        ],
        check=False,
        capture_output=True,
    )
    if completed.returncode not in {0, 1}:
        raise RuntimeError("Unable to verify protected baseline ancestry")
    return completed.returncode == 0


def validate_release_state(
    root: Path,
    *,
    protected_baseline_commit: str | None = None,
) -> None:
    """Require the exact committed/tagged local state before final packaging."""

    expected_baseline = (
        PROTECTED_BASELINE_COMMIT
        if protected_baseline_commit is None
        else protected_baseline_commit
    )
    status_rows = _git_output(
        root,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        error_message="Unable to resolve Git working-tree status",
    ).splitlines()
    if status_rows:
        raise RuntimeError("Review release requires a clean Git working tree")

    head_snapshot = snapshot_tree(root, ref="HEAD")
    _validate_tracked_worktree_bytes(
        root,
        head_snapshot,
        subject="Current release worktree",
    )
    validate_release_metadata(root, source_files=head_snapshot)

    branch = _git_output(
        root,
        "branch",
        "--show-current",
        error_message="Unable to resolve Git branch",
    )
    if branch != RELEASE_BRANCH:
        raise RuntimeError("Review release branch is invalid")

    head = _git_output(
        root,
        "rev-parse",
        "HEAD",
        error_message="Unable to resolve Git HEAD",
    )
    baseline_tag_commit = _git_output(
        root,
        "rev-parse",
        "--verify",
        f"{BASELINE_TAG_REF}^{{commit}}",
        error_message="Protected baseline tag is missing",
    )
    if baseline_tag_commit != expected_baseline:
        raise RuntimeError(
            "Protected baseline tag commit does not match the accepted commit"
        )
    if head == expected_baseline or not _git_is_ancestor(
        root,
        expected_baseline,
        head,
    ):
        raise RuntimeError(
            "Protected baseline is not a strict ancestor of the release"
        )

    current_tag_commit = _git_output(
        root,
        "rev-parse",
        "--verify",
        f"{CURRENT_TAG_REF}^{{commit}}",
        error_message="Current release tag is missing",
    )
    if current_tag_commit != head:
        raise RuntimeError("Current release tag does not point at Git HEAD")
    current_tag_type = _git_output(
        root,
        "cat-file",
        "-t",
        CURRENT_TAG_REF,
        error_message="Unable to inspect current release tag",
    )
    if current_tag_type != "tag":
        raise RuntimeError("Current release tag must be annotated")
    head_tags = sorted(
        filter(
            None,
            _git_output(
                root,
                "tag",
                "--points-at",
                "HEAD",
                "--sort=refname",
                error_message="Unable to resolve release tags at HEAD",
            ).splitlines(),
        )
    )
    if head_tags != [CURRENT_TAG_NAME]:
        raise RuntimeError(
            "Review release requires the exact release tag at HEAD"
        )

    remote_names = _git_output(
        root,
        "remote",
        error_message="Unable to resolve Git remotes",
    ).splitlines()
    if remote_names:
        raise RuntimeError("Review release must remain local without remotes")


def _changed_paths(
    baseline: Mapping[PurePosixPath, bytes],
    current: Mapping[PurePosixPath, bytes],
) -> tuple[list[PurePosixPath], list[PurePosixPath], list[PurePosixPath]]:
    before = set(baseline)
    after = set(current)
    added = sorted(after - before, key=PurePosixPath.as_posix)
    deleted = sorted(before - after, key=PurePosixPath.as_posix)
    modified = sorted(
        (
            path
            for path in before & after
            if baseline[path] != current[path]
        ),
        key=PurePosixPath.as_posix,
    )
    return added, modified, deleted


def _diff_lines(payload: bytes) -> list[str] | None:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.splitlines(keepends=True)


def _terminated_diff(lines: Iterable[str]) -> str:
    output: list[str] = []
    for line in lines:
        if line.endswith(("\n", "\r")):
            output.append(line)
        else:
            output.extend((line, "\n\\ No newline at end of file\n"))
    return "".join(output)


def build_unified_diff(
    baseline: Mapping[PurePosixPath, bytes],
    current: Mapping[PurePosixPath, bytes],
) -> bytes:
    """Create a stable, path-only unified diff of two clean snapshots."""

    chunks: list[str] = []
    for path in sorted(set(baseline) | set(current), key=PurePosixPath.as_posix):
        old_payload = baseline.get(path)
        new_payload = current.get(path)
        if old_payload == new_payload:
            continue
        relative = path.as_posix()
        old_name = f"a/{relative}" if old_payload is not None else "/dev/null"
        new_name = f"b/{relative}" if new_payload is not None else "/dev/null"
        chunks.append(f"diff --git a/{relative} b/{relative}\n")
        if old_payload is None:
            chunks.append("new file mode 100644\n")
        elif new_payload is None:
            chunks.append("deleted file mode 100644\n")

        old_lines = _diff_lines(old_payload or b"")
        new_lines = _diff_lines(new_payload or b"")
        if old_lines is None or new_lines is None:
            chunks.append(f"Binary files {old_name} and {new_name} differ\n")
            continue
        chunks.append(
            _terminated_diff(
                difflib.unified_diff(
                    old_lines,
                    new_lines,
                    fromfile=old_name,
                    tofile=new_name,
                    n=3,
                    lineterm="\n",
                )
            )
        )
    return "".join(chunks).encode("utf-8")


def _path_list(paths: Iterable[PurePosixPath]) -> list[str]:
    materialized = list(paths)
    if not materialized:
        return ["- None."]
    return [f"- `{path.as_posix()}`" for path in materialized]


def build_summary(
    baseline: Mapping[PurePosixPath, bytes],
    current: Mapping[PurePosixPath, bytes],
) -> bytes:
    baseline_count, baseline_hash = tree_fingerprint(baseline)
    current_count, current_hash = tree_fingerprint(current)
    added, modified, deleted = _changed_paths(baseline, current)
    lines = [
        (
            f"# FoodAgent Local Backend {CURRENT_VERSION} — "
            "semantic trace replay completeness review"
        ),
        "",
        "This package is a deterministic, offline review snapshot. The exact",
        f"safe tracked {CURRENT_VERSION} HEAD tree is under `source/`; the",
        (
            f"protected {BASELINE_VERSION} tag/sibling is represented by "
            f"`{DIFF_NAME.as_posix()}` and its fingerprint."
        ),
        "",
        "## Tree fingerprints",
        "",
        (
            f"- Protected backend {BASELINE_VERSION}: {baseline_count} files, "
            f"SHA-256 `{baseline_hash}`."
        ),
        (
            f"- Packaged backend {CURRENT_VERSION}: {current_count} files, "
            f"SHA-256 `{current_hash}`."
        ),
        "",
        "The tree digest is SHA-256 over sorted rows of the form",
        "`SHA256(file bytes)␠␠relative/path\\n` for the exact tracked regular",
        "file inventory. A tracked forbidden or non-regular entry fails closed.",
        "",
        "## Review focus",
        "",
        (
            "- This release closes the persisted semantic-trace replay "
            "invariants while preserving the structured-field discovery "
            "boundary."
        ),
        (
            f"- Current offline replay accepts only "
            f"`{SEMANTIC_TRACE_SCHEMA_VERSION}`; its required "
            "`quantityContext` reconstructs ranking comparability and its "
            "non-prose `decisionContext` binds app-owned variant choices."
        ),
        (
            "- The immutable v1 trace/schema pair is retained byte-for-byte "
            "as archival baseline evidence and is not silently migrated or "
            "reinterpreted by current replay."
        ),
        (
            "- JSON Schema and runtime validation share bounded collection "
            "limits; replay reconstructs derived quantity filtering, "
            "substitution eligibility, unknown-family outcomes, unresolved "
            "reasons and exact app-owned reason-code outcomes."
        ),
        (
            "- Recommendation behavior, semantic eligibility, economic "
            "ranking, basket selection, the job API and PWA plan v1.1 are "
            "unchanged."
        ),
        (
            "- ProductMeaningResolver, household defaults and live catalog "
            f"inventory are not implemented in {CURRENT_VERSION}."
        ),
        (
            "- Scope and verification are documented in "
            f"`source/docs/reviews/{RELEASE_REPORT_NAME}`."
        ),
        (
            f"- `{GIT_STATE_NAME.as_posix()}` records sanitized local "
            "commit/tag provenance without email, raw tag prose or remote "
            "URLs."
        ),
        "",
        "## Change inventory",
        "",
        (
            f"- Added: {len(added)}; modified: {len(modified)}; "
            f"deleted: {len(deleted)}."
        ),
        "",
        "### Added",
        "",
        *_path_list(added),
        "",
        "### Modified",
        "",
        *_path_list(modified),
        "",
        "### Deleted",
        "",
        *_path_list(deleted),
        "",
        "## Independent offline verification",
        "",
        "From a fresh extraction:",
        "",
        "```bash",
        "cd source",
        "python -m pytest -o addopts='' -q",
        "```",
        "",
        "`REVIEW-MANIFEST.md` records the byte size and SHA-256 of every other",
        "archive member. ZIP metadata is fixed to 1980-01-01 00:00:00, and the",
        "builder validates CRCs, paths, member types, manifest coverage, and",
        "every extracted byte before reporting success.",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def build_manifest(
    payloads: Mapping[PurePosixPath, bytes],
    baseline_fingerprint: tuple[int, str],
    current_fingerprint: tuple[int, str],
) -> bytes:
    lines = [
        (
            f"# FoodAgent Local Backend {CURRENT_VERSION} — "
            "review manifest"
        ),
        "",
        f"- Archive root: `{ARCHIVE_ROOT}/`",
        "- ZIP timestamp: `1980-01-01 00:00:00`",
        (
            f"- Protected {BASELINE_VERSION}: {baseline_fingerprint[0]} files, "
            f"tree SHA-256 `{baseline_fingerprint[1]}`"
        ),
        (
            f"- Packaged {CURRENT_VERSION}: {current_fingerprint[0]} files, "
            f"tree SHA-256 `{current_fingerprint[1]}`"
        ),
        "",
        "`REVIEW-MANIFEST.md` is excluded from its own recursive digest.",
        "Every other archive member appears exactly once below.",
        "",
        "| Path | Bytes | SHA-256 |",
        "|---|---:|---|",
    ]
    for path, payload in sorted(
        payloads.items(),
        key=lambda item: item[0].as_posix(),
    ):
        validate_relative_path(path)
        lines.append(
            f"| `{path.as_posix()}` | {len(payload)} | "
            f"`{sha256_bytes(payload)}` |"
        )
    lines.append("")
    return "\n".join(lines).encode("utf-8")


def _validate_tracked_worktree_bytes(
    worktree_root: Path,
    tracked: Mapping[PurePosixPath, bytes],
    *,
    subject: str,
) -> None:
    """Verify actual tracked files even when Git index hints hide changes."""

    root = _git_repository_root(worktree_root)
    for relative, expected in tracked.items():
        target = root.joinpath(*relative.parts)
        try:
            descriptor = os.open(
                target,
                os.O_RDONLY
                | getattr(os, "O_BINARY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
            )
            with os.fdopen(descriptor, "rb") as handle:
                before = os.fstat(handle.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise RuntimeError(
                        f"{subject} tracked entry is not regular: "
                        f"{relative.as_posix()}"
                    )
                actual = handle.read()
                after = os.fstat(handle.fileno())
        except OSError as error:
            raise RuntimeError(
                f"{subject} tracked bytes are unavailable: "
                f"{relative.as_posix()}"
            ) from error
        stable_identity = (
            before.st_dev,
            before.st_ino,
            before.st_mode,
            before.st_size,
            before.st_mtime_ns,
        ) == (
            after.st_dev,
            after.st_ino,
            after.st_mode,
            after.st_size,
            after.st_mtime_ns,
        )
        if (
            not stable_identity
            or actual != expected
        ):
            raise RuntimeError(
                f"{subject} bytes do not match committed Git data: "
                f"{relative.as_posix()}"
            )


def _protected_baseline_snapshot(
    current_root: Path,
    baseline_root: Path,
    expected_commit: str,
) -> dict[PurePosixPath, bytes]:
    baseline_tag_commit = _git_output(
        current_root,
        "rev-parse",
        "--verify",
        f"{BASELINE_TAG_REF}^{{commit}}",
        error_message="Protected baseline tag is missing",
    )
    if baseline_tag_commit != expected_commit:
        raise RuntimeError(
            "Protected baseline tag commit does not match the accepted commit"
        )

    sibling_tag_commit = _git_output(
        baseline_root,
        "rev-parse",
        "--verify",
        f"{BASELINE_TAG_REF}^{{commit}}",
        error_message="Baseline sibling is missing the protected baseline tag",
    )
    sibling_head = _git_output(
        baseline_root,
        "rev-parse",
        "HEAD",
        error_message="Unable to resolve baseline sibling HEAD",
    )
    if sibling_tag_commit != expected_commit or sibling_head != expected_commit:
        raise RuntimeError(
            "Baseline sibling HEAD/tag does not match the protected commit"
        )

    sibling_status = _git_output(
        baseline_root,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        error_message="Unable to verify baseline sibling worktree bytes",
    ).splitlines()
    if sibling_status:
        raise RuntimeError(
            "Baseline sibling worktree bytes do not match the protected tag"
        )

    tagged = snapshot_tree(current_root, ref=baseline_tag_commit)
    sibling = snapshot_tree(baseline_root, ref=sibling_head)
    if sibling != tagged:
        raise RuntimeError(
            "Baseline sibling inventory/bytes do not match the protected tag"
        )
    _validate_tracked_worktree_bytes(
        baseline_root,
        tagged,
        subject="Baseline sibling worktree",
    )
    return tagged


def assemble_review_payloads(
    current_root: Path,
    baseline_root: Path,
    *,
    protected_baseline: tuple[int, str] | None = (
        PROTECTED_BASELINE_FINGERPRINT
    ),
    protected_baseline_commit: str | None = None,
) -> tuple[dict[PurePosixPath, bytes], dict[PurePosixPath, bytes]]:
    """Return archive payloads and the current clean snapshot."""

    expected_commit = (
        PROTECTED_BASELINE_COMMIT
        if protected_baseline_commit is None
        else protected_baseline_commit
    )
    baseline = _protected_baseline_snapshot(
        current_root,
        baseline_root,
        expected_commit,
    )
    current = snapshot_tree(current_root)
    baseline_fingerprint = tree_fingerprint(baseline)
    if (
        protected_baseline is not None
        and baseline_fingerprint != protected_baseline
    ):
        raise RuntimeError(
            f"Protected backend {BASELINE_VERSION} fingerprint mismatch: "
            f"expected {protected_baseline}, got {baseline_fingerprint}"
        )

    payloads: dict[PurePosixPath, bytes] = {
        SOURCE_ROOT / relative: payload
        for relative, payload in current.items()
    }
    payloads[GIT_STATE_NAME] = build_git_state(current_root)
    payloads[SUMMARY_NAME] = build_summary(baseline, current)
    payloads[DIFF_NAME] = build_unified_diff(baseline, current)
    for relative, payload in payloads.items():
        validate_payload_content(relative, payload)
    payloads = dict(
        sorted(payloads.items(), key=lambda item: item[0].as_posix())
    )
    payloads[MANIFEST_NAME] = build_manifest(
        payloads,
        baseline_fingerprint,
        tree_fingerprint(current),
    )
    return (
        dict(sorted(payloads.items(), key=lambda item: item[0].as_posix())),
        current,
    )


def deterministic_zip(
    payloads: Mapping[PurePosixPath, bytes],
    destination: Path,
) -> None:
    if destination.is_symlink():
        raise RuntimeError(
            "Refusing to replace a symbolic-link archive destination"
        )
    if destination.exists() and not destination.is_file():
        raise RuntimeError(
            "Archive destination exists and is not a regular file"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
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
            for relative, payload in sorted(
                payloads.items(),
                key=lambda item: item[0].as_posix(),
            ):
                safe_relative = validate_relative_path(relative)
                member = PurePosixPath(ARCHIVE_ROOT) / safe_relative
                info = zipfile.ZipInfo(member.as_posix())
                info.date_time = FIXED_ZIP_TIMESTAMP
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                bundle.writestr(info, payload, compresslevel=9)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def parse_manifest(payload: bytes) -> dict[PurePosixPath, tuple[int, str]]:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as error:
        raise RuntimeError("Review manifest is not UTF-8") from error
    inventory: dict[PurePosixPath, tuple[int, str]] = {}
    for line in text.splitlines():
        match = MANIFEST_ROW.fullmatch(line)
        if match is None:
            continue
        path = validate_relative_path(match.group(1))
        if path in inventory:
            raise RuntimeError(f"Duplicate manifest path: {path}")
        inventory[path] = (int(match.group(2)), match.group(3))
    return inventory


def _safe_zip_member(info: zipfile.ZipInfo) -> PurePosixPath:
    path = PurePosixPath(info.filename)
    if (
        info.filename != path.as_posix()
        or path.is_absolute()
        or len(path.parts) < 2
        or path.parts[0] != ARCHIVE_ROOT
    ):
        raise RuntimeError(f"Unsafe ZIP path: {info.filename!r}")
    validate_relative_path(PurePosixPath(*path.parts[1:]))
    mode = info.external_attr >> 16
    if info.is_dir() or stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise RuntimeError(f"Non-regular ZIP member: {info.filename}")
    if info.flag_bits & 0x1:
        raise RuntimeError(f"Encrypted ZIP member: {info.filename}")
    if info.extra or info.comment:
        raise RuntimeError(f"Unmanifested ZIP metadata: {info.filename}")
    if info.date_time != FIXED_ZIP_TIMESTAMP:
        raise RuntimeError(f"Non-deterministic ZIP timestamp: {info.filename}")
    expected_flags = 0
    try:
        info.filename.encode("ascii")
    except UnicodeEncodeError:
        expected_flags = 0x800
    if (
        info.compress_type != zipfile.ZIP_DEFLATED
        or info.create_system != 3
        or info.external_attr != (stat.S_IFREG | 0o644) << 16
        or info.flag_bits != expected_flags
    ):
        raise RuntimeError(
            f"Non-canonical ZIP metadata: {info.filename}"
        )
    return path


def verify_archive(
    archive: Path,
    expected: Mapping[PurePosixPath, bytes],
) -> None:
    """Verify archive structure, bytes, CRC, manifest, and extraction."""

    if not archive.is_file() or archive.is_symlink():
        raise RuntimeError(f"Missing or unsafe archive: {archive}")
    expected_names = {
        (PurePosixPath(ARCHIVE_ROOT) / validate_relative_path(path)).as_posix()
        for path in expected
    }
    with zipfile.ZipFile(archive) as bundle:
        if bundle.comment:
            raise RuntimeError("Unmanifested ZIP archive comment")
        infos = bundle.infolist()
        safe_names = [_safe_zip_member(info).as_posix() for info in infos]
        expected_order = sorted(expected_names)
        if len(safe_names) != len(set(safe_names)):
            raise RuntimeError("ZIP payload inventory mismatch")
        if safe_names != expected_order:
            if set(safe_names) != expected_names:
                raise RuntimeError("ZIP payload inventory mismatch")
            raise RuntimeError("Non-canonical ZIP member order")
        failed_crc = bundle.testzip()
        if failed_crc is not None:
            raise RuntimeError(f"ZIP CRC validation failed: {failed_crc}")
        for relative, expected_payload in expected.items():
            member = (
                PurePosixPath(ARCHIVE_ROOT) / validate_relative_path(relative)
            ).as_posix()
            if bundle.read(member) != expected_payload:
                raise RuntimeError(f"ZIP payload byte mismatch: {relative}")

        manifest = parse_manifest(
            bundle.read(f"{ARCHIVE_ROOT}/{MANIFEST_NAME.as_posix()}")
        )
        expected_inventory = {
            path: (len(payload), sha256_bytes(payload))
            for path, payload in expected.items()
            if path != MANIFEST_NAME
        }
        if manifest != expected_inventory:
            raise RuntimeError("Manifest inventory or digest mismatch")

        with tempfile.TemporaryDirectory(
            prefix=(
                "foodagent-backend-"
                f"{CURRENT_VERSION.replace('.', '')}-review-verify-"
            )
        ) as temporary:
            extraction = Path(temporary)
            bundle.extractall(extraction)
            extracted_root = extraction / ARCHIVE_ROOT
            for relative, expected_payload in expected.items():
                target = extracted_root.joinpath(*relative.parts)
                if (
                    not target.is_file()
                    or target.is_symlink()
                    or target.read_bytes() != expected_payload
                ):
                    raise RuntimeError(
                        f"Extracted payload byte mismatch: {relative}"
                    )
                if (
                    target.stat().st_size != len(expected_payload)
                    or sha256_file(target) != sha256_bytes(expected_payload)
                ):
                    raise RuntimeError(
                        f"Extracted payload digest mismatch: {relative}"
                    )
            canonical = extraction / "canonical-review.zip"
            deterministic_zip(expected, canonical)
            if archive.read_bytes() != canonical.read_bytes():
                raise RuntimeError("Non-canonical ZIP byte representation")


def build_review_archive(
    current_root: Path = BACKEND_ROOT,
    baseline_root: Path = BASELINE_ROOT,
    destination: Path = ARCHIVE,
) -> tuple[int, int, str]:
    validate_release_state(current_root)
    payloads, current_snapshot = assemble_review_payloads(
        current_root,
        baseline_root,
    )
    if destination.is_symlink():
        raise RuntimeError(
            "Refusing to replace a symbolic-link archive destination"
        )
    if destination.exists() and not destination.is_file():
        raise RuntimeError(
            "Archive destination exists and is not a regular file"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, staged_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.name}.verified.",
        suffix=".zip",
    )
    os.close(descriptor)
    staged_archive = Path(staged_name)
    staged_archive.unlink()
    try:
        deterministic_zip(payloads, staged_archive)
        verify_archive(staged_archive, payloads)

        if snapshot_tree(current_root) != current_snapshot:
            raise RuntimeError("Current source tree changed during packaging")
        if build_git_state(current_root) != payloads[GIT_STATE_NAME]:
            raise RuntimeError("Current Git state changed during packaging")
        validate_release_state(current_root)
        actual_baseline = tree_fingerprint(
            _protected_baseline_snapshot(
                current_root,
                baseline_root,
                PROTECTED_BASELINE_COMMIT,
            )
        )
        if actual_baseline != PROTECTED_BASELINE_FINGERPRINT:
            raise RuntimeError(
                f"Protected backend {BASELINE_VERSION} changed during packaging"
            )
        os.replace(staged_archive, destination)
    finally:
        staged_archive.unlink(missing_ok=True)
    return len(payloads), destination.stat().st_size, sha256_file(destination)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current-root", type=Path, default=BACKEND_ROOT)
    parser.add_argument("--baseline-root", type=Path, default=BASELINE_ROOT)
    parser.add_argument("--output", type=Path, default=ARCHIVE)
    args = parser.parse_args(argv)
    count, byte_count, digest = build_review_archive(
        args.current_root,
        args.baseline_root,
        args.output,
    )
    print(f"archive={args.output.resolve()}")
    print(f"files={count}")
    print(f"bytes={byte_count}")
    print(f"sha256={digest}")


if __name__ == "__main__":
    main()
