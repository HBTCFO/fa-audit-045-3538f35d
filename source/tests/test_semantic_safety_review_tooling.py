from __future__ import annotations

import ast
import hashlib
import json
import stat
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_semantic_safety_review as review_builder  # noqa: E402


def _is_legacy_0311_source(root: Path) -> bool:
    metadata = tomllib.loads(
        (root / "pyproject.toml").read_text(encoding="utf-8")
    )
    return (
        metadata.get("project", {}).get("version")
        == review_builder.CURRENT_VERSION
    )


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _write(root: Path, relative: str, payload: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")


def _init_repository(root: Path) -> None:
    _git(root, "init", "--quiet")
    _git(
        root,
        "config",
        "user.name",
        review_builder.PROJECT_GIT_IDENTITY,
    )
    _git(
        root,
        "config",
        "user.email",
        "review-fixture@example.invalid",
    )


def _trees(tmp_path: Path) -> tuple[Path, Path]:
    baseline = (
        tmp_path
        / f"foodagent-local-backend-{review_builder.BASELINE_VERSION}"
    )
    current = (
        tmp_path
        / f"foodagent-local-backend-{review_builder.CURRENT_VERSION}"
    )
    _write(
        baseline,
        "app.py",
        f"VERSION = '{review_builder.BASELINE_VERSION}'\n",
    )
    _write(baseline, "tests/test_app.py", "def test_old(): pass\n")
    _write(baseline, "obsolete.txt", "removed\n")
    _init_repository(baseline)
    _git(baseline, "add", ".")
    _git(baseline, "commit", "--quiet", "-m", "fixture baseline")
    _git(
        baseline,
        "tag",
        "-a",
        review_builder.BASELINE_TAG_NAME,
        "-m",
        "protected fixture baseline",
    )
    subprocess.run(
        ["git", "clone", "--quiet", str(baseline), str(current)],
        check=True,
        capture_output=True,
    )
    _git(
        current,
        "config",
        "user.name",
        review_builder.PROJECT_GIT_IDENTITY,
    )
    _git(
        current,
        "config",
        "user.email",
        "review-fixture@example.invalid",
    )
    _git(current, "remote", "remove", "origin")
    _write(
        current,
        "app.py",
        f"VERSION = '{review_builder.CURRENT_VERSION}'\n",
    )
    _write(
        current,
        "pyproject.toml",
        (
            "[project]\n"
            'name = "foodagent-local-backend"\n'
            f'version = "{review_builder.CURRENT_VERSION}"\n'
        ),
    )
    _write(
        current,
        "foodagent_local_backend/app.py",
        (
            "from fastapi import FastAPI\n"
            "app = FastAPI("
            f'title="fixture", version="{review_builder.CURRENT_VERSION}")\n'
        ),
    )
    _write(
        current,
        "README.md",
        (
            f"# FoodAgent Local Backend {review_builder.CURRENT_VERSION}\n"
            f"{review_builder.SEMANTIC_TRACE_SCHEMA_VERSION}\n"
            + "\n".join(
                review_builder.CURRENT_SEMANTIC_TRACE_ARTIFACTS
            )
            + "\n"
        ),
    )
    _write(
        current,
        "TRUST-BOUNDARY.md",
        (
            f"Status: backend {review_builder.CURRENT_VERSION}\n"
            f"{review_builder.SEMANTIC_TRACE_SCHEMA_VERSION}\n"
        ),
    )
    _write(
        current,
        "docs/API.md",
        f"# FoodAgent Local API v1 — backend {review_builder.CURRENT_VERSION}\n",
    )
    _write(
        current,
        "docs/reviews/REVIEW-WORKFLOW.md",
        (
            f"branch: `{review_builder.RELEASE_BRANCH}`\n"
            f"baseline: `{review_builder.BASELINE_TAG_NAME}`\n"
            f"tag: `{review_builder.CURRENT_TAG_NAME}`\n"
            f"trace: `{review_builder.SEMANTIC_TRACE_SCHEMA_VERSION}`\n"
        ),
    )
    _write(
        current,
        f"docs/reviews/{review_builder.RELEASE_REPORT_NAME}",
        (
            "# Semantic trace replay completeness "
            f"{review_builder.CURRENT_VERSION}\n\n"
            f"tag `{review_builder.CURRENT_TAG_NAME}`\n"
            f"trace `{review_builder.SEMANTIC_TRACE_SCHEMA_VERSION}`\n"
            + "\n".join(
                review_builder.CURRENT_SEMANTIC_TRACE_ARTIFACTS
            )
            + "\n"
        ),
    )
    source_root = Path(__file__).resolve().parents[1]
    for name in (
        *review_builder.CURRENT_SEMANTIC_TRACE_ARTIFACTS,
        *review_builder.LEGACY_SEMANTIC_TRACE_ARTIFACT_SHA256,
    ):
        destination = current / "artifacts" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(
            (source_root / "artifacts" / name).read_bytes()
        )
    _write(current, "tests/test_app.py", "def test_new(): pass\n")
    _write(
        current,
        (
            "docs/reviews/PRO-REVIEW-DECISION-"
            f"{review_builder.BASELINE_VERSION}.md"
        ),
        "# PASS\n",
    )
    _write(current, "artifacts/semantic-regression/fixed.json", "{}\n")
    (current / "obsolete.txt").unlink()
    _write(current, "release-state.txt", "stage 2a\n")
    _git(current, "add", "--all")
    _git(current, "commit", "--quiet", "-m", "fixture stage 2a")
    _git(
        current,
        "tag",
        "-a",
        review_builder.CURRENT_TAG_NAME,
        "-m",
        "fixture stage 2a release",
    )
    _git(current, "branch", "-M", review_builder.RELEASE_BRANCH)
    return baseline, current


def _fixture_baseline_commit(current: Path) -> str:
    return _git(
        current,
        "rev-parse",
        f"{review_builder.BASELINE_TAG_NAME}^{{commit}}",
    )


def _assemble_fixture(
    current: Path,
    baseline: Path,
) -> tuple[
    dict[PurePosixPath, bytes],
    dict[PurePosixPath, bytes],
]:
    protected = review_builder.tree_fingerprint(
        review_builder.snapshot_tree(baseline)
    )
    return review_builder.assemble_review_payloads(
        current,
        baseline,
        protected_baseline=protected,
        protected_baseline_commit=_fixture_baseline_commit(current),
    )


def test_review_configuration_targets_0311_over_protected_0310() -> None:
    assert review_builder.CURRENT_VERSION == "0.3.11"
    assert review_builder.BASELINE_VERSION == "0.3.10"
    assert review_builder.PROTECTED_BASELINE_FINGERPRINT == (
        175,
        "9c77e4a2695403b1be8c01bb9a9351aba4787e9d29813e6c78e5119f4a8337d7",
    )
    assert review_builder.PROTECTED_BASELINE_COMMIT == (
        "fa77da332f473f70f0f8340859a63df2460a2f92"
    )
    assert (
        review_builder.BASELINE_TAG_NAME
        == "v0.3.10-semantic-trace-hardening"
    )
    assert review_builder.SEMANTIC_TRACE_SCHEMA_VERSION == (
        "foodagent-semantic-decision-trace-v1.1"
    )
    assert review_builder.CURRENT_SEMANTIC_TRACE_ARTIFACTS == (
        "semantic-decision-trace-v1.1.json",
        "semantic-decision-trace-v1.1.schema.json",
    )
    assert (
        review_builder.CURRENT_TAG_NAME
        == "v0.3.11-semantic-trace-replay-completeness"
    )
    assert review_builder.RELEASE_BRANCH == (
        "fix/semantic-trace-replay-completeness"
    )
    assert review_builder.ARCHIVE.name == (
        "foodagent-local-backend-0.3.11-review.zip"
    )
    assert review_builder.DIFF_NAME == PurePosixPath(
        "DIFF-0.3.10-TO-0.3.11.patch"
    )
    assert review_builder.RELEASE_REPORT_NAME == (
        "SEMANTIC-TRACE-REPLAY-COMPLETENESS-0.3.11.md"
    )
    assert review_builder.GIT_STATE_NAME == PurePosixPath("GIT-STATE.txt")
    assert review_builder.PROJECT_GIT_IDENTITY == "FoodAgent Local"


def test_clean_snapshot_is_complete_and_excludes_sensitive_runtime_files(
    tmp_path: Path,
) -> None:
    root = tmp_path / "source"
    _write(root, "src/module.py", "safe\n")
    decision_name = (
        "docs/reviews/PRO-REVIEW-DECISION-"
        f"{review_builder.BASELINE_VERSION}.md"
    )
    _write(root, decision_name, "PASS\n")
    _write(root, "tests/test_module.py", "safe\n")
    _write(root, "artifacts/clean.json", "{}\n")
    for relative in (
        ".git/config",
        ".venv/pyvenv.cfg",
        "__pycache__/module.pyc",
        ".pytest_cache/state",
        "data/jobs/job.json",
        "runtime/state.json",
        "jobs/job.json",
        "plans/plan.json",
        "diagnostics/provider.log",
        ".DS_Store",
        ".env",
        ".env.local",
        ".envrc",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".aws/credentials",
        ".ssh/id_custom",
        "cookies.json",
        "headers.json",
        "sessionstorage.json",
        "private.key",
        "previous-review.zip",
    ):
        _write(root, relative, "private\n")
    _init_repository(root)
    _git(
        root,
        "add",
        "artifacts/clean.json",
        decision_name,
        "src/module.py",
        "tests/test_module.py",
    )
    _git(root, "commit", "--quiet", "-m", "tracked safe source")

    snapshot = review_builder.snapshot_tree(root)

    assert set(snapshot) == {
        PurePosixPath("artifacts/clean.json"),
        PurePosixPath(decision_name),
        PurePosixPath("src/module.py"),
        PurePosixPath("tests/test_module.py"),
    }


def test_clean_snapshot_rejects_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "source"
    outside = tmp_path / "outside.txt"
    _write(root, "safe.txt", "safe\n")
    outside.write_text("private\n", encoding="utf-8")
    (root / "linked.txt").symlink_to(outside)
    _init_repository(root)
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "tracked symbolic link")

    with pytest.raises(RuntimeError, match="Symbolic link"):
        review_builder.snapshot_tree(root)


