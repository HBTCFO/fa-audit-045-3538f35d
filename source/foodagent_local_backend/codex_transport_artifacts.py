from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.codex_transport_schema import (
    CODEX_TRANSPORT_ALLOWED_KEYWORDS,
    CODEX_TRANSPORT_SCHEMA_VERSION,
    codex_transport_combined_matcher_schema,
    validate_codex_transport_schema,
)
from kuper_browser_catalog.matcher_errors import (
    CodexTransportSchemaError,
    MatcherValidationError,
)
from kuper_browser_catalog.matcher_models import MatcherCandidate
from kuper_browser_catalog.matcher_schemas import combined_matcher_schema
from kuper_browser_catalog.models import NormalizedUnit


ARTIFACT_NAME = "codex-transport-schema-validation-v1.json"
QUERY = "молоко 2,5%"
SENTINEL = "SYNTHETIC_PROVIDER_PROSE_SENTINEL"
FORBIDDEN_KEYWORDS = frozenset(
    {
        "allOf",
        "oneOf",
        "not",
        "if",
        "then",
        "else",
        "dependentRequired",
        "dependentSchemas",
        "patternProperties",
        "minLength",
        "maxLength",
        "pattern",
        "minimum",
        "maximum",
        "multipleOf",
        "minItems",
        "maxItems",
        "uniqueItems",
    }
)


def _canonical(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _candidate(offer_id: str, name: str) -> MatcherCandidate:
    return MatcherCandidate(
        offer_id=offer_id,
        name=name,
        volume_raw="930 мл",
        volume_from_name_raw="930 мл",
        brand_candidate=None,
        candidate_signals=CandidateSignalExtractor().extract(name),
        normalized_quantity=Decimal("0.93"),
        normalized_unit=NormalizedUnit.LITER,
    )


def _candidates() -> tuple[MatcherCandidate, ...]:
    return (
        _candidate(
            "synthetic-offer-1",
            "Молоко пастеризованное 2,5% 930 мл",
        ),
        _candidate(
            "synthetic-offer-2",
            "Кефир 2,5% 930 мл",
        ),
    )


def _payload() -> dict[str, Any]:
    return {
        "shoppingIntent": {
            "originalQuery": QUERY,
            "productType": SENTINEL,
            "explicitAttributes": [SENTINEL],
            "preferences": [],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.99,
            "clarificationNeeded": False,
            "clarificationQuestion": None,
        },
        "matches": [
            {
                "offerId": "synthetic-offer-1",
                "classification": "exact_match",
                "semanticScore": 99,
                "confidence": 0.99,
                "materialDifferences": [SENTINEL],
                "consumerWarnings": [SENTINEL],
                "matchedAttributes": [SENTINEL],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": SENTINEL,
            },
            {
                "offerId": "synthetic-offer-2",
                "classification": "irrelevant",
                "semanticScore": 1,
                "confidence": 0.99,
                "materialDifferences": [],
                "consumerWarnings": [],
                "matchedAttributes": [],
                "differingAttributes": [SENTINEL],
                "substitutionChanges": [],
                "shortReason": SENTINEL,
            },
        ],
        "variantProposal": {
            "productFamily": SENTINEL,
            "groups": [
                {
                    "label": SENTINEL,
                    "memberOfferIds": ["synthetic-offer-1"],
                    "differences": [],
                },
                {
                    "label": SENTINEL,
                    "memberOfferIds": ["synthetic-offer-2"],
                    "differences": [],
                },
            ],
            "selectedOfferId": "synthetic-offer-2",
            "status": "resolved",
            "confidence": 0.99,
            "reasonCodes": ["synthetic_provider_prose"],
            "clarification": None,
        },
    }


class _Provider:
    name = "synthetic_transport_provider"
    version = "test-v1"

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = copy.deepcopy(dict(payload))
        self.call_count = 0
        self.schema: Mapping[str, Any] | None = None
        self.prompt: str | None = None

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        self.call_count += 1
        self.prompt = prompt
        self.schema = copy.deepcopy(output_schema)
        return _canonical(self.payload)


def _all_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, Mapping):
        for key, nested in value.items():
            keys.add(str(key))
            keys.update(_all_keys(nested))
    elif isinstance(value, list):
        for nested in value:
            keys.update(_all_keys(nested))
    return keys


def _required_paths(schema: Mapping[str, Any]) -> dict[str, list[str]]:
    intent = schema["properties"]["shoppingIntent"]
    match = schema["properties"]["matches"]["items"]
    proposal = schema["properties"]["variantProposal"]
    group = proposal["properties"]["groups"]["items"]
    difference = group["properties"]["differences"]["items"]
    clarification = proposal["properties"]["clarification"]["anyOf"][0]
    option = clarification["properties"]["options"]["items"]
    return {
        "root": sorted(schema["required"]),
        "shoppingIntent": sorted(intent["required"]),
        "match": sorted(match["required"]),
        "variantProposal": sorted(proposal["required"]),
        "group": sorted(group["required"]),
        "difference": sorted(difference["required"]),
        "clarification": sorted(clarification["required"]),
        "option": sorted(option["required"]),
    }


