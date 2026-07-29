from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Sequence
from urllib.parse import parse_qsl, urlsplit

from .basket_models import (
    BasketLineInput,
    BasketOptimizationScope,
    BasketRecommendationResult,
    ConsentRequiredBasketLine,
    LINE_PROCESSING_FAILED_REASON,
    OriginalBasketLine,
    PUBLIC_UNRESOLVED_REASONS,
    SelectedBasketLine,
    UnresolvedBasketLine,
)
from .family_role_policy import has_standalone_provider_family_role
from .matcher_models import CandidateClassification, ShoppingIntent
from .milk_variant_policy import requires_explicit_consent
from .models import NormalizedUnit, QuantityStatus
from .provider_category_evidence import provider_offer_identity_sha256
from .recommendation_models import (
    EvaluatedCandidate,
    ItemRecommendationResult,
    PrimarySelectionAuthorization,
    PrimarySelectionPath,
    QuantityAssumption,
    RecommendedItem,
)
from .recommendation_policy import money
from .semantic_authorization import (
    candidate_authorization_sha256,
    canonical_intent_key,
    intent_identity_sha256,
)
from .variant_family_policy import (
    candidate_variant_code,
    has_resolved_critical_variant_meaning,
    requested_variant_constraints,
    requires_resolved_critical_variant_meaning,
    variant_code_matches,
)
from .variant_models import (
    CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
    VariantIntentStatus,
    VariantResolutionStatus,
)


BASKET_CALCULATION_VERSION = "basket-recommendation-v1.8"
STORE_ID_PATTERN = re.compile(r"^[1-9]\d{0,9}$")
RETAILER_SLUG_PATTERN = re.compile(r"^[a-z0-9_]+$")
PRODUCT_PATH_PATTERN = re.compile(
    r"^/product/[a-z0-9]+(?:-[a-z0-9]+)*$"
)
BASKET_LIMITATIONS = (
    "Корзина рассчитана для одного магазина и одной витрины.",
    "Доставка не включена в productSubtotalRub.",
    "Сервисные сборы не включены в productSubtotalRub.",
    "Минимальная сумма заказа не учтена.",
    "Будущие скидки уровня корзины не учтены.",
    "Промокоды не учтены.",
    "Наличие отражает только момент получения каждого каталога.",
    "Итоговая экономия не заявляется: альтернативная корзина и "
    "пользовательский baseline отсутствуют.",
)


class BasketValidationError(RuntimeError):
    code = "basket_validation_error"

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors))


def _recommended_matches_candidate(
    recommended: RecommendedItem,
    candidate: EvaluatedCandidate,
) -> bool:
    """Bind every downstream-selected field to one evaluated candidate."""

    return (
        recommended.store_id == candidate.store_id
        and recommended.retailer_slug == candidate.retailer_slug
        and recommended.offer_id == candidate.offer_id
        and recommended.sku == candidate.sku
        and recommended.name == candidate.name
        and recommended.classification == candidate.classification
        and recommended.semantic_score == candidate.semantic_score
        and recommended.confidence == candidate.confidence
        and recommended.material_differences
        == candidate.material_differences
        and recommended.candidate_signals == candidate.candidate_signals
        and recommended.volume_raw == candidate.volume_raw
        and recommended.volume_from_name_raw
        == candidate.volume_from_name_raw
        and recommended.quantity_status == candidate.quantity_status
        and recommended.available == candidate.available
        and recommended.catalog_fetched_at == candidate.catalog_fetched_at
        and recommended.matched_attributes == candidate.matched_attributes
        and recommended.package_price_rub == candidate.package_price_rub
        and recommended.original_price_rub == candidate.original_price_rub
        and recommended.package_quantity == candidate.package_quantity
        and recommended.normalized_unit_price_rub
        == candidate.normalized_unit_price_rub
        and recommended.candidate_web_url == candidate.candidate_web_url
        and recommended.first_image == candidate.first_image
        and recommended.discount_amount_rub
        == candidate.discount_amount_rub
        and recommended.discount_percent == candidate.discount_percent
        and recommended.consumer_warnings == candidate.consumer_warnings
        and recommended.purchase_plan == candidate.purchase_plan
        and recommended.trusted_differences
        == candidate.trusted_differences
    )


