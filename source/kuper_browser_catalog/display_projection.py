"""Deterministic display-only projections for trusted full catalog text."""

from __future__ import annotations

import re
import unicodedata


PWA_PRODUCT_NAME_MAX_LENGTH = 320


def safe_product_display_name(value: str) -> str:
    """Return a bounded PWA label without changing identity-bearing text."""

    normalized = unicodedata.normalize("NFKC", value)
    inert = "".join(
        (
            character
            if not unicodedata.category(character).startswith("C")
            else " "
        )
        for character in normalized
    )
    cleaned = re.sub(r"\s+", " ", inert).strip()
    if len(cleaned) <= PWA_PRODUCT_NAME_MAX_LENGTH:
        return cleaned
    prefix = cleaned[: PWA_PRODUCT_NAME_MAX_LENGTH - 1].rstrip()
    if not prefix:
        return "Товар"
    return prefix + "…"


__all__ = [
    "PWA_PRODUCT_NAME_MAX_LENGTH",
    "safe_product_display_name",
]
