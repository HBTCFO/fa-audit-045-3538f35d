from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from .family_role_policy import (
    CucumberBaseProductRole,
    CucumberProcessingState,
    classify_cucumber_title_semantics,
    has_standalone_provider_family_role,
)
from .matcher_models import CandidateClassification, ShoppingIntent
from .text_normalization import normalize_boundary_text
from .trusted_attributes import safe_catalog_option_label
from .variant_models import (
    CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
    VariantCandidateInput,
    VariantClarification,
    VariantClarificationOption,
    VariantGroup,
    VariantIntentConstraints,
    VariantIntentStatus,
    VariantResolutionStatus,
)


APP_CLARIFICATION_QUESTION = "Какой вариант вам нужен?"
APP_CHOOSE_BEST_LABEL = "Неважно — выберите выгоднее"

_USABLE_CLASSIFICATIONS = {
    CandidateClassification.EXACT_MATCH,
    CandidateClassification.ACCEPTABLE_SUBSTITUTE,
}
_UNRESOLVED_CRITICAL_VARIANT_CODES = {
    "огурцы": frozenset({"unknown"}),
    "кофе": frozenset({"unknown"}),
}

_FROZEN_FISH_PATTERN = (
    r"\b(?:замороженн\w*|морожен\w*|свежеморожен\w*|"
    r"свеже[-\s]?замороженн\w*)\b"
)
_CHILLED_FISH_PATTERN = (
    r"\bохлажд[её]нн?\w*\b|\bсвеж(?!е(?:мор|замор))\w*\b"
)
_INSTANT_COFFEE_PATTERN = r"\b(?:растворим|сублим)\w*\b"
_BEANS_COFFEE_PATTERN = (
    r"\bзернов\w*\b|\b(?:в\s+)?з[её]рн(?:о|а|е|ах|ами)\b"
)
_PREPARED_FISH_PATTERN = (
    r"\b(?:готов\w*|копч[её]н\w*|сол[её]н\w*)\b"
)
_CUCUMBER_FRESH_CONFLICT_PATTERN = (
    r"\b(?:"
    r"малосол\w*|"
    r"слабосол\w*|"
    r"рассол\w*|"
    r"квашен\w*|"
    r"консерв\w*|"
    r"бочков\w*|"
    r"засол\w*|"
    r"солень\w*|"
    r"солени\w*"
    r")\b"
)


def _contains(pattern: str, value: str) -> bool:
    return re.search(pattern, value, re.IGNORECASE) is not None


def _fish_state(text: str) -> str:
    """Classify storage state with frozen compounds taking precedence."""

    if _contains(r"\bкопч[её]н\w*\b", text):
        return "smoked"
    if _contains(r"\bсол[её]н\w*\b", text):
        return "salted"
    if _contains(_FROZEN_FISH_PATTERN, text):
        return "frozen"
    if _contains(_CHILLED_FISH_PATTERN, text):
        return "chilled"
    return "unknown_state"


def candidate_variant_code(family: str, name: str) -> str:
    """Extract a small app-owned variant code for supported families."""

    text = name.casefold()
    if family == "огурцы":
        semantics = classify_cucumber_title_semantics(name)
        if (
            semantics.base_product_role
            is not CucumberBaseProductRole.STANDALONE_CUCUMBER
        ):
            return "unknown"
        state_codes = {
            CucumberProcessingState.FRESH: "fresh",
            CucumberProcessingState.PICKLED: "pickled",
            CucumberProcessingState.SALTED: "salted",
            CucumberProcessingState.LIGHTLY_SALTED: "lightly_salted",
            CucumberProcessingState.FERMENTED: "fermented",
            CucumberProcessingState.CANNED: "canned",
            CucumberProcessingState.BARREL: "barrel",
            CucumberProcessingState.BRINED: "brined",
            CucumberProcessingState.OTHER_PROCESSED: "other_processed",
        }
        if semantics.processing_state in state_codes:
            return state_codes[semantics.processing_state]
        return "unknown"

    if family == "кофе":
        if _contains(r"\bкапсул\w*\b", text):
            return "capsules"
        if _contains(_INSTANT_COFFEE_PATTERN, text):
            return "instant"
        if _contains(r"\bмолот\w*\b", text):
            return "ground"
        if _contains(_BEANS_COFFEE_PATTERN, text):
            return "beans"
        if _contains(r"\bнапиток\w*\b|\b3\s*в\s*1\b", text):
            return "coffee_drink"
        return "unknown"

    if family == "рыба":
        if _contains(_PREPARED_FISH_PATTERN, text):
            form = "prepared"
        elif _contains(r"\bфиле\b", text):
            form = "fillet"
        elif _contains(r"\bстейк\w*\b", text):
            form = "steak"
        elif _contains(r"\bтушк\w*\b|\bцел\w*\b", text):
            form = "whole"
        else:
            form = "unspecified_form"

        state = _fish_state(text)
        return f"{form}:{state}"

    return "unknown"


