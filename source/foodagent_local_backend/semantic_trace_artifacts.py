"""Build deterministic, cleaned Stage 2A semantic observability artifacts."""

from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

from kuper_browser_catalog.basket_pipeline import _matcher_run_payload
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_variant_fixtures import (
    RETAILER_NAME,
    RETAILER_SLUG,
    STORE_ID,
    SyntheticCatalogClient,
    SyntheticSemanticDecisionProvider,
    SyntheticVariantFixture,
    SyntheticVariantItem,
)
from kuper_browser_catalog.semantic_trace import (
    build_semantic_decision_trace,
    canonical_trace_bytes,
    replay_semantic_decision_trace,
    semantic_trace_schema,
)
from kuper_browser_catalog.structured_field_discovery import (
    build_structured_field_discovery,
)


ARTIFACT_NAMES = (
    "semantic-decision-trace-v1.1.json",
    "semantic-decision-trace-v1.1.schema.json",
    "structured-field-discovery-v1.json",
)

LEGACY_ARTIFACT_SHA256 = {
    "semantic-decision-trace-v1.json": (
        "50a32772370d5531467ba7b0e476d99014b8aa5b102d2f2a9a59a6ca29d799c4"
    ),
    "semantic-decision-trace-v1.schema.json": (
        "60b1be07391d80c504ef121cb1e1898d7c307f95977302a5ffc902fbea35f1a1"
    ),
}

_REALISTIC_CUCUMBER = SyntheticVariantFixture(
    key="realistic-cucumber-title",
    original_query="огурцы",
    product_type="огурцы",
    explicit_attributes=(),
    items=(
        SyntheticVariantItem(
            offer_id="1000143746",
            name="Огурцы короткоплодные пупырчатые",
            volume="500 г",
            price="53",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=99,
            matched_attributes=("огурцы",),
        ),
    ),
    variant_proposal={
        "productFamily": "огурцы",
        "groups": [
            {
                "label": "Synthetic provider group",
                "memberOfferIds": ["1000143746"],
                "differences": [],
            }
        ],
        "selectedOfferId": "1000143746",
        "status": "resolved",
        "confidence": 0.98,
        "reasonCodes": ["synthetic_provider_resolved"],
        "clarification": None,
    },
)


def _canonical(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _trace_artifact() -> dict[str, Any]:
    catalog = SyntheticCatalogClient(_REALISTIC_CUCUMBER)
    search = catalog.search(
        store_id=STORE_ID,
        query=_REALISTIC_CUCUMBER.original_query,
        page=1,
        per_page=24,
    )
    provider = SyntheticSemanticDecisionProvider(_REALISTIC_CUCUMBER)
    matcher_run = NeuralCandidateMatcher(provider).analyze(
        original_query=_REALISTIC_CUCUMBER.original_query,
        candidates=tuple(
            _REALISTIC_CUCUMBER.matcher_candidates()
        ),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=search.offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-realistic-cucumber-v039",
        fixture_id="realistic-cucumber-title-v039",
        line_id="line-cucumber-v039",
        normalized_products=search.offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=catalog.call_count,
    )
    replay = replay_semantic_decision_trace(trace)
    if (
        replay.winner_offer_id is not None
        or replay.semantic_eligible_offer_ids
        or replay.unresolved_reason
        != "critical_variant_meaning_unresolved"
    ):
        raise RuntimeError("semantic trace fixture did not remain fail-closed")
    return trace.to_dict()


def _field_discovery_artifact() -> dict[str, Any]:
    return build_structured_field_discovery(
        fixture_id="synthetic-structured-shapes-v039",
        products=(
            {
                "category": "synthetic-value-not-exported",
                "category_path": [
                    "synthetic-value-not-exported",
                    "synthetic-value-not-exported",
                ],
                "attributes": {
                    "preservation_state": "synthetic-value-not-exported",
                    "physical_form": "synthetic-value-not-exported",
                },
                "tags": ["synthetic-value-not-exported"],
            },
            {
                "category": None,
                "facets": {
                    "preservation_state": [
                        "synthetic-value-not-exported"
                    ],
                },
                "product_type": "synthetic-value-not-exported",
                "packaging": {"kind": "synthetic-value-not-exported"},
                "badges": [{"kind": "synthetic-value-not-exported"}],
            },
        ),
    )


def build_artifacts() -> dict[str, dict[str, Any]]:
    return {
        ARTIFACT_NAMES[0]: _trace_artifact(),
        ARTIFACT_NAMES[1]: semantic_trace_schema(),
        ARTIFACT_NAMES[2]: _field_discovery_artifact(),
    }


def render_artifacts() -> dict[str, bytes]:
    artifacts = build_artifacts()
    return {
        ARTIFACT_NAMES[0]: canonical_trace_bytes(
            artifacts[ARTIFACT_NAMES[0]]
        ),
        ARTIFACT_NAMES[1]: _canonical(artifacts[ARTIFACT_NAMES[1]]),
        ARTIFACT_NAMES[2]: _canonical(artifacts[ARTIFACT_NAMES[2]]),
    }


def write_artifacts(directory: Path) -> None:
    legacy_mismatches = tuple(
        name
        for name, expected_sha256 in LEGACY_ARTIFACT_SHA256.items()
        if not (directory / name).is_file()
        or (directory / name).is_symlink()
        or hashlib.sha256((directory / name).read_bytes()).hexdigest()
        != expected_sha256
    )
    if legacy_mismatches:
        raise RuntimeError(
            "Immutable legacy semantic trace artifacts are missing or "
            "modified; current artifacts cannot be written"
        )
    directory.mkdir(parents=True, exist_ok=True)
    for name, payload in render_artifacts().items():
        destination = directory / name
        descriptor, temporary_name = tempfile.mkstemp(
            dir=directory,
            prefix=f".{name}.",
            suffix=".tmp",
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            temporary.write_bytes(payload)
            os.replace(temporary, destination)
            destination.chmod(0o644)
        finally:
            temporary.unlink(missing_ok=True)


def check_artifacts(directory: Path) -> tuple[str, ...]:
    expected = render_artifacts()
    mismatches = [
        name
        for name, payload in expected.items()
        if not (directory / name).is_file()
        or (directory / name).read_bytes() != payload
    ]
    for name, expected_sha256 in LEGACY_ARTIFACT_SHA256.items():
        path = directory / name
        if (
            not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest()
            != expected_sha256
        ):
            mismatches.append(name)
    return tuple(mismatches)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write",
        action="store_true",
        help="atomically write the deterministic Stage 2A artifacts",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare committed artifacts byte-for-byte",
    )
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "artifacts",
    )
    args = parser.parse_args(argv)
    if args.write:
        write_artifacts(args.directory)
    if args.check:
        mismatches = check_artifacts(args.directory)
        if mismatches:
            raise SystemExit(
                "artifacts are missing or not reproducible: "
                + ", ".join(mismatches)
            )
    if not args.write and not args.check:
        print(
            json.dumps(
                build_artifacts(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )


if __name__ == "__main__":
    main()
