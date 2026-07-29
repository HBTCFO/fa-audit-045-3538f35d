from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from .matcher_models import (
    CandidateSignals,
    ChildAgeRestriction,
    MilkFatSubstitute,
    MilkProcessingMethod,
)
from .text_normalization import (
    normalize_boundary_text,
    normalize_known_regulated_markers,
)


FAT_PERCENT_PATTERN = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*%")
CHILD_AGE_PATTERN = re.compile(
    r"\bс\s+(\d+)\s*"
    r"(месяц(?:а|ев)?|мес(?:яцев)?\.?|лет|года?|год)\b",
    re.IGNORECASE,
)
RAW_MARKER_PATTERN = re.compile(r"(?<![А-ЯЁA-Z0-9])[А-ЯЁA-Z]{2,8}(?![А-ЯЁA-Z0-9])")
KNOWN_MILK_FAT_MARKERS = {"БЗМЖ", "СЗМЖ"}
MILK_FAT_SUBSTITUTE_PHRASE = (
    r"заменител\w*(?:\s+\w+){0,4}\s+"
    r"молочн\w*(?:\s+\w+){0,4}\s+жир\w*"
)
MILK_FAT_REPLACEMENT_PHRASE = (
    r"(?:частичн\w*\s+)?замен\w*(?:\s+\w+){0,3}\s+"
    r"молочн\w*(?:\s+\w+){0,3}\s+жир\w*"
    r"(?:\s+\w+){0,3}\s+растительн\w*"
    r"(?:\s+(?:жир\w*|масл\w*))?"
)
PLANT_FAT_ADDITION_PHRASE = (
    r"добавлен\w*(?:\s+\w+){0,3}\s+"
    r"растительн\w*\s+жир\w*"
)
MILK_FAT_REPLACED_PASSIVE_PHRASE = (
    r"молочн\w*\s+жир\w*(?:\s+частичн\w*)?\s+"
    r"замен\w*\s+растительн\w*(?:\s+жир\w*)?"
)
PLANT_ORIGIN_FAT_PHRASE = (
    r"жир\w*\s+растительн\w*\s+происхожден\w*"
)
MILK_CONTEXT_PATTERN = re.compile(
    r"\b(?:молок\w*|молоч\w*|молокосодерж\w*)\b",
    re.IGNORECASE,
)
NO_MILK_FAT_SUBSTITUTE_PATTERN = re.compile(
    rf"\b(?:без(?:\s+\w+){{0,4}}\s+|"
    rf"не\s+содерж\w*(?:\s+\w+){{0,3}}\s+)"
    rf"(?:{MILK_FAT_SUBSTITUTE_PHRASE}|"
    rf"{MILK_FAT_REPLACEMENT_PHRASE}|"
    rf"{PLANT_FAT_ADDITION_PHRASE}|"
    rf"растительн\w*\s+жир\w*)\b",
    re.IGNORECASE,
)
CONTAINS_MILK_FAT_SUBSTITUTE_PATTERN = re.compile(
    rf"(?:\bс(?:\s+\w+){{0,3}}\s+"
    rf"{MILK_FAT_SUBSTITUTE_PHRASE}\b|"
    rf"(?<!не\s)\bсодерж\w*(?:\s+\w+){{0,4}}\s+"
    rf"{MILK_FAT_SUBSTITUTE_PHRASE}\b|"
    rf"(?<!не\s)\bсодерж\w*(?:\s+\w+){{0,4}}\s+"
    rf"{PLANT_ORIGIN_FAT_PHRASE}\b|"
    rf"\b{MILK_FAT_SUBSTITUTE_PHRASE}\b|"
    rf"\bс(?:\s+\w+){{0,3}}\s+"
    rf"{MILK_FAT_REPLACEMENT_PHRASE}\b|"
    rf"\bс\s+{PLANT_FAT_ADDITION_PHRASE}\b|"
    rf"\b{MILK_FAT_REPLACED_PASSIVE_PHRASE}\b)",
    re.IGNORECASE,
)
PLANT_FAT_PATTERN = re.compile(
    r"\bс\s+растительн\w*\s+жир\w*\b",
    re.IGNORECASE,
)
SUSPECTED_MILK_FAT_MARKER_PATTERN = re.compile(
    r"(?<![А-ЯЁA-Z0-9])(?:"
    r"ЗМЖ|[СC]МЖ|[СC]ЗМ|"
    r"[СC]3[МM]Ж|[БB]3[МM]Ж|"
    r"З[.\s_\-/‐‑‒–—―]*М[.\s_\-/‐‑‒–—―]*Ж\.?|"
    r"[СC][.\s_\-/‐‑‒–—―]*З"
    r"[.\s_\-/‐‑‒–—―]*[МM][.\s_\-/‐‑‒–—―]*Ж\.?"
    r")(?![А-ЯЁA-Z0-9])",
    re.IGNORECASE,
)
ULTRA_PASTEURIZED_PATTERN = re.compile(
    r"\bультра[-\s]?пастеризованн\w*\b",
    re.IGNORECASE,
)
PASTEURIZED_PATTERN = re.compile(
    r"\bпастеризованн\w*\b",
    re.IGNORECASE,
)
STERILIZED_PATTERN = re.compile(
    r"\bстерилизованн\w*\b",
    re.IGNORECASE,
)
BAKED_PATTERN = re.compile(r"\bтопл[её]н\w*\b", re.IGNORECASE)
LACTOSE_FREE_PATTERN = re.compile(r"\bбезлактозн\w*\b", re.IGNORECASE)
CHILD_PRODUCT_PATTERN = re.compile(r"\bдетск\w*\b", re.IGNORECASE)
VITAMIN_ENRICHED_PATTERN = re.compile(
    r"\b(?:витаминизированн\w*|обогащ[её]нн?\w*)\b",
    re.IGNORECASE,
)