def test_source_snapshot_is_exactly_the_tracked_head_tree(
    tmp_path: Path,
) -> None:
    root = tmp_path / "source"
    _write(root, ".gitignore", "ignored.txt\n")
    _write(root, "tracked.txt", "committed bytes\n")
    _init_repository(root)
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "tracked source")
    _write(root, "tracked.txt", "dirty worktree bytes\n")
    _write(root, "ignored.txt", "ignored private bytes\n")
    _write(root, "untracked.txt", "untracked bytes\n")

    snapshot = review_builder.snapshot_tree(root)

    assert snapshot == {
        PurePosixPath(".gitignore"): b"ignored.txt\n",
        PurePosixPath("tracked.txt"): b"committed bytes\n",
    }


@pytest.mark.parametrize(
    "relative",
    [
        "runtime/state.json",
        "private.key",
        "artifacts/provider-response.json",
        "artifacts/provider_output.json",
        "diagnostics.stdout.txt",
        "prompt.json",
    ],
)
def test_source_snapshot_rejects_tracked_forbidden_paths(
    tmp_path: Path,
    relative: str,
) -> None:
    root = tmp_path / "source"
    _write(root, "safe.txt", "safe\n")
    _write(root, relative, "must fail closed\n")
    _init_repository(root)
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "tracked forbidden path")

    with pytest.raises(RuntimeError, match="Forbidden tracked"):
        review_builder.snapshot_tree(root)


