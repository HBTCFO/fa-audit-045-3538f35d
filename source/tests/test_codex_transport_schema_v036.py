from __future__ import annotations

import copy
import json
import subprocess
from decimal import Decimal
from typing import Any, Mapping

import pytest

from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.codex_transport_schema import (
    CODEX_TRANSPORT_SCHEMA_VERSION,
    codex_transport_combined_matcher_schema,
    validate_codex_transport_schema,
)
from kuper_browser_catalog.matcher_errors import (
    CodexTransportSchemaError,
    MatcherValidationError,
)
from kuper_browser_catalog.matcher_models import MatcherCandidate
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.matcher_schemas import combined_matcher_schema
from kuper_browser_catalog.models import NormalizedUnit


QUERY = "молоко 2,5%"
SENTINEL = "PROVIDER_TRANSPORT_SECRET_SENTINEL"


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


CANDIDATES = (
    _candidate(
        "synthetic-offer-1",
        "Молоко пастеризованное 2,5% 930 мл",
    ),
    _candidate(
        "synthetic-offer-2",
        "Кефир 2,5% 930 мл",
    ),
)


def _match(offer_id: str, classification: str) -> dict[str, Any]:
    return {
        "offerId": offer_id,
        "classification": classification,
        "semanticScore": 99 if classification == "exact_match" else 5,
        "confidence": 0.99,
        "materialDifferences": [],
        "consumerWarnings": [],
        "matchedAttributes": [SENTINEL],
        "differingAttributes": [SENTINEL],
        "substitutionChanges": [SENTINEL],
        "shortReason": SENTINEL,
    }


def _payload() -> dict[str, Any]:
    return {
        "shoppingIntent": {
            "originalQuery": QUERY,
            "productType": SENTINEL,
            "explicitAttributes": [SENTINEL],
            "preferences": [SENTINEL],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.99,
            "clarificationNeeded": False,
            "clarificationQuestion": None,
        },
        "matches": [
            _match("synthetic-offer-1", "exact_match"),
            _match("synthetic-offer-2", "irrelevant"),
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
            "reasonCodes": ["provider_transport_secret"],
            "clarification": None,
        },
    }


class _CapturingProvider:
    name = "synthetic_transport_provider"
    version = "test-v1"

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = copy.deepcopy(dict(payload))
        self.call_count = 0
        self.schemas: list[dict[str, Any]] = []
        self.prompts: list[str] = []

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        self.call_count += 1
        self.prompts.append(prompt)
        self.schemas.append(copy.deepcopy(dict(output_schema)))
        return json.dumps(
            self.payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )


def _assert_invalid_payload(mutator) -> None:
    payload = _payload()
    mutator(payload)
    provider = _CapturingProvider(payload)
    with pytest.raises(MatcherValidationError):
        NeuralCandidateMatcher(provider).analyze(
            original_query=QUERY,
            candidates=CANDIDATES,
        )
    assert provider.call_count == 1


def _all_required_paths(schema: Mapping[str, Any]) -> dict[str, set[str]]:
    intent = schema["properties"]["shoppingIntent"]
    match = schema["properties"]["matches"]["items"]
    proposal = schema["properties"]["variantProposal"]
    group = proposal["properties"]["groups"]["items"]
    difference = group["properties"]["differences"]["items"]
    clarification = proposal["properties"]["clarification"]["anyOf"][0]
    option = clarification["properties"]["options"]["items"]
    return {
        "root": set(schema["required"]),
        "intent": set(intent["required"]),
        "match": set(match["required"]),
        "proposal": set(proposal["required"]),
        "group": set(group["required"]),
        "difference": set(difference["required"]),
        "clarification": set(clarification["required"]),
        "option": set(option["required"]),
    }


def test_full_schema_is_rejected_red_first_for_all_of() -> None:
    with pytest.raises(CodexTransportSchemaError) as caught:
        validate_codex_transport_schema(
            combined_matcher_schema(QUERY, CANDIDATES)
        )
    assert caught.value.keyword == "allOf"
    assert QUERY not in str(caught.value)


@pytest.mark.parametrize("keyword", ["if", "then", "else"])
def test_conditional_keywords_are_rejected(keyword: str) -> None:
    schema = {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
        keyword: {},
    }
    with pytest.raises(CodexTransportSchemaError) as caught:
        validate_codex_transport_schema(schema)
    assert caught.value.keyword == keyword


def test_nested_forbidden_keyword_is_detected_without_schema_dump() -> None:
    schema = {
        "type": "object",
        "properties": {
            "safe": {
                "type": "array",
                "items": {
                    "type": "string",
                    "maxLength": 10,
                },
            }
        },
        "required": ["safe"],
        "additionalProperties": False,
    }
    with pytest.raises(CodexTransportSchemaError) as caught:
        validate_codex_transport_schema(schema)
    assert caught.value.keyword == "maxLength"
    assert "safe" not in str(caught.value)


