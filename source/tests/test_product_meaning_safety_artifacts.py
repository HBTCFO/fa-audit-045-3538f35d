from __future__ import annotations

import json

from foodagent_local_backend.product_meaning_safety_artifacts import (
    ARTIFACT_PATH,
    check_artifact,
    render_artifact,
)


def test_product_meaning_safety_artifact_is_byte_reproducible() -> None:
    assert render_artifact() == render_artifact()
    assert check_artifact()


def test_product_meaning_safety_artifact_contains_only_safe_projection() -> None:
    payload = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))

    assert payload["fixedResult"]["winnerOfferId"] is None
    assert payload["fixedResult"]["selectedOfferIds"] == []
    assert payload["fixedResult"]["reasonCodes"] == [
        "critical_variant_meaning_unresolved"
    ]
    assert payload["invariants"]["fixtureCount"] == 1
    assert payload["invariants"]["wrongMeaningWinnerCount"] == 0
    assert payload["provenance"] == {
        "kind": "synthetic_offline_regression",
        "catalogCalls": 0,
        "providerCalls": 0,
        "networkCalls": 0,
        "cdpCalls": 0,
        "chromeCalls": 0,
        "liveJobs": 0,
    }
    serialized = ARTIFACT_PATH.read_text(encoding="utf-8").casefold()
    for forbidden in (
        "prompt",
        "cookie",
        "authorization",
        "browser storage",
        "raw provider",
        "websocket",
    ):
        assert forbidden not in serialized
