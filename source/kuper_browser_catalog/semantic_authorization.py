"""Small canonical primitives shared by semantic authorization boundaries."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata


def canonical_intent_key(value: str) -> str:
    """Normalize only identity-insensitive query formatting."""

    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"\s+", " ", normalized).strip().casefold()


def intent_identity_sha256(value: str) -> str:
    return hashlib.sha256(
        canonical_intent_key(value).encode("utf-8")
    ).hexdigest()


def candidate_authorization_sha256(
    *,
    offer_id: str,
    sku: str,
    name: str,
) -> str:
    """Bind trusted candidate identity without provider-specific ID syntax."""

    payload = json.dumps(
        {
            "offerId": offer_id,
            "sku": sku,
            "fullName": name,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


__all__ = [
    "candidate_authorization_sha256",
    "canonical_intent_key",
    "intent_identity_sha256",
]