@pytest.mark.parametrize(
    "payload",
    [
        "local path: /" + "Users/reviewer/private/file.txt\n",
        "local path with spaces: /" + "Users/Review Team/private/file.txt\n",
        "local Unicode path: /" + "Users/Ревьюер/private/file.txt\n",
        "home path: /" + "home/reviewer/private/file.txt\n",
        "home path with spaces: /" + "home/Review Team/private/file.txt\n",
        "home Unicode path: /" + "home/Ревьюер/private/file.txt\n",
        "root path: /" + "root/private/file.txt\n",
        "Authorization: " + "Bearer " + "abcdefghijklmnopqrstuvwxyz\n",
        "-----BEGIN " + "PRIVATE KEY-----\n",
        "token=sk-" + "proj-abcdefghijklmnopqrstuvwxyz\n",
        "github token: github_pat_" + "a" * 24 + "\n",
        "aws access: AKIA" + "A" * 16 + "\n",
        (
            "aws_secret_access_key="
            + "a" * 40
            + "\n"
        ),
        "temp path: /private/" + "var/folders/aa/private/file\n",
        "temp path: /" + "var/folders/aa/private/file\n",
        "temp path: /" + "tmp/private/file\n",
        "temp path: /private/" + "tmp/private/file\n",
    ],
)
def test_clean_snapshot_rejects_sensitive_content(
    tmp_path: Path,
    payload: str,
) -> None:
    root = tmp_path / "source"
    _write(root, "notes.txt", payload)
    _init_repository(root)
    _git(root, "add", "notes.txt")
    _git(root, "commit", "--quiet", "-m", "sensitive tracked payload")

    with pytest.raises(RuntimeError, match="Forbidden sensitive content"):
        review_builder.snapshot_tree(root)


def test_current_source_snapshot_passes_payload_content_scan() -> None:
    root = Path(__file__).resolve().parents[1]
    if not _is_legacy_0311_source(root):
        pytest.skip("covered by the 0.3.14 review-package tests")
    try:
        snapshot = review_builder.snapshot_tree(root)
    except RuntimeError as error:
        if str(error) != "Source root is not a Git worktree":
            raise
        manifest_path = root.parent / review_builder.MANIFEST_NAME.as_posix()
        assert manifest_path.is_file()
        manifest = review_builder.parse_manifest(
            manifest_path.read_bytes()
        )
        snapshot = {}
        for archived_path, (size, digest) in manifest.items():
            if (
                not archived_path.parts
                or archived_path.parts[0] != "source"
            ):
                continue
            relative = PurePosixPath(*archived_path.parts[1:])
            payload = root.joinpath(*relative.parts).read_bytes()
            assert len(payload) == size
            assert review_builder.sha256_bytes(payload) == digest
            snapshot[relative] = payload
        assert snapshot

    for relative, payload in snapshot.items():
        review_builder.validate_payload_content(relative, payload)


def test_current_project_release_metadata_is_consistent() -> None:
    root = Path(__file__).resolve().parents[1]
    if not _is_legacy_0311_source(root):
        pytest.skip("legacy 0.3.11 release metadata is immutable")

    review_builder.validate_release_metadata(root)