def test_new_transport_schema_passes_recursive_validation() -> None:
    schema = codex_transport_combined_matcher_schema(QUERY, CANDIDATES)
    assert validate_codex_transport_schema(schema) is schema
    assert CODEX_TRANSPORT_SCHEMA_VERSION == "codex-transport-schema-v1"


def test_transport_schema_preserves_every_required_output_field() -> None:
    full = _all_required_paths(combined_matcher_schema(QUERY, CANDIDATES))
    transport = _all_required_paths(
        codex_transport_combined_matcher_schema(QUERY, CANDIDATES)
    )
    assert transport == full


def test_unknown_offer_id_is_rejected_after_json_parse() -> None:
    _assert_invalid_payload(
        lambda payload: payload["matches"][0].update(
            offerId="invented-offer"
        )
    )


def test_missing_candidate_is_rejected_after_json_parse() -> None:
    _assert_invalid_payload(lambda payload: payload["matches"].pop())


def test_duplicate_offer_id_is_rejected_after_json_parse() -> None:
    _assert_invalid_payload(
        lambda payload: payload["matches"][1].update(
            offerId="synthetic-offer-1"
        )
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("classification", "invented"),
        ("semanticScore", 101),
        ("semanticScore", -1),
        ("confidence", 1.1),
        ("confidence", -0.1),
    ],
)
def test_classification_score_and_confidence_remain_app_validated(
    field: str,
    value: object,
) -> None:
    _assert_invalid_payload(
        lambda payload: payload["matches"][0].update({field: value})
    )


def test_variant_clarification_condition_remains_app_validated() -> None:
    def mutate(payload: dict[str, Any]) -> None:
        payload["shoppingIntent"]["clarificationNeeded"] = True
        payload["shoppingIntent"]["clarificationQuestion"] = (
            "Какой вариант вам нужен?"
        )
        payload["variantProposal"]["status"] = "clarification_required"
        payload["variantProposal"]["selectedOfferId"] = None
        payload["variantProposal"]["clarification"] = None

    _assert_invalid_payload(mutate)


def test_provider_prose_is_discarded_and_transport_schema_is_used() -> None:
    provider = _CapturingProvider(_payload())
    run = NeuralCandidateMatcher(provider).analyze(
        original_query=QUERY,
        candidates=CANDIDATES,
    )
    projection = json.dumps(
        {
            "intent": run.shopping_intent.to_dict(),
            "matches": [match.to_dict() for match in run.matches],
            "proposal": run.variant_proposal.to_dict(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    assert SENTINEL not in projection
    assert provider.call_count == 1
    assert validate_codex_transport_schema(provider.schemas[0])
    assert "allOf" not in json.dumps(provider.schemas[0])
    # selectedOfferId remains diagnostic-only; the application resolver,
    # recommendation and consent policies never use it as a decision.
    assert run.variant_proposal.selected_offer_id == "synthetic-offer-2"


def test_direct_and_reverse_order_have_identical_prompt_and_transport_schema() -> None:
    direct_provider = _CapturingProvider(_payload())
    reverse_provider = _CapturingProvider(_payload())
    NeuralCandidateMatcher(direct_provider).analyze(
        original_query=QUERY,
        candidates=CANDIDATES,
    )
    NeuralCandidateMatcher(reverse_provider).analyze(
        original_query=QUERY,
        candidates=tuple(reversed(CANDIDATES)),
    )
    assert direct_provider.prompts == reverse_provider.prompts
    assert json.dumps(
        direct_provider.schemas,
        ensure_ascii=False,
        separators=(",", ":"),
    ) == json.dumps(
        reverse_provider.schemas,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def test_incompatible_transport_schema_stops_before_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Version:
        returncode = 0
        stdout = "codex-cli synthetic-v1\n"
        stderr = ""

    popen_calls = 0

    def forbidden_popen(*_args, **_kwargs):
        nonlocal popen_calls
        popen_calls += 1
        raise AssertionError("subprocess must not start")

    monkeypatch.setattr(
        "kuper_browser_catalog.matcher_provider.shutil.which",
        lambda _value: "/synthetic/codex",
    )
    monkeypatch.setattr(
        "kuper_browser_catalog.matcher_provider.subprocess.run",
        lambda *_args, **_kwargs: _Version(),
    )
    monkeypatch.setattr(
        "kuper_browser_catalog.matcher_provider.subprocess.Popen",
        forbidden_popen,
    )
    provider = CodexCliMatcherProvider()

    with pytest.raises(CodexTransportSchemaError):
        provider.generate(
            prompt="synthetic",
            output_schema={"allOf": []},
        )

    assert provider.call_count == 0
    assert popen_calls == 0
