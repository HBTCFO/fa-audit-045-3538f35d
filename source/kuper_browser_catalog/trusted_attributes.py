from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .matcher_models import (
    CandidateSignals,
    RequestedQuantity,
    ShoppingIntent,
    SubstitutionPolicy,
)
from .models import NormalizedCatalogOffer
from .text_normalization import (
    normalize_boundary_text,
    normalize_known_regulated_markers,
    normalize_phrase_grammar_text,
)


SAFETY_STOP_CODE = "safety_constraint_requires_manual_check"

_MEDICAL_SOURCE_PATTERN = re.compile(
    r"\b(?:"
    r"врач\w*|доктор\w*|педиатр\w*|терапевт\w*|"
    r"гастроэнтеролог\w*|эндокринолог\w*|аллерголог\w*|"
    r"иммунолог\w*|диетолог\w*|кардиолог\w*|невролог\w*"
    r")\b",
    re.IGNORECASE,
)
_MEDICAL_NEGATIVE_ACTION_PATTERN = re.compile(
    r"\b(?:"
    r"запрет\w*|запрещ\w*|"
    r"не\s+(?:разреш\w*|рекоменд\w*|совет\w*|"
    r"употребля\w*|пить|есть|кушать)|"
    r"исключ\w*|убра\w*|"
    r"отказ\w*(?:\s+от)?|воздерж\w*(?:\s+от)?|"
    r"огранич\w*(?:\s+употреблен\w*)?|"
    r"(?:рекоменд\w*|совет\w*|сказ\w*|попрос\w*)"
    r"(?:\s+\w+){0,5}\s+не\s+"
    r"(?:употребля\w*|пить|есть|кушать)"
    r")\b",
    re.IGNORECASE,
)