VARIANT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("топлёное", BAKED_PATTERN),
    (
        "ультрапастеризованное",
        ULTRA_PASTEURIZED_PATTERN,
    ),
    (
        "пастеризованное",
        PASTEURIZED_PATTERN,
    ),
    (
        "стерилизованное",
        STERILIZED_PATTERN,
    ),
    ("детское", CHILD_PRODUCT_PATTERN),
    (
        "витаминизированное",
        VITAMIN_ENRICHED_PATTERN,
    ),
    ("питьевое", re.compile(r"\bпитьев\w*\b", re.IGNORECASE)),
    (
        "нормализованное",
        re.compile(r"\bнормализованн\w*\b", re.IGNORECASE),
    ),
)

FLAVOR_WORDS = (
    "клубника",
    "черника",
    "ваниль",
    "персик",
    "вишня",
    "малина",
)


def _canonical_regulated_marker(value: str) -> str:
    """Normalize confusables only inside the two regulated abbreviations."""

    upper = value.upper()
    if re.fullmatch(r"[СC]ЗМЖ", upper):
        return "СЗМЖ"
    if re.fullmatch(r"[БB]ЗМЖ", upper):
        return "БЗМЖ"
    return upper


def _decimal_to_float(raw: str) -> float | None:
    try:
        return float(Decimal(raw.replace(",", ".")))
    except (InvalidOperation, ValueError):
        return None


