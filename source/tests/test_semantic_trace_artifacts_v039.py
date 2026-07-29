from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import socket
import subprocess

import pytest

from foodagent_local_backend import semantic_replay
from foodagent_local_backend.semantic_trace_artifacts import (
    ARTIFACT_NAMES,
    LEGACY_ARTIFACT_SHA256,
    build_artifacts,
    check_artifacts,
    render_artifacts,
    write_artifacts,
)
from kuper_browser_catalog.basket_pipeline import _matcher_run_payload
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.offline_variant_fixtures import (
    MILK_FIXTURE,
    RETAILER_NAME,
    RETAILER_SLUG,
    SyntheticSemanticDecisionProvider,
    SyntheticVariantFixture,
    SyntheticVariantItem,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.semantic_trace import (
    SEMANTIC_TRACE_SCHEMA_VERSION,
    SemanticDecisionTrace,
    TraceValidationError,
    build_semantic_decision_trace,
    replay_semantic_decision_trace,
)


ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / "artifacts"


def _milk_trace(*, reverse: bool = False):
    offers = MILK_FIXTURE.normalized_offers(reverse=reverse)
    provider = SyntheticSemanticDecisionProvider(MILK_FIXTURE)
    matcher_run = NeuralCandidateMatcher(provider).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=MILK_FIXTURE.matcher_candidates(reverse=reverse),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    before = recommendation.to_dict()
    trace = build_semantic_decision_trace(
        trace_id="trace-milk-order-v039",
        fixture_id="milk-order-v039",
        line_id="line-milk-v039",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )
    assert recommendation.to_dict() == before
    return trace, recommendation


def test_all_stage2a_artifacts_are_built_and_byte_reproducible() -> None:
    assert tuple(build_artifacts()) == ARTIFACT_NAMES
    assert render_artifacts() == render_artifacts()
    assert check_artifacts(ARTIFACT_DIR) == ()
    for name, payload in render_artifacts().items():
        assert (ARTIFACT_DIR / name).read_bytes() == payload


def test_legacy_v1_artifacts_remain_byte_identical_and_checked(
    tmp_path: Path,
) -> None:
    for name, expected_sha256 in LEGACY_ARTIFACT_SHA256.items():
        payload = (ARTIFACT_DIR / name).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == expected_sha256
        (tmp_path / name).write_bytes(payload)
    for name, payload in render_artifacts().items():
        (tmp_path / name).write_bytes(payload)

    assert check_artifacts(tmp_path) == ()

    legacy_name = next(iter(LEGACY_ARTIFACT_SHA256))
    (tmp_path / legacy_name).write_bytes(b"tampered\n")
    assert check_artifacts(tmp_path) == (legacy_name,)


def test_artifact_writer_requires_locked_legacy_evidence(
    tmp_path: Path,
) -> None:
    with pytest.raises(RuntimeError, match="Immutable legacy"):
        write_artifacts(tmp_path)

    assert not any(
        (tmp_path / name).exists()
        for name in ARTIFACT_NAMES
    )


def test_realistic_trace_is_fail_closed_and_provider_status_is_observational() -> None:
    trace = SemanticDecisionTrace.from_dict(
        build_artifacts()["semantic-decision-trace-v1.1.json"]
    )
    replay = replay_semantic_decision_trace(trace)

    assert trace.provider_decision.status.value == "resolved"
    assert trace.variant_status.value == "no_suitable_group"
    assert trace.meaning_observations[0].variant_code == "unknown"
    assert (
        trace.meaning_observations[0].critical_meaning_status.value
        == "unresolved_critical"
    )
    assert trace.semantic_eligible_offer_ids == ()
    assert trace.ranking_pools == ()
    assert replay.winner_offer_id is None
    assert replay.unresolved_reason == "critical_variant_meaning_unresolved"


def test_trace_builder_is_behavior_neutral_and_order_invariant() -> None:
    direct, direct_recommendation = _milk_trace()
    reverse, reverse_recommendation = _milk_trace(reverse=True)

    assert direct.to_canonical_json_bytes() == (
        reverse.to_canonical_json_bytes()
    )
    assert direct_recommendation.recommended is not None
    assert reverse_recommendation.recommended is not None
    assert direct_recommendation.recommended.offer_id == (
        reverse_recommendation.recommended.offer_id
    )
    assert direct.winner_offer_id == direct_recommendation.recommended.offer_id
    assert direct.runtime_counters.provider_call_count == 1


def test_trace_fallback_pool_matches_production_classification_boundary() -> None:
    fixture = SyntheticVariantFixture(
        key="trace-fallback-classification-boundary",
        original_query="молоко 2,5%",
        product_type="молоко",
        explicit_attributes=("2,5%",),
        items=(
            SyntheticVariantItem(
                offer_id="exact-expensive",
                name="Молоко пастеризованное 2,5% упаковка",
                volume="упаковка",
                price="60",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=90,
                matched_attributes=("молоко",),
            ),
            SyntheticVariantItem(
                offer_id="irrelevant-cheap",
                name="Молоко пастеризованное 2,5% упаковка",
                volume="упаковка",
                price="1",
                classification=CandidateClassification.IRRELEVANT,
                semantic_score=1,
                matched_attributes=(),
            ),
        ),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Synthetic same group",
                    "memberOfferIds": [
                        "exact-expensive",
                        "irrelevant-cheap",
                    ],
                    "differences": [],
                }
            ],
            "selectedOfferId": "exact-expensive",
            "status": "resolved",
            "confidence": 0.9,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    offers = fixture.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(fixture)
    ).analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )

    assert recommendation.recommended is not None
    assert recommendation.recommended.offer_id == "exact-expensive"
    trace = build_semantic_decision_trace(
        trace_id="trace-fallback-classification-v039",
        fixture_id="trace-fallback-classification-v039",
        line_id="line-fallback-v039",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert trace.winner_offer_id == "exact-expensive"
    assert tuple(
        entry.offer_id for entry in trace.ranking_pools[0].entries
    ) == ("exact-expensive",)


def test_known_pickled_only_household_default_gap_is_observed_not_fixed() -> None:
    fixture = SyntheticVariantFixture(
        key="known-pickled-only-gap",
        original_query="огурцы",
        product_type="огурцы",
        explicit_attributes=(),
        items=(
            SyntheticVariantItem(
                offer_id="pickled-only",
                name="Огурцы маринованные 680 г",
                volume="680 г",
                price="149",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=98,
                matched_attributes=("огурцы",),
            ),
        ),
        variant_proposal={
            "productFamily": "огурцы",
            "groups": [
                {
                    "label": "Synthetic pickled group",
                    "memberOfferIds": ["pickled-only"],
                    "differences": [],
                }
            ],
            "selectedOfferId": "pickled-only",
            "status": "resolved",
            "confidence": 0.98,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    provider = SyntheticSemanticDecisionProvider(fixture)
    run = NeuralCandidateMatcher(provider).analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    offers = fixture.normalized_offers()
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-known-pickled-gap",
        fixture_id="known-pickled-gap",
        line_id="line-pickled-gap",
        normalized_products=offers,
        matcher_run=run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert recommendation.recommended is not None
    assert recommendation.recommended.offer_id == "pickled-only"
    assert trace.meaning_observations[0].variant_code == "pickled"
    assert trace.variant_status.value == "resolved"
    assert trace.winner_offer_id == "pickled-only"


def test_trace_schema_is_strict_for_every_payload_object() -> None:
    schema = build_artifacts()[
        "semantic-decision-trace-v1.1.schema.json"
    ]
    assert schema["$id"] == SEMANTIC_TRACE_SCHEMA_VERSION

    def visit(value: object) -> None:
        if isinstance(value, dict):
            if value.get("type") == "object":
                assert value["additionalProperties"] is False
                assert set(value["required"]) == set(value["properties"])
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(schema)


def test_artifacts_exclude_raw_query_provider_prose_and_unapproved_values() -> None:
    encoded = b"".join(render_artifacts().values())
    for forbidden in (
        b"selectedOfferId",
        b"shortReason",
        b"clarificationQuestion",
        b"PROVIDER_PRIVATE_SENTINEL",
        b"synthetic-value-not-exported",
        "огурцы".encode(),
    ):
        assert forbidden not in encoded
    discovery = build_artifacts()["structured-field-discovery-v1.json"]
    assert all(
        item["approvalStatus"] == "unreviewed"
        for item in discovery["fields"]
    )
    assert discovery["productCount"] == 2


def test_artifact_builder_cannot_use_network_or_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def blocked(*_args, **_kwargs):
        raise AssertionError("external activity attempted")

    monkeypatch.setattr(socket, "socket", blocked)
    monkeypatch.setattr(subprocess, "run", blocked)

    artifacts = build_artifacts()
    assert artifacts["semantic-decision-trace-v1.1.json"][
        "winnerOfferId"
    ] is None


def test_replay_cli_emits_only_safe_offline_projection(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    trace_path = tmp_path / "trace.json"
    trace_path.write_bytes(
        render_artifacts()["semantic-decision-trace-v1.1.json"]
    )

    semantic_replay.main([str(trace_path)])

    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "replayed"
    assert output["result"]["winnerOfferId"] is None
    assert all(value == 0 for value in output["externalActivity"].values())


def test_replay_cli_rejects_extra_provider_field_without_echo(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sentinel = "PROVIDER_PRIVATE_SENTINEL"
    payload = build_artifacts()["semantic-decision-trace-v1.1.json"]
    payload["providerDecision"]["providerText"] = sentinel
    path = tmp_path / "invalid.json"
    path.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as raised:
        semantic_replay.main([str(path)])

    assert raised.value.code == 2
    output = capsys.readouterr().out
    assert "extra_fields_invalid" in output
    assert sentinel not in output


def test_trace_from_dict_rejects_price_tampering_that_changes_recorded_winner() -> None:
    trace, _ = _milk_trace()
    payload = trace.to_dict()
    primary = next(
        pool for pool in payload["rankingPools"] if pool["stage"] == "primary"
    )
    primary["entries"] = list(reversed(primary["entries"]))

    # Canonical replay sorts by the recorded numeric key, not source order.
    parsed = SemanticDecisionTrace.from_dict(payload)
    assert parsed.winner_offer_id == trace.winner_offer_id

    tampered = trace.to_dict()
    tampered["winnerOfferId"] = "2103"
    with pytest.raises(TraceValidationError) as caught:
        SemanticDecisionTrace.from_dict(tampered)
    assert caught.value.issue_codes == ("ranking_winner_pool_invalid",)