def _substitution_matches_candidate(
    substitution,
    candidate: EvaluatedCandidate,
    *,
    recommended: EvaluatedCandidate,
    assumption: QuantityAssumption,
) -> bool:
    """Rebuild every exported substitution field from trusted candidates."""

    package_delta = money(
        candidate.package_price_rub - recommended.package_price_rub
    )
    unit_price_delta: Decimal | None = None
    unit_price_basis: NormalizedUnit | None = None
    reference_cost_delta: Decimal | None = None
    reference_quantity: Decimal | None = None
    quantity_delta: Decimal | None = None
    quantity_unit: NormalizedUnit | None = None
    if (
        candidate.unit_price_exact_rub is not None
        and recommended.unit_price_exact_rub is not None
        and candidate.package_quantity is not None
        and recommended.package_quantity is not None
        and candidate.package_quantity.unit
        == recommended.package_quantity.unit
    ):
        exact_unit_delta = (
            candidate.unit_price_exact_rub
            - recommended.unit_price_exact_rub
        )
        unit_price_delta = money(exact_unit_delta)
        unit_price_basis = candidate.package_quantity.unit
        quantity_delta = (
            candidate.package_quantity.quantity
            - recommended.package_quantity.quantity
        )
        quantity_unit = candidate.package_quantity.unit
        if (
            assumption.reference_quantity is not None
            and assumption.reference_unit == unit_price_basis
        ):
            reference_quantity = assumption.reference_quantity
            reference_cost_delta = money(
                exact_unit_delta * reference_quantity
            )
    if candidate.comparable_for_primary and reference_cost_delta is not None:
        price_label = (
            "дешевле выбранной рекомендации по стоимости "
            "referenceQuantity"
            if reference_cost_delta < 0
            else "стоимость сопоставимого объёма"
        )
    else:
        price_label = "разница в цене упаковки; объёмы несопоставимы"
    what_user_gets = (
        candidate.substitution_changes
        or candidate.material_differences
        or ("характеристики optional substitution",)
    )

    return (
        substitution.store_id == candidate.store_id
        and substitution.retailer_slug == candidate.retailer_slug
        and substitution.offer_id == candidate.offer_id
        and substitution.sku == candidate.sku
        and substitution.name == candidate.name
        and substitution.classification == candidate.classification
        and substitution.semantic_score == candidate.semantic_score
        and substitution.confidence == candidate.confidence
        and substitution.package_price_rub == candidate.package_price_rub
        and substitution.original_price_rub == candidate.original_price_rub
        and substitution.discount_amount_rub
        == candidate.discount_amount_rub
        and substitution.discount_percent == candidate.discount_percent
        and substitution.package_quantity == candidate.package_quantity
        and substitution.normalized_unit_price_rub
        == candidate.normalized_unit_price_rub
        and substitution.comparable_for_primary
        == candidate.comparable_for_primary
        and substitution.material_differences
        == candidate.material_differences
        and substitution.consumer_warnings == candidate.consumer_warnings
        and substitution.candidate_web_url == candidate.candidate_web_url
        and substitution.first_image == candidate.first_image
        and substitution.trusted_differences
        == candidate.trusted_differences
        and substitution.display_quantity
        == _display_quantity(candidate)
        and substitution.package_price_delta_rub == package_delta
        and substitution.unit_price_delta_rub == unit_price_delta
        and substitution.unit_price_basis == unit_price_basis
        and substitution.reference_quantity_cost_delta_rub
        == reference_cost_delta
        and substitution.reference_quantity == reference_quantity
        and substitution.quantity_delta == quantity_delta
        and substitution.quantity_delta_unit == quantity_unit
        and substitution.consent_required
        == requires_explicit_consent(
            signals=candidate.candidate_signals,
            trusted_differences=candidate.trusted_differences,
        )
        and substitution.what_user_gets_instead == what_user_gets
        and substitution.price_comparison_label == price_label
    )