_MEDICAL_PATTERNS = (
    re.compile(r"\bаллерги\w*\b", re.IGNORECASE),
    re.compile(r"\bаллерген\w*\b", re.IGNORECASE),
    re.compile(r"\bанафилак\w*\b", re.IGNORECASE),
    re.compile(r"\bнепереносимост\w*\b", re.IGNORECASE),
    re.compile(
        r"\bне\s+(?:переношу|переносишь|переносит|переносим|"
        r"переносите|переносят|переносил(?:а|и)?|переносится)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bплохо\s+(?:переношу|переносишь|переносит|переносим|"
        r"переносите|переносят)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bне\s+мог(?:у|ут|ла|ли)\s+"
        r"(?:есть|пить|употреблять|кушать)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bне\s+мог(?:у|ут|ла|ли)\s+перенос\w*\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bопасн\w*\s+реакци\w*\s+на\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bцелиаки\w*\b", re.IGNORECASE),
    re.compile(r"\bпротивопоказ\w*\b", re.IGNORECASE),
    re.compile(
        r"\b(?:по\s+медицинск\w+\s+показани\w*|"
        r"по\s+состоянию\s+здоровья)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:врач\w*|доктор\w*|педиатр\w*)\b.{0,80}\b"
        r"(?:запрет\w*|запрещ\w*|исключ\w*|"
        r"не\s+разреш\w*|сказал\w*\s+не\s+"
        r"(?:есть|пить|употреблять)|не\s+рекоменду\w*|"
        r"велел\w*\s+не\s+(?:есть|пить|употреблять)|"
        r"назначил\w*\s+диет\w*\s+без)\b",
        re.IGNORECASE,
    ),
    # A medical authority and a negative consumption action may appear in
    # either order. Positive phrases such as "врач разрешил" and bare
    # "по рекомендации врача" deliberately contain no negative action.
    re.compile(
        r"\b(?:врач\w*|доктор\w*|педиатр\w*)\b.{0,120}\b"
        r"(?:"
        r"не\s+(?:разреш\w*|рекомендов\w*|"
        r"пить|есть|употреблять|кушать)|"
        r"рекомендов\w*\s+не\s+"
        r"(?:пить|есть|употреблять|кушать)|"
        r"запрет\w*|запрещ\w*|исключ\w*|"
        r"убра\w*.{0,40}\bиз\s+рацион\w*|"
        r"нельзя"
        r")\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:"
        r"не\s+(?:разреш\w*|рекомендов\w*|"
        r"пить|есть|употреблять|кушать)|"
        r"рекомендов\w*\s+не\s+"
        r"(?:пить|есть|употреблять|кушать)|"
        r"запрет\w*|запрещ\w*|исключ\w*|"
        r"убра\w*.{0,40}\bиз\s+рацион\w*|"
        r"нельзя"
        r")\b.{0,120}\b"
        r"(?:врач\w*|доктор\w*|педиатр\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bубра\w*\b.{0,80}\b"
        r"(?:врач\w*|доктор\w*|педиатр\w*)\b"
        r".{0,80}\bиз\s+рацион\w*\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:запрет\w*|запрещ\w*|исключ\w*|"
        r"не\s+разреш\w*|нельзя)\b.{0,120}\b"
        r"(?:по\s+здоровью|по\s+состоянию\s+здоровья|"
        r"по\s+медицинск\w+\s+показани\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:запрет\w*|запрещ\w*|исключ\w*)\b.{0,80}\b"
        r"(?:врач\w*|доктор\w*|педиатр\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bпо\s+назначени\w*\s+(?:врач\w*|доктор\w*|"
        r"педиатр\w*)\b.{0,80}\b(?:исключ\w*|не\s+"
        r"(?:есть|пить|употреблять)|запрет\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bмедицинск\w*\s+(?:запрет\w*|ограничени\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:диабет\w*|фенилкетонури\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:мне|ему|ей|реб[её]нку|нам)\s+нельзя\b"
        r".{0,80}\b(?:по\s+здоровью|по\s+медицинск\w+\s+"
        r"показани\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:мне|ему|ей|реб[её]нку|нам)\s+"
        r"(?:по\s+здоровью|по\s+медицинск\w+\s+показани\w*)\b"
        r".{0,80}\bнельзя\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bпо\s+здоровью\b.{0,80}\bнельзя\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bнельзя\b.{0,80}\b"
        r"(?:по\s+здоровью|по\s+медицинск\w+\s+показани\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bмне\s+нельзя\s+(?:лактоз\w*|глютен\w*)\b",
        re.IGNORECASE,
    ),
)
_FAT_PATTERN = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*%")
_AGE_PATTERN = re.compile(
    r"\bс\s+(\d+)\s*(месяц(?:а|ев)?|мес(?:яцев)?\.?|лет|года?|год)\b",
    re.IGNORECASE,
)
_PACKAGE_QUANTITY_PATTERN = re.compile(
    r"(?<!\d)(\d+(?:[.,]\d+)?)\s*"
    r"(мл|л|г|кг|шт\.?|штук(?:а|и)?|упаковк(?:а|и|у|ок)?)\b",
    re.IGNORECASE,
)
_REQUESTED_PACKAGES_PATTERN = re.compile(
    r"(?<!\d)(\d{1,2})\s*(упаковк(?:а|и|у|ок)?|пачк(?:а|и|у|ек)?)\b",
    re.IGNORECASE,
)

_FAMILY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "молоко",
        re.compile(
            r"\b(?:молок\w*|молоч\w*|сзмж|бзмж|"
            r"заменител\w*(?:\s+\w+){0,3}\s+"
            r"молочн\w*(?:\s+\w+){0,3}\s+жир\w*|"
            r"замен\w*(?:\s+\w+){0,3}\s+"
            r"молочн\w*(?:\s+\w+){0,3}\s+жир\w*)\b",
            re.IGNORECASE,
        ),
    ),
    ("огурцы", re.compile(r"\bогурц\w*\b", re.IGNORECASE)),
    ("кофе", re.compile(r"\bкофе\b", re.IGNORECASE)),
    (
        "рыба",
        re.compile(
            r"\b(?:рыб\w*|форел\w*|лосос\w*|с[её]мг\w*|"
            r"горбуш\w*|кет(?:а|ы|е|у|ой)\b|треск\w*|"
            r"минта[йяюем]\w*|скумбри\w*|сельд\w*|"
            r"сел[её]д\w*|тун(?:ец|ца|цу|цом|це)\b|"
            r"хек\w*|камбал\w*|судак\w*|сибас\w*|дорад\w*|"
            r"пикш\w*)\b",
            re.IGNORECASE,
        ),
    ),
    ("сосиски", re.compile(r"\bсосиск\w*\b", re.IGNORECASE)),
    ("каша", re.compile(r"\bкаш\w*\b", re.IGNORECASE)),
)

