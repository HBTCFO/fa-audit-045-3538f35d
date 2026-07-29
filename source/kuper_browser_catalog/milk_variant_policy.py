from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Sequence

from .clarification_models import (
    SzmzhQueryState,
    parse_szmzh_query_state,
)
from .matcher_models import (
    CandidateClassification,
    CandidateSignals,
    MilkFatSubstitute,
    MilkProcessingMethod,
    ShoppingIntent,
)
from .recommendation_validation import JoinedRecommendationCandidate
from .text_normalization import (
    normalize_boundary_text,
    normalize_known_regulated_markers,
)
from .variant_models import VariantDifference


MILK_VARIANT_POLICY_VERSION = "milk-variant-policy-v3"
ULTRA_MATERIAL_DIFFERENCE = (
    "ультрапастеризованное вместо обычного пастеризованного"
)
ULTRA_CONSUMER_WARNING = (
    "Способ обработки другой: такое молоко обычно дольше хранится, "
    "вкус может отличаться."
)
ULTRA_FALLBACK_EXPLANATION = (
    "Обычного пастеризованного молока среди найденных товаров нет. "
    "Подобрали ультрапастеризованное."
)

_FAT_PATTERN = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*%")
_AGE_PATTERN = re.compile(
    r"\bс\s+(\d+)\s*(месяц(?:а|ев)?|мес(?:яцев)?\.?|лет|года?|год)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MilkVariantIntent:
    is_milk_query: bool
    processing_method: MilkProcessingMethod
    processing_explicit: bool
    baked: bool
    lactose_free: bool
    child_product: bool
    vitamin_enriched: bool
    requested_age_months: int | None
    fat_percent: Decimal | None
    szmzh_query_state: SzmzhQueryState
    milk_fat_substitute: MilkFatSubstitute
    fat_substitute_explicit: bool
    fat_substitute_permitted: bool

    @property
    def is_generic(self) -> bool:
        return (
            self.is_milk_query
            and not self.processing_explicit
            and not self.baked
            and not self.lactose_free
            and not self.child_product
            and not self.vitamin_enriched
            and not self.fat_substitute_explicit
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "isMilkQuery": self.is_milk_query,
            "processingMethod": self.processing_method.value,
            "processingExplicit": self.processing_explicit,
            "baked": self.baked,
            "lactoseFree": self.lactose_free,
            "childProduct": self.child_product,
            "vitaminEnriched": self.vitamin_enriched,
            "requestedAgeMonths": self.requested_age_months,
            "fatPercent": (
                float(self.fat_percent)
                if self.fat_percent is not None
                else None
            ),
            "szmzhQueryState": self.szmzh_query_state.value,
            "milkFatSubstitute": self.milk_fat_substitute.value,
            "fatSubstituteExplicit": self.fat_substitute_explicit,
            "fatSubstitutePermitted": self.fat_substitute_permitted,
        }


@dataclass(frozen=True)
class MilkVariantResolution:
    intent: MilkVariantIntent
    candidates: tuple[JoinedRecommendationCandidate, ...]


def _query_text(intent: ShoppingIntent) -> str:
    value = " ".join(
        (
            intent.original_query,
            *intent.explicit_attributes,
            *intent.preferences,
            *intent.safety_constraints,
        )
    )
    return normalize_known_regulated_markers(
        normalize_boundary_text(value, casefold=True)
    ).casefold()


def parse_milk_variant_intent(
    intent: ShoppingIntent,
    *,
    szmzh_state_override: SzmzhQueryState | None = None,
) -> MilkVariantIntent:
    text = _query_text(intent)
    is_milk = (
        intent.product_type == "молоко"
        or re.search(r"\bмолок\w*\b", text) is not None
    )
    if re.search(r"\bультра[-\s]?пастеризованн\w*\b", text):
        processing = MilkProcessingMethod.ULTRA_PASTEURIZED
        processing_explicit = True
    elif re.search(r"\bпастеризованн\w*\b", text):
        processing = MilkProcessingMethod.PASTEURIZED
        processing_explicit = True
    elif re.search(r"\bстерилизованн\w*\b", text):
        processing = MilkProcessingMethod.STERILIZED
        processing_explicit = True
    else:
        processing = MilkProcessingMethod.UNKNOWN
        processing_explicit = False

    age_match = _AGE_PATTERN.search(text)
    requested_age: int | None = None
    if age_match:
        amount = int(age_match.group(1))
        requested_age = (
            amount
            if age_match.group(2).casefold().startswith("ме")
            else amount * 12
        )

    fat_match = _FAT_PATTERN.search(text)
    fat_percent: Decimal | None = None
    if fat_match:
        try:
            fat_percent = Decimal(fat_match.group(1).replace(",", "."))
        except InvalidOperation:
            fat_percent = None

    szmzh_state = (
        szmzh_state_override
        if szmzh_state_override is not None
        else parse_szmzh_query_state(text)
    )
    if szmzh_state == SzmzhQueryState.REQUIRED:
        fat_substitute = MilkFatSubstitute.CONTAINS
    elif szmzh_state == SzmzhQueryState.FORBIDDEN:
        fat_substitute = MilkFatSubstitute.NONE
    else:
        fat_substitute = MilkFatSubstitute.UNKNOWN

    return MilkVariantIntent(
        is_milk_query=is_milk,
        processing_method=processing,
        processing_explicit=processing_explicit,
        baked=re.search(r"\bтопл[её]н\w*\b", text) is not None,
        lactose_free=re.search(r"\bбезлактозн\w*\b", text) is not None,
        child_product=(
            re.search(r"\bдетск\w*\b", text) is not None
            or requested_age is not None
        ),
        vitamin_enriched=(
            re.search(
                r"\b(?:витаминизированн\w*|обогащ[её]нн?\w*)\b",
                text,
            )
            is not None
        ),
        requested_age_months=requested_age,
        fat_percent=fat_percent,
        szmzh_query_state=szmzh_state,
        milk_fat_substitute=fat_substitute,
        fat_substitute_explicit=(
            szmzh_state
            in {
                SzmzhQueryState.FORBIDDEN,
                SzmzhQueryState.REQUIRED,
            }
        ),
        fat_substitute_permitted=(
            szmzh_state == SzmzhQueryState.PERMITTED
        ),
    )


def _append_unique(values: Sequence[str], *items: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*values, *(item for item in items if item))))