def _validate_created_at(value: str) -> str:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise BasketValidationError(
            ["createdAt must be an ISO-8601 UTC timestamp ending in Z."]
        )
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise BasketValidationError(
            ["createdAt is not a valid ISO-8601 timestamp."]
        ) from exc
    if parsed.utcoffset() != timedelta(0):
        raise BasketValidationError(["createdAt must use UTC."])
    return value


def _validated_candidate_url(value: str | None, *, store_id: str) -> str:
    if not isinstance(value, str) or not value:
        raise BasketValidationError(
            ["Selected candidateWebUrl is missing."]
        )
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise BasketValidationError(
            ["candidateWebUrl is malformed."]
        ) from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname != "web.kuper.ru"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
        or parsed.fragment
        or not PRODUCT_PATH_PATTERN.fullmatch(parsed.path)
        or "checkout" in parsed.path.casefold()
        or "payment" in parsed.path.casefold()
        or parse_qsl(parsed.query, keep_blank_values=True)
        != [("sid", store_id)]
    ):
        raise BasketValidationError(
            ["candidateWebUrl violates the strict Kuper product URL contract."]
        )
    return value


def _fold_quantity_text(value: str) -> str:
    return re.sub(r"\s+", "", value.casefold().replace(",", "."))


def _display_quantity(
    recommended: RecommendedItem | EvaluatedCandidate,
) -> str | None:
    """Use normalized source fields; never re-parse the final product name."""

    if recommended.volume_from_name_raw:
        return recommended.volume_from_name_raw
    if recommended.volume_raw:
        return recommended.volume_raw
    if recommended.package_quantity is None:
        return None
    quantity = recommended.package_quantity.quantity
    unit = recommended.package_quantity.unit
    suffix = {
        NormalizedUnit.LITER: "л",
        NormalizedUnit.KILOGRAM: "кг",
        NormalizedUnit.ITEM: "шт",
    }[unit]
    return f"{quantity.normalize()} {suffix}"


def _requested_age_matches(
    intent: ShoppingIntent,
    recommended: RecommendedItem,
) -> bool:
    age = recommended.candidate_signals.child_age_restriction
    if age is None:
        return False
    raw = age.raw.casefold()
    requested_text = " ".join(
        (
            intent.original_query,
            *intent.explicit_attributes,
            *intent.safety_constraints,
        )
    ).casefold()
    matched_text = " ".join(
        recommended.matched_attributes
    ).casefold()
    return raw in requested_text and raw in matched_text


def _selection_consumer_warnings(
    intent: ShoppingIntent,
    recommended: RecommendedItem,
) -> tuple[str, ...]:
    if not _requested_age_matches(intent, recommended):
        return recommended.consumer_warnings
    age = recommended.candidate_signals.child_age_restriction
    assert age is not None
    raw = age.raw.casefold()
    return tuple(
        warning
        for warning in recommended.consumer_warnings
        if not (
            raw in warning.casefold()
            and (
                "возрастн" in warning.casefold()
                or "предназначен для детей" in warning.casefold()
            )
        )
    )


def _selection_reason_codes(
    intent: ShoppingIntent,
    recommended: RecommendedItem,
) -> tuple[str, ...]:
    codes: list[str] = []
    if recommended.classification == CandidateClassification.EXACT_MATCH:
        codes.append("exact_semantic_match")
    if (
        recommended.normalized_unit_price_rub is not None
        and any(
            "минимальная нормализованная стоимость" in reason
            for reason in recommended.recommendation_reasons
        )
    ):
        codes.append("best_comparable_unit_price")

    matched_text = " ".join(recommended.matched_attributes).casefold()
    if "бренд" in matched_text:
        codes.append("exact_brand_match")

    explicit_text = " ".join(intent.explicit_attributes).casefold()
    variant_markers = (
        "разновидност",
        "вариант",
        "варен",
        "пшенич",
        "молочн",
        "стерилиз",
        "пастериз",
    )
    if any(marker in explicit_text for marker in variant_markers):
        codes.append("exact_variant_match")

    display = _display_quantity(recommended)
    if display and _fold_quantity_text(display) in _fold_quantity_text(
        matched_text
    ):
        codes.append("exact_package_quantity")
    if _requested_age_matches(intent, recommended):
        codes.append("requested_age_match")
    if recommended.quantity_status == QuantityStatus.CONFLICT:
        codes.append("quantity_conflict_preserved")
    return tuple(dict.fromkeys(codes))


