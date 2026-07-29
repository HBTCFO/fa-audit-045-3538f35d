from __future__ import annotations

import unicodedata
import re


_BOUNDARY_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Zs"})
_PHRASE_GRAMMAR_PUNCTUATION_EXCEPTIONS = frozenset({"?", "%"})
_SZMZH_MARKER = re.compile(
    r"(?<!\w)[сc]\s*з\s*м\s*ж(?!\w)",
    re.IGNORECASE,
)
_BZMZH_MARKER = re.compile(
    r"(?<!\w)[бb]\s*з\s*м\s*ж(?!\w)",
    re.IGNORECASE,
)


def normalize_boundary_text(
    value: str,
    *,
    casefold: bool = False,
    maximum: int | None = None,
) -> str:
    """Normalize app-owned parsing text without joining separated words.

    Unicode control/format characters and every whitespace separator become a
    single word boundary. This is intentionally not transliteration: catalog
    names and ordinary user text keep their script and spelling.
    """

    if not isinstance(value, str):
        raise TypeError("text value must be a string")
    normalized = unicodedata.normalize("NFKC", value)
    bounded = "".join(
        (
            " "
            if (
                character.isspace()
                or unicodedata.category(character) in _BOUNDARY_CATEGORIES
            )
            else character
        )
        for character in normalized
    )
    result = " ".join(bounded.split())
    if casefold:
        result = result.casefold()
    if maximum is not None:
        if maximum < 0:
            raise ValueError("maximum must be non-negative")
        result = result[:maximum].rstrip()
    return result


def normalize_phrase_grammar_text(
    value: str,
    *,
    casefold: bool = False,
    maximum: int | None = None,
) -> str:
    """Normalize text for bounded application-owned phrase grammars.

    Whitespace, Unicode controls/formatting and punctuation become word
    boundaries. Question marks are retained so an explicit question cannot
    be mistaken for permission. Percent signs are retained for nearby intent
    parsers. This is not transliteration and must not replace catalog text.
    """

    if not isinstance(value, str):
        raise TypeError("text value must be a string")
    normalized = unicodedata.normalize("NFKC", value)
    bounded = "".join(
        (
            " "
            if (
                character.isspace()
                or unicodedata.category(character) in _BOUNDARY_CATEGORIES
                or (
                    unicodedata.category(character).startswith("P")
                    and character
                    not in _PHRASE_GRAMMAR_PUNCTUATION_EXCEPTIONS
                )
            )
            else character
        )
        for character in normalized
    )
    result = " ".join(bounded.split())
    if casefold:
        result = result.casefold()
    if maximum is not None:
        if maximum < 0:
            raise ValueError("maximum must be non-negative")
        result = result[:maximum].rstrip()
    return result


def normalize_known_regulated_markers(value: str) -> str:
    """Canonicalize only the known БЗМЖ/СЗМЖ regulatory abbreviations."""

    return _BZMZH_MARKER.sub(
        "БЗМЖ",
        _SZMZH_MARKER.sub("СЗМЖ", value),
    )
