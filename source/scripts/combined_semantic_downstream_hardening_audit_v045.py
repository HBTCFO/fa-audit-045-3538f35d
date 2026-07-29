#!/usr/bin/env python3
"""Generate deterministic offline evidence for combined release 0.4.5."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / "artifacts" / "review"
TEST_FILE = ROOT / "tests" / (
    "test_combined_semantic_downstream_hardening_v045.py"
)
ARTIFACT_NAMES = (
    "combined-hardening-regressions-v045.json",
    "combined-hardening-boundary-matrix-v045.json",
    "combined-hardening-invariants-v045.json",
)
EXPECTED_TEST_COUNT = 75

FINDINGS = (
    (
        "M-01",
        "Compositional negation and exclusion scopes remain negative.",
        16,
    ),
    (
        "M-02",
        "Processed cucumber intents remain exact and purpose-only wording "
        "fails closed.",
        6,
    ),
    (
        "M-03",
        "A typed clarification answer continues the original ambiguity.",
        1,
    ),
    (
        "M-04",
        "A processing marker cannot hide an unknown second product.",
        36,
    ),
    (
        "M-05",
        "Basket selection replays authoritative primary authorization.",
        5,
    ),
    (
        "M-06",
        "Unavailable substitutions are not authorized downstream.",
        1,
    ),
    (
        "M-07",
        "Basket line text is bound to the recommendation intent.",
        3,
    ),
    (
        "M-08",
        "Full identity names have a bounded deterministic PWA projection.",
        7,
    ),
)


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _run_pytest(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        (
            sys.executable,
            "-m",
            "pytest",
            *arguments,
        ),
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )


def _validated_test_count() -> int:
    collected = _run_pytest(
        "--collect-only",
        "-q",
        str(TEST_FILE.relative_to(ROOT)),
    )
    if collected.returncode != 0:
        raise RuntimeError("combined audit test collection failed")
    match = re.search(
        r"(?:^|:\s)(\d+)(?:\s+tests?\s+collected)?$",
        collected.stdout.strip(),
    )
    if match is None:
        raise RuntimeError("combined audit test count missing")
    count = int(match.group(1))
    if count != EXPECTED_TEST_COUNT:
        raise RuntimeError("combined audit test count changed")

    executed = _run_pytest(
        "-q",
        str(TEST_FILE.relative_to(ROOT)),
    )
    if executed.returncode != 0:
        raise RuntimeError("combined audit regression failed")
    return count


def build_artifacts() -> dict[str, Any]:
    test_count = _validated_test_count()
    test_sha256 = _sha256(TEST_FILE.read_bytes())
    common = {
        "release": "0.4.5",
        "testFile": str(TEST_FILE.relative_to(ROOT)),
        "testFileSha256": test_sha256,
        "collected": test_count,
        "passed": test_count,
        "failed": 0,
        "externalActivity": {
            "catalogCalls": 0,
            "cdpCalls": 0,
            "chromeCalls": 0,
            "networkCalls": 0,
            "aiCalls": 0,
            "liveCalls": 0,
            "cartCalls": 0,
            "checkoutCalls": 0,
        },
    }
    regressions = {
        "schemaVersion": "combined-hardening-regressions-v045",
        **common,
        "findings": [
            {
                "id": finding_id,
                "summary": summary,
                "caseCount": case_count,
                "result": "PASS",
            }
            for finding_id, summary, case_count in FINDINGS
        ],
    }
    matrix = {
        "schemaVersion": "combined-hardening-boundary-matrix-v045",
        **common,
        "dimensions": {
            "polarity": [
                "required",
                "excluded",
                "ambiguous",
                "unresolved",
            ],
            "processingState": [
                "fresh",
                "pickled",
                "salted",
                "lightly_salted",
                "fermented",
                "canned",
                "barrel",
                "brined",
                "other_processed",
                "unknown",
            ],
            "baseProductRole": [
                "standalone_cucumber",
                "composite_or_dish",
                "other_product",
                "unknown",
            ],
            "primaryAuthorization": [
                "direct_primary",
                "quantity_fallback",
                "typed_acceptable_fallback",
                "generic_milk_fallback",
                "forged_rejected",
            ],
            "downstreamStage": [
                "engine",
                "basket",
                "substitution",
                "pwa_v1_1",
            ],
            "displayIdentityLength": [320, 321, 500, 999, 1000],
        },
        "normalUserPathMediumFindingsRemaining": 0,
        "result": "PASS",
    }
    invariants = {
        "schemaVersion": "combined-hardening-invariants-v045",
        **common,
        "invariants": [
            {
                "id": "excluded-never-positive",
                "result": "PASS",
            },
            {
                "id": "processed-intent-exact",
                "result": "PASS",
            },
            {
                "id": "typed-clarification-continues",
                "result": "PASS",
            },
            {
                "id": "base-role-independent-from-processing",
                "result": "PASS",
            },
            {
                "id": "primary-authorized-and-available",
                "result": "PASS",
            },
            {
                "id": "substitution-authorized-and-available",
                "result": "PASS",
            },
            {
                "id": "line-bound-to-intent",
                "result": "PASS",
            },
            {
                "id": "full-identity-bounded-display",
                "result": "PASS",
            },
            {
                "id": "positive-only-provider-membership-preserved",
                "result": "PASS",
            },
            {
                "id": "request-budget-and-retries-unchanged",
                "result": "PASS",
            },
        ],
        "result": "PASS",
    }
    return {
        ARTIFACT_NAMES[0]: regressions,
        ARTIFACT_NAMES[1]: matrix,
        ARTIFACT_NAMES[2]: invariants,
    }


def render_artifacts() -> dict[str, bytes]:
    return {
        name: _canonical(payload)
        for name, payload in build_artifacts().items()
    }


def write_artifacts() -> None:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    for name, payload in render_artifacts().items():
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{name}.",
            suffix=".tmp",
            dir=ARTIFACT_DIR,
        )
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, ARTIFACT_DIR / name)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


def check_artifacts() -> tuple[str, ...]:
    expected = render_artifacts()
    return tuple(
        name
        for name, payload in expected.items()
        if (
            not (ARTIFACT_DIR / name).is_file()
            or (ARTIFACT_DIR / name).read_bytes() != payload
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    arguments = parser.parse_args()
    if arguments.write:
        write_artifacts()
        for name in ARTIFACT_NAMES:
            print(f"wrote=artifacts/review/{name}")
        return 0
    mismatches = check_artifacts()
    if mismatches:
        for name in mismatches:
            print(f"mismatch=artifacts/review/{name}")
        return 1
    print(f"combined_release=0.4.5 tests={EXPECTED_TEST_COUNT} status=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