def _has_trusted_critical_variant_meaning(
    *,
    family: str,
    candidate: EvaluatedCandidate,
) -> bool:
    """Recheck either title grammar or identity-bound provider evidence."""

    if has_resolved_critical_variant_meaning(
        family=family,
        name=candidate.name,
    ):
        return True
    evidence = candidate.meaning_evidence
    if evidence is None:
        return False
    if (
        family == "огурцы"
        and evidence.variant_code == "fresh"
        and not has_standalone_provider_family_role(
            family=family,
            name=candidate.name,
        )
    ):
        return False
    return bool(
        evidence.offer_id == candidate.offer_id
        and evidence.family == family
        and evidence.retailer_slug == candidate.retailer_slug
        and evidence.store_id == candidate.store_id
        and provider_offer_identity_sha256(
            offer_id=candidate.offer_id,
            sku=candidate.sku,
            name=candidate.name,
        )
        == evidence.offer_identity_sha256
    )


def _trusted_candidate_variant_code(
    *,
    family: str,
    candidate: EvaluatedCandidate,
) -> str:
    evidence = candidate.meaning_evidence
    if evidence is not None and _has_trusted_critical_variant_meaning(
        family=family,
        candidate=candidate,
    ):
        return evidence.variant_code
    return candidate_variant_code(family, candidate.name)


def _primary_path_is_valid(
    *,
    authorization: PrimarySelectionAuthorization,
    result: ItemRecommendationResult,
    candidate: EvaluatedCandidate,
) -> bool:
    quantity_reasons = {
        "quantity_not_comparable",
        "unit_price_unavailable",
    }
    classification_reason = "classification_not_allowed_for_primary"
    observed_reasons = set(candidate.primary_exclusion_reasons)
    if authorization.path is PrimarySelectionPath.DIRECT_PRIMARY:
        return bool(
            candidate.primary_eligible
            and candidate.classification
            in result.policy.primary_classifications
            and not observed_reasons
        )
    if authorization.path is PrimarySelectionPath.QUANTITY_FALLBACK:
        return bool(
            not candidate.primary_eligible
            and candidate.classification
            in result.policy.primary_classifications
            and observed_reasons
            and observed_reasons <= quantity_reasons
        )
    if (
        authorization.path
        is PrimarySelectionPath.TYPED_ACCEPTABLE_FALLBACK
    ):
        return bool(
            candidate.classification
            == CandidateClassification.ACCEPTABLE_SUBSTITUTE
            and authorization.allowed_group_ids
            and authorization.selected_group_id
            in authorization.allowed_group_ids
            and not candidate.primary_eligible
            and observed_reasons
            and observed_reasons
            <= (quantity_reasons | {classification_reason})
        )
    if authorization.path is PrimarySelectionPath.GENERIC_MILK_FALLBACK:
        milk_intent = result.effective_decision_context.milk_intent
        return bool(
            milk_intent is not None
            and milk_intent.is_generic
            and candidate.classification
            == CandidateClassification.ACCEPTABLE_SUBSTITUTE
            and not candidate.primary_eligible
            and observed_reasons
            and observed_reasons
            <= (quantity_reasons | {classification_reason})
        )
    return False


