from __future__ import annotations

import json
from pathlib import Path

from foodagent_local_backend.provider_category_artifacts import (
    build_artifacts,
    load_evidence,
)
from kuper_browser_catalog.provider_category_trace import (
    replay_provider_category_decision_trace,
)


def test_checked_artifacts_match_deterministic_builder() -> None:
    root = Path(__file__).resolve().parents[1]
    built = build_artifacts()

    for name, expected in built.items():
        actual = json.loads(
            (root / "artifacts" / name).read_text(encoding="utf-8")
        )
        assert actual == expected


def test_checked_trace_replays() -> None:
    trace = build_artifacts()[
        "provider-category-decision-trace-v1.1.json"
    ]

    replay = replay_provider_category_decision_trace(
        trace,
        evidence=load_evidence(),
    )

    assert replay.selected_offer_ids == (
        "1000143746",
        "1000227406",
    )
