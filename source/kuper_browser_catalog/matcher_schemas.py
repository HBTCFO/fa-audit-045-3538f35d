from __future__ import annotations

from typing import Any, Sequence

from .matcher_models import (
    CandidateClassification,
    MatcherCandidate,
    SubstitutionPolicy,
)
from .variant_schemas import variant_proposal_schema


def shopping_intent_schema(original_query: str) -> dict[str, Any]:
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
                "enum": [item.value for item in SubstitutionPolicy],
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
        "allOf": [
            {
                "if": {
                    "properties": {
                        "clarificationNeeded": {"const": True},
                    },
                    "required": ["clarificationNeeded"],
                },
                "then": {
                    "properties": {
                        "clarificationQuestion": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 300,
                        },
                    },
                },
                "else": {
                    "properties": {
                        "clarificationQuestion": {"type": "null"},
                    },
                },
            },
        ],
    }


def candidate_matches_schema(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    offer_ids = sorted(candidate.offer_id for candidate in candidates)
    match_schema = {
        "type": "object",
        "properties": {
            "offerId": {
                "type": "string",
                "enum": offer_ids,
            },
            "classification": {
                "type": "string",
                "enum": [item.value for item in CandidateClassification],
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
    return {
        "type": "object",
        "properties": {
            "matches": {
                "type": "array",
                "items": match_schema,
            }
        },
        "required": ["matches"],
        "additionalProperties": False,
    }


def combined_matcher_schema(
    original_query: str,
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    matches = candidate_matches_schema(candidates)
    return {
        "type": "object",
        "properties": {
            "shoppingIntent": shopping_intent_schema(original_query),
            "matches": matches["properties"]["matches"],
            "variantProposal": variant_proposal_schema(candidates),
        },
        "required": [
            "shoppingIntent",
            "matches",
            "variantProposal",
        ],
        "additionalProperties": False,
    }