_APP_ATTRIBUTE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ультрапастеризованное",
        re.compile(r"\bультра[-\s]?пастеризованн\w*\b", re.IGNORECASE),
    ),
    (
        "пастеризованное",
        re.compile(
            r"(?<!ультра[-\s])\bпастеризованн\w*\b",
            re.IGNORECASE,
        ),
    ),
    (
        "стерилизованное",
        re.compile(r"\bстерилизованн\w*\b", re.IGNORECASE),
    ),
    ("топлёное", re.compile(r"\bтопл[её]н\w*\b", re.IGNORECASE)),
    (
        "безлактозное",
        re.compile(r"\bбезлактозн\w*\b", re.IGNORECASE),
    ),
    ("детское", re.compile(r"\bдетск\w*\b", re.IGNORECASE)),
    ("БЗМЖ", re.compile(r"\bбзмж\b", re.IGNORECASE)),
    ("СЗМЖ", re.compile(r"\bсзмж\b", re.IGNORECASE)),
    (
        "свежие",
        re.compile(
            r"\bсвеж(?:ий|ие|ая|ее|его|их|им|ими|ую|ей|ем|ему)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "маринованные",
        re.compile(
            r"\bмаринованн(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "солёные",
        re.compile(
            r"\bсол[её]н(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)\b",
            re.IGNORECASE,
        ),
    ),
    ("молотый", re.compile(r"\bмолот\w*\b", re.IGNORECASE)),
    (
        "растворимый",
        re.compile(r"\b(?:растворим|сублим)\w*\b", re.IGNORECASE),
    ),
    (
        "зерновой",
        re.compile(
            r"\bзернов\w*\b|\b(?:в\s+)?з[её]рн(?:о|а|е|ах|ами)\b",
            re.IGNORECASE,
        ),
    ),
    ("капсулы", re.compile(r"\bкапсул\w*\b", re.IGNORECASE)),
    ("филе", re.compile(r"\bфиле\b", re.IGNORECASE)),
    ("стейк", re.compile(r"\bстейк\w*\b", re.IGNORECASE)),
    (
        "охлаждённая",
        re.compile(r"\bохлажд[её]нн?\w*\b", re.IGNORECASE),
    ),
    (
        "замороженная",
        re.compile(
            r"\b(?:"
            r"замороженн\w*|морожен\w*|"
            r"свежеморожен\w*|свеже[-\s]?замороженн\w*"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    ("копчёная", re.compile(r"\bкопч[её]н\w*\b", re.IGNORECASE)),
    ("готовая", re.compile(r"\bготов\w*\b", re.IGNORECASE)),
)


def _clean_text(value: str, *, maximum: int) -> str:
    return normalize_known_regulated_markers(
        normalize_boundary_text(value, maximum=maximum)
    )


def safe_catalog_option_label(value: str) -> str:
    """Return bounded inert catalog text for an unknown-family option."""

    cleaned = _clean_text(value, maximum=90)
    return cleaned or "Вариант товара"


def requires_manual_safety_check(original_query: str) -> bool:
    cleaned = normalize_known_regulated_markers(
        normalize_phrase_grammar_text(
            original_query,
            maximum=500,
        )
    )
    if any(pattern.search(cleaned) for pattern in _MEDICAL_PATTERNS):
        return True
    return bool(
        _MEDICAL_SOURCE_PATTERN.search(cleaned)
        and _MEDICAL_NEGATIVE_ACTION_PATTERN.search(cleaned)
    )


def detect_product_family(original_query: str) -> str:
    cleaned = _clean_text(original_query, maximum=500)
    for family, pattern in _FAMILY_PATTERNS:
        if pattern.search(cleaned):
            return family
    return "товар"


def _normalized_number(raw: str) -> str:
    try:
        value = Decimal(raw.replace(",", "."))
    except InvalidOperation:
        return raw.replace(".", ",")
    formatted = format(value.normalize(), "f")
    return formatted.replace(".", ",")


def _age_attribute(query: str) -> tuple[str, int] | None:
    match = _AGE_PATTERN.search(query)
    if match is None:
        return None
    amount = int(match.group(1))
    unit = match.group(2).casefold()
    months = amount if unit.startswith("ме") else amount * 12
    if unit.startswith("ме"):
        return f"с {amount} месяцев", months
    return f"с {amount} лет", months


def _requested_quantity(query: str) -> RequestedQuantity | None:
    match = _REQUESTED_PACKAGES_PATTERN.search(query)
    if match is None:
        return None
    amount = int(match.group(1))
    if amount <= 0:
        return None
    return RequestedQuantity(
        raw=f"{amount} упаковок",
        quantity=float(amount),
        unit="шт",
    )


@dataclass(frozen=True)
class TrustedIntentBuilder:
    """Build persisted intent fields from the original query only.

    Provider prose is validated at the protocol boundary but is never copied
    into this application-owned representation.
    """

    def build(self, original_query: str) -> ShoppingIntent:
        query = _clean_text(original_query, maximum=500)
        family = detect_product_family(query)
        attributes: list[str] = []

        fat = _FAT_PATTERN.search(query)
        if fat is not None:
            attributes.append(
                f"жирность {_normalized_number(fat.group(1))}%"
            )

        age = _age_attribute(query)
        if age is not None:
            attributes.append(age[0])

        for label, pattern in _APP_ATTRIBUTE_PATTERNS:
            if pattern.search(query):
                attributes.append(label)

        package = _PACKAGE_QUANTITY_PATTERN.search(query)
        if package is not None:
            unit = package.group(2).casefold().rstrip(".")
            if not unit.startswith(("упаков", "пачк")):
                attributes.append(
                    f"{_normalized_number(package.group(1))} {unit}"
                )

        exact_only = bool(
            re.search(
                r"\b(?:без\s+замен|только\s+этот|не\s+заменять)\b",
                query,
                re.IGNORECASE,
            )
        )
        allow_substitutes = bool(
            re.search(
                r"\b(?:можно\s+замен\w*|допустим\w*\s+замен\w*)\b",
                query,
                re.IGNORECASE,
            )
        )
        substitution_policy = (
            SubstitutionPolicy.EXACT_ONLY
            if exact_only
            else SubstitutionPolicy.ALLOW_CLOSE_SUBSTITUTES
            if allow_substitutes
            else SubstitutionPolicy.UNSPECIFIED
        )
        safety_constraints = (
            (SAFETY_STOP_CODE,)
            if requires_manual_safety_check(query)
            else ()
        )
        return ShoppingIntent(
            original_query=query,
            product_type=family,
            explicit_attributes=tuple(dict.fromkeys(attributes)),
            preferences=(),
            safety_constraints=safety_constraints,
            requested_quantity=_requested_quantity(query),
            substitution_policy=substitution_policy,
            interpretation_confidence=1.0 if family != "товар" else 0.5,
            clarification_needed=False,
            clarification_question=None,
        )


@dataclass(frozen=True)
class TrustedAttributeBuilder:
    """Build visible matched attributes from verified inputs only."""

    def build(
        self,
        *,
        intent: ShoppingIntent,
        offer: NormalizedCatalogOffer,
        signals: CandidateSignals,
    ) -> tuple[str, ...]:
        query = intent.original_query
        name = offer.name
        values: list[str] = []
        family = detect_product_family(query)

        family_pattern = next(
            (
                pattern
                for known_family, pattern in _FAMILY_PATTERNS
                if known_family == family
            ),
            None,
        )
        if family_pattern is not None and family_pattern.search(name):
            values.append(family)

        requested_fat = _FAT_PATTERN.search(query)
        if requested_fat is not None and signals.fat_percent is not None:
            requested = Decimal(requested_fat.group(1).replace(",", "."))
            actual = Decimal(str(signals.fat_percent))
            if requested == actual:
                values.append(
                    f"жирность {_normalized_number(requested_fat.group(1))}%"
                )

        requested_age = _age_attribute(query)
        if (
            requested_age is not None
            and signals.child_age_restriction is not None
            and requested_age[1]
            == signals.child_age_restriction.minimum_age_months
        ):
            values.append(requested_age[0])

        for label, pattern in _APP_ATTRIBUTE_PATTERNS:
            if pattern.search(query) and pattern.search(name):
                values.append(label)

        requested_package = _PACKAGE_QUANTITY_PATTERN.search(query)
        if requested_package is not None:
            requested_text = (
                f"{_normalized_number(requested_package.group(1))} "
                f"{requested_package.group(2).casefold().rstrip('.')}"
            )
            sources = " ".join(
                value
                for value in (
                    offer.volume_from_name_raw,
                    offer.volume_raw,
                )
                if value
            )
            if (
                re.sub(r"\s+", "", requested_text.casefold())
                in re.sub(r"\s+", "", sources.casefold())
            ):
                values.append(requested_text)

        return tuple(dict.fromkeys(values))