def provider_category_claim_conflicts(
    *,
    family: str,
    name: str,
    claimed_variant_code: str,
) -> bool:
    """Reject high-confidence title conflicts without inferring freshness.

    This detector is deliberately one-way.  A processing marker can disprove
    a provider claim that a cucumber is fresh, but the absence of such a
    marker never proves freshness and does not assign a salted/pickled group.
    """

    if family != "огурцы" or claimed_variant_code != "fresh":
        title_code = candidate_variant_code(family, name)
        return title_code not in {"unknown", claimed_variant_code}
    if not has_standalone_provider_family_role(
        family=family,
        name=name,
    ):
        return True
    title_code = candidate_variant_code(family, name)
    if title_code not in {"unknown", claimed_variant_code}:
        return True
    text = normalize_boundary_text(
        name,
        casefold=True,
    )
    return _contains(_CUCUMBER_FRESH_CONFLICT_PATTERN, text)


def effective_candidate_variant_code(
    *,
    family: str,
    candidate: VariantCandidateInput,
) -> str:
    """Merge title grammar with positive evidence, rejecting conflicts."""

    title_code = candidate_variant_code(family, candidate.name)
    evidence = candidate.meaning_evidence
    if evidence is None:
        return title_code
    if (
        evidence.offer_id != candidate.offer_id
        or evidence.family != family
    ):
        raise ValueError("provider_category_context_mismatch")
    if provider_category_claim_conflicts(
        family=family,
        name=candidate.name,
        claimed_variant_code=evidence.variant_code,
    ):
        raise ValueError("provider_category_evidence_conflict")
    return evidence.variant_code


_CUCUMBER_QUERY_VARIANT_PATTERNS: dict[str, re.Pattern[str]] = {
    "fresh": re.compile(
        r"\bсвеж(?:ий|ие|ая|ее|его|их|им|ими|ую|ей|ем|ему)\b"
    ),
    "pickled": re.compile(
        r"\bмаринован(?:ный|ные|ная|ное|ного|ных|ным|ными|ную|ной|"
        r"ном|ному)\b"
    ),
    "salted": re.compile(
        r"\bсол[её]н(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)\b"
    ),
    "lightly_salted": re.compile(
        r"\b(?:"
        r"(?:малосол[её]н|малосольн)"
        r"(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)|"
        r"слабосол[её]н(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)"
        r")\b"
    ),
    "fermented": re.compile(
        r"\bквашен(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)\b"
    ),
    "canned": re.compile(
        r"\bконсервированн"
        r"(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)\b"
    ),
    "barrel": re.compile(
        r"\bбочков(?:ый|ые|ая|ое|ого|ых|ым|ыми|ую|ой|ом|ому)\b"
    ),
    "brined": re.compile(
        r"\b(?:в\s+)?рассол(?:е|а|ом)?\b"
    ),
}
_CUCUMBER_VARIANT_ORDER = (
    "fresh",
    "pickled",
    "salted",
    "lightly_salted",
    "fermented",
    "canned",
    "barrel",
    "brined",
)


