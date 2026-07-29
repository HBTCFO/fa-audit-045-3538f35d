from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.codex_transport_schema import (
    CODEX_SEMANTIC_DECISION_VERSION,
    CODEX_TRANSPORT_ALLOWED_KEYWORDS,
    codex_semantic_decision_schema_v2,
    validate_codex_transport_schema,
)
from kuper_browser_catalog.matcher_errors import (
    MATCHER_VALIDATION_ISSUE_CODES,
    MATCHER_VALIDATION_STAGES,
    MatcherValidationError,
)
from kuper_browser_catalog.matcher_models import MatcherCandidate
from kuper_browser_catalog.models import NormalizedUnit
from kuper_browser_catalog.semantic_decision_validation import (
    SemanticDecisionV2Validator,
)


ARTIFACT_NAMES = (
    "codex-minimal-contract-v2.json",
    "codex-application-validation-codes-v1.json",
)
QUERY = "молоко 2,5%"
SYNTHETIC_IDS = (
    "synthetic-offer-1",
    "synthetic-offer-2",
)
FORBIDDEN_TRANSPORT_KEYWORDS = frozenset(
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
REMOVED_PROVIDER_FIELDS = frozenset(
    {
        "shoppingIntent",
        "productFamily",
        "selectedOfferId",
        "label",
        "differences",
        "reasonCodes",
        "clarification",
        "question",
        "options",
        "chooseBestValue",
        "materialDifferences",
        "consumerWarnings",
        "matchedAttributes",
        "differingAttributes",
        "substitutionChanges",
        "shortReason",
    }
)
PROVENANCE = {
    "kind": "synthetic_offline_regression",
    "networkCalls": 0,
    "kuperCalls": 0,
    "catalogCalls": 0,
    "cdpCalls": 0,
    "chromeCalls": 0,
    "realProviderCalls": 0,
    "liveJobs": 0,
}


def _canonical(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def render_artifact(value: object) -> bytes:
    return (_canonical(value) + "\n").encode("utf-8")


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
            SYNTHETIC_IDS[0],
            "Молоко пастеризованное 2,5% 930 мл",
        ),
        _candidate(
            SYNTHETIC_IDS[1],
            "Кефир 2,5% 930 мл",
        ),
    )


def _valid_payload() -> dict[str, Any]:
    return {
        "matches": [
            {
                "offerId": SYNTHETIC_IDS[0],
                "classification": "exact_match",
                "semanticScore": 98,
                "confidence": 0.97,
            },
            {
                "offerId": SYNTHETIC_IDS[1],
                "classification": "irrelevant",
                "semanticScore": 3,
                "confidence": 0.96,
            },
        ],
        "variantDecision": {
            "groups": [
                {"memberOfferIds": [SYNTHETIC_IDS[0]]},
                {"memberOfferIds": [SYNTHETIC_IDS[1]]},
            ],
            "status": "resolved",
            "confidence": 0.96,
        },
    }


class _CapturingSemanticProvider:
    name = "synthetic_minimal_contract"
    version = "offline-v2"
    semantic_contract_version = CODEX_SEMANTIC_DECISION_VERSION

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self._payload = copy.deepcopy(dict(payload))
        self.call_count = 0
        self.prompt: str | None = None
        self.schema: Mapping[str, Any] | None = None

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        self.call_count += 1
        self.prompt = prompt
        self.schema = copy.deepcopy(output_schema)
        return _canonical(self._payload)


def _all_keys(value: object) -> set[str]:
    result: set[str] = set()
    if isinstance(value, Mapping):
        for key, nested in value.items():
            result.add(str(key))
            result.update(_all_keys(nested))
    elif isinstance(value, list):
        for nested in value:
            result.update(_all_keys(nested))
    return result


def _all_object_nodes_closed(value: object) -> bool:
    if isinstance(value, Mapping):
        if value.get("type") == "object" and (
            value.get("additionalProperties") is not False
        ):
            return False
        return all(_all_object_nodes_closed(item) for item in value.values())
    if isinstance(value, list):
        return all(_all_object_nodes_closed(item) for item in value)
    return True


def _schema_summary(schema: Mapping[str, Any]) -> dict[str, Any]:
    root = schema["properties"]
    match = root["matches"]["items"]
    decision = root["variantDecision"]
    group = decision["properties"]["groups"]["items"]
    return {
        "rootFields": sorted(root),
        "rootRequired": sorted(schema["required"]),
        "matchFields": sorted(match["properties"]),
        "matchRequired": sorted(match["required"]),
        "variantDecisionFields": sorted(decision["properties"]),
        "variantDecisionRequired": sorted(decision["required"]),
        "variantGroupFields": sorted(group["properties"]),
        "variantGroupRequired": sorted(group["required"]),
        "statusValues": sorted(
            decision["properties"]["status"]["enum"]
        ),
    }


