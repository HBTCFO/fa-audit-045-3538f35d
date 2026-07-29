from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, Mapping, Sequence

from .clarification_models import UserVariantDecision
from .matcher_models import (
    CandidateClassification,
    MilkFatSubstitute,
    ShoppingIntent,
)
from .models import (
    NormalizedCatalogOffer,
    NormalizedUnit,
    QuantityStatus,
)
from .milk_variant_policy import (
    MILK_VARIANT_POLICY_VERSION,
    MilkVariantIntent,
    apply_milk_variant_policy,
    explicitly_requires_szmzh,
    requires_explicit_consent,
)
from .product_variant_resolver import ProductVariantResolver
from .provider_category_evidence import (
    ProviderCategoryMembershipEvidence,
)
from .recommendation_models import (
    BaselineComparison,
    EffectiveDecisionContext,
    EvaluatedCandidate,
    ItemRecommendationResult,
    OptimizationPolicy,
    OptimizationScope,
    OptionalSubstitution,
    PrimarySelectionAuthorization,
    PrimarySelectionPath,
    PurchasePlan,
    PurchaseQuantity,
    QuantityAssumption,
    QuantityAssumptionKind,
    RecommendedItem,
    SzmzhStateSource,
)
from .semantic_authorization import (
    candidate_authorization_sha256,
    intent_identity_sha256,
)
from .recommendation_policy import (
    compatibility_consumer_warnings,
    compatibility_material_differences,
    derive_quantity_assumption,
    merge_deterministic_signal_differences,
    money,
    validate_policy,
    whole_packages,
)
from .recommendation_validation import (
    JoinedRecommendationCandidate,
    RecommendationInputValidator,
    RecommendationValidationError,
)
from .trusted_attributes import TrustedAttributeBuilder
from .variant_family_policy import (
    requested_variant_code,
    requested_variant_constraints,
    requires_resolved_critical_variant_meaning,
)
from .variant_models import (
    ResolverInput,
    VariantCandidateInput,
    VariantDifference,
    VariantMeaningEvidence,
    VariantResolutionStatus,
)


CALCULATION_VERSION = "single-item-recommendation-v1.8"
MANDATORY_LIMITATIONS = (
    "Расчёт выполнен для одного магазина.",
    "Расчёт выполнен для одной витрины.",
    "Доставка и сервисные сборы не учтены.",
    "Минимальная сумма заказа не учтена.",
    "Акции уровня всей корзины не учтены.",
    "Наличие отражает только момент получения каталога.",
)


def _package_quantity(
    offer: NormalizedCatalogOffer,
) -> PurchaseQuantity | None:
    if (
        offer.quantity_status
        in (QuantityStatus.CONFLICT, QuantityStatus.UNKNOWN)
        or offer.normalized_quantity is None
        or offer.normalized_unit is None
        or offer.normalized_quantity <= 0
    ):
        return None
    return PurchaseQuantity(
        quantity=offer.normalized_quantity,
        unit=offer.normalized_unit,
    )


def _exact_unit_price(
    *,
    package_price: Decimal,
    package_quantity: PurchaseQuantity | None,
) -> Decimal | None:
    if package_quantity is None or package_quantity.quantity <= 0:
        return None
    return package_price / package_quantity.quantity


def _is_comparable(
    *,
    package_quantity: PurchaseQuantity | None,
    assumption: QuantityAssumption,
) -> bool:
    if (
        package_quantity is None
        or assumption.reference_quantity is None
        or assumption.reference_unit is None
        or package_quantity.unit != assumption.reference_unit
    ):
        return False
    if (
        assumption.kind
        == QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY
    ):
        return True
    if assumption.comparable_range is None:
        return False
    return (
        assumption.comparable_range.minimum
        <= package_quantity.quantity
        <= assumption.comparable_range.maximum
    )