def _negative_scope_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Return explicit exclusion scopes without interpreting conjunctions.

    Scope starters consume a coordinated list until a clause boundary.
    Local ``не``/``ни`` prefixes and postfix prohibitions are handled per
    variant occurrence below.
    """

    starters = re.compile(
        r"\b(?:"
        r"кроме|"
        r"исключить(?:\s+все)?|"
        r"никаких|"
        r"не\s+хочу|"
        r"не\s+нужно|"
        r"не\s+предлагать|"
        r"избегать|"
        r"без"
        r")\b"
    )
    boundary = re.compile(r"[,.;!?]|\b(?:но|можно|разрешены?)\b")
    spans: list[tuple[int, int]] = []
    for match in starters.finditer(text):
        tail = text[match.end() :]
        end_match = boundary.search(tail)
        end = (
            match.end() + end_match.start()
            if end_match is not None
            else len(text)
        )
        spans.append((match.end(), end))
    return tuple(spans)


def _query_variant_is_excluded(
    text: str,
    pattern: re.Pattern[str],
    *,
    match: re.Match[str],
    negative_scopes: Sequence[tuple[int, int]],
) -> bool:
    if any(
        start <= match.start() and match.end() <= end
        for start, end in negative_scopes
    ):
        return True
    prefix = text[max(0, match.start() - 24) : match.start()]
    if re.search(r"\b(?:не|ни)\s+\Z", prefix) is not None:
        return True
    suffix = text[match.end() : min(len(text), match.end() + 48)]
    return (
        re.match(
            r"(?:\s+огурц\w*)?\s+"
            r"(?:не\s+предлагать|нельзя)\b",
            suffix,
        )
        is not None
    )


def requested_variant_constraints(
    family: str,
    query: str,
    explicit_attributes: Sequence[str] = (),
) -> VariantIntentConstraints:
    """Parse app-owned variant intent with polarity and ambiguity."""

    if family != "огурцы":
        code = requested_variant_code(family, query)
        return VariantIntentConstraints(
            required_variant_codes=((code,) if code is not None else ()),
        )

    query_text = normalize_boundary_text(query, casefold=True)
    query_codes = {
        code
        for code, pattern in _CUCUMBER_QUERY_VARIANT_PATTERNS.items()
        if pattern.search(query_text) is not None
    }
    retained_attributes: list[str] = []
    for attribute in explicit_attributes:
        attribute_text = normalize_boundary_text(
            attribute,
            casefold=True,
        )
        attribute_codes = {
            code
            for code, pattern in _CUCUMBER_QUERY_VARIANT_PATTERNS.items()
            if pattern.search(attribute_text) is not None
        }
        # TrustedIntentBuilder derives positive-looking attribute labels from
        # the same query. Do not let that lossy projection override polarity
        # already present in the original sentence. Independently supplied
        # attributes for other dimensions remain compositional.
        if attribute_codes and attribute_codes <= query_codes:
            continue
        retained_attributes.append(attribute)
    text = normalize_boundary_text(
        " ".join((query, *retained_attributes)),
        casefold=True,
    )
    if re.search(r"\bдля\s+засол(?:а|ки)\b", text) is not None:
        return VariantIntentConstraints(
            status=VariantIntentStatus.UNRESOLVED,
        )
    mentioned: list[str] = []
    excluded: list[str] = []
    special_exclusions: dict[str, tuple[str, ...]] = {
        r"\bбез\s+сол(?:и|ь)\b": (
            "salted",
            "lightly_salted",
            "brined",
        ),
        r"\bбез\s+маринад(?:а|ов)?\b": ("pickled",),
        r"\bбез\s+рассол(?:а|ов)?\b": ("salted", "brined"),
    }
    for special_pattern, codes in special_exclusions.items():
        if re.search(special_pattern, text) is None:
            continue
        for code in codes:
            if code not in mentioned:
                mentioned.append(code)
            if code not in excluded:
                excluded.append(code)
    negative_scopes = _negative_scope_spans(text)
    for code in _CUCUMBER_VARIANT_ORDER:
        pattern = _CUCUMBER_QUERY_VARIANT_PATTERNS[code]
        matches = tuple(pattern.finditer(text))
        if not matches:
            continue
        if code not in mentioned:
            mentioned.append(code)
        if all(
            _query_variant_is_excluded(
                text,
                pattern,
                match=match,
                negative_scopes=negative_scopes,
            )
            for match in matches
        ):
            if code not in excluded:
                excluded.append(code)
    positive = tuple(
        code for code in mentioned if code not in set(excluded)
    )
    excluded_codes = tuple(
        code for code in _CUCUMBER_VARIANT_ORDER if code in set(excluded)
    )
    if len(positive) > 1:
        return VariantIntentConstraints(
            excluded_variant_codes=excluded_codes,
            ambiguous_variant_codes=positive,
            status=VariantIntentStatus.CLARIFICATION_REQUIRED,
        )
    return VariantIntentConstraints(
        required_variant_codes=positive,
        excluded_variant_codes=excluded_codes,
        status=VariantIntentStatus.RESOLVED,
    )


def requested_variant_code(family: str, query: str) -> str | None:
    text = query.casefold()
    if family == "огурцы":
        constraints = requested_variant_constraints(family, query)
        if (
            constraints.status is VariantIntentStatus.RESOLVED
            and len(constraints.required_variant_codes) == 1
        ):
            return constraints.required_variant_codes[0]
        return None

    if family == "кофе":
        if _contains(r"\bкапсул\w*\b", text):
            return "capsules"
        if _contains(_INSTANT_COFFEE_PATTERN, text):
            return "instant"
        if _contains(r"\bмолот\w*\b", text):
            return "ground"
        if _contains(_BEANS_COFFEE_PATTERN, text):
            return "beans"
        if _contains(r"\bнапиток\w*\b|\b3\s*в\s*1\b", text):
            return "coffee_drink"
        return None

    if family == "рыба":
        form: str | None = None
        state: str | None = None
        if _contains(_PREPARED_FISH_PATTERN, text):
            form = "prepared"
        elif _contains(r"\bфиле\b", text):
            form = "fillet"
        elif _contains(r"\bстейк\w*\b", text):
            form = "steak"
        elif _contains(r"\bтушк\w*\b|\bцел\w*\b", text):
            form = "whole"
        detected_state = _fish_state(text)
        if detected_state == "smoked":
            form, state = "prepared", "smoked"
        elif detected_state == "salted":
            form, state = "prepared", "salted"
        elif detected_state != "unknown_state":
            state = detected_state
        if form is None and state is None:
            return None
        return f"{form or '*'}:{state or '*'}"

    return None


def variant_code_matches(candidate_code: str, requested_code: str) -> bool:
    if ":" not in requested_code:
        return candidate_code == requested_code
    candidate_parts = candidate_code.split(":", 1)
    requested_parts = requested_code.split(":", 1)
    return all(
        requested == "*" or candidate == requested
        for candidate, requested in zip(
            candidate_parts,
            requested_parts,
            strict=True,
        )
    )


def app_group_label(family: str, code: str, representative: str) -> str:
    labels = {
        ("огурцы", "fresh"): "Свежие",
        ("огурцы", "pickled"): "Маринованные",
        ("огурцы", "salted"): "Солёные",
        ("огурцы", "lightly_salted"): "Малосольные",
        ("огурцы", "fermented"): "Квашеные",
        ("огурцы", "canned"): "Консервированные",
        ("огурцы", "barrel"): "Бочковые",
        ("огурцы", "brined"): "В рассоле",
        ("огурцы", "other_processed"): "Другой способ обработки",
        ("огурцы", "unknown"): "Вид не указан",
        ("кофе", "instant"): "Растворимый",
        ("кофе", "ground"): "Молотый",
        ("кофе", "beans"): "В зёрнах",
        ("кофе", "capsules"): "В капсулах",
        ("кофе", "coffee_drink"): "Кофейный напиток",
        ("кофе", "unknown"): "Вид не указан",
        ("рыба", "fillet:chilled"): "Охлаждённое филе",
        ("рыба", "fillet:frozen"): "Замороженное филе",
        ("рыба", "steak:chilled"): "Охлаждённый стейк",
        ("рыба", "steak:frozen"): "Замороженный стейк",
        ("рыба", "whole:chilled"): "Охлаждённая целая рыба",
        ("рыба", "whole:frozen"): "Замороженная целая рыба",
        ("рыба", "fillet:unknown_state"): "Филе, способ хранения не указан",
        ("рыба", "steak:unknown_state"): "Стейк, способ хранения не указан",
        ("рыба", "whole:unknown_state"): "Целая рыба, способ хранения не указан",
        ("рыба", "unspecified_form:chilled"): "Форма не указана, охлаждённая",
        ("рыба", "unspecified_form:frozen"): "Форма не указана, замороженная",
        (
            "рыба",
            "unspecified_form:unknown_state",
        ): "Форма и способ хранения не указаны",
        ("рыба", "prepared:smoked"): "Копчёная готовая рыба",
        ("рыба", "prepared:salted"): "Солёная готовая рыба",
        ("рыба", "prepared:chilled"): "Готовая охлаждённая рыба",
        ("рыба", "prepared:frozen"): "Готовая замороженная рыба",
        (
            "рыба",
            "prepared:unknown_state",
        ): "Готовая рыба, способ хранения не указан",
    }
    known = labels.get((family, code))
    if known is not None:
        return known
    if family in {"огурцы", "кофе", "рыба"}:
        return "Вид не указан"
    return safe_catalog_option_label(representative)


@dataclass(frozen=True)
class AppOwnedGroupSelection:
    selected_group_id: str | None
    status: VariantResolutionStatus
    reason_codes: tuple[str, ...]
    clarification: VariantClarification | None


def _usable_group_ids(
    groups: Sequence[VariantGroup],
    candidates: Sequence[VariantCandidateInput],
) -> tuple[str, ...]:
    classification_by_id = {
        candidate.offer_id: candidate.classification
        for candidate in candidates
    }
    return tuple(
        group.group_id
        for group in groups
        if any(
            classification_by_id[offer_id] in _USABLE_CLASSIFICATIONS
            for offer_id in group.member_offer_ids
        )
    )


def _has_resolved_critical_meaning(
    *,
    family: str,
    code: str,
) -> bool:
    """Return whether the current flat adapter proved a critical meaning.

    This is a narrow safety gate for the existing resolver, not the future
    multidimensional ProductMeaningResolver. Fish partial dimensions require
    separate domain policy and are intentionally unchanged in this patch.
    """

    return code not in _UNRESOLVED_CRITICAL_VARIANT_CODES.get(
        family,
        frozenset(),
    )


def has_resolved_critical_variant_meaning(
    *,
    family: str,
    name: str,
) -> bool:
    """Recheck the current app-owned critical meaning from catalog facts."""

    return _has_resolved_critical_meaning(
        family=family,
        code=candidate_variant_code(family, name),
    )


def requires_resolved_critical_variant_meaning(family: str) -> bool:
    """Return whether unknown is unsafe for this flat family adapter."""

    return family in _UNRESOLVED_CRITICAL_VARIANT_CODES


def _normalized_label(value: str) -> str:
    return normalize_boundary_text(value, casefold=True)


def _validate_clarification(
    clarification: VariantClarification,
    groups: Sequence[VariantGroup],
) -> None:
    labels = [
        _normalized_label(option.label)
        for option in clarification.options
    ]
    if len(labels) != len(set(labels)):
        raise ValueError("App-owned clarification labels must be unique.")
    choose_best = [
        option
        for option in clarification.options
        if option.choose_best_value
    ]
    if (
        len(choose_best) != 1
        or choose_best[0].label != APP_CHOOSE_BEST_LABEL
        or choose_best[0].group_ids
    ):
        raise ValueError("Clarification must contain one app-owned best option.")
    ordinary_ids = [
        group_id
        for option in clarification.options
        if not option.choose_best_value
        for group_id in option.group_ids
    ]
    expected_ids = sorted(group.group_id for group in groups)
    if sorted(ordinary_ids) != expected_ids or len(ordinary_ids) != len(
        set(ordinary_ids)
    ):
        raise ValueError(
            "Clarification groups must be covered exactly once."
        )
    technical = re.compile(
        r"\b(?:resolver|confidence|groupid|offerid|classification|fallback)\b",
        re.IGNORECASE,
    )
    if technical.search(clarification.question) or any(
        technical.search(option.label)
        for option in clarification.options
    ):
        raise ValueError("Technical identifiers are not user-facing labels.")


def _clarification(groups: Sequence[VariantGroup]) -> VariantClarification:
    options = [
        VariantClarificationOption(
            label=group.label,
            group_ids=(group.group_id,),
            choose_best_value=False,
        )
        for group in sorted(groups, key=lambda value: value.group_id)
    ]
    options.append(
        VariantClarificationOption(
            label=APP_CHOOSE_BEST_LABEL,
            group_ids=(),
            choose_best_value=True,
        )
    )
    clarification = VariantClarification(
        question=APP_CLARIFICATION_QUESTION,
        options=tuple(options),
    )
    _validate_clarification(clarification, groups)
    return clarification


def choose_group(
    *,
    intent: ShoppingIntent,
    groups: Sequence[VariantGroup],
    candidates: Sequence[VariantCandidateInput],
    group_codes: dict[str, str],
    allowed_group_ids: Sequence[str] | None = None,
    force_clarification: bool = False,
) -> AppOwnedGroupSelection:
    """Select a group without consulting provider selectedOfferId or price."""

    intent_constraints = requested_variant_constraints(
        intent.product_type,
        intent.original_query,
        intent.explicit_attributes,
    )
    semantic_usable_ids = set(_usable_group_ids(groups, candidates))
    if allowed_group_ids is not None:
        allowed = set(allowed_group_ids)
        known = {group.group_id for group in groups}
        if not allowed or not allowed <= known:
            raise ValueError(
                "User decision contains an unknown or empty group set."
            )
        semantic_usable_ids.intersection_update(allowed)
    excluded_codes = set(intent_constraints.excluded_variant_codes)
    semantic_usable_ids.difference_update(
        group_id
        for group_id in tuple(semantic_usable_ids)
        if any(
            variant_code_matches(group_codes[group_id], excluded)
            for excluded in excluded_codes
        )
    )
    unresolved_critical_ids = {
        group_id
        for group_id in semantic_usable_ids
        if not _has_resolved_critical_meaning(
            family=intent.product_type,
            code=group_codes[group_id],
        )
    }
    usable_ids = semantic_usable_ids - unresolved_critical_ids
    usable_groups = tuple(
        group for group in groups if group.group_id in usable_ids
    )
    if not usable_groups:
        return AppOwnedGroupSelection(
            selected_group_id=None,
            status=VariantResolutionStatus.NO_SUITABLE_GROUP,
            reason_codes=(
                (
                    CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                    if unresolved_critical_ids
                    else "no_suitable_semantic_group"
                ),
            ),
            clarification=None,
        )

    if force_clarification:
        if len(usable_groups) < 2:
            return AppOwnedGroupSelection(
                selected_group_id=None,
                status=VariantResolutionStatus.NO_SUITABLE_GROUP,
                reason_codes=(
                    "clarification_has_fewer_than_two_safe_options",
                ),
                clarification=None,
            )
        return AppOwnedGroupSelection(
            selected_group_id=None,
            status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
            reason_codes=("provider_status_requires_clarification",),
            clarification=_clarification(usable_groups),
        )

    if allowed_group_ids is not None and len(usable_groups) == 1:
        return AppOwnedGroupSelection(
            selected_group_id=usable_groups[0].group_id,
            status=VariantResolutionStatus.RESOLVED,
            reason_codes=("typed_user_variant_decision_applied",),
            clarification=None,
        )

    if (
        intent_constraints.status
        is VariantIntentStatus.CLARIFICATION_REQUIRED
    ):
        ambiguous_codes = set(
            intent_constraints.ambiguous_variant_codes
        )
        matching = tuple(
            group
            for group in usable_groups
            if any(
                variant_code_matches(
                    group_codes[group.group_id],
                    code,
                )
                for code in ambiguous_codes
            )
        )
        if len(matching) >= 2:
            return AppOwnedGroupSelection(
                selected_group_id=None,
                status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
                reason_codes=("multiple_explicit_variants_require_clarification",),
                clarification=_clarification(matching),
            )
        return AppOwnedGroupSelection(
            selected_group_id=None,
            status=VariantResolutionStatus.NO_SUITABLE_GROUP,
            reason_codes=("ambiguous_variant_options_unavailable",),
            clarification=None,
        )

    if intent_constraints.status is VariantIntentStatus.UNRESOLVED:
        return AppOwnedGroupSelection(
            selected_group_id=None,
            status=VariantResolutionStatus.NO_SUITABLE_GROUP,
            reason_codes=("variant_intent_unresolved",),
            clarification=None,
        )

    requested = (
        intent_constraints.required_variant_codes[0]
        if (
            intent_constraints.status is VariantIntentStatus.RESOLVED
            and len(intent_constraints.required_variant_codes) == 1
        )
        else None
    )
    if requested is not None:
        matching = tuple(
            group
            for group in usable_groups
            if variant_code_matches(
                group_codes[group.group_id],
                requested,
            )
        )
        if len(matching) == 1:
            return AppOwnedGroupSelection(
                selected_group_id=matching[0].group_id,
                status=VariantResolutionStatus.RESOLVED,
                reason_codes=(
                    "explicit_variant_selected_by_application",
                ),
                clarification=None,
            )
        if not matching:
            return AppOwnedGroupSelection(
                selected_group_id=None,
                status=VariantResolutionStatus.NO_SUITABLE_GROUP,
                reason_codes=("explicit_variant_not_found",),
                clarification=None,
            )
        return AppOwnedGroupSelection(
            selected_group_id=None,
            status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
            reason_codes=("multiple_groups_match_explicit_variant",),
            clarification=_clarification(matching),
        )

    if len(usable_groups) == 1:
        return AppOwnedGroupSelection(
            selected_group_id=usable_groups[0].group_id,
            status=VariantResolutionStatus.RESOLVED,
            reason_codes=(
                (
                    "single_suitable_group_after_exclusion"
                    if excluded_codes
                    else "single_suitable_group_selected"
                ),
            ),
            clarification=None,
        )

    return AppOwnedGroupSelection(
        selected_group_id=None,
        status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
        reason_codes=("multiple_meanings_require_clarification",),
        clarification=_clarification(usable_groups),
    )


def group_members_by_app_policy(
    *,
    family: str,
    candidates: Sequence[VariantCandidateInput],
) -> dict[str, tuple[VariantCandidateInput, ...]]:
    grouped: dict[str, list[VariantCandidateInput]] = {}
    for candidate in candidates:
        code = effective_candidate_variant_code(
            family=family,
            candidate=candidate,
        )
        grouped.setdefault(code, []).append(candidate)
    return {
        code: tuple(sorted(values, key=lambda value: value.offer_id))
        for code, values in sorted(grouped.items())
    }


def all_offer_ids(groups: Iterable[VariantGroup]) -> tuple[str, ...]:
    return tuple(
        sorted(
            offer_id
            for group in groups
            for offer_id in group.member_offer_ids
        )
    )
