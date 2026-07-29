#!/usr/bin/env python3
"""Build the deterministic 0.4.5 review ZIP over protected 0.4.4."""

from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORK_ROOT = ROOT.parent
BASE_BUILDER = ROOT / "scripts" / "build_provider_category_review.py"
SPEC = importlib.util.spec_from_file_location(
    "foodagent_review_builder_base",
    BASE_BUILDER,
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("review builder cannot be loaded")
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)

review.CURRENT_VERSION = "0.4.5"
review.BASELINE_VERSION = "0.4.4"
review.BASELINE_ZIP = WORK_ROOT / "foodagent-local-backend-0.4.4-review.zip"
review.BASELINE_ZIP_SHA256 = (
    "171ef137fa4bdd32aa8d087a895b57808d8ee39cf5045ccb6f12210e204b3e04"
)
review.ARCHIVE_ROOT = "foodagent-local-backend-0.4.5-review"
review.ARCHIVE = WORK_ROOT / "foodagent-local-backend-0.4.5-review.zip"


def main() -> int:
    return review.main()


if __name__ == "__main__":
    raise SystemExit(main())
