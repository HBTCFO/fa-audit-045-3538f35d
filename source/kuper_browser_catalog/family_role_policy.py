"""Authoritative app-owned product-family role policy.

The current scope is intentionally narrow. A candidate can use cucumber
freshness from any source only when its title is positively recognised as a
standalone cucumber product. Composite and unknown roles fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re

from .text_normalization import (
    normalize_boundary_text,
    normalize_phrase_grammar_text,
)


class ProviderFamilyRole(str, Enum):
    """App-owned role of a provider title in the current family scope."""

    STANDALONE = "standalone"
    COMPOSITE = "composite"
    INGREDIENT_MENTION = "ingredient_mention"
    PROCESSED = "processed"
    UNKNOWN = "unknown"


class CucumberBaseProductRole(str, Enum):
    """Application-owned answer to "what base product is this?"."""

    STANDALONE_CUCUMBER = "standalone_cucumber"
    COMPOSITE = "composite"
    INGREDIENT_MENTION = "ingredient_mention"
    UNRELATED = "unrelated"
    UNKNOWN = "unknown"


class CucumberProcessingState(str, Enum):
    """Application-owned processing state, independent from base product."""

    FRESH = "fresh"
    PICKLED = "pickled"
    SALTED = "salted"
    LIGHTLY_SALTED = "lightly_salted"
    FERMENTED = "fermented"
    CANNED = "canned"
    BARREL = "barrel"
    BRINED = "brined"
    OTHER_PROCESSED = "other_processed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class CucumberTitleSemantics:
    base_product_role: CucumberBaseProductRole
    processing_state: CucumberProcessingState


_CUCUMBER_HEADS = frozenset(
    {"огурец", "огурцы", "корнишон", "корнишоны"}
)
_CUCUMBER_TOKEN = re.compile(
    r"\b(?:"
    r"огур(?:ец|цы|ца|цов|цом|цами|цах)|"
    r"корнишон(?:ы|а|ов|ом|ами|ах)?"
    r")\b"
)
_ADJECTIVE_ENDING = (
    r"(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому|"
    r"ий|ие|яя|ее|его|их|им|ими|юю|ей|ем|ему)"
)
_CUCUMBER_PICKLED_MARKER = re.compile(
    rf"\bмаринованн{_ADJECTIVE_ENDING}\b"
)
_CUCUMBER_SALTED_MARKER = re.compile(
    r"\b(?:"
    rf"сол[её]н{_ADJECTIVE_ENDING}"
    r")\b"
)
_CUCUMBER_LIGHTLY_SALTED_MARKER = re.compile(
    r"\b(?:"
    rf"(?:малосол[её]н|малосольн){_ADJECTIVE_ENDING}|"
    rf"слабосол[её]н{_ADJECTIVE_ENDING}"
    r")\b"
)
_CUCUMBER_FERMENTED_MARKER = re.compile(
    rf"\bквашен{_ADJECTIVE_ENDING}\b"
)
_CUCUMBER_CANNED_MARKER = re.compile(
    rf"\bконсервированн{_ADJECTIVE_ENDING}\b"
)
_CUCUMBER_BARREL_MARKER = re.compile(
    rf"\bбочков{_ADJECTIVE_ENDING}\b"
)
_CUCUMBER_BRINED_MARKER = re.compile(
    r"\bрассол(?:е|а|ом)?\b"
)
_CUCUMBER_OTHER_PROCESSED_MARKER = re.compile(
    r"\b(?:"
    r"засол(?:а|е|ом)?|"
    r"солень(?:е|я|ев|ям|ями|ях)"
    r")\b"
)
_CUCUMBER_FRESH_MARKER = re.compile(
    r"\bсвеж(?:ий|ие|ая|ее|его|их|им|ими|ую|ей|ем|ему)\b"
)
_CUCUMBER_INGREDIENT_HEAD = re.compile(
    r"^(?:"
    r"соус\w*|"
    r"закуск\w*|"
    r"сэндвич\w*|"
    r"ролл\w*|"
    r"йогурт\w*|"
    r"напиток\w*|"
    r"маск\w*"
    r")\b"
)
_CUCUMBER_SECOND_PRODUCT = re.compile(
    r"\b(?:"
    r"помидор(?:ы|а|ов|ом|ами|ах)?|"
    r"томат(?:ы|а|ов|ом|ами|ах)?|"
    r"пер(?:ец|цы|ца|цев|цем|цами|цах)|"
    r"лук(?:а|ом|ом|и)?|"
    r"капуст(?:а|ы|у|ой|е)|"
    r"гриб(?:ы|а|ов|ом|ами|ах)?|"
    r"морков(?:ь|и|ью)|"
    r"чеснок(?:а|ом)?|"
    r"кабач(?:ок|ки|ка|ков|ком|ками|ках)|"
    r"баклажан(?:ы|а|ов|ом|ами|ах)?|"
    r"св[её]кл(?:а|ы|у|ой|е)"
    r")\b"
)
_CUCUMBER_EXPLICIT_COMPOSITE_MARKER = re.compile(
    r"\b(?:"
    r"набор\w*|"
    r"салат\w*|"
    r"смес\w*|"
    r"соус\w*|"
    r"закуск\w*|"
    r"ассорти|"
    r"микс\w*|"
    r"дуэт\w*|"
    r"трио|"
    r"коктейл\w*|"
    r"и|"
    r"с|"
    r"со"
    r")\b"
)
_CUCUMBER_COMPOSITE_SYMBOL = re.compile(r"[+&/]")
_CUCUMBER_STANDALONE_MODIFIER = re.compile(
    r"(?:"
        rf"(?:короткоплодн|среднеплодн|длинноплодн|пупырчат|"
        rf"тепличн|грунтов|парников|гладк|колюч|отборн|"
        rf"фасованн|мыт|хрустящ){_ADJECTIVE_ENDING}|"
    rf"(?:фермерск|бакинск|луховицк){_ADJECTIVE_ENDING}|"
    r"свеж(?:ий|ие|ая|ее|его|их|им|ими|ую|ей|ем|ему)|"
    r"мини|"
    r"корнишон(?:ы|а|ов|ом|ами|ах)?|"
    r"\d+(?:[.,]\d+)?|"
    r"г|гр|кг|"
    r"шт|штук(?:а|и|у)?|"
    r"уп|упак(?:овка|овки|овку|овок|овке)?|"
    r"пакет(?:а|ы|ов|ом|ами|ах)?|"
    r"подложк(?:а|и|у|е|ой|ами|ах)|"
    r"лоток|лотк(?:а|и|ов|ом|ами|ах)|"
    r"парти(?:я|и|ю|ей|ями|ях)"
    r")\Z"
)
_CUCUMBER_PROCESSING_TOKEN = re.compile(
    r"(?:"
    rf"маринованн{_ADJECTIVE_ENDING}|"
    rf"сол[её]н{_ADJECTIVE_ENDING}|"
    rf"(?:малосол[её]н|малосольн){_ADJECTIVE_ENDING}|"
    rf"слабосол[её]н{_ADJECTIVE_ENDING}|"
    rf"квашен{_ADJECTIVE_ENDING}|"
    rf"консервированн{_ADJECTIVE_ENDING}|"
    rf"бочков{_ADJECTIVE_ENDING}|"
    r"рассол(?:е|а|ом)?|"
    r"засол(?:а|е|ом)?|"
    r"солень(?:е|я|ев|ям|ями|ях)"
    r")\Z"
)
_CUCUMBER_KNOWN_BRAND_TOKEN = re.compile(
    r"(?:"
    r"green|ribbon|соток|кубань|продукт|моя|цена|"
    r"дядя|ваня|скатерть|самобранка|меленъ|"
    r"бондюэль|bonduelle|лютик|дядюшка|ваня|"
    r"[a-zа-яё]"
    r")\Z"
)
_CUCUMBER_PROCESSING_PREPOSITION = frozenset({"в"})


def classify_cucumber_processing_state(
    name: str,
) -> CucumberProcessingState:
    """Classify only whole-token processing forms.

    Arbitrary suffixes are deliberately not accepted: ``свежемаринованные``
    is one unknown compound, not positive evidence of either state.
    """

    text = normalize_boundary_text(name, casefold=True)
    if _CUCUMBER_PICKLED_MARKER.search(text) is not None:
        return CucumberProcessingState.PICKLED
    if _CUCUMBER_BARREL_MARKER.search(text) is not None:
        return CucumberProcessingState.BARREL
    if _CUCUMBER_BRINED_MARKER.search(text) is not None:
        return CucumberProcessingState.BRINED
    if _CUCUMBER_LIGHTLY_SALTED_MARKER.search(text) is not None:
        return CucumberProcessingState.LIGHTLY_SALTED
    if _CUCUMBER_SALTED_MARKER.search(text) is not None:
        return CucumberProcessingState.SALTED
    if _CUCUMBER_FERMENTED_MARKER.search(text) is not None:
        return CucumberProcessingState.FERMENTED
    if _CUCUMBER_CANNED_MARKER.search(text) is not None:
        return CucumberProcessingState.CANNED
    if _CUCUMBER_OTHER_PROCESSED_MARKER.search(text) is not None:
        return CucumberProcessingState.OTHER_PROCESSED
    if _CUCUMBER_FRESH_MARKER.search(text) is not None:
        return CucumberProcessingState.FRESH
    return CucumberProcessingState.UNKNOWN


def classify_cucumber_title_semantics(name: str) -> CucumberTitleSemantics:
    """Return independent base-product and processing dimensions."""

    boundary_name = normalize_boundary_text(name, casefold=True)
    processing = classify_cucumber_processing_state(boundary_name)
    cucumber_present = _CUCUMBER_TOKEN.search(boundary_name) is not None
    if (
        _CUCUMBER_INGREDIENT_HEAD.search(boundary_name) is not None
        and cucumber_present
    ):
        return CucumberTitleSemantics(
            CucumberBaseProductRole.INGREDIENT_MENTION,
            processing,
        )
    if not cucumber_present:
        return CucumberTitleSemantics(
            CucumberBaseProductRole.UNRELATED,
            processing,
        )
    if (
        _CUCUMBER_EXPLICIT_COMPOSITE_MARKER.search(boundary_name)
        is not None
        or _CUCUMBER_COMPOSITE_SYMBOL.search(boundary_name) is not None
        or _CUCUMBER_SECOND_PRODUCT.search(boundary_name) is not None
    ):
        return CucumberTitleSemantics(
            CucumberBaseProductRole.COMPOSITE,
            processing,
        )

    grammar_name = normalize_phrase_grammar_text(
        boundary_name,
        casefold=True,
    )
    tokens = grammar_name.split()
    if not tokens or tokens[0] not in _CUCUMBER_HEADS:
        return CucumberTitleSemantics(
            CucumberBaseProductRole.UNKNOWN,
            processing,
        )

    if all(
        (
            _CUCUMBER_STANDALONE_MODIFIER.fullmatch(token) is not None
            or _CUCUMBER_PROCESSING_TOKEN.fullmatch(token) is not None
            or _CUCUMBER_KNOWN_BRAND_TOKEN.fullmatch(token) is not None
            or token in _CUCUMBER_PROCESSING_PREPOSITION
        )
        for token in tokens[1:]
    ):
        return CucumberTitleSemantics(
            CucumberBaseProductRole.STANDALONE_CUCUMBER,
            processing,
        )
    return CucumberTitleSemantics(
        CucumberBaseProductRole.UNKNOWN,
        processing,
    )


def classify_provider_family_role(
    *,
    family: str,
    name: str,
) -> ProviderFamilyRole:
    """Classify a title using positive standalone grammar.

    Missing composite markers are not proof. Unrecognised titles stay
    unknown and cannot use critical family meaning from any source.
    """

    if family != "огурцы":
        return ProviderFamilyRole.UNKNOWN
    semantics = classify_cucumber_title_semantics(name)
    if (
        semantics.base_product_role
        is CucumberBaseProductRole.INGREDIENT_MENTION
    ):
        return ProviderFamilyRole.INGREDIENT_MENTION
    if (
        semantics.base_product_role is CucumberBaseProductRole.COMPOSITE
    ):
        return ProviderFamilyRole.COMPOSITE
    if (
        semantics.base_product_role
        is not CucumberBaseProductRole.STANDALONE_CUCUMBER
    ):
        return ProviderFamilyRole.UNKNOWN
    if semantics.processing_state in {
        CucumberProcessingState.PICKLED,
        CucumberProcessingState.SALTED,
        CucumberProcessingState.LIGHTLY_SALTED,
        CucumberProcessingState.FERMENTED,
        CucumberProcessingState.CANNED,
        CucumberProcessingState.BARREL,
        CucumberProcessingState.BRINED,
        CucumberProcessingState.OTHER_PROCESSED,
    }:
        return ProviderFamilyRole.PROCESSED
    return ProviderFamilyRole.STANDALONE


def has_standalone_provider_family_role(
    *,
    family: str,
    name: str,
) -> bool:
    """Return true only for a positively recognised standalone title."""

    return (
        family == "огурцы"
        and classify_cucumber_title_semantics(name).base_product_role
        is CucumberBaseProductRole.STANDALONE_CUCUMBER
    )


__all__ = [
    "ProviderFamilyRole",
    "CucumberBaseProductRole",
    "CucumberProcessingState",
    "CucumberTitleSemantics",
    "classify_cucumber_processing_state",
    "classify_cucumber_title_semantics",
    "classify_provider_family_role",
    "has_standalone_provider_family_role",
]