@pytest.mark.parametrize(
    "path",
    [
        "../escape",
        "/absolute",
        "safe/../../escape",
        r"windows\escape",
        "C:/escape",
        "safe:name.txt",
        "unsafe|table",
        "unsafe`table",
        "control\u007f.txt",
        "format\u200b.txt",
        "Cafe\u0301.txt",
        "trailing.",
        "trailing ",
        "folder/CON",
        "folder/con.txt",
        "folder/CON .txt",
        "folder/AUX.json",
        "folder/COM1",
        "folder/lpt9.log",
    ],
)
def test_archive_relative_paths_are_strictly_safe(path: str) -> None:
    with pytest.raises(RuntimeError, match="Unsafe relative path"):
        review_builder.validate_relative_path(path)


def test_assembled_review_is_self_contained_and_manifested(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)
    baseline_snapshot = review_builder.snapshot_tree(baseline)

    payloads, snapshot = _assemble_fixture(current, baseline)

    decision = PurePosixPath(
        "source/docs/reviews/PRO-REVIEW-DECISION-"
        f"{review_builder.BASELINE_VERSION}.md"
    )
    assert payloads[decision] == b"# PASS\n"
    assert payloads[PurePosixPath("source/app.py")] == (
        f"VERSION = '{review_builder.CURRENT_VERSION}'\n".encode()
    )
    assert snapshot[PurePosixPath("app.py")] == (
        f"VERSION = '{review_builder.CURRENT_VERSION}'\n".encode()
    )
    assert b"--- a/app.py" in payloads[review_builder.DIFF_NAME]
    assert b"+++ b/app.py" in payloads[review_builder.DIFF_NAME]
    assert (
        f"Protected backend {review_builder.BASELINE_VERSION}".encode()
        in payloads[review_builder.SUMMARY_NAME]
    )
    assert b"replay completeness" in payloads[review_builder.SUMMARY_NAME]
    assert b"Recommendation behavior" in payloads[review_builder.SUMMARY_NAME]
    assert b"ProductMeaningResolver" in payloads[review_builder.SUMMARY_NAME]
    assert b"not implemented" in payloads[review_builder.SUMMARY_NAME]
    assert review_builder.GIT_STATE_NAME in payloads
    assert not any(".git" in path.parts for path in payloads)
    git_state = json.loads(payloads[review_builder.GIT_STATE_NAME])
    assert git_state["workingTree"] == {
        "changeCount": 0,
        "dirty": False,
    }
    changed_count = len(
        {*baseline_snapshot, *snapshot}
        - {
            path
            for path in baseline_snapshot
            if path in snapshot
            and baseline_snapshot[path] == snapshot[path]
        }
    )
    diff_headers = [
        line
        for line in payloads[review_builder.DIFF_NAME].splitlines()
        if line.startswith(b"diff --git ")
    ]
    assert len(diff_headers) == changed_count
    assert len(diff_headers) == len(set(diff_headers))

    inventory = review_builder.parse_manifest(
        payloads[review_builder.MANIFEST_NAME]
    )
    assert inventory == {
        path: (len(payload), review_builder.sha256_bytes(payload))
        for path, payload in payloads.items()
        if path != review_builder.MANIFEST_NAME
    }
    assert review_builder.GIT_STATE_NAME in inventory


def test_git_state_is_deterministic_and_never_contains_remote_urls_or_email(
    tmp_path: Path,
) -> None:
    _, current = _trees(tmp_path)
    _git(
        current,
        "remote",
        "add",
        "origin",
        "https://fixture-user:fixture-secret@example.invalid/repo.git",
    )
    _write(
        current,
        "app.py",
        f"VERSION = '{review_builder.CURRENT_VERSION}-dirty'\n",
    )
    _write(current, "untracked.txt", "untracked\n")

    first = review_builder.build_git_state(current)
    second = review_builder.build_git_state(current)
    state = json.loads(first)

    assert first == second
    assert state["formatVersion"] == "foodagent-git-state-v2"
    assert state["head"]["commit"] == _git(current, "rev-parse", "HEAD")
    assert state["head"]["tree"] == _git(
        current,
        "rev-parse",
        "HEAD^{tree}",
    )
    assert state["head"]["branch"] == review_builder.RELEASE_BRANCH
    assert (
        state["head"]["authorName"]
        == review_builder.PROJECT_GIT_IDENTITY
    )
    assert (
        state["head"]["committerName"]
        == review_builder.PROJECT_GIT_IDENTITY
    )
    assert state["head"]["subject"] == "fixture stage 2a"
    assert "authorEmail" not in state["head"]
    assert "committerEmail" not in state["head"]
    assert state["head"]["tags"] == [review_builder.CURRENT_TAG_NAME]
    assert state["currentTag"] == {
        "messageSha256": hashlib.sha256(
            b"fixture stage 2a release\n"
        ).hexdigest(),
        "object": _git(
            current,
            "rev-parse",
            f"refs/tags/{review_builder.CURRENT_TAG_NAME}",
        ),
        "ref": f"refs/tags/{review_builder.CURRENT_TAG_NAME}",
        "taggerAt": _git(
            current,
            "for-each-ref",
            "--format=%(taggerdate:iso-strict)",
            f"refs/tags/{review_builder.CURRENT_TAG_NAME}",
        ),
        "targetCommit": _git(current, "rev-parse", "HEAD"),
    }
    assert state["baselineTag"] == {
        "commit": _git(
            current,
            "rev-parse",
            f"refs/tags/{review_builder.BASELINE_TAG_NAME}^{{commit}}",
        ),
        "isAncestorOfHead": True,
        "pointsAtHead": False,
        "ref": f"refs/tags/{review_builder.BASELINE_TAG_NAME}",
    }
    assert state["workingTree"] == {
        "changeCount": 2,
        "dirty": True,
    }
    assert state["remotes"] == {
        "count": 1,
        "names": ["origin"],
        "urlsIncluded": False,
    }
    assert (
        first.count(review_builder.PROJECT_GIT_IDENTITY.encode("utf-8"))
        == 2
    )
    assert b"review-fixture@example.invalid" not in first
    assert b"fixture stage 2a release" not in first
    assert b"fixture-secret" not in first
    assert b"https://" not in first