def _demote_exact(
    joined: JoinedRecommendationCandidate,
    *,
    material_difference: str,
    consumer_warning: str = "",
    substitution_change: str = "",
) -> JoinedRecommendationCandidate:
    match = joined.match
    classification = match.classification
    if classification == CandidateClassification.EXACT_MATCH:
        classification = CandidateClassification.ACCEPTABLE_SUBSTITUTE
    return replace(
        joined,
        match=replace(
            match,
            classification=classification,
            material_differences=_append_unique(
                match.material_differences,
                material_difference,
            ),
            consumer_warnings=_append_unique(
                match.consumer_warnings,
                consumer_warning,
            ),
            differing_attributes=_append_unique(
                match.differing_attributes,
                material_difference,
            ),
            substitution_changes=_append_unique(
                match.substitution_changes,
                substitution_change or material_difference,
            ),
        ),
    )


def _fat_matches(
    requested: Decimal | None,
    signals: CandidateSignals,
) -> bool:
    if requested is None:
        return True
    if signals.fat_percent is None:
        return False
    return Decimal(str(signals.fat_percent)) == requested


def _explicit_variant_matches(
    request: MilkVariantIntent,
    signals: CandidateSignals,
) -> bool:
    if (
        request.processing_explicit
        and signals.processing_method != request.processing_method
    ):
        return False
    if request.baked and not signals.baked:
        return False
    if request.lactose_free and not signals.lactose_free:
        return False
    if request.child_product and not signals.child_product:
        return False
    if request.vitamin_enriched and not signals.vitamin_enriched:
        return False
    if (
        request.requested_age_months is not None
        and (
            signals.child_age_restriction is None
            or signals.child_age_restriction.minimum_age_months
            != request.requested_age_months
        )
    ):
        return False
    if (
        request.fat_substitute_explicit
        and signals.milk_fat_substitute
        != request.milk_fat_substitute
    ):
        return False
    return _fat_matches(request.fat_percent, signals)