def _validate_primary_selection_authorization(
    *,
    line: BasketLineInput,
    result: ItemRecommendationResult,
    recommended: RecommendedItem,
    candidate: EvaluatedCandidate,
) -> None:
    authorization = result.primary_selection_authorization
    resolution = result.variant_resolution
    context = result.effective_decision_context
    if authorization is None or resolution is None:
        raise BasketValidationError(
            ["primary selection authorization is missing."]
        )
    expected_constraints = requested_variant_constraints(
        result.intent.product_type,
        result.intent.original_query,
        result.intent.explicit_attributes,
    )
    assignments = [
        assignment
        for assignment in resolution.candidate_assignments
        if assignment.offer_id == candidate.offer_id
    ]
    selected_group = next(
        (
            group
            for group in resolution.groups
            if group.group_id == resolution.selected_group_id
        ),
        None,
    )
    candidate_code = _trusted_candidate_variant_code(
        family=result.intent.product_type,
        candidate=candidate,
    )
    projection_matches = bool(
        authorization.intent_sha256
        == intent_identity_sha256(result.intent.original_query)
        and authorization.intent_sha256
        == intent_identity_sha256(line.original_text)
        and authorization.variant_intent_constraints
        == expected_constraints
        and context.variant_intent_constraints == expected_constraints
        and authorization.allowed_group_ids
        == context.allowed_group_ids
        and authorization.choose_best == context.choose_best
        and authorization.selected_group_id
        == resolution.selected_group_id
        and authorization.offer_id == candidate.offer_id
        and authorization.candidate_identity_sha256
        == candidate_authorization_sha256(
            offer_id=candidate.offer_id,
            sku=candidate.sku,
            name=candidate.name,
        )
        and authorization.classification == candidate.classification
        and authorization.available == candidate.available
        and authorization.comparable_for_primary
        == candidate.comparable_for_primary
        and authorization.primary_eligible == candidate.primary_eligible
        and authorization.primary_exclusion_reasons
        == candidate.primary_exclusion_reasons
        and recommended.offer_id == authorization.offer_id
        and resolution.status is VariantResolutionStatus.RESOLVED
        and resolution.selected_group_id is not None
        and selected_group is not None
        and candidate.offer_id in selected_group.member_offer_ids
        and len(assignments) == 1
        and assignments[0].group_id == resolution.selected_group_id
        and assignments[0].classification == candidate.classification
        and assignments[0].candidate_signals
        == candidate.candidate_signals
        and result.variant_selection_reason_codes
        == (
            "variant_group_selected_before_price",
            *resolution.reason_codes,
        )
        and candidate.available
        and _primary_path_is_valid(
            authorization=authorization,
            result=result,
            candidate=candidate,
        )
    )
    required_codes = expected_constraints.required_variant_codes
    excluded_codes = expected_constraints.excluded_variant_codes
    semantics_match = bool(
        not any(
            variant_code_matches(candidate_code, excluded)
            for excluded in excluded_codes
        )
        and (
            not required_codes
            or any(
                variant_code_matches(candidate_code, required)
                for required in required_codes
            )
        )
        and (
            expected_constraints.status
            is VariantIntentStatus.RESOLVED
            or (
                expected_constraints.status
                is VariantIntentStatus.CLARIFICATION_REQUIRED
                and bool(authorization.allowed_group_ids)
                and authorization.selected_group_id
                in authorization.allowed_group_ids
            )
        )
        and expected_constraints.status
        is not VariantIntentStatus.UNRESOLVED
        and (
            not authorization.allowed_group_ids
            or authorization.selected_group_id
            in authorization.allowed_group_ids
            or authorization.choose_best
        )
    )
    if not projection_matches or not semantics_match:
        raise BasketValidationError(
            ["primary selection authorization replay failed."]
        )


