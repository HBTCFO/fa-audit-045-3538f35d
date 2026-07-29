from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .matcher_errors import CodexTransportSchemaError
from .matcher_models import (
    CandidateClassification,
    MatcherCandidate,
    SubstitutionPolicy,
)
from .variant_models import DifferenceSeverity, VariantResolutionStatus


CODEX_TRANSPORT_SCHEMA_VERSION = "codex-transport-schema-v1"
CODEX_SEMANTIC_DECISION_VERSION = "codex-semantic-decision-v2"
CODEX_TRANSPORT_ALLOWED_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "anyOf",
    }
)
CODEX_TRANSPORT_TYPES = frozenset(
    {
        "string",
        "number",
        "integer",
        "boolean",
        "object",
        "array",
        "null",
    }
)


def _raise(keyword: str) -> None:
    raise CodexTransportSchemaError(keyword)


def _validate_schema_node(node: object) -> None:
    if not isinstance(node, Mapping):
        _raise("schema_node")
    for key in node:
        if not isinstance(key, str) or key not in (
            CODEX_TRANSPORT_ALLOWED_KEYWORDS
        ):
            _raise(key if isinstance(key, str) else "schema_keyword")

    type_name = node.get("type")
    if type_name is not None and (
        not isinstance(type_name, str)
        or type_name not in CODEX_TRANSPORT_TYPES
    ):
        _raise("type")

    properties = node.get("properties")
    if properties is not None:
        if not isinstance(properties, Mapping):
            _raise("properties")
        for property_schema in properties.values():
            _validate_schema_node(property_schema)

    required = node.get("required")
    if required is not None and (
        not isinstance(required, list)
        or any(not isinstance(value, str) for value in required)
        or len(required) != len(set(required))
    ):
        _raise("required")

    additional = node.get("additionalProperties")
    if additional is not None and additional is not False:
        _raise("additionalProperties")

    if type_name == "object":
        if not isinstance(properties, Mapping):
            _raise("properties")
        if not isinstance(required, list):
            _raise("required")
        if additional is not False:
            _raise("additionalProperties")

    items = node.get("items")
    if items is not None:
        _validate_schema_node(items)
    elif type_name == "array":
        _raise("items")

    enum = node.get("enum")
    if enum is not None and (
        not isinstance(enum, list)
        or not enum
        or any(
            isinstance(value, (dict, list))
            for value in enum
        )
    ):
        _raise("enum")

    alternatives = node.get("anyOf")
    if alternatives is not None:
        if not isinstance(alternatives, list) or not alternatives:
            _raise("anyOf")
        for alternative in alternatives:
            _validate_schema_node(alternative)


