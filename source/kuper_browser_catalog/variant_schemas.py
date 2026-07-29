from __future__ import annotations

from typing import Any, Sequence

from .matcher_models import MatcherCandidate
from .variant_models import DifferenceSeverity, VariantResolutionStatus


def variant_proposal_schema(
    candidates: Sequence[MatcherCandidate],
) -> dict[str, Any]:
    """Strict provider schema; group identifiers are intentionally absent."""

    offer_ids = sorted(candidate.offer_id for candidate in candidates)
    difference = {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "pattern": "^[a-z][a-z0-9_]{0,79}$",
            },
            "description": {
                "type": "string",
                "minLength": 1,
                "maxLength": 300,
            },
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
            "label": {
                "type": "string",
                "minLength": 1,
                "maxLength": 160,
            },
            "memberOfferIds": {
                "type": "array",
                "items": {"type": "string", "enum": offer_ids},
                "minItems": 1,
                "uniqueItems": True,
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
            "label": {
                "type": "string",
                "minLength": 1,
                "maxLength": 120,
            },
            "memberOfferIds": {
                "type": "array",
                "items": {"type": "string", "enum": offer_ids},
                "uniqueItems": True,
            },
            "chooseBestValue": {"type": "boolean"},
        },
        "required": ["label", "memberOfferIds", "chooseBestValue"],
        "additionalProperties": False,
        "allOf": [
            {
                "if": {
                    "properties": {
                        "chooseBestValue": {"const": True},
                    },
                    "required": ["chooseBestValue"],
                },
                "then": {
                    "properties": {
                        "memberOfferIds": {"maxItems": 0},
                    },
                },
                "else": {
                    "properties": {
                        "memberOfferIds": {"minItems": 1},
                    },
                },
            },
        ],
    }
    clarification = {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "minLength": 1,
                "maxLength": 300,
            },
            "options": {
                "type": "array",
                "items": option,
                "minItems": 2,
                "maxItems": 6,
            },
        },
        "required": ["question", "options"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "productFamily": {
                "type": "string",
                "minLength": 1,
                "maxLength": 160,
            },
            "groups": {
                "type": "array",
                "items": group,
                "minItems": 1,
                "maxItems": len(offer_ids),
            },
            "selectedOfferId": {
                "anyOf": [
                    {"type": "string", "enum": offer_ids},
                    {"type": "null"},
                ]
            },
            "status": {
                "type": "string",
                "enum": [
                    value.value for value in VariantResolutionStatus
                ],
            },
            "confidence": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
            },
            "reasonCodes": {
                "type": "array",
                "items": {
                    "type": "string",
                    "pattern": "^[a-z][a-z0-9_]{0,79}$",
                },
                "uniqueItems": True,
            },
            "clarification": {
                "anyOf": [clarification, {"type": "null"}]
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
        "allOf": [
            {
                "if": {
                    "properties": {
                        "status": {
                            "const": VariantResolutionStatus.CLARIFICATION_REQUIRED.value
                        }
                    },
                    "required": ["status"],
                },
                "then": {
                    "properties": {
                        "groups": {"minItems": 2},
                        "selectedOfferId": {"type": "null"},
                        "clarification": clarification,
                    }
                },
                "else": {
                    "properties": {
                        "clarification": {"type": "null"},
                    }
                },
            }
        ],
    }
