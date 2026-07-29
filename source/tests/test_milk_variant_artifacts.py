from __future__ import annotations

import json
import socket
import subprocess

from foodagent_local_backend.milk_variant_artifacts import (
    ARTIFACT_NAMES,
    build_artifacts,
)
from foodagent_local_backend.plan_contract import validate_pwa_plan_v11


def test_all_required_artifacts_are_built() -> None:
    assert tuple(build_artifacts()) == ARTIFACT_NAMES


def test_generic_artifact_contains_all_candidates_and_signals() -> None:
    artifact = build_artifacts()[ARTIFACT_NAMES[0]]
    recommendation = artifact["recommendation"]

    assert len(recommendation["evaluatedCandidates"]) == 6
    assert (
        recommendation["recommended"]["offerId"] == "1000000001"
    )
    ultra = next(
        item
        for item in recommendation[
            "economicallyUsefulSubstitutions"
        ]
        if item["offerId"] == "1000000002"
    )
    assert ultra["consentRequired"] is False
    assert ultra["referenceQuantityCostDeltaRub"] == -22.24
    assert all(
        "candidateSignals" in item
        for item in recommendation["evaluatedCandidates"]
    )


def test_source_order_diff_proves_invariance() -> None:
    diff = build_artifacts()[ARTIFACT_NAMES[2]]

    assert diff["directSourceOrder"] == list(
        reversed(diff["reverseSourceOrder"])
    )
    assert diff["checks"] == {
        "recommendedOfferIdEqual": True,
        "substitutionOfferIdsAndMoneyEqual": True,
        "sourceOrderUsedForDecision": False,
        "stableTieBreaker": "offerId",
    }


def test_pwa_plan_contract_remains_v11() -> None:
    plan = build_artifacts()[ARTIFACT_NAMES[3]]

    assert validate_pwa_plan_v11(plan) is plan
    assert plan["schemaVersion"] == "foodagent-pwa-basket-plan-v1.1"
    assert plan["summary"]["selectedLineCount"] == 1
    assert plan["items"][0]["offerId"] == "1000000001"
    external_ultra = next(
        item
        for item in plan["items"][0][
            "economicallyUsefulSubstitutions"
        ]
        if item["offerId"] == "1000000002"
    )
    assert external_ultra["consentRequired"] is False
    assert external_ultra["materialDifferences"] == []
    assert any(
        "Способ обработки другой" in warning
        for warning in external_ultra["consumerWarnings"]
    )


def test_artifact_build_is_reproducible() -> None:
    first = json.dumps(
        build_artifacts(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    second = json.dumps(
        build_artifacts(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )

    assert first == second


def test_artifact_build_cannot_use_network_or_ai(monkeypatch) -> None:
    def forbidden(*_args, **_kwargs):
        raise AssertionError("offline artifact build attempted external I/O")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)

    assert build_artifacts()[ARTIFACT_NAMES[0]]["fixtureProvenance"][
        "networkCalls"
    ] == 0
