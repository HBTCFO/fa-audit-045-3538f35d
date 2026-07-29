from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from .text_normalization import (
    normalize_known_regulated_markers,
    normalize_phrase_grammar_text,
)


class SzmzhQueryState(str, Enum):
    """Application-owned interpretation of an explicit СЗМЖ request."""

    UNSPECIFIED = "unspecified"
    FORBIDDEN = "forbidden"
    PERMITTED = "permitted"
    REQUIRED = "required"
    CLARIFICATION_REQUIRED = "clarification_required"


def _normalized_query_text(value: str) -> str:
    return normalize_known_regulated_markers(
        normalize_phrase_grammar_text(value, casefold=True)
    ).casefold()


def parse_szmzh_query_state(value: str) -> SzmzhQueryState:
    """Interpret only explicit, application-owned СЗМЖ language.

    A plain product phrase such as ``молоко СЗМЖ`` is a requirement.
    Questions and contradictory instructions are deliberately not guessed.
    """

    text = _normalized_query_text(value)
    has_szmzh = re.search(r"\bсзмж\b", text) is not None
    has_bzmzh = re.search(r"\bбзмж\b", text) is not None
    substitute_words = (
        r"(?:"
        r"(?:растительн\w*\s+)?заменител\w*"
        r"(?:\s+\w+){0,3}\s+молочн\w*"
        r"(?:\s+\w+){0,3}\s+жир\w*|"
        r"замен\w*(?:\s+\w+){0,3}\s+молочн\w*"
        r"(?:\s+\w+){0,3}\s+жир\w*"
        r")"
    )
    mentions_substitute = bool(
        re.search(rf"\b{substitute_words}\b", text, re.IGNORECASE)
    )
    marker = rf"(?:сзмж|{substitute_words})"
    interrogative = bool(
        re.search(
            r"\b(?:можно|допустим\w*|разреш\w*)\s+ли\b"
            rf".{{0,50}}\b{marker}\b",
            text,
            re.IGNORECASE,
        )
        or re.search(
            rf"\b{marker}\b"
            r".{0,50}\b(?:можно|допустим\w*|разреш\w*)\s+ли\b",
            text,
            re.IGNORECASE,
        )
        or (
            "?" in text
            and (has_szmzh or mentions_substitute)
        )
    )
    selection_verbs = (
        r"(?:покупа\w*|выбира\w*|предлага\w*|включа\w*|"
        r"класть|добавля\w*|брать|использова\w*)"
    )
    forbidden_patterns = (
        rf"\bбез(?:\s+\w+){{0,5}}\s+{marker}\b",
        rf"\bне\s+(?:с\s+)?{marker}\b",
        rf"\bне\s+{selection_verbs}\b.{{0,60}}\b{marker}\b",
        rf"\b{marker}\b.{{0,60}}\bне\s+{selection_verbs}\b",
        rf"\bникак\w*\b.{{0,40}}\b{marker}\b",
        rf"\b{marker}\b.{{0,40}}\bни\s+в\s+коем\s+случа\w*\b",
        rf"\bотказ\w*\s+от\b.{{0,40}}\b{marker}\b",
        rf"\bпротив\b.{{0,40}}\b{marker}\b",
        rf"\bне\s+(?:хочу|надо|нуж\w*|подход\w*)\b"
        rf".{{0,80}}\b{marker}\b",
        rf"\bне\s+(?:допуска\w*|разреш\w*|содерж\w*)\b"
        rf".{{0,80}}\b{marker}\b",
        rf"\b{marker}\b.{{0,80}}\b"
        r"(?:мне\s+)?не\s+(?:подход\w*|нуж\w*|надо|хочу)\b",
        rf"\bне\s+долж\w*(?:\s+\w+){{0,4}}\s+{marker}\b",
        rf"\b{marker}\b.{{0,40}}\b"
        r"(?:нельзя|исключ\w*|избега\w*|убра\w*|"
        r"под\s+запрет\w*|недопустим\w*|"
        r"не\s+(?:допуска\w*|допустим\w*|разреш\w*|"
        r"требу\w*))\b",
        rf"\b(?:исключ\w*|избега\w*|убра\w*|запрет\w*)\b"
        rf".{{0,60}}\b{marker}\b",
        rf"\b{marker}\b"
        r"(?:\s+(?!не\b)\w+){0,4}\s+запрещ\w*\b",
    )
    forbidden = has_bzmzh or any(
        re.search(pattern, text, re.IGNORECASE)
        for pattern in forbidden_patterns
    )
    permitted = bool(
        re.search(
            rf"\b(?:можно\s+(?!ли\b)(?:с\s+)?{marker}|"
            rf"{marker}\s+"
            r"(?:можно|допустим\w*|допуска\w*|разреш\w*)|"
            r"(?<!не\s)(?:можно|допустим\w*|допуска\w*|"
            rf"разреш\w*)\s+(?:с\s+)?{marker}|"
            rf"{marker}\s+не\s+запрещ\w*|"
            rf"не\s+запрещ\w*\s+{marker}|"
            rf"(?:может|могут)\s+быть\s+с\s+{marker}|"
            rf"{marker}\s+подойд\w*)\b",
            text,
            re.IGNORECASE,
        )
        or re.search(
            rf"\b{marker}\b.{{0,50}}\bно\s+"
            r"(?:можно|допустим\w*|допуска\w*|разреш\w*)\b",
            text,
            re.IGNORECASE,
        )
    )
    required_directive = bool(
        re.search(
            r"(?<!не\s)\b(?:только|нуж(?:ен|на|но|ны)|"
            r"обязательн\w*|требу\w*)\b"
            r"(?:\s+(?!без\b)\w+){0,5}\s+"
            rf"{marker}\b",
            text,
            re.IGNORECASE,
        )
        or re.search(
            rf"\b{marker}\b"
            r".{0,35}(?<!не\s)\b(?:только|обязательн\w*|"
            r"требу\w*|нуж\w*)\b",
            text,
            re.IGNORECASE,
        )
    )

    if interrogative:
        return SzmzhQueryState.CLARIFICATION_REQUIRED
    if (
        (has_bzmzh and (has_szmzh or permitted or required_directive))
        or (forbidden and (permitted or required_directive))
        or (permitted and required_directive)
    ):
        return SzmzhQueryState.CLARIFICATION_REQUIRED
    if forbidden:
        return SzmzhQueryState.FORBIDDEN
    if permitted:
        return SzmzhQueryState.PERMITTED
    if required_directive or has_szmzh or mentions_substitute:
        return SzmzhQueryState.REQUIRED
    return SzmzhQueryState.UNSPECIFIED


@dataclass(frozen=True)
class UserVariantDecision:
    """Trusted in-memory answer; never serialized into a public job."""

    allowed_group_ids: tuple[str, ...] = ()
    choose_best: bool = False
    szmzh_state: SzmzhQueryState | None = None


@dataclass(frozen=True)
class InternalClarificationOption:
    """App-owned label and its private typed effect."""

    label: str
    decision: UserVariantDecision


@dataclass(frozen=True)
class InternalClarificationRequest:
    """Safe request passed from the pipeline to the local job controller."""

    line_id: str
    question: str
    options: tuple[InternalClarificationOption, ...]


class ClarificationFlowError(RuntimeError):
    """Control-flow signal that must never become an unresolved product."""


class ClarificationCancelledError(ClarificationFlowError):
    pass


class ClarificationExpiredError(ClarificationFlowError):
    pass


class InvalidClarificationDecisionError(ClarificationFlowError):
    pass