def _purchase_plan(
    *,
    package_price: Decimal,
    package_quantity: PurchaseQuantity | None,
    assumption: QuantityAssumption,
) -> PurchasePlan | None:
    if (
        assumption.kind
        != QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY
        or package_quantity is None
        or assumption.reference_quantity is None
        or assumption.reference_unit != package_quantity.unit
    ):
        return None
    packages = whole_packages(
        assumption.reference_quantity / package_quantity.quantity
    )
    acquired = package_quantity.quantity * packages
    surplus = max(
        acquired - assumption.reference_quantity,
        Decimal("0"),
    )
    return PurchasePlan(
        packages_to_buy=packages,
        acquired_quantity=acquired,
        surplus_quantity=surplus,
        unit=package_quantity.unit,
        total_price_rub=money(package_price * packages),
    )


def _primary_sort_key(candidate: EvaluatedCandidate) -> tuple[object, ...]:
    assert candidate.unit_price_exact_rub is not None
    return (
        candidate.unit_price_exact_rub,
        candidate.package_price_rub,
        -candidate.semantic_score,
        candidate.offer_id,
    )


def _substitution_sort_key(
    candidate: EvaluatedCandidate,
) -> tuple[object, ...]:
    return (
        0 if candidate.comparable_for_primary else 1,
        (
            candidate.unit_price_exact_rub
            if candidate.unit_price_exact_rub is not None
            else Decimal("Infinity")
        ),
        -candidate.semantic_score,
        candidate.package_price_rub,
        candidate.offer_id,
    )


def _fallback_primary_sort_key(
    candidate: EvaluatedCandidate,
) -> tuple[object, ...]:
    return (
        candidate.package_price_rub,
        -candidate.semantic_score,
        candidate.offer_id,
    )


def _display_quantity(candidate: EvaluatedCandidate) -> str | None:
    """Use normalized quantity sources without parsing the product name."""

    if candidate.volume_from_name_raw:
        return candidate.volume_from_name_raw
    if candidate.volume_raw:
        return candidate.volume_raw
    if candidate.package_quantity is None:
        return None
    suffix = {
        NormalizedUnit.LITER: "л",
        NormalizedUnit.KILOGRAM: "кг",
        NormalizedUnit.ITEM: "шт",
    }[candidate.package_quantity.unit]
    return (
        f"{candidate.package_quantity.quantity.normalize()} {suffix}"
    )


