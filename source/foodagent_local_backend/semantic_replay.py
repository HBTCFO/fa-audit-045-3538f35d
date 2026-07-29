"""Validate and replay one cleaned SemanticDecisionTrace without external I/O."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from kuper_browser_catalog.semantic_trace import (
    SemanticDecisionTrace,
    TraceValidationError,
    replay_semantic_decision_trace,
)


MAX_TRACE_BYTES = 2 * 1024 * 1024


def load_trace(path: Path) -> SemanticDecisionTrace:
    if (
        not path.is_file()
        or path.is_symlink()
        or path.stat().st_size > MAX_TRACE_BYTES
    ):
        raise TraceValidationError(("trace_file_invalid",))
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise TraceValidationError(("trace_json_invalid",)) from None
    return SemanticDecisionTrace.from_dict(raw)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args(argv)
    try:
        replay = replay_semantic_decision_trace(load_trace(args.trace))
    except TraceValidationError as error:
        print(
            json.dumps(
                {
                    "status": "rejected",
                    "issueCodes": list(error.issue_codes),
                    "issueCount": error.issue_count,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        raise SystemExit(2) from None
    print(
        json.dumps(
            {
                "status": "replayed",
                "result": replay.to_dict(),
                "externalActivity": {
                    "networkCalls": 0,
                    "catalogCalls": 0,
                    "cdpCalls": 0,
                    "chromeCalls": 0,
                    "subprocessCalls": 0,
                    "aiCalls": 0,
                },
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()