@pytest.mark.parametrize(
    "unsafe_identity",
    [
        "Personal Reviewer",
        "person" + "@example.invalid",
    ],
)
def test_git_state_requires_exact_project_scoped_identity(
    tmp_path: Path,
    unsafe_identity: str,
) -> None:
    _, current = _trees(tmp_path)
    _git(current, "tag", "-d", review_builder.CURRENT_TAG_NAME)
    _git(current, "config", "user.name", unsafe_identity)
    _git(
        current,
        "commit",
        "--quiet",
        "--amend",
        "--reset-author",
        "-m",
        "safe release subject",
    )
    _git(
        current,
        "tag",
        "-a",
        review_builder.CURRENT_TAG_NAME,
        "-m",
        "safe release tag",
    )

    with pytest.raises(RuntimeError, match="project-scoped Git identity"):
        review_builder.build_git_state(current)


@pytest.mark.parametrize(
    "unsafe_subject",
    [
        "Contact person" + "@example.invalid",
        "See https" + "://user:secret" + "@example.invalid/private",
        "release token" + "=private-credential-value",
        "Authorization: " + "Bearer " + "private-credential-value",
    ],
)
def test_git_state_rejects_sensitive_commit_subject(
    tmp_path: Path,
    unsafe_subject: str,
) -> None:
    _, current = _trees(tmp_path)
    _git(current, "tag", "-d", review_builder.CURRENT_TAG_NAME)
    _git(
        current,
        "commit",
        "--quiet",
        "--amend",
        "-m",
        unsafe_subject,
    )
    _git(
        current,
        "tag",
        "-a",
        review_builder.CURRENT_TAG_NAME,
        "-m",
        "safe release tag",
    )

    with pytest.raises(RuntimeError, match="sensitive Git commit subject"):
        review_builder.build_git_state(current)


def test_review_builder_defines_git_bytes_helper_once() -> None:
    source = Path(review_builder.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    definitions = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]

    assert definitions.count("_git_bytes") == 1


def test_review_docs_distinguish_runtime_ai_data_from_source_templates() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / "docs/reviews/REVIEW-WORKFLOW.md").read_text(
        encoding="utf-8"
    )
    replay_report = (
        root
        / f"docs/reviews/{review_builder.RELEASE_REPORT_NAME}"
    ).read_text(encoding="utf-8")

    assert (
        "runtime prompts and runtime ai/provider responses"
        in workflow.casefold()
    )
    assert (
        "source-controlled prompt templates remain included"
        in workflow.casefold()
    )
    assert "every other payload" in workflow
    assert (
        "runtime prompts and runtime ai/provider responses"
        in replay_report.casefold()
    )
    assert (
        "source-controlled prompt templates remain included"
        in replay_report.casefold()
    )
    assert "every other payload" in replay_report


def test_git_state_requires_the_protected_baseline_tag(tmp_path: Path) -> None:
    _, current = _trees(tmp_path)
    _git(current, "tag", "-d", review_builder.BASELINE_TAG_NAME)

    with pytest.raises(RuntimeError, match="baseline tag"):
        review_builder.build_git_state(current)


def test_git_state_rejects_an_oversized_commit_subject(
    tmp_path: Path,
) -> None:
    _, current = _trees(tmp_path)
    _git(current, "tag", "-d", review_builder.CURRENT_TAG_NAME)
    _git(
        current,
        "commit",
        "--quiet",
        "--amend",
        "-m",
        "x" * 201,
    )
    _git(
        current,
        "tag",
        "-a",
        review_builder.CURRENT_TAG_NAME,
        "-m",
        "bounded public tag message",
    )

    with pytest.raises(RuntimeError, match="oversized Git commit subject"):
        review_builder.build_git_state(current)


