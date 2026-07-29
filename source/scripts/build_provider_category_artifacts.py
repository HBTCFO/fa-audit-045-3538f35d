#!/usr/bin/env python3
"""Write deterministic provider-category integration artifacts."""

from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from foodagent_local_backend.provider_category_artifacts import (
    build_artifacts,
)


def main() -> int:
    artifacts = ROOT / "artifacts"
    for name, value in build_artifacts().items():
        payload = (
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        )
        (artifacts / name).write_text(payload, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