class BasketRecommendationEngine:
    """Combine deterministic single-item results without network or AI."""

    def build(
        self,
        *,
        store_id: str,
        retailer_slug: str,
        created_at: str,
        lines: Sequence[BasketLineInput],
    ) -> BasketRecommendationResult:
        if not isinstance(store_id, str) or not STORE_ID_PATTERN.fullmatch(
            store_id
        ):
            raise BasketValidationError(["storeId is invalid."])
        if (
            not isinstance(retailer_slug, str)
            or not RETAILER_SLUG_PATTERN.fullmatch(retailer_slug)
        ):
            raise BasketValidationError(["retailerSlug is invalid."])
        timestamp = _validate_created_at(created_at)
        line_tuple = tuple(lines)
        if not line_tuple:
            raise BasketValidationError(
                ["At least one basket line is required."]
            )

        errors: list[str] = []
        seen_line_ids: set[str] = set()
        original_lines: list[OriginalBasketLine] = []
        for index, line in enumerate(line_tuple):
            prefix = f"lines[{index}]"
            if not isinstance(line, BasketLineInput):
                errors.append(f"{prefix} has an invalid type.")
                continue
            if (
                not isinstance(line.line_id, str)
                or not line.line_id
                or line.line_id in seen_line_ids
            ):
                errors.append(f"{prefix}.lineId is invalid or duplicated.")
            seen_line_ids.add(line.line_id)
            if (
                not isinstance(line.original_text, str)
                or not line.original_text.strip()
            ):
                errors.append(f"{prefix}.originalText is empty.")
            if (
                isinstance(line.requested_packages, bool)
                or not isinstance(line.requested_packages, int)
                or line.requested_packages < 1
                or line.requested_packages > 1000
            ):
                errors.append(
                    f"{prefix}.requestedPackages must be within 1..1000."
                )
            if line.item_result is None:
                if not line.unresolved_reason:
                    errors.append(
                        f"{prefix} needs unresolvedReason when itemResult "
                        "is null."
                    )
                elif line.unresolved_reason not in PUBLIC_UNRESOLVED_REASONS:
                    errors.append(
                        f"{prefix}.unresolvedReason is not public."
                    )
            else:
                if line.unresolved_reason is not None:
                    errors.append(
                        f"{prefix} cannot have unresolvedReason when "
                        "itemResult is present."
                    )
                if (
                    line.item_result.optimization_scope.retailer_slug
                    != retailer_slug
                ):
                    errors.append(f"{prefix} belongs to another retailer.")
                if canonical_intent_key(line.original_text) != (
                    canonical_intent_key(
                        line.item_result.intent.original_query
                    )
                ):
                    errors.append(
                        f"{prefix} does not match its item intent."
                    )
                if any(
                    candidate.store_id != store_id
                    or candidate.retailer_slug != retailer_slug
                    for candidate in line.item_result.evaluated_candidates
                ):
                    errors.append(f"{prefix} belongs to another store.")
            original_lines.append(
                OriginalBasketLine(
                    line_id=line.line_id,
                    original_text=line.original_text,
                    requested_packages=line.requested_packages,
                )
            )
        if errors:
            raise BasketValidationError(errors)

        selected: list[SelectedBasketLine] = []
        unresolved: list[UnresolvedBasketLine] = []
        consent_lines: list[ConsentRequiredBasketLine] = []
        selected_offer_keys: dict[str, str | None] = {}
        subtotal_exact = Decimal("0")
        total_packages = 0

        for line in line_tuple:
            if line.item_result is None:
                unresolved.append(
                    UnresolvedBasketLine(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        reason=line.unresolved_reason
                        or LINE_PROCESSING_FAILED_REASON,
                    )
                )
                continue
            recommended = line.item_result.recommended
            if recommended is None:
                unresolved_reason = "no_reliable_exact_recommendation"
                if (
                    line.item_result.variant_resolution is not None
                    and CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                    in line.item_result.variant_resolution.reason_codes
                ):
                    unresolved_reason = (
                        CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                    )
                unresolved.append(
                    UnresolvedBasketLine(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        reason=unresolved_reason,
                    )
                )
                continue
            variant_resolution = line.item_result.variant_resolution
            trusted_family = line.item_result.intent.product_type
            evaluated_by_id = {
                candidate.offer_id: candidate
                for candidate in line.item_result.evaluated_candidates
            }
            trusted_recommended = evaluated_by_id.get(
                recommended.offer_id
            )
            if (
                trusted_recommended is not None
                and not _recommended_matches_candidate(
                    recommended,
                    trusted_recommended,
                )
            ):
                raise BasketValidationError(
                    [
                        "RecommendedItem does not match its trusted "
                        "evaluated candidate."
                    ]
                )
            if (
                variant_resolution is None
                or variant_resolution.product_family != trusted_family
                or trusted_recommended is None
                or trusted_recommended.name != recommended.name
                or recommended.offer_id
                not in set(variant_resolution.selected_offer_ids())
                or (
                    CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                    in variant_resolution.reason_codes
                )
                or not _has_trusted_critical_variant_meaning(
                    family=trusted_family,
                    candidate=trusted_recommended,
                )
            ):
                unresolved_reason = "no_reliable_exact_recommendation"
                if (
                    variant_resolution is not None
                    and (
                        CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                        in variant_resolution.reason_codes
                        or (
                            trusted_recommended is None
                            or not _has_trusted_critical_variant_meaning(
                                family=trusted_family,
                                candidate=trusted_recommended,
                            )
                        )
                    )
                ):
                    unresolved_reason = (
                        CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                    )
                unresolved.append(
                    UnresolvedBasketLine(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        reason=unresolved_reason,
                    )
                )
                continue

            _validate_primary_selection_authorization(
                line=line,
                result=line.item_result,
                recommended=recommended,
                candidate=trusted_recommended,
            )

            selected_semantic_ids = set(
                variant_resolution.selected_offer_ids()
            )
            group_id_by_offer = {
                assignment.offer_id: assignment.group_id
                for assignment in variant_resolution.candidate_assignments
            }

            def safe_substitution(substitution) -> bool:
                trusted_candidate = evaluated_by_id.get(
                    substitution.offer_id
                )
                return bool(
                    trusted_candidate is not None
                    and trusted_candidate.available
                    and trusted_candidate.offer_id
                    != trusted_recommended.offer_id
                    and _substitution_matches_candidate(
                        substitution,
                        trusted_candidate,
                        recommended=trusted_recommended,
                        assumption=line.item_result.quantity_assumption,
                    )
                    and trusted_candidate.classification
                    in line.item_result.policy.substitution_classifications
                    and _has_trusted_critical_variant_meaning(
                        family=trusted_family,
                        candidate=trusted_candidate,
                    )
                    and (
                        not requires_resolved_critical_variant_meaning(
                            trusted_family
                        )
                        or (
                            substitution.offer_id
                            in selected_semantic_ids
                            and group_id_by_offer.get(
                                substitution.offer_id
                            )
                            == variant_resolution.selected_group_id
                        )
                    )
                )

            safe_economic_substitutions = tuple(
                substitution
                for substitution in (
                    line.item_result.economically_useful_substitutions
                )
                if safe_substitution(substitution)
            )
            safe_other_substitutions = tuple(
                substitution
                for substitution in (
                    line.item_result.other_acceptable_substitutions
                )
                if safe_substitution(substitution)
            )

            self._validate_recommended_identity(
                recommended,
                store_id=store_id,
                retailer_slug=retailer_slug,
            )
            candidate_url = _validated_candidate_url(
                recommended.candidate_web_url,
                store_id=store_id,
            )
            consent_required = requires_explicit_consent(
                signals=recommended.candidate_signals,
                trusted_differences=recommended.trusted_differences,
            )
            if consent_required:
                unresolved.append(
                    UnresolvedBasketLine(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        reason="material_difference_requires_consent",
                    )
                )
                consent_lines.append(
                    ConsentRequiredBasketLine(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        proposed_offer_id=recommended.offer_id,
                        proposed_sku=recommended.sku,
                        proposed_name=recommended.name,
                        classification=recommended.classification,
                        confidence=recommended.confidence,
                        material_differences=(
                            recommended.material_differences
                        ),
                        consumer_warnings=(
                            recommended.consumer_warnings
                        ),
                        trusted_differences=(
                            recommended.trusted_differences
                        ),
                        candidate_web_url=candidate_url,
                        first_image=recommended.first_image,
                    )
                )
                continue

            prior_key = selected_offer_keys.get(recommended.offer_id)
            if recommended.offer_id in selected_offer_keys and not (
                line.processing_key is not None
                and line.processing_key == prior_key
            ):
                raise BasketValidationError(
                    [
                        "The same offerId cannot satisfy unrelated basket "
                        "lines automatically."
                    ]
                )
            selected_offer_keys[recommended.offer_id] = (
                line.processing_key
            )
            line_total_exact = (
                recommended.package_price_rub
                * Decimal(line.requested_packages)
            )
            subtotal_exact += line_total_exact
            total_packages += line.requested_packages
            selected.append(
                SelectedBasketLine(
                    line_id=line.line_id,
                    original_text=line.original_text,
                    offer_id=recommended.offer_id,
                    sku=recommended.sku,
                    name=recommended.name,
                    display_quantity=_display_quantity(recommended),
                    volume_raw=recommended.volume_raw,
                    volume_from_name_raw=(
                        recommended.volume_from_name_raw
                    ),
                    quantity_status=recommended.quantity_status,
                    available=recommended.available,
                    catalog_fetched_at=(
                        recommended.catalog_fetched_at
                    ),
                    matched_attributes=recommended.matched_attributes,
                    selection_reason_codes=_selection_reason_codes(
                        line.item_result.intent,
                        recommended,
                    ),
                    requested_packages=line.requested_packages,
                    package_price_rub=money(
                        recommended.package_price_rub
                    ),
                    original_price_rub=money(
                        recommended.original_price_rub
                    ),
                    discount_amount_rub=money(
                        recommended.discount_amount_rub
                    ),
                    discount_percent=recommended.discount_percent,
                    computed_unit_price_rub=(
                        recommended.normalized_unit_price_rub
                    ),
                    computed_unit_basis=(
                        recommended.package_quantity.unit
                        if (
                            recommended.normalized_unit_price_rub
                            is not None
                            and recommended.package_quantity is not None
                        )
                        else None
                    ),
                    economically_useful_substitutions=(
                        safe_economic_substitutions
                    ),
                    other_acceptable_substitution_count=len(
                        safe_other_substitutions
                    ),
                    line_total_rub=money(line_total_exact),
                    classification=recommended.classification,
                    confidence=recommended.confidence,
                    material_differences=(
                        recommended.material_differences
                    ),
                    consumer_warnings=_selection_consumer_warnings(
                        line.item_result.intent,
                        recommended,
                    ),
                    consent_required=False,
                    trusted_differences=(
                        recommended.trusted_differences
                    ),
                    candidate_web_url=candidate_url,
                    first_image=recommended.first_image,
                )
            )

        return BasketRecommendationResult(
            calculation_version=BASKET_CALCULATION_VERSION,
            store_id=store_id,
            retailer_slug=retailer_slug,
            created_at=timestamp,
            original_user_lines=tuple(original_lines),
            selected_lines=tuple(selected),
            unresolved_lines=tuple(unresolved),
            consent_required_lines=tuple(consent_lines),
            product_subtotal_rub=money(subtotal_exact),
            total_packages=total_packages,
            limitations=BASKET_LIMITATIONS,
            optimization_scope=BasketOptimizationScope(
                selected_line_count=len(selected),
                unresolved_line_count=len(unresolved),
            ),
        )

    @staticmethod
    def _validate_recommended_identity(
        recommended: RecommendedItem,
        *,
        store_id: str,
        retailer_slug: str,
    ) -> None:
        errors: list[str] = []
        if recommended.store_id != store_id:
            errors.append("Recommended item belongs to another store.")
        if recommended.retailer_slug != retailer_slug:
            errors.append("Recommended item belongs to another retailer.")
        if not recommended.offer_id:
            errors.append("Recommended offerId is empty.")
        if not recommended.sku:
            errors.append("Recommended sku is empty.")
        if recommended.package_price_rub < 0:
            errors.append("Recommended package price is negative.")
        if not Decimal("0") <= recommended.confidence <= Decimal("1"):
            errors.append("Recommended confidence is outside 0..1.")
        if errors:
            raise BasketValidationError(errors)