def test_release_state_requires_clean_tree_current_tag_and_branch(
    tmp_path: Path,
) -> None:
    _, current = _trees(tmp_path)
    baseline_commit = _git(
        current,
        "rev-parse",
        f"{review_builder.BASELINE_TAG_NAME}^{{commit}}",
    )
    review_builder.validate_release_state(
        current,
        protected_baseline_commit=baseline_commit,
    )

    _write(current, "dirty.txt", "dirty\n")
    with pytest.raises(RuntimeError, match="clean Git working tree"):
        review_builder.validate_release_state(
            current,
            protected_baseline_commit=baseline_commit,
        )
    (current / "dirty.txt").unlink()

    _git(current, "tag", "-d", review_builder.CURRENT_TAG_NAME)
    with pytest.raises(RuntimeError, match="release tag"):
        review_builder.validate_release_state(
            current,
            protected_baseline_commit=baseline_commit,
        )
    _git(
        current,
        "tag",
        "-a",
        review_builder.CURRENT_TAG_NAME,
        "-m",
        "restore current release",
    )

    _git(current, "branch", "-M", "wrong/release")
    with pytest.raises(RuntimeError, match="release branch"):
        review_builder.validate_release_state(
            current,
            protected_baseline_commit=baseline_commit,
        )


def test_release_state_requires_exact_baseline_commit_and_ancestry(
    tmp_path: Path,
) -> None:
    _, current = _trees(tmp_path)
    baseline_commit = _git(
        current,
        "rev-parse",
        f"{review_builder.BASELINE_TAG_NAME}^{{commit}}",
    )

    with pytest.raises(RuntimeError, match="baseline tag commit"):
        review_builder.validate_release_state(
            current,
            protected_baseline_commit="0" * 40,
        )

    _git(current, "tag", "-d", review_builder.BASELINE_TAG_NAME)
    _git(
        current,
        "tag",
        "-a",
        review_builder.BASELINE_TAG_NAME,
        "-m",
        "move baseline to release",
    )
    with pytest.raises(RuntimeError, match="baseline"):
        review_builder.validate_release_state(
            current,
            protected_baseline_commit=baseline_commit,
        )


def test_release_state_requires_exactly_one_release_tag_at_head(
    tmp_path: Path,
) -> None:
    _, current = _trees(tmp_path)
    baseline_commit = _git(
        current,
        "rev-parse",
        f"{review_builder.BASELINE_TAG_NAME}^{{commit}}",
    )
    _git(current, "tag", "-a", "unexpected-release-tag", "-m", "unexpected")

    with pytest.raises(RuntimeError, match="exact release tag"):
        review_builder.validate_release_state(
            current,
            protected_baseline_commit=baseline_commit,
        )


@pytest.mark.parametrize(
    ("relative", "payload"),
    [
        (
            "pyproject.toml",
            '[project]\nname = "foodagent-local-backend"\nversion = "9.9.9"\n',
        ),
        (
            "foodagent_local_backend/app.py",
            'from fastapi import FastAPI\napp = FastAPI(version="9.9.9")\n',
        ),
        ("README.md", "# Wrong project version\n"),
        ("TRUST-BOUNDARY.md", "Status: wrong backend version\n"),
        ("docs/API.md", "# Wrong API version\n"),
        (
            "docs/reviews/REVIEW-WORKFLOW.md",
            "branch and tag intentionally missing\n",
        ),
        (
            "docs/reviews/"
            "SEMANTIC-TRACE-REPLAY-COMPLETENESS-0.3.11.md",
            "# Wrong replay completeness report\n",
        ),
        (
            "artifacts/semantic-decision-trace-v1.json",
            "{}\n",
        ),
        (
            "artifacts/semantic-decision-trace-v1.1.schema.json",
            '{"$id":"wrong-trace-version"}\n',
        ),
    ],
)
def test_release_metadata_is_fail_closed(
    tmp_path: Path,
    relative: str,
    payload: str,
) -> None:
    _, current = _trees(tmp_path)
    _write(current, relative, payload)

    with pytest.raises(RuntimeError, match="release metadata"):
        review_builder.validate_release_metadata(current)


def test_protected_baseline_fingerprint_mismatch_fails_closed(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)

    with pytest.raises(RuntimeError, match="fingerprint mismatch"):
        review_builder.assemble_review_payloads(
            current,
            baseline,
            protected_baseline=(999, "0" * 64),
            protected_baseline_commit=_fixture_baseline_commit(current),
        )


def test_baseline_sibling_head_must_be_the_protected_tag_commit(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)
    protected = review_builder.tree_fingerprint(
        review_builder.snapshot_tree(baseline)
    )
    _git(
        baseline,
        "commit",
        "--quiet",
        "--allow-empty",
        "-m",
        "different commit with identical tree",
    )

    with pytest.raises(RuntimeError, match="Baseline sibling HEAD"):
        review_builder.assemble_review_payloads(
            current,
            baseline,
            protected_baseline=protected,
            protected_baseline_commit=_fixture_baseline_commit(current),
        )


