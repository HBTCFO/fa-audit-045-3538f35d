# FoodAgent Git and review-package workflow

## Protected history

The versioned backend line uses local Git and immutable sibling directories as
two independent protections.

- 0.3.8 baseline: branch `main`, tag `v0.3.8-semantic-safety`;
- accepted Stage 2A 0.3.9: commit
  `7f95256a255ca3a833678d2ba795490ed9ae8dd7`, tag
  `v0.3.9-semantic-trace`;
- accepted 0.3.10 hardening: commit
  `fa77da332f473f70f0f8340859a63df2460a2f92`, tag
  `v0.3.10-semantic-trace-hardening`;
- current 0.3.11 replay completeness: branch
  `fix/semantic-trace-replay-completeness`, release tag
  `v0.3.11-semantic-trace-replay-completeness`.
- current offline trace: `foodagent-semantic-decision-trace-v1.1`, artifacts
  `semantic-decision-trace-v1.1.json` and
  `semantic-decision-trace-v1.1.schema.json`;
- immutable legacy artifacts: `semantic-decision-trace-v1.json` SHA-256
  `50a32772370d5531467ba7b0e476d99014b8aa5b102d2f2a9a59a6ca29d799c4`
  and `semantic-decision-trace-v1.schema.json` SHA-256
  `60b1be07391d80c504ef121cb1e1898d7c307f95977302a5ffc902fbea35f1a1`.

Historical sibling directories are read-only references. No remote, push,
merge, deployment or publication is configured. The project-scoped local
author identity does not claim a personal email identity.

## Release gates

The deterministic review builder fails closed unless all of these conditions
hold:

1. the worktree is clean and has no Git remotes;
2. the branch is exactly `fix/semantic-trace-replay-completeness`;
3. `v0.3.10-semantic-trace-hardening` resolves to the exact accepted 0.3.10
   commit;
4. that accepted commit is a strict ancestor of release HEAD;
5. exactly one tag points at HEAD and it is the annotated tag
   `v0.3.11-semantic-trace-replay-completeness`;
6. `pyproject.toml` and the FastAPI application both declare version
   `0.3.11`;
7. README, API, trust-boundary, workflow and replay-completeness report contain the
   matching release markers;
8. the baseline sibling HEAD and baseline tag resolve to the accepted commit,
   and its tracked regular-file inventory and bytes equal that tag exactly;
9. the protected 0.3.10 tracked-tree fingerprint is exactly 175 files and
   SHA-256
   `9c77e4a2695403b1be8c01bb9a9351aba4787e9d29813e6c78e5119f4a8337d7`.
10. current trace artifacts declare
    `foodagent-semantic-decision-trace-v1.1`, while both legacy v1 files still
    match their locked hashes.

The artifact writer also requires those immutable legacy files to be present
and byte-correct before writing current artifacts. It never reconstructs,
silently replaces or bootstraps accepted historical evidence.

These checks run before packaging and again before the verified staged ZIP
replaces any previous archive.

## Review package after each completed stage

Every completed version produces one self-contained review ZIP containing:

- exactly the safe regular files tracked by release `HEAD`, using committed
  Git blob bytes (ignored and other untracked files are not payloads);
- all tests;
- relevant documentation;
- committed deterministic offline artifacts;
- a human-readable review summary;
- a unified diff from the previous protected baseline;
- a sanitized `GIT-STATE.txt` with commit/tree, bounded commit subject,
  project-scoped author/committer names, branch, tags and clean/dirty state,
  but without email, raw tag message, remote URLs or changed-file paths;
- `REVIEW-MANIFEST.md` with size and SHA-256 for every other payload.

The package excludes:

- `.git`, `.venv`, Python/test/build caches and prior ZIP files;
- runtime job, plan or diagnostic data;
- cookies, browser storage, tokens, headers and CDP/session data;
- runtime prompts and runtime AI/provider responses, plus stdout/stderr
  captures; source-controlled prompt templates remain included as ordinary
  tracked source;
- `.env` files, secrets, symlinks and unsafe paths.

A forbidden tracked entry aborts the build; it is never silently omitted from
an otherwise successful source snapshot.

Verification requirements:

1. deterministic build with fixed ZIP metadata;
2. CRC validation;
3. safe relative paths and regular files only;
4. manifest coverage exactly once for every other payload (the manifest
   excludes only its own recursive digest);
5. size, SHA-256 and extracted bytes match for every file;
6. full pytest and required artifact checks from a fresh extraction.

The ZIP is placed beside the versioned project and is not committed into Git.

## Handoff to an independent reviewer

Normally send only:

1. the latest `*-review.zip`;
2. its byte size and SHA-256;
3. the protected baseline tag and current release commit/tag;
4. the narrow question for the next stage.

Because the package contains the full clean source and baseline diff, a
reviewer can independently choose a full review or a change-only review.
