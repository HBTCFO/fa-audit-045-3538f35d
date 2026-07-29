from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from typing import Sequence

from .matcher_models import (
    CandidateClassification,
    CandidateSignals,
    MilkFatSubstitute,
    ShoppingIntent,
)
from .models import NormalizedUnit, QuantityStatus
from .recommendation_models import (
    AssumptionConfidence,
    ComparableRange,
    OptimizationPolicy,
    PurchaseQuantity,
    QuantityAssumption,
    QuantityAssumptionKind,
)
from .recommendation_validation import (
    JoinedRecommendationCandidate,
    RecommendationValidationError,
)
from .variant_models import (
    DifferenceSeverity,
    DifferenceSource,
    VariantDifference,
)


MONEY_QUANTUM = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def whole_packages(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def validate_policy(policy: OptimizationPolicy) -> None:
    errors: list[str] = []
    if policy.primary_classifications != (
        CandidateClassification.EXACT_MATCH,
    ):
        errors.append(
            "Single-item v1.2 permits only exact_match as a primary "
            "classification."
        )
    if any(
        value
        in (
            CandidateClassification.DISTANT_ALTERNATIVE,
            CandidateClassification.IRRELEVANT,
        )
        for value in policy.substitution_classifications
    ):
        errors.append(
            "distant_alternative and irrelevant cannot be substitution "
            "classifications."
        )
    if not Decimal("0") <= policy.comparable_quantity_tolerance_percent <= Decimal(
        "100"
    ):
        errors.append(
            "comparableQuantityTolerancePercent must be within 0..100."
        )
    if policy.maximum_alternatives < 0 or policy.maximum_alternatives > 50:
        errors.append("maximumAlternatives must be within 0..50.")
    if not policy.deterministic_tie_breaking:
        errors.append(
            "deterministicTieBreaking must be enabled for this engine."
        )
    if (
        policy.requested_quantity is not None
        and policy.requested_quantity.quantity <= 0
    ):
        errors.append("requestedQuantity must be positive.")
    if (
        policy.requested_quantity is not None
        and policy.preferred_unit_basis is not None
        and policy.requested_quantity.unit != policy.preferred_unit_basis
    ):
        errors.append(
            "requestedQuantity and preferredUnitBasis use different units."
        )
    if policy.baseline_offer_id is not None and not policy.baseline_offer_id:
        errors.append("baselineOfferId must be null or non-empty.")
    if errors:
        raise RecommendationValidationError(errors)


def sanitize_consumer_warnings(
    warnings: Sequence[str],
    *,
    signal_warnings: Sequence[str],
) -> tuple[str, ...]:
    """Remove internal unknown-token diagnostics from user-facing warnings."""

    unknown_markers = tuple(
        warning.split(":", 1)[1]
        for warning in signal_warnings
        if warning.startswith("unknown_marker:") and ":" in warning
    )
    result: list[str] = []
    for warning in warnings:
        folded = warning.casefold()
        is_unknown_marker_notice = any(
            marker.casefold() in folded
            and (
                "неизвест" in folded
                or "значение" in folded
                or "не интерпрет" in folded
                or "не расшифров" in folded
            )
            for marker in unknown_markers
        )
        if not is_unknown_marker_notice:
            result.append(warning)
    return tuple(dict.fromkeys(result))


def verified_consumer_warnings(
    warnings: Sequence[str],
    *,
    signals: CandidateSignals,
) -> tuple[str, ...]:
    """Return warnings derived by the application, never raw provider text.

    ``warnings`` remains in the signature for replay compatibility, but is an
    untrusted provider advisory and intentionally does not cross the
    user-facing boundary.
    """

    del warnings
    result: list[str] = []
    if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
        if not any(
            "сзмж" in warning.casefold()
            or "заменител" in warning.casefold()
            for warning in result
        ):
            result.append(
                "СЗМЖ: продукт содержит заменитель молочного жира."
            )
    if signals.child_age_restriction is not None:
        raw = signals.child_age_restriction.raw
        if not any(raw.casefold() in warning.casefold() for warning in result):
            result.append(f"Продукт имеет возрастную маркировку: {raw}.")
    return tuple(dict.fromkeys(result))


def verified_material_differences(
    differences: Sequence[str],
    *,
    signals: CandidateSignals,
) -> tuple[str, ...]:
    """Return verified domain facts without trusting provider prose."""

    del differences
    result: list[str] = []
    if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
        if not any(
            "заменител" in difference.casefold()
            for difference in result
        ):
            result.append("содержит заменитель молочного жира")
    return tuple(dict.fromkeys(result))


def trusted_consent_required(
    *,
    signals: CandidateSignals,
    differences: Sequence[VariantDifference],
    explicit_critical_constraint: bool = False,
) -> bool:
    """Calculate consent strictly from verified facts and trusted policy."""

    if explicit_critical_constraint:
        return True
    if signals.milk_fat_substitute in {
        MilkFatSubstitute.CONTAINS,
        MilkFatSubstitute.SUSPECTED,
    }:
        return True
    return any(
        difference.trusted_consent_required
        for difference in differences
    )


def merge_deterministic_signal_differences(
    *,
    signals: CandidateSignals,
    differences: Sequence[VariantDifference],
) -> tuple[VariantDifference, ...]:
    """Attach trusted signal facts without relying on a product-family label."""

    by_code = {difference.code: difference for difference in differences}
    if signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS:
        by_code["contains_milk_fat_substitute"] = VariantDifference(
            code="contains_milk_fat_substitute",
            description="содержит заменитель молочного жира (СЗМЖ)",
            severity=DifferenceSeverity.MATERIAL,
            consent_required=True,
            source=DifferenceSource.VERIFIED_DOMAIN,
        )
    elif signals.milk_fat_substitute == MilkFatSubstitute.SUSPECTED:
        by_code["suspected_milk_fat_marker"] = VariantDifference(
            code="suspected_milk_fat_marker",
            description=(
                "маркировка о заменителе молочного жира указана неясно"
            ),
            severity=DifferenceSeverity.MATERIAL,
            consent_required=True,
            source=DifferenceSource.VERIFIED_DOMAIN,
        )
    return tuple(
        sorted(
            by_code.values(),
            key=lambda difference: (
                difference.code,
                difference.source.value,
            ),
        )
    )


def compatibility_material_differences(
    differences: Sequence[VariantDifference],
) -> tuple[str, ...]:
    """Map typed trusted blocking differences to the PWA v1.1 shape."""

    return tuple(
        dict.fromkeys(
            difference.description
            for difference in differences
            if (
                difference.source
                in {
                    DifferenceSource.VERIFIED_DOMAIN,
                    DifferenceSource.EXPLICIT_USER_CONSTRAINT,
                }
                and difference.severity == DifferenceSeverity.MATERIAL
                and difference.consent_required
            )
        )
    )


def compatibility_consumer_warnings(
    differences: Sequence[VariantDifference],
    *,
    signals: CandidateSignals,
) -> tuple[str, ...]:
    """Produce bounded app-side warnings for the unchanged PWA v1.1 plan."""

    result = list(compatibility_difference_warnings(differences))
    if (
        signals.milk_fat_substitute == MilkFatSubstitute.CONTAINS
        and not any("сзмж" in warning.casefold() for warning in result)
    ):
        result.append(
            "СЗМЖ: продукт содержит заменитель молочного жира."
        )
    if signals.child_age_restriction is not None:
        raw = signals.child_age_restriction.raw
        if not any(raw.casefold() in warning.casefold() for warning in result):
            result.append(f"Продукт имеет возрастную маркировку: {raw}.")
    return tuple(dict.fromkeys(result))


def compatibility_difference_warnings(
    differences: Sequence[VariantDifference],
) -> tuple[str, ...]:
    """Map typed differences to app-authored PWA v1.1 warning text."""

    result: list[str] = []
    for difference in differences:
        if difference.source == DifferenceSource.PROVIDER_ADVISORY:
            # Provider prose/codes are never user-facing facts.
            continue
        elif difference.code == "contains_milk_fat_substitute":
            warning = (
                "СЗМЖ: продукт содержит заменитель молочного жира."
            )
        elif difference.code == "ultra_pasteurized_processing":
            warning = (
                "Способ обработки другой: такое молоко обычно дольше "
                "хранится, вкус может отличаться."
            )
        elif difference.code == "suspected_milk_fat_marker":
            warning = (
                "Маркировка о заменителе молочного жира указана "
                "неясно. Проверьте состав вручную."
            )
        else:
            warning = difference.description
        if warning:
            result.append(warning)
    return tuple(dict.fromkeys(result))


def requested_quantity_from_intent(
    intent: ShoppingIntent,
) -> PurchaseQuantity | None:
    requested = intent.requested_quantity
    if requested is None:
        return None
    quantity = Decimal(str(requested.quantity))
    unit = requested.unit.strip().casefold()
    if unit in {"л", "литр", "литра", "литров", "liter"}:
        return PurchaseQuantity(quantity, NormalizedUnit.LITER)
    if unit in {"мл", "миллилитр", "миллилитров"}:
        return PurchaseQuantity(
            quantity / Decimal("1000"),
            NormalizedUnit.LITER,
        )
    if unit in {"кг", "килограмм", "килограмма", "килограммов", "kilogram"}:
        return PurchaseQuantity(quantity, NormalizedUnit.KILOGRAM)
    if unit in {"г", "грамм", "грамма", "граммов"}:
        return PurchaseQuantity(
            quantity / Decimal("1000"),
            NormalizedUnit.KILOGRAM,
        )
    if unit in {"шт", "штука", "штуки", "штук", "item"}:
        return PurchaseQuantity(quantity, NormalizedUnit.ITEM)
    raise RecommendationValidationError(
        ["ShoppingIntent requestedQuantity uses an unsupported unit."]
    )


def _median(values: Sequence[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal("2")


def derive_quantity_assumption(
    *,
    intent: ShoppingIntent,
    candidates: Sequence[JoinedRecommendationCandidate],
    policy: OptimizationPolicy,
) -> QuantityAssumption:
    explicit = policy.requested_quantity or requested_quantity_from_intent(
        intent
    )
    if explicit is not None:
        exact_range = ComparableRange(
            minimum=explicit.quantity,
            maximum=explicit.quantity,
            unit=explicit.unit,
        )
        return QuantityAssumption(
            kind=QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY,
            reference_quantity=explicit.quantity,
            reference_unit=explicit.unit,
            comparable_range=exact_range,
            calculation_confidence=AssumptionConfidence.HIGH,
            user_intent_confidence=AssumptionConfidence.HIGH,
            explanation=(
                "Использовано явно указанное количество; приобретаются только "
                "целые упаковки, возможный избыток показывается отдельно."
            ),
        )

    by_unit: dict[NormalizedUnit, list[Decimal]] = {
        NormalizedUnit.LITER: [],
        NormalizedUnit.KILOGRAM: [],
        NormalizedUnit.ITEM: [],
    }
    for joined in candidates:
        offer = joined.offer
        if (
            joined.match.classification
            != CandidateClassification.EXACT_MATCH
            or offer.quantity_status
            in (QuantityStatus.CONFLICT, QuantityStatus.UNKNOWN)
            or offer.normalized_quantity is None
            or offer.normalized_unit is None
            or offer.normalized_quantity <= 0
        ):
            continue
        by_unit[offer.normalized_unit].append(
            offer.normalized_quantity
        )

    if policy.preferred_unit_basis is not None:
        reference_unit = policy.preferred_unit_basis
    else:
        unit_priority = {
            NormalizedUnit.LITER: 0,
            NormalizedUnit.KILOGRAM: 1,
            NormalizedUnit.ITEM: 2,
        }
        reference_unit = sorted(
            by_unit,
            key=lambda unit: (
                -len(by_unit[unit]),
                unit_priority[unit],
            ),
        )[0]

    quantities = by_unit[reference_unit]
    if not quantities:
        return QuantityAssumption(
            kind=QuantityAssumptionKind.UNAVAILABLE,
            reference_quantity=None,
            reference_unit=reference_unit,
            comparable_range=None,
            calculation_confidence=AssumptionConfidence.LOW,
            user_intent_confidence=AssumptionConfidence.LOW,
            explanation=(
                "Не удалось вывести типичный размер упаковки из надёжно "
                "нормализованных exact_match-кандидатов."
            ),
        )

    reference = _median(quantities)
    tolerance = (
        policy.comparable_quantity_tolerance_percent / Decimal("100")
    )
    comparable_range = ComparableRange(
        minimum=reference * (Decimal("1") - tolerance),
        maximum=reference * (Decimal("1") + tolerance),
        unit=reference_unit,
    )
    count = len(quantities)
    confidence = (
        AssumptionConfidence.HIGH
        if count >= 5
        else AssumptionConfidence.MEDIUM
        if count >= 3
        else AssumptionConfidence.LOW
    )
    return QuantityAssumption(
        kind=QuantityAssumptionKind.INFERRED_TYPICAL_PACK,
        reference_quantity=reference,
        reference_unit=reference_unit,
        comparable_range=comparable_range,
        calculation_confidence=confidence,
        user_intent_confidence=(
            AssumptionConfidence.MEDIUM
            if confidence
            in (
                AssumptionConfidence.HIGH,
                AssumptionConfidence.MEDIUM,
            )
            else AssumptionConfidence.LOW
        ),
        explanation=(
            f"Типичная упаковка выведена как устойчивая медиана {count} "
            "надёжно нормализованных exact_match-кандидатов; сопоставимым "
            f"считается диапазон ±{policy.comparable_quantity_tolerance_percent}%. "
            "Это уверенность в расчёте типичной упаковки, а не подтверждение "
            "намерения пользователя."
        ),
    )