class CandidateSignalExtractor:
    """Extract explicit facts from a product name without ranking or inference."""

    def extract(self, name: str) -> CandidateSignals:
        if not isinstance(name, str):
            raise TypeError("Product name must be a string.")

        warnings: list[str] = []
        fat_matches = FAT_PERCENT_PATTERN.findall(name)
        fat_percent = (
            _decimal_to_float(fat_matches[0]) if fat_matches else None
        )
        if len(set(fat_matches)) > 1:
            warnings.append("multiple_fat_percent_values")

        marker_text = normalize_known_regulated_markers(
            normalize_boundary_text(name)
        )
        suspected_markers = tuple(
            dict.fromkeys(
                match.group(0).upper()
                for match in SUSPECTED_MILK_FAT_MARKER_PATTERN.finditer(
                    marker_text
                )
            )
        )
        detected_markers = tuple(
            _canonical_regulated_marker(marker)
            for marker in RAW_MARKER_PATTERN.findall(marker_text)
        )
        raw_markers = tuple(
            dict.fromkeys(
                (
                    *detected_markers,
                    *suspected_markers,
                    *(
                        _canonical_regulated_marker(marker)
                        for marker in re.findall(
                            r"(?<!\w)(?:[бБB]|[сСC])змж(?!\w)",
                            marker_text,
                            re.IGNORECASE,
                        )
                    ),
                )
            )
        )
        phrase_evidence = (
            CONTAINS_MILK_FAT_SUBSTITUTE_PATTERN.search(marker_text)
            is not None
            or (
                MILK_CONTEXT_PATTERN.search(marker_text) is not None
                and PLANT_FAT_PATTERN.search(marker_text) is not None
            )
        )
        has_no_substitute = (
            "БЗМЖ" in raw_markers
            or NO_MILK_FAT_SUBSTITUTE_PATTERN.search(marker_text)
            is not None
        )
        has_substitute = (
            "СЗМЖ" in raw_markers
            or (
                phrase_evidence
                and NO_MILK_FAT_SUBSTITUTE_PATTERN.search(marker_text)
                is None
            )
        )
        if has_no_substitute and has_substitute:
            # Fail closed: a verified СЗМЖ marker must keep its consent
            # consequence even when the catalog name is contradictory.
            milk_fat_substitute = MilkFatSubstitute.CONTAINS
            warnings.append("conflicting_milk_fat_markers")
        elif has_no_substitute:
            milk_fat_substitute = MilkFatSubstitute.NONE
        elif has_substitute:
            milk_fat_substitute = MilkFatSubstitute.CONTAINS
        elif suspected_markers:
            milk_fat_substitute = MilkFatSubstitute.SUSPECTED
            warnings.append("suspected_milk_fat_marker")
        else:
            milk_fat_substitute = MilkFatSubstitute.UNKNOWN

        for marker in raw_markers:
            if marker not in KNOWN_MILK_FAT_MARKERS:
                warnings.append(f"unknown_marker:{marker}")

        child_age: ChildAgeRestriction | None = None
        age_match = CHILD_AGE_PATTERN.search(name)
        if age_match:
            value = int(age_match.group(1))
            unit = age_match.group(2).casefold()
            months = value if unit.startswith("ме") else value * 12
            child_age = ChildAgeRestriction(
                raw=age_match.group(0),
                minimum_age_months=months,
            )

        if ULTRA_PASTEURIZED_PATTERN.search(name):
            processing_method = MilkProcessingMethod.ULTRA_PASTEURIZED
        elif PASTEURIZED_PATTERN.search(name):
            processing_method = MilkProcessingMethod.PASTEURIZED
        elif STERILIZED_PATTERN.search(name):
            processing_method = MilkProcessingMethod.STERILIZED
        else:
            processing_method = MilkProcessingMethod.UNKNOWN

        baked = BAKED_PATTERN.search(name) is not None
        lactose_free = LACTOSE_FREE_PATTERN.search(name) is not None
        child_product = (
            CHILD_PRODUCT_PATTERN.search(name) is not None
            or child_age is not None
        )
        vitamin_enriched = (
            VITAMIN_ENRICHED_PATTERN.search(name) is not None
        )

        variants: list[str] = []
        for canonical, pattern in VARIANT_PATTERNS:
            if pattern.search(name):
                variants.append(canonical)
        name_casefold = name.casefold()
        for flavor in FLAVOR_WORDS:
            if re.search(rf"\b{re.escape(flavor)}\w*\b", name_casefold):
                variants.append(f"вкус: {flavor}")

        return CandidateSignals(
            fat_percent=fat_percent,
            milk_fat_substitute=milk_fat_substitute,
            processing_method=processing_method,
            baked=baked,
            lactose_free=lactose_free,
            child_product=child_product,
            vitamin_enriched=vitamin_enriched,
            child_age_restriction=child_age,
            product_variant=tuple(dict.fromkeys(variants)),
            raw_markers=raw_markers,
            signal_warnings=tuple(dict.fromkeys(warnings)),
        )