class SingleItemRecommendationEngine:
    """Deterministic single-item optimizer with no AI or network calls."""

    def __init__(
        self,
        *,
        validator: RecommendationInputValidator | None = None,
        variant_resolver: ProductVariantResolver | None = None,
    ) -> None:
        self.validator = validator or RecommendationInputValidator()
        self.variant_resolver = (
            variant_resolver or ProductVariantResolver()
        )
        self.trusted_attribute_builder = TrustedAttributeBuilder()

    def _evaluate_candidate(
        self,
        joined: JoinedRecommendationCandidate,
        *,
        assumption: QuantityAssumption,
        policy: OptimizationPolicy,
        milk_intent: MilkVariantIntent,
        intent: ShoppingIntent,
        trusted_differences: tuple[VariantDifference, ...],
        meaning_evidence: VariantMeaningEvidence | None,
    ) -> EvaluatedCandidate:
        offer = joined.offer
        match = joined.match
        trusted_differences = merge_deterministic_signal_differences(
            signals=match.candidate_signals,
            differences=trusted_differences,
        )
        expected_discount = max(
            offer.original_price_rub - offer.current_price_rub,
            Decimal("0"),
        )
        discount_percent = (
            money(
                expected_discount
                / offer.original_price_rub
                * Decimal("100")
            )
            if offer.original_price_rub > 0
            else Decimal("0.00")
        )
        package_quantity = _package_quantity(offer)
        unit_price_exact = _exact_unit_price(
            package_price=offer.current_price_rub,
            package_quantity=package_quantity,
        )
        normalized_unit_price = (
            money(unit_price_exact)
            if unit_price_exact is not None
            else None
        )
        comparable = _is_comparable(
            package_quantity=package_quantity,
            assumption=assumption,
        )
        warnings = compatibility_consumer_warnings(
            trusted_differences,
            signals=match.candidate_signals,
        )
        material_differences = compatibility_material_differences(
            trusted_differences,
        )

        exclusion_reasons: list[str] = []
        if match.classification not in policy.primary_classifications:
            exclusion_reasons.append(
                "classification_not_allowed_for_primary"
            )
        if not offer.available:
            exclusion_reasons.append("unavailable")
        if not comparable:
            exclusion_reasons.append("quantity_not_comparable")
        if normalized_unit_price is None:
            exclusion_reasons.append("unit_price_unavailable")
        if (
            match.candidate_signals.milk_fat_substitute
            in {
                MilkFatSubstitute.CONTAINS,
                MilkFatSubstitute.SUSPECTED,
            }
            and not policy.allow_material_substitutions
            and not explicitly_requires_szmzh(milk_intent)
        ):
            exclusion_reasons.append(
                "material_substitution_not_allowed_for_primary"
            )

        return EvaluatedCandidate(
            store_id=offer.store_id,
            retailer_slug=offer.retailer_slug,
            offer_id=offer.offer_id,
            sku=offer.sku,
            name=offer.name,
            classification=match.classification,
            semantic_score=match.semantic_score,
            confidence=match.confidence,
            available=offer.available,
            volume_raw=offer.volume_raw,
            volume_from_name_raw=offer.volume_from_name_raw,
            quantity_status=offer.quantity_status,
            quantity_conflict=offer.quantity_conflict,
            quantity_candidates=offer.quantity_candidates,
            normalization_warnings=offer.normalization_warnings,
            catalog_fetched_at=offer.fetched_at,
            matched_attributes=self.trusted_attribute_builder.build(
                intent=intent,
                offer=offer,
                signals=match.candidate_signals,
            ),
            package_price_rub=money(offer.current_price_rub),
            original_price_rub=money(offer.original_price_rub),
            discount_amount_rub=money(expected_discount),
            discount_percent=discount_percent,
            package_quantity=package_quantity,
            normalized_unit_price_rub=normalized_unit_price,
            unit_price_exact_rub=unit_price_exact,
            comparable_for_primary=comparable,
            primary_eligible=not exclusion_reasons,
            primary_exclusion_reasons=tuple(exclusion_reasons),
            candidate_signals=match.candidate_signals,
            material_differences=material_differences,
            consumer_warnings=warnings,
            substitution_changes=tuple(
                difference.description
                for difference in trusted_differences
            ),
            source_index=joined.source_index,
            candidate_web_url=offer.candidate_web_url,
            first_image=offer.first_image,
            purchase_plan=_purchase_plan(
                package_price=offer.current_price_rub,
                package_quantity=package_quantity,
                assumption=assumption,
            ),
            trusted_differences=trusted_differences,
            meaning_evidence=meaning_evidence,
        )

    @staticmethod
    def _baseline_comparison(
        *,
        recommended: EvaluatedCandidate,
        baseline: EvaluatedCandidate | None,
        assumption: QuantityAssumption,
    ) -> BaselineComparison | None:
        if baseline is None:
            return None
        package_delta = money(
            recommended.package_price_rub - baseline.package_price_rub
        )
        comparable_delta: Decimal | None = None
        savings: Decimal | None = None
        if (
            recommended.unit_price_exact_rub is not None
            and baseline.unit_price_exact_rub is not None
            and assumption.reference_quantity is not None
            and recommended.package_quantity is not None
            and baseline.package_quantity is not None
            and recommended.package_quantity.unit
            == baseline.package_quantity.unit
            == assumption.reference_unit
        ):
            comparable_delta = money(
                (
                    recommended.unit_price_exact_rub
                    - baseline.unit_price_exact_rub
                )
                * assumption.reference_quantity
            )
            savings = money(max(-comparable_delta, Decimal("0")))
        return BaselineComparison(
            baseline_offer_id=baseline.offer_id,
            comparable_volume_cost_delta_rub=comparable_delta,
            package_price_delta_rub=package_delta,
            savings_against_baseline_rub=savings,
            explanation=(
                "Экономия рассчитана только относительно явно заданного "
                "baselineOfferId; цена упаковки и стоимость сопоставимого "
                "объёма показаны раздельно."
            ),
        )

    @staticmethod
    def _recommended_item(
        candidate: EvaluatedCandidate,
        *,
        baseline_comparison: BaselineComparison | None,
        alternative: bool = False,
        quantity_fallback: bool = False,
        variant_reasons: tuple[str, ...] = (),
        best_comparable_unit_price: bool = False,
    ) -> RecommendedItem:
        if quantity_fallback:
            reasons = (
                "exact_match",
                "доступен",
                "количество conflict/unknown: unit-price ranking отключён",
                "fallback по semanticScore и цене целой упаковки",
            )
        else:
            reasons = (
                (
                    "exact_match",
                    "доступен",
                    "упаковка сопоставима с referenceQuantity",
                    "альтернативный exact_match-кандидат",
                )
                if alternative
                else (
                    "exact_match",
                    "доступен",
                    "упаковка сопоставима с referenceQuantity",
                )
            )
            if best_comparable_unit_price and not alternative:
                reasons = (
                    *reasons,
                    "минимальная нормализованная стоимость среди eligible "
                    "exact_match-кандидатов",
                )
        reasons = tuple(dict.fromkeys((*reasons, *variant_reasons)))
        return RecommendedItem(
            store_id=candidate.store_id,
            retailer_slug=candidate.retailer_slug,
            offer_id=candidate.offer_id,
            sku=candidate.sku,
            name=candidate.name,
            classification=candidate.classification,
            semantic_score=candidate.semantic_score,
            confidence=candidate.confidence,
            material_differences=candidate.material_differences,
            candidate_signals=candidate.candidate_signals,
            volume_raw=candidate.volume_raw,
            volume_from_name_raw=candidate.volume_from_name_raw,
            quantity_status=candidate.quantity_status,
            available=candidate.available,
            catalog_fetched_at=candidate.catalog_fetched_at,
            matched_attributes=candidate.matched_attributes,
            package_price_rub=candidate.package_price_rub,
            original_price_rub=candidate.original_price_rub,
            package_quantity=candidate.package_quantity,
            normalized_unit_price_rub=(
                candidate.normalized_unit_price_rub
            ),
            candidate_web_url=candidate.candidate_web_url,
            first_image=candidate.first_image,
            discount_amount_rub=candidate.discount_amount_rub,
            discount_percent=candidate.discount_percent,
            recommendation_reasons=reasons,
            consumer_warnings=candidate.consumer_warnings,
            purchase_plan=candidate.purchase_plan,
            baseline_comparison=baseline_comparison,
            trusted_differences=candidate.trusted_differences,
        )

    @staticmethod
    def _optional_substitution(
        candidate: EvaluatedCandidate,
        *,
        recommended: EvaluatedCandidate,
        assumption: QuantityAssumption,
    ) -> OptionalSubstitution:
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

        if (
            candidate.comparable_for_primary
            and reference_cost_delta is not None
        ):
            label = (
                "дешевле выбранной рекомендации по стоимости "
                "referenceQuantity"
                if reference_cost_delta < 0
                else "стоимость сопоставимого объёма"
            )
        else:
            label = (
                "разница в цене упаковки; объёмы несопоставимы"
            )
        what_user_gets = (
            candidate.substitution_changes
            or candidate.material_differences
            or ("характеристики optional substitution",)
        )
        return OptionalSubstitution(
            store_id=candidate.store_id,
            retailer_slug=candidate.retailer_slug,
            offer_id=candidate.offer_id,
            sku=candidate.sku,
            name=candidate.name,
            classification=candidate.classification,
            semantic_score=candidate.semantic_score,
            confidence=candidate.confidence,
            display_quantity=_display_quantity(candidate),
            package_price_rub=candidate.package_price_rub,
            original_price_rub=candidate.original_price_rub,
            discount_amount_rub=candidate.discount_amount_rub,
            discount_percent=candidate.discount_percent,
            package_quantity=candidate.package_quantity,
            normalized_unit_price_rub=(
                candidate.normalized_unit_price_rub
            ),
            comparable_for_primary=candidate.comparable_for_primary,
            package_price_delta_rub=package_delta,
            unit_price_delta_rub=unit_price_delta,
            unit_price_basis=unit_price_basis,
            reference_quantity_cost_delta_rub=reference_cost_delta,
            reference_quantity=reference_quantity,
            quantity_delta=quantity_delta,
            quantity_delta_unit=quantity_unit,
            consent_required=requires_explicit_consent(
                signals=candidate.candidate_signals,
                trusted_differences=candidate.trusted_differences,
            ),
            material_differences=candidate.material_differences,
            consumer_warnings=candidate.consumer_warnings,
            what_user_gets_instead=what_user_gets,
            price_comparison_label=label,
            candidate_web_url=candidate.candidate_web_url,
            first_image=candidate.first_image,
            trusted_differences=candidate.trusted_differences,
        )

    def recommend(
        self,
        *,
        normalized_products: Sequence[NormalizedCatalogOffer],
        matcher_payload: Mapping[str, Any],
        retailer_name: str,
        retailer_slug: str,
        policy: OptimizationPolicy | None = None,
        user_decision: UserVariantDecision | None = None,
        provider_category_evidence: (
            ProviderCategoryMembershipEvidence | None
        ) = None,
    ) -> ItemRecommendationResult:
        selected_policy = policy or OptimizationPolicy()
        validate_policy(selected_policy)
        validated_input = self.validator.validate(
            normalized_products=normalized_products,
            matcher_payload=matcher_payload,
        )
        milk_resolution = apply_milk_variant_policy(
            intent=validated_input.intent,
            candidates=validated_input.candidates,
            szmzh_state_override=(
                user_decision.szmzh_state
                if user_decision is not None
                else None
            ),
        )
        validated = replace(
            validated_input,
            candidates=milk_resolution.candidates,
        )
        if provider_category_evidence is not None:
            provider_category_evidence.validate_catalog_context(
                offers=tuple(
                    joined.offer for joined in validated.candidates
                ),
                retailer_slug=retailer_slug,
                product_family=validated.intent.product_type,
            )
            validated = replace(
                validated,
                # Supported-family groups are rebuilt by app policy. A
                # provider proposal cannot veto current, identity-bound
                # category evidence with a stochastic status. The evidence
                # proves freshness only; it never upgrades candidate
                # product-family relevance or matcher classification.
                variant_proposal=None,
            )
        meaning_evidence_by_offer = {
            joined.offer.offer_id: (
                provider_category_evidence.meaning_evidence_for(
                    joined.offer.offer_id
                )
                if provider_category_evidence is not None
                else None
            )
            for joined in validated.candidates
        }
        if any(
            joined.offer.retailer_slug != retailer_slug
            for joined in validated.candidates
        ):
            raise RecommendationValidationError(
                ["retailerSlug differs from normalized catalog data."]
            )

        resolver_candidates = tuple(
            VariantCandidateInput(
                offer_id=joined.offer.offer_id,
                name=joined.offer.name,
                volume_raw=joined.offer.volume_raw,
                volume_from_name_raw=joined.offer.volume_from_name_raw,
                normalized_quantity=joined.offer.normalized_quantity,
                normalized_unit=joined.offer.normalized_unit,
                candidate_signals=joined.match.candidate_signals,
                classification=joined.match.classification,
                meaning_evidence=meaning_evidence_by_offer[
                    joined.offer.offer_id
                ],
            )
            for joined in validated.candidates
        )
        product_variant_resolution = self.variant_resolver.resolve(
            ResolverInput(
                intent=validated.intent,
                candidates=resolver_candidates,
                proposal=validated.variant_proposal,
                user_decision=user_decision,
            )
        )
        groups_by_id = {
            group.group_id: group
            for group in product_variant_resolution.groups
        }
        differences_by_offer = {
            assignment.offer_id: groups_by_id[
                assignment.group_id
            ].differences
            for assignment in (
                product_variant_resolution.candidate_assignments
            )
        }
        selected_variant_ids = set(
            product_variant_resolution.selected_offer_ids()
        )
        group_id_by_offer = {
            assignment.offer_id: assignment.group_id
            for assignment in product_variant_resolution.candidate_assignments
        }
        selected_group_id = product_variant_resolution.selected_group_id
        substitution_allowed_ids = set(selected_variant_ids)
        if selected_group_id is not None:
            substitution_allowed_ids.update(
                offer_id
                for offer_id, differences in differences_by_offer.items()
                if (
                    group_id_by_offer.get(offer_id) != selected_group_id
                    and differences
                )
            )
        quantity_assumption_candidates = validated.candidates
        if requires_resolved_critical_variant_meaning(
            validated.intent.product_type
        ):
            quantity_assumption_candidates = tuple(
                joined
                for joined in validated.candidates
                if joined.offer.offer_id in selected_variant_ids
            )
        assumption = derive_quantity_assumption(
            intent=validated.intent,
            candidates=quantity_assumption_candidates,
            policy=selected_policy,
        )
        evaluated = tuple(
            self._evaluate_candidate(
                joined,
                assumption=assumption,
                policy=selected_policy,
                milk_intent=milk_resolution.intent,
                intent=validated.intent,
                trusted_differences=differences_by_offer.get(
                    joined.offer.offer_id,
                    (),
                ),
                meaning_evidence=meaning_evidence_by_offer[
                    joined.offer.offer_id
                ],
            )
            for joined in validated.candidates
        )
        evaluated_by_id = {
            candidate.offer_id: candidate for candidate in evaluated
        }

        baseline: EvaluatedCandidate | None = None
        if selected_policy.baseline_offer_id is not None:
            baseline = evaluated_by_id.get(
                selected_policy.baseline_offer_id
            )
            if baseline is None:
                raise RecommendationValidationError(
                    ["baselineOfferId is not present in candidates."]
                )
            if (
                requires_resolved_critical_variant_meaning(
                    validated.intent.product_type
                )
                and baseline.offer_id not in selected_variant_ids
            ):
                raise RecommendationValidationError(
                    [
                        "baselineOfferId is outside the selected semantic "
                        "variant group."
                    ]
                )

        eligible_ids = selected_variant_ids
        evaluated = tuple(
            (
                candidate
                if (
                    candidate.offer_id in eligible_ids
                    or not candidate.primary_eligible
                )
                else replace(
                    candidate,
                    primary_eligible=False,
                    primary_exclusion_reasons=tuple(
                        dict.fromkeys(
                            (
                                *candidate.primary_exclusion_reasons,
                                "variant_group_not_selected_for_primary",
                            )
                        )
                    ),
                )
            )
            for candidate in evaluated
        )
        evaluated_by_id = {
            candidate.offer_id: candidate for candidate in evaluated
        }
        eligible = sorted(
            (
                candidate
                for candidate in evaluated
                if candidate.offer_id in eligible_ids
                and candidate.primary_eligible
            ),
            key=_primary_sort_key,
        )
        quantity_fallback = False
        recommended_candidate = eligible[0] if eligible else None
        if recommended_candidate is None:
            fallback_pool = [
                candidate
                for candidate in evaluated
                if candidate.offer_id in eligible_ids
                if candidate.available
                and (
                    candidate.classification
                    in selected_policy.primary_classifications
                    or (
                        user_decision is not None
                        and candidate.offer_id in eligible_ids
                        and candidate.classification
                        == CandidateClassification.ACCEPTABLE_SUBSTITUTE
                    )
                    or (
                        milk_resolution.intent.is_generic
                        and candidate.classification
                        == CandidateClassification.ACCEPTABLE_SUBSTITUTE
                    )
                )
                and (
                    candidate.candidate_signals.milk_fat_substitute
                    not in {
                        MilkFatSubstitute.CONTAINS,
                        MilkFatSubstitute.SUSPECTED,
                    }
                    or selected_policy.allow_material_substitutions
                    or explicitly_requires_szmzh(milk_resolution.intent)
                )
            ]
            fallback_candidates = sorted(
                fallback_pool,
                key=lambda candidate: (
                    0
                    if candidate.unit_price_exact_rub is not None
                    else 1,
                    (
                        candidate.unit_price_exact_rub
                        if candidate.unit_price_exact_rub is not None
                        else Decimal("Infinity")
                    ),
                    *_fallback_primary_sort_key(candidate),
                ),
            )
            if fallback_candidates:
                recommended_candidate = fallback_candidates[0]
                quantity_fallback = (
                    recommended_candidate.unit_price_exact_rub is None
                )
        baseline_comparison = (
            self._baseline_comparison(
                recommended=recommended_candidate,
                baseline=baseline,
                assumption=assumption,
            )
            if recommended_candidate
            else None
        )
        variant_reason_codes = (
            (
                "variant_group_selected_before_price",
                *product_variant_resolution.reason_codes,
            )
            if recommended_candidate
            else product_variant_resolution.reason_codes
        )
        variant_explanation = (
            product_variant_resolution.user_explanation
        )
        best_comparable_unit_price = bool(
            recommended_candidate is not None
            and recommended_candidate.primary_eligible
            and recommended_candidate.unit_price_exact_rub is not None
            and recommended_candidate.unit_price_exact_rub
            == min(
                candidate.unit_price_exact_rub
                for candidate in eligible
                if candidate.unit_price_exact_rub is not None
            )
        )

        recommended = (
            self._recommended_item(
                recommended_candidate,
                baseline_comparison=baseline_comparison,
                quantity_fallback=quantity_fallback,
                variant_reasons=variant_reason_codes,
                best_comparable_unit_price=(
                    best_comparable_unit_price
                ),
            )
            if recommended_candidate
            else None
        )

        exact_alternatives: tuple[RecommendedItem, ...] = ()
        economically_useful_substitutions: tuple[
            OptionalSubstitution, ...
        ] = ()
        other_acceptable_substitutions: tuple[
            OptionalSubstitution, ...
        ] = ()
        if recommended_candidate:
            alternative_candidates = [
                candidate
                for candidate in eligible[1:]
                if candidate.classification
                == CandidateClassification.EXACT_MATCH
            ][: selected_policy.maximum_alternatives]
            exact_alternatives = tuple(
                self._recommended_item(
                    candidate,
                    baseline_comparison=None,
                    alternative=True,
                    variant_reasons=variant_reason_codes,
                )
                for candidate in alternative_candidates
            )

            substitutions = sorted(
                (
                    candidate
                    for candidate in evaluated
                    if candidate.available
                    and candidate.offer_id in substitution_allowed_ids
                    and candidate.offer_id
                    != recommended_candidate.offer_id
                    and candidate.classification
                    in selected_policy.substitution_classifications
                ),
                key=_substitution_sort_key,
            )[: selected_policy.maximum_alternatives]
            substitution_models = tuple(
                self._optional_substitution(
                    candidate,
                    recommended=recommended_candidate,
                    assumption=assumption,
                )
                for candidate in substitutions
            )
            economically_useful_substitutions = tuple(
                candidate
                for candidate in substitution_models
                if candidate.comparable_for_primary
                and candidate.reference_quantity_cost_delta_rub
                is not None
                and candidate.reference_quantity_cost_delta_rub < 0
            )
            other_acceptable_substitutions = tuple(
                candidate
                for candidate in substitution_models
                if candidate
                not in economically_useful_substitutions
            )

        limitations = list(MANDATORY_LIMITATIONS)
        if (
            assumption.kind
            == QuantityAssumptionKind.INFERRED_TYPICAL_PACK
        ):
            limitations.append(
                "Inferred quantity не является явно указанным желанием "
                "пользователя."
            )
        if selected_policy.baseline_offer_id is None:
            limitations.append(
                "Экономия не заявляется: baselineOfferId не задан; "
                "показывается только разница цен и стоимости сопоставимого "
                "объёма."
            )
        limitations.append(
            "Непроверенные contextualInference не используются для "
            "eligibility или денежных расчётов."
        )
        if provider_category_evidence is not None:
            limitations.append(
                "Категорийное evidence используется только как "
                "положительное доказательство смысла товара; отсутствие "
                "товара в категории не считается отрицательным фактом."
            )

        resolved_intent = replace(
            validated.intent,
            clarification_needed=(
                product_variant_resolution.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
            ),
            clarification_question=(
                product_variant_resolution.clarification.question
                if product_variant_resolution.clarification is not None
                else None
            ),
        )
        variant_intent_constraints = requested_variant_constraints(
            resolved_intent.product_type,
            resolved_intent.original_query,
            resolved_intent.explicit_attributes,
        )
        primary_authorization: PrimarySelectionAuthorization | None = None
        if recommended_candidate is not None:
            if product_variant_resolution.selected_group_id is None:
                raise RecommendationValidationError(
                    [
                        "A recommended candidate requires one selected "
                        "semantic group."
                    ]
                )
            if recommended_candidate.primary_eligible:
                selection_path = PrimarySelectionPath.DIRECT_PRIMARY
            elif (
                recommended_candidate.classification
                == CandidateClassification.ACCEPTABLE_SUBSTITUTE
                and user_decision is not None
                and bool(user_decision.allowed_group_ids)
            ):
                selection_path = (
                    PrimarySelectionPath.TYPED_ACCEPTABLE_FALLBACK
                )
            elif (
                recommended_candidate.classification
                == CandidateClassification.ACCEPTABLE_SUBSTITUTE
                and milk_resolution.intent.is_generic
            ):
                selection_path = (
                    PrimarySelectionPath.GENERIC_MILK_FALLBACK
                )
            else:
                selection_path = PrimarySelectionPath.QUANTITY_FALLBACK
            primary_authorization = PrimarySelectionAuthorization(
                intent_sha256=intent_identity_sha256(
                    resolved_intent.original_query
                ),
                variant_intent_constraints=variant_intent_constraints,
                allowed_group_ids=(
                    user_decision.allowed_group_ids
                    if user_decision is not None
                    else ()
                ),
                choose_best=(
                    user_decision.choose_best
                    if user_decision is not None
                    else False
                ),
                selected_group_id=(
                    product_variant_resolution.selected_group_id
                ),
                offer_id=recommended_candidate.offer_id,
                candidate_identity_sha256=(
                    candidate_authorization_sha256(
                        offer_id=recommended_candidate.offer_id,
                        sku=recommended_candidate.sku,
                        name=recommended_candidate.name,
                    )
                ),
                classification=recommended_candidate.classification,
                available=recommended_candidate.available,
                comparable_for_primary=(
                    recommended_candidate.comparable_for_primary
                ),
                primary_eligible=recommended_candidate.primary_eligible,
                primary_exclusion_reasons=(
                    recommended_candidate.primary_exclusion_reasons
                ),
                path=selection_path,
            )

        return ItemRecommendationResult(
            intent=resolved_intent,
            optimization_scope=OptimizationScope(
                retailer_name=retailer_name,
                retailer_slug=retailer_slug,
                original_query=resolved_intent.original_query,
                candidate_count=len(evaluated),
            ),
            policy=selected_policy,
            quantity_assumption=assumption,
            recommended=recommended,
            exact_alternatives=exact_alternatives,
            economically_useful_substitutions=(
                economically_useful_substitutions
            ),
            other_acceptable_substitutions=(
                other_acceptable_substitutions
            ),
            evaluated_candidates=evaluated,
            limitations=tuple(limitations),
            calculation_version=CALCULATION_VERSION,
            effective_decision_context=EffectiveDecisionContext(
                milk_intent=(
                    milk_resolution.intent
                    if milk_resolution.intent.is_milk_query
                    else None
                ),
                szmzh_state_source=(
                    SzmzhStateSource.NOT_APPLICABLE
                    if not milk_resolution.intent.is_milk_query
                    else (
                        SzmzhStateSource.USER_ACTION
                        if (
                            user_decision is not None
                            and user_decision.szmzh_state is not None
                        )
                        else SzmzhStateSource.QUERY
                    )
                ),
                requested_variant_code=requested_variant_code(
                    resolved_intent.product_type,
                    resolved_intent.original_query,
                ),
                allowed_group_ids=(
                    user_decision.allowed_group_ids
                    if user_decision is not None
                    else ()
                ),
                choose_best=(
                    user_decision.choose_best
                    if user_decision is not None
                    else False
                ),
                variant_intent_constraints=variant_intent_constraints,
            ),
            primary_selection_authorization=primary_authorization,
            variant_resolution=product_variant_resolution,
            variant_policy_version=(
                MILK_VARIANT_POLICY_VERSION
                if milk_resolution.intent.is_milk_query
                else product_variant_resolution.policy_version
            ),
            variant_selection_reason_codes=variant_reason_codes,
            variant_user_explanation=variant_explanation,
        )