def test_baseline_sibling_worktree_must_match_tag_bytes(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)
    protected = review_builder.tree_fingerprint(
        review_builder.snapshot_tree(baseline)
    )
    _write(baseline, "app.py", "dirty baseline bytes\n")

    with pytest.raises(RuntimeError, match="Baseline sibling.*bytes"):
        review_builder.assemble_review_payloads(
            current,
            baseline,
            protected_baseline=protected,
            protected_baseline_commit=_fixture_baseline_commit(current),
        )


def test_baseline_sibling_bytes_ignore_assume_unchanged_hint(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)
    protected = review_builder.tree_fingerprint(
        review_builder.snapshot_tree(baseline)
    )
    _git(baseline, "update-index", "--assume-unchanged", "app.py")
    _write(baseline, "app.py", "hidden dirty baseline bytes\n")
    assert _git(
        baseline,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    ) == ""

    with pytest.raises(RuntimeError, match="Baseline sibling.*bytes"):
        review_builder.assemble_review_payloads(
            current,
            baseline,
            protected_baseline=protected,
            protected_baseline_commit=_fixture_baseline_commit(current),
        )


@pytest.mark.parametrize(
    ("index_flag", "relative"),
    [
        ("--assume-unchanged", "pyproject.toml"),
        ("--skip-worktree", "README.md"),
    ],
)
def test_current_release_bytes_ignore_hidden_index_hints(
    tmp_path: Path,
    index_flag: str,
    relative: str,
) -> None:
    _, current = _trees(tmp_path)
    baseline_commit = _fixture_baseline_commit(current)
    _git(current, "update-index", index_flag, relative)
    _write(current, relative, "hidden dirty current bytes\n")
    assert _git(
        current,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    ) == ""

    with pytest.raises(RuntimeError, match="Current release worktree.*bytes"):
        review_builder.validate_release_state(
            current,
            protected_baseline_commit=baseline_commit,
        )


def test_zip_is_reproducible_and_passes_full_verification(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)
    payloads, _ = _assemble_fixture(current, baseline)
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"

    review_builder.deterministic_zip(payloads, first)
    review_builder.deterministic_zip(payloads, second)
    review_builder.verify_archive(first, payloads)
    review_builder.verify_archive(second, payloads)

    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as bundle:
        assert all(
            info.date_time == review_builder.FIXED_ZIP_TIMESTAMP
            for info in bundle.infolist()
        )
        assert all(
            stat.S_ISREG(info.external_attr >> 16)
            for info in bundle.infolist()
        )


def _patch_zip_flag_bits(archive: Path, bit: int) -> None:
    payload = bytearray(archive.read_bytes())
    local_signature = b"PK\x03\x04"
    central_signature = b"PK\x01\x02"
    local_offset = payload.find(local_signature)
    central_offset = payload.find(central_signature)
    assert local_offset >= 0
    assert central_offset >= 0
    local_flags = int.from_bytes(
        payload[local_offset + 6 : local_offset + 8],
        "little",
    )
    central_flags = int.from_bytes(
        payload[central_offset + 8 : central_offset + 10],
        "little",
    )
    payload[local_offset + 6 : local_offset + 8] = (
        local_flags | bit
    ).to_bytes(2, "little")
    payload[central_offset + 8 : central_offset + 10] = (
        central_flags | bit
    ).to_bytes(2, "little")
    archive.write_bytes(payload)


@pytest.mark.parametrize(
    "mutation",
    [
        "member_order",
        "compression",
        "create_system",
        "permissions",
        "flags",
        "timestamp",
    ],
)
def test_verifier_rejects_noncanonical_zip_metadata(
    tmp_path: Path,
    mutation: str,
) -> None:
    baseline, current = _trees(tmp_path)
    payloads, _ = _assemble_fixture(current, baseline)
    archive = tmp_path / f"noncanonical-{mutation}.zip"
    ordered_payloads = sorted(
        payloads.items(),
        key=lambda item: item[0].as_posix(),
    )
    if mutation == "member_order":
        ordered_payloads.reverse()

    with zipfile.ZipFile(archive, "w") as bundle:
        for relative, payload in ordered_payloads:
            member = (
                PurePosixPath(review_builder.ARCHIVE_ROOT) / relative
            )
            info = zipfile.ZipInfo(member.as_posix())
            info.date_time = (
                (1981, 1, 1, 0, 0, 0)
                if mutation == "timestamp"
                else review_builder.FIXED_ZIP_TIMESTAMP
            )
            info.compress_type = (
                zipfile.ZIP_STORED
                if mutation == "compression"
                else zipfile.ZIP_DEFLATED
            )
            info.create_system = 0 if mutation == "create_system" else 3
            mode = (
                stat.S_IFREG | 0o600
                if mutation == "permissions"
                else stat.S_IFREG | 0o644
            )
            info.external_attr = mode << 16
            bundle.writestr(info, payload)

    if mutation == "flags":
        _patch_zip_flag_bits(archive, 0x4)

    with pytest.raises(
        RuntimeError,
        match=r"(?:Non-canonical|Non-deterministic) ZIP",
    ):
        review_builder.verify_archive(archive, payloads)