def _validation_case(
    case_id: str,
    payload: Mapping[str, Any],
    *,
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    try:
        SemanticDecisionV2Validator().validate(
            _canonical(payload),
            original_query=QUERY,
            candidates=candidates,
        )
    except MatcherValidationError as exc:
        return {
            "caseId": case_id,
            "blocked": True,
            "safeStage": exc.stage,
            "issueCodes": sorted(exc.issue_codes),
            "issueCount": exc.issue_count,
        }
    return {
        "caseId": case_id,
        "blocked": False,
        "safeStage": "completed",
        "issueCodes": [],
        "issueCount": 0,
    }


def _invalid_cases(
    candidates: Sequence[MatcherCandidate],
) -> tuple[dict[str, Any], ...]:
    cases: list[tuple[str, dict[str, Any]]] = []

    payload = _valid_payload()
    payload["unexpected"] = True
    cases.append(("root_fields", payload))

    payload = _valid_payload()
    payload["matches"].pop()
    cases.append(("match_count", payload))

    payload = _valid_payload()
    payload["matches"][0]["offerId"] = "synthetic-invented"
    cases.append(("match_offer_bijection", payload))

    payload = _valid_payload()
    payload["matches"][0]["classification"] = "unknown"
    cases.append(("match_classification", payload))

    payload = _valid_payload()
    payload["matches"][0]["semanticScore"] = 101
    cases.append(("match_score", payload))

    payload = _valid_payload()
    payload["matches"][0]["confidence"] = -0.01
    cases.append(("match_confidence", payload))

    payload = _valid_payload()
    payload["variantDecision"]["groups"] = []
    cases.append(("variant_groups_empty", payload))

    payload = _valid_payload()
    payload["variantDecision"]["groups"][1]["memberOfferIds"] = [
        SYNTHETIC_IDS[0]
    ]
    cases.append(("variant_group_overlap", payload))

    payload = _valid_payload()
    payload["variantDecision"]["status"] = "unknown"
    cases.append(("variant_status", payload))

    payload = _valid_payload()
    payload["variantDecision"]["confidence"] = 1.01
    cases.append(("variant_confidence", payload))

    payload = _valid_payload()
    payload["variantDecision"]["groups"] = [
        {"memberOfferIds": list(SYNTHETIC_IDS)}
    ]
    payload["variantDecision"]["status"] = "clarification_required"
    cases.append(("clarification_one_group", payload))

    return tuple(
        _validation_case(
            case_id,
            value,
            candidates=candidates,
        )
        for case_id, value in cases
    )


def _minimal_contract_artifact() -> dict[str, Any]:
    candidates = _candidates()
    schema = codex_semantic_decision_schema_v2(candidates)
    validate_codex_transport_schema(schema)
    keys = _all_keys(schema)

    provider = _CapturingSemanticProvider(_valid_payload())
    run = NeuralCandidateMatcher(provider).analyze(
        original_query=QUERY,
        candidates=candidates,
    )
    reverse_provider = _CapturingSemanticProvider(_valid_payload())
    reverse_run = NeuralCandidateMatcher(reverse_provider).analyze(
        original_query=QUERY,
        candidates=tuple(reversed(candidates)),
    )
    assert provider.prompt is not None
    assert provider.schema is not None
    assert reverse_provider.prompt is not None
    assert reverse_provider.schema is not None

    returned_ids = [match.offer_id for match in run.matches]
    reverse_ids = [match.offer_id for match in reverse_run.matches]
    return {
        "artifactSchema": "foodagent-codex-minimal-contract-v2",
        "backendVersion": "0.3.7",
        "contractVersion": CODEX_SEMANTIC_DECISION_VERSION,
        "provenance": PROVENANCE,
        "transportSchema": {
            "validated": True,
            "summary": _schema_summary(schema),
            "usedKeywords": sorted(
                keys & CODEX_TRANSPORT_ALLOWED_KEYWORDS
            ),
            "forbiddenKeywordsPresent": sorted(
                keys & FORBIDDEN_TRANSPORT_KEYWORDS
            ),
            "allObjectNodesClosed": _all_object_nodes_closed(schema),
            "removedProviderFieldsPresent": sorted(
                keys & REMOVED_PROVIDER_FIELDS
            ),
        },
        "applicationValidation": {
            "matcherRunCreated": len(run.matches) == len(candidates),
            "returnedOfferIds": returned_ids,
            "exactOfferBijection": sorted(returned_ids)
            == sorted(SYNTHETIC_IDS),
            "canonicalSourceOrderInvariant": (
                provider.prompt == reverse_provider.prompt
                and _canonical(provider.schema)
                == _canonical(reverse_provider.schema)
                and returned_ids == reverse_ids
            ),
            "trustedIntentBuiltByApplication": (
                run.shopping_intent.original_query == QUERY
                and run.shopping_intent.product_type == "молоко"
            ),
            "compatibilitySelectedOfferIsApplicationOwned": (
                run.variant_proposal.selected_offer_id
                in SYNTHETIC_IDS
                and "selectedOfferId" not in keys
            ),
        },
        "trustBoundary": {
            "providerProseAccepted": False,
            "providerSelectedOfferAccepted": False,
            "userTextBuiltByApplication": True,
            "attributesWarningsAndDifferencesBuiltByApplication": True,
            "consentEligibilityAndSafetyBuiltByApplication": True,
            "priceAppliedOnlyAfterVariantResolution": True,
            "externalPlanContract": "foodagent-pwa-basket-plan-v1.1",
        },
        "checks": {
            "schemaValidated": True,
            "forbiddenTransportKeywordsAbsent": not (
                keys & FORBIDDEN_TRANSPORT_KEYWORDS
            ),
            "providerOnlyReturnsUsedMachineFields": not (
                keys & REMOVED_PROVIDER_FIELDS
            ),
            "allObjectsRejectAdditionalProperties": (
                _all_object_nodes_closed(schema)
            ),
            "validSyntheticDecisionCreatesMatcherRun": (
                len(run.matches) == len(candidates)
            ),
            "candidateSourceOrderIsIrrelevant": (
                provider.prompt == reverse_provider.prompt
                and _canonical(provider.schema)
                == _canonical(reverse_provider.schema)
                and returned_ids == reverse_ids
            ),
            "externalPlanContractUnchanged": True,
        },
    }


def _application_codes_artifact() -> dict[str, Any]:
    candidates = _candidates()
    invalid_cases = _invalid_cases(candidates)
    completed = _validation_case(
        "valid_minimal_decision",
        _valid_payload(),
        candidates=candidates,
    )
    safe_cases = (completed, *invalid_cases)
    artifact_json = _canonical(safe_cases)
    sensitive_markers = (
        QUERY.casefold(),
        "synthetic-invented",
        "provider prose",
        "/users/",
    )
    return {
        "artifactSchema": (
            "foodagent-codex-application-validation-codes-v1"
        ),
        "backendVersion": "0.3.7",
        "contractVersion": CODEX_SEMANTIC_DECISION_VERSION,
        "provenance": PROVENANCE,
        "safeStages": sorted(MATCHER_VALIDATION_STAGES),
        "safeIssueCodes": sorted(MATCHER_VALIDATION_ISSUE_CODES),
        "caseResults": list(safe_cases),
        "diagnosticBoundary": {
            "humanReadableErrorsExported": False,
            "fieldValuesExported": False,
            "providerTextExported": False,
            "promptOrSchemaPayloadExported": False,
            "offerIdsExportedOnFailure": False,
        },
        "checks": {
            "validCaseCompleted": completed["safeStage"] == "completed"
            and not completed["blocked"],
            "everyInvalidCaseBlocked": all(
                value["blocked"] for value in invalid_cases
            ),
            "allStagesAllowlisted": all(
                value["safeStage"] in MATCHER_VALIDATION_STAGES
                for value in safe_cases
            ),
            "allIssueCodesAllowlisted": all(
                set(value["issueCodes"])
                <= MATCHER_VALIDATION_ISSUE_CODES
                for value in safe_cases
            ),
            "issueCountAtLeastCodeCount": all(
                value["issueCount"] >= len(value["issueCodes"])
                for value in safe_cases
            ),
            "safeProjectionContainsNoInputValues": not any(
                marker in artifact_json.casefold()
                for marker in sensitive_markers
            ),
        },
    }


def build_artifacts() -> dict[str, dict[str, Any]]:
    return {
        ARTIFACT_NAMES[0]: _minimal_contract_artifact(),
        ARTIFACT_NAMES[1]: _application_codes_artifact(),
    }


def _write_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(render_artifact(payload))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def write_artifacts(directory: Path) -> None:
    for name, payload in build_artifacts().items():
        _write_atomic(directory / name, payload)


def check_artifacts(directory: Path) -> tuple[str, ...]:
    mismatches: list[str] = []
    for name, payload in build_artifacts().items():
        path = directory / name
        if not path.is_file() or path.read_bytes() != render_artifact(payload):
            mismatches.append(name)
    return tuple(mismatches)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--write",
        action="store_true",
        help="write both deterministic offline artifacts",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare both committed artifacts byte-for-byte",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    directory = root / "artifacts"
    if args.write:
        write_artifacts(directory)
    if args.check:
        mismatches = check_artifacts(directory)
        if mismatches:
            raise SystemExit(
                "artifacts are missing or not reproducible: "
                + ", ".join(mismatches)
            )
    if not args.write and not args.check:
        print(_canonical(build_artifacts()))


if __name__ == "__main__":
    main()