def apply_milk_variant_policy(
    *,
    intent: ShoppingIntent,
    candidates: Sequence[JoinedRecommendationCandidate],
    szmzh_state_override: SzmzhQueryState | None = None,
) -> MilkVariantResolution:
    request = parse_milk_variant_intent(
        intent,
        szmzh_state_override=szmzh_state_override,
    )
    if not request.is_milk_query:
        return MilkVariantResolution(request, tuple(candidates))

    adjusted: list[JoinedRecommendationCandidate] = []
    for joined in candidates:
        signals = joined.match.candidate_signals
        current = joined

        if not _fat_matches(request.fat_percent, signals):
            current = _demote_exact(
                current,
                material_difference="жирность отличается от запроса",
            )

        if request.is_generic:
            if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
                current = _demote_exact(
                    current,
                    material_difference="содержит заменитель молочного жира",
                    consumer_warning=(
                        "СЗМЖ: продукт содержит заменитель молочного жира."
                    ),
                )
            elif (
                signals.milk_fat_substitute
                == MilkFatSubstitute.SUSPECTED
            ):
                current = _demote_exact(
                    current,
                    material_difference=(
                        "маркировка о заменителе молочного жира "
                        "указана неясно"
                    ),
                    consumer_warning=(
                        "Маркировка о заменителе молочного жира "
                        "указана неясно. Проверьте состав вручную."
                    ),
                )
            if signals.processing_method == MilkProcessingMethod.ULTRA_PASTEURIZED:
                current = _demote_exact(
                    current,
                    material_difference=ULTRA_MATERIAL_DIFFERENCE,
                    consumer_warning=ULTRA_CONSUMER_WARNING,
                    substitution_change="другой способ обработки молока",
                )
            elif signals.processing_method == MilkProcessingMethod.STERILIZED:
                current = _demote_exact(
                    current,
                    material_difference="стерилизованное вместо обычного молока",
                )
            if signals.baked:
                current = _demote_exact(
                    current,
                    material_difference="топлёное вместо обычного молока",
                )
            if signals.lactose_free:
                current = _demote_exact(
                    current,
                    material_difference="безлактозное вместо обычного молока",
                )
            if signals.child_product:
                current = _demote_exact(
                    current,
                    material_difference="детское молоко вместо обычного",
                )
            if signals.vitamin_enriched:
                current = _demote_exact(
                    current,
                    material_difference="витаминизированное вместо обычного молока",
                )
        elif not _explicit_variant_matches(request, signals):
            current = _demote_exact(
                current,
                material_difference="разновидность отличается от явного запроса",
            )

        adjusted.append(current)
    return MilkVariantResolution(request, tuple(adjusted))


def primary_group_priority(
    request: MilkVariantIntent,
    signals: CandidateSignals,
) -> int | None:
    if not request.is_milk_query:
        return 0
    if not _fat_matches(request.fat_percent, signals):
        return None
    if not request.is_generic:
        return 0 if _explicit_variant_matches(request, signals) else None

    if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
        return 60
    if signals.milk_fat_substitute == MilkFatSubstitute.SUSPECTED:
        return None
    if signals.baked:
        return 30
    if signals.lactose_free:
        return 31
    if signals.child_product:
        return 32
    if signals.vitamin_enriched:
        return 33
    if signals.processing_method == MilkProcessingMethod.PASTEURIZED:
        return 0
    if signals.processing_method == MilkProcessingMethod.UNKNOWN:
        return 1
    if signals.processing_method == MilkProcessingMethod.ULTRA_PASTEURIZED:
        return 10
    if signals.processing_method == MilkProcessingMethod.STERILIZED:
        return 20
    return None


def explicitly_allows_szmzh(request: MilkVariantIntent) -> bool:
    return request.szmzh_query_state in {
        SzmzhQueryState.PERMITTED,
        SzmzhQueryState.REQUIRED,
    }


def explicitly_requires_szmzh(request: MilkVariantIntent) -> bool:
    return request.szmzh_query_state == SzmzhQueryState.REQUIRED


def requires_explicit_consent(
    *,
    signals: CandidateSignals,
    trusted_differences: Sequence[VariantDifference],
    explicit_critical_constraint: bool = False,
) -> bool:
    """Compatibility entrypoint backed only by trusted application facts."""

    from .recommendation_policy import trusted_consent_required

    return trusted_consent_required(
        signals=signals,
        differences=trusted_differences,
        explicit_critical_constraint=explicit_critical_constraint,
    )