def build_artifact() -> dict[str, Any]:
    candidates = _candidates()
    full = combined_matcher_schema(QUERY, candidates)
    transport = codex_transport_combined_matcher_schema(
        QUERY,
        candidates,
    )
    full_rejected = False
    rejected_keyword = None
    try:
        validate_codex_transport_schema(full)
    except CodexTransportSchemaError as exc:
        full_rejected = True
        rejected_keyword = exc.keyword
    validate_codex_transport_schema(transport)

    provider = _Provider(_payload())
    run = NeuralCandidateMatcher(provider).analyze(
        original_query=QUERY,
        candidates=candidates,
    )
    safe_projection = _canonical(
        {
            "shoppingIntent": run.shopping_intent.to_dict(),
            "matches": [match.to_dict() for match in run.matches],
            "variantProposal": run.variant_proposal.to_dict(),
        }
    )

    invalid = _payload()
    invalid["matches"][0]["offerId"] = "invented-offer"
    invalid_blocked = False
    try:
        NeuralCandidateMatcher(_Provider(invalid)).analyze(
            original_query=QUERY,
            candidates=candidates,
        )
    except MatcherValidationError:
        invalid_blocked = True

    reverse_provider = _Provider(_payload())
    NeuralCandidateMatcher(reverse_provider).analyze(
        original_query=QUERY,
        candidates=tuple(reversed(candidates)),
    )
    assert provider.prompt is not None
    assert provider.schema is not None
    assert reverse_provider.prompt is not None
    assert reverse_provider.schema is not None

    full_keys = _all_keys(full)
    transport_keys = _all_keys(transport)
    return {
        "artifactSchema": (
            "foodagent-codex-transport-schema-validation-v1"
        ),
        "backendVersion": "0.3.6",
        "transportSchemaVersion": CODEX_TRANSPORT_SCHEMA_VERSION,
        "provenance": {
            "kind": "synthetic_offline_regression",
            "networkCalls": 0,
            "kuperCalls": 0,
            "catalogCalls": 0,
            "cdpCalls": 0,
            "chromeCalls": 0,
            "realProviderCalls": 0,
            "liveJobs": 0,
        },
        "fullInternalSchema": {
            "rejectedByTransportValidator": full_rejected,
            "firstRejectedKeyword": rejected_keyword,
            "businessConstraintKeywords": sorted(
                full_keys & FORBIDDEN_KEYWORDS
            ),
        },
        "transportSchema": {
            "validated": True,
            "usedKeywords": sorted(
                transport_keys & CODEX_TRANSPORT_ALLOWED_KEYWORDS
            ),
            "forbiddenKeywordsPresent": sorted(
                transport_keys & FORBIDDEN_KEYWORDS
            ),
            "requiredFieldsEqualFullSchema": (
                _required_paths(full) == _required_paths(transport)
            ),
            "requiredFields": _required_paths(transport),
            "sourceOrderInvariant": (
                provider.prompt == reverse_provider.prompt
                and _canonical(provider.schema)
                == _canonical(reverse_provider.schema)
            ),
        },
        "applicationValidation": {
            "validSyntheticJsonCreatedMatcherRun": (
                len(run.matches) == len(candidates)
            ),
            "returnedOfferIds": [
                match.offer_id for match in run.matches
            ],
            "invalidSyntheticJsonBlocked": invalid_blocked,
            "providerFreeTextDiscarded": SENTINEL not in safe_projection,
            "candidateSignalsRemainApplicationOwned": all(
                match.candidate_signals
                == candidates[index].candidate_signals
                for index, match in enumerate(run.matches)
            ),
        },
        "trustBoundary": {
            "scoresAndConfidenceValidatedByApplication": True,
            "offerIdBijectionValidatedByApplication": True,
            "variantClarificationRulesValidatedByApplication": True,
            "providerSelectedOfferIdIsDiagnosticOnly": True,
            "consentEligibilityAndSafetyRemainApplicationOwned": True,
            "externalPlanContract": "foodagent-pwa-basket-plan-v1.1",
        },
    }


def _write_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = _canonical(payload) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--write",
        action="store_true",
        help="write the deterministic artifact",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare the existing artifact byte-for-byte",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    path = root / "artifacts" / ARTIFACT_NAME
    rendered = _canonical(build_artifact()) + "\n"
    if args.write:
        _write_atomic(path, json.loads(rendered))
    if args.check:
        if not path.is_file() or path.read_text(encoding="utf-8") != rendered:
            raise SystemExit("artifact is missing or not reproducible")
    if not args.write and not args.check:
        print(rendered, end="")


if __name__ == "__main__":
    main()