def validate_codex_transport_schema(
    schema: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Fail closed before subprocess launch without exposing schema content."""

    _validate_schema_node(schema)
    return schema


def codex_transport_shopping_intent_schema(
    original_query: str,
) -> dict[str, Any]:
    requested_quantity = {
        "type": "object",
        "properties": {
            "raw": {"type": "string"},
            "quantity": {"type": "number"},
            "unit": {"type": "string"},
        },
        "required": ["raw", "quantity", "unit"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "originalQuery": {
                "type": "string",
                "enum": [original_query],
            },
            "productType": {"type": "string"},
            "explicitAttributes": {
                "type": "array",
                "items": {"type": "string"},
            },
            "preferences": {
                "type": "array",
                "items": {"type": "string"},
            },
            "safetyConstraints": {
                "type": "array",
                "items": {"type": "string"},
            },
            "requestedQuantity": {
                "anyOf": [
                    requested_quantity,
                    {"type": "null"},
                ]
            },
            "substitutionPolicy": {
                "type": "string",
                "enum": [value.value for value in SubstitutionPolicy],
            },
            "interpretationConfidence": {"type": "number"},
            "clarificationNeeded": {"type": "boolean"},
            "clarificationQuestion": {
                "anyOf": [
                    {"type": "string"},
                    {"type": "null"},
                ]
            },
        },
        "required": [
            "originalQuery",
            "productType",
            "explicitAttributes",
            "preferences",
            "safetyConstraints",
            "requestedQuantity",
            "substitutionPolicy",
            "interpretationConfidence",
            "clarificationNeeded",
            "clarificationQuestion",
        ],
        "additionalProperties": False,
    }


def _transport_match_schema(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    offer_ids = sorted(candidate.offer_id for candidate in candidates)
    return {
        "type": "object",
        "properties": {
            "offerId": {
                "type": "string",
                "enum": offer_ids,
            },
            "classification": {
                "type": "string",
                "enum": [
                    value.value for value in CandidateClassification
                ],
            },
            "semanticScore": {"type": "number"},
            "confidence": {"type": "number"},
            "materialDifferences": {
                "type": "array",
                "items": {"type": "string"},
            },
            "consumerWarnings": {
                "type": "array",
                "items": {"type": "string"},
            },
            "matchedAttributes": {
                "type": "array",
                "items": {"type": "string"},
            },
            "differingAttributes": {
                "type": "array",
                "items": {"type": "string"},
            },
            "substitutionChanges": {
                "type": "array",
                "items": {"type": "string"},
            },
            "shortReason": {"type": "string"},
        },
        "required": [
            "offerId",
            "classification",
            "semanticScore",
            "confidence",
            "materialDifferences",
            "consumerWarnings",
            "matchedAttributes",
            "differingAttributes",
            "substitutionChanges",
            "shortReason",
        ],
        "additionalProperties": False,
    }


def codex_transport_candidate_matches_schema(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "matches": {
                "type": "array",
                "items": _transport_match_schema(candidates),
            }
        },
        "required": ["matches"],
        "additionalProperties": False,
    }


def _transport_variant_proposal_schema(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    offer_ids = sorted(candidate.offer_id for candidate in candidates)
    difference = {
        "type": "object",
        "properties": {
            "code": {"type": "string"},
            "description": {"type": "string"},
            "severity": {
                "type": "string",
                "enum": [value.value for value in DifferenceSeverity],
            },
            "consentRequired": {"type": "boolean"},
        },
        "required": [
            "code",
            "description",
            "severity",
            "consentRequired",
        ],
        "additionalProperties": False,
    }
    group = {
        "type": "object",
        "properties": {
            "label": {"type": "string"},
            "memberOfferIds": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": offer_ids,
                },
            },
            "differences": {
                "type": "array",
                "items": difference,
            },
        },
        "required": ["label", "memberOfferIds", "differences"],
        "additionalProperties": False,
    }
    option = {
        "type": "object",
        "properties": {
            "label": {"type": "string"},
            "memberOfferIds": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": offer_ids,
                },
            },
            "chooseBestValue": {"type": "boolean"},
        },
        "required": [
            "label",
            "memberOfferIds",
            "chooseBestValue",
        ],
        "additionalProperties": False,
    }
    clarification = {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {
                "type": "array",
                "items": option,
            },
        },
        "required": ["question", "options"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "productFamily": {"type": "string"},
            "groups": {
                "type": "array",
                "items": group,
            },
            "selectedOfferId": {
                "anyOf": [
                    {
                        "type": "string",
                        "enum": offer_ids,
                    },
                    {"type": "null"},
                ]
            },
            "status": {
                "type": "string",
                "enum": [
                    value.value for value in VariantResolutionStatus
                ],
            },
            "confidence": {"type": "number"},
            "reasonCodes": {
                "type": "array",
                "items": {"type": "string"},
            },
            "clarification": {
                "anyOf": [
                    clarification,
                    {"type": "null"},
                ]
            },
        },
        "required": [
            "productFamily",
            "groups",
            "selectedOfferId",
            "status",
            "confidence",
            "reasonCodes",
            "clarification",
        ],
        "additionalProperties": False,
    }


def codex_transport_combined_matcher_schema(
    original_query: str,
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    schema = {
        "type": "object",
        "properties": {
            "shoppingIntent": (
                codex_transport_shopping_intent_schema(original_query)
            ),
            "matches": {
                "type": "array",
                "items": _transport_match_schema(candidates),
            },
            "variantProposal": _transport_variant_proposal_schema(
                candidates
            ),
        },
        "required": [
            "shoppingIntent",
            "matches",
            "variantProposal",
        ],
        "additionalProperties": False,
    }
    validate_codex_transport_schema(schema)
    return schema


def _semantic_match_schema_v2(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    offer_ids = sorted(candidate.offer_id for candidate in candidates)
    return {
        "type": "object",
        "properties": {
            "offerId": {
                "type": "string",
                "enum": offer_ids,
            },
            "classification": {
                "type": "string",
                "enum": [
                    value.value for value in CandidateClassification
                ],
            },
            "semanticScore": {"type": "number"},
            "confidence": {"type": "number"},
        },
        "required": [
            "offerId",
            "classification",
            "semanticScore",
            "confidence",
        ],
        "additionalProperties": False,
    }


def codex_semantic_matches_schema_v2(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    """Return the prose-free matches-only schema for direct matching."""

    schema = {
        "type": "object",
        "properties": {
            "matches": {
                "type": "array",
                "items": _semantic_match_schema_v2(candidates),
            },
        },
        "required": ["matches"],
        "additionalProperties": False,
    }
    validate_codex_transport_schema(schema)
    return schema


def codex_semantic_decision_schema_v2(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    """Return the minimal production Codex semantic decision schema.

    The schema intentionally carries no ShoppingIntent, selected offer,
    labels, explanations, warnings, differences, or clarification copy.
    Those values are either deterministic application facts or are not used.
    """

    offer_ids = sorted(candidate.offer_id for candidate in candidates)
    group = {
        "type": "object",
        "properties": {
            "memberOfferIds": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": offer_ids,
                },
            },
        },
        "required": ["memberOfferIds"],
        "additionalProperties": False,
    }
    decision = {
        "type": "object",
        "properties": {
            "groups": {
                "type": "array",
                "items": group,
            },
            "status": {
                "type": "string",
                "enum": [
                    value.value for value in VariantResolutionStatus
                ],
            },
            "confidence": {"type": "number"},
        },
        "required": ["groups", "status", "confidence"],
        "additionalProperties": False,
    }
    schema = {
        "type": "object",
        "properties": {
            "matches": {
                "type": "array",
                "items": _semantic_match_schema_v2(candidates),
            },
            "variantDecision": decision,
        },
        "required": ["matches", "variantDecision"],
        "additionalProperties": False,
    }
    validate_codex_transport_schema(schema)
    return schema