def test_verifier_rejects_an_unsafe_zip_path(tmp_path: Path) -> None:
    archive = tmp_path / "unsafe.zip"
    info = zipfile.ZipInfo(
        f"{review_builder.ARCHIVE_ROOT}/../escape.txt"
    )
    info.date_time = review_builder.FIXED_ZIP_TIMESTAMP
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(info, b"escape")

    with pytest.raises(RuntimeError, match="Unsafe"):
        review_builder.verify_archive(archive, {})


def test_verifier_detects_manifested_payload_tampering(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)
    payloads, _ = _assemble_fixture(current, baseline)
    tampered = dict(payloads)
    tampered[PurePosixPath("source/app.py")] = b"tampered\n"
    archive = tmp_path / "tampered.zip"
    review_builder.deterministic_zip(tampered, archive)

    with pytest.raises(RuntimeError, match="Manifest inventory"):
        review_builder.verify_archive(archive, tampered)


def test_verifier_rejects_unmanifested_archive_comment(
    tmp_path: Path,
) -> None:
    baseline, current = _trees(tmp_path)
    payloads, _ = _assemble_fixture(current, baseline)
    archive = tmp_path / "commented.zip"
    review_builder.deterministic_zip(payloads, archive)
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.comment = b"unmanifested-private-metadata"

    with pytest.raises(RuntimeError, match="archive comment"):
        review_builder.verify_archive(archive, payloads)


@pytest.mark.parametrize("metadata_kind", ["comment", "extra"])
def test_verifier_rejects_unmanifested_member_metadata(
    tmp_path: Path,
    metadata_kind: str,
) -> None:
    baseline, current = _trees(tmp_path)
    payloads, _ = _assemble_fixture(current, baseline)
    clean = tmp_path / "clean.zip"
    archive = tmp_path / f"member-{metadata_kind}.zip"
    review_builder.deterministic_zip(payloads, clean)

    with (
        zipfile.ZipFile(clean) as source,
        zipfile.ZipFile(archive, "w") as destination,
    ):
        for original in source.infolist():
            replacement = zipfile.ZipInfo(original.filename)
            replacement.date_time = original.date_time
            replacement.compress_type = original.compress_type
            replacement.create_system = original.create_system
            replacement.external_attr = original.external_attr
            if original.filename.endswith("/source/app.py"):
                if metadata_kind == "comment":
                    replacement.comment = b"unmanifested-private-metadata"
                else:
                    replacement.extra = (
                        b"\xfe\xca\x1d\x00unmanifested-private-metadata"
                    )
            destination.writestr(replacement, source.read(original.filename))

    with pytest.raises(RuntimeError, match="Unmanifested ZIP metadata"):
        review_builder.verify_archive(archive, payloads)


def test_zip_refuses_a_symbolic_link_destination(tmp_path: Path) -> None:
    destination = tmp_path / "review.zip"
    destination.symlink_to(tmp_path / "missing.zip")

    with pytest.raises(RuntimeError, match="symbolic-link"):
        review_builder.deterministic_zip(
            {PurePosixPath("payload.txt"): b"safe"},
            destination,
        )


def test_failed_final_verification_preserves_previous_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline, current = _trees(tmp_path)
    destination = tmp_path / "review.zip"
    destination.write_bytes(b"previous verified archive")
    protected = review_builder.tree_fingerprint(
        review_builder.snapshot_tree(baseline)
    )
    original_assemble = review_builder.assemble_review_payloads
    monkeypatch.setattr(
        review_builder,
        "PROTECTED_BASELINE_FINGERPRINT",
        protected,
    )
    monkeypatch.setattr(
        review_builder,
        "PROTECTED_BASELINE_COMMIT",
        _git(
            current,
            "rev-parse",
            f"{review_builder.BASELINE_TAG_NAME}^{{commit}}",
        ),
    )

    def assemble_with_fixture_fingerprint(
        current_root: Path,
        baseline_root: Path,
    ) -> tuple[
        dict[PurePosixPath, bytes],
        dict[PurePosixPath, bytes],
    ]:
        return original_assemble(
            current_root,
            baseline_root,
            protected_baseline=protected,
        )

    monkeypatch.setattr(
        review_builder,
        "assemble_review_payloads",
        assemble_with_fixture_fingerprint,
    )

    def fail_verification(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected verification failure")

    monkeypatch.setattr(
        review_builder,
        "verify_archive",
        fail_verification,
    )

    with pytest.raises(RuntimeError, match="injected verification failure"):
        review_builder.build_review_archive(
            current,
            baseline,
            destination,
        )

    assert destination.read_bytes() == b"previous verified archive"
    assert not list(tmp_path.glob(".review.zip.verified.*"))


def test_builder_has_no_network_client_dependency() -> None:
    source = Path(review_builder.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots.update(
                alias.name.partition(".")[0] for alias in node.names
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.partition(".")[0])

    assert imported_roots.isdisjoint(
        {"aiohttp", "http", "httpx", "requests", "socket", "urllib"}
    )
