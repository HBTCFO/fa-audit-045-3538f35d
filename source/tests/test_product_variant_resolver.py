from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.matcher_errors import MatcherValidationError
from kuper_browser_catalog.matcher_models import (
    CandidateClassification,
    MatcherCandidate,
    ShoppingIntent,
    SubstitutionPolicy,
)
from kuper_browser_catalog.models import NormalizedUnit
from kuper_browser_catalog.product_variant_resolver import (
    PRODUCT_VARIANT_RESOLVER_VERSION,
    UNKNOWN_PROCESSING_EXPLANATION,
    ProductVariantResolver,
)
from kuper_browser_catalog.variant_models import (
    DifferenceSeverity,
    ResolverInput,
    VariantCandidateInput,
    VariantResolutionStatus,
)
from kuper_browser_catalog.variant_validation import VariantOutputValidator


def _intent(query: str, product_type: str) -> ShoppingIntent:
    return ShoppingIntent(
        original_query=query,
        product_type=product_type,
        explicit_attributes=(),
        preferences=(),
        safety_constraints=(),
        requested_quantity=None,
        substitution_policy=SubstitutionPolicy.UNSPECIFIED,
        interpretation_confidence=0.95,
        clarification_needed=False,
        clarification_question=None,
    )


def _candidate(
    offer_id: str,
    name: str,
    *,
    classification: CandidateClassification = (
        CandidateClassification.EXACT_MATCH
    ),
    quantity: str = "1",
    unit: NormalizedUnit = NormalizedUnit.LITER,
) -> VariantCandidateInput:
    matcher_candidate = MatcherCandidate(
        offer_id=offer_id,
        name=name,
        volume_raw=None,
        volume_from_name_raw=None,
        brand_candidate=None,
        candidate_signals=CandidateSignalExtractor().extract(name),
        normalized_quantity=Decimal(quantity),
        normalized_unit=unit,
    )
    return VariantCandidateInput(
        offer_id=matcher_candidate.offer_id,
        name=matcher_candidate.name,
        volume_raw=matcher_candidate.volume_raw,
        volume_from_name_raw=matcher_candidate.volume_from_name_raw,
        normalized_quantity=matcher_candidate.normalized_quantity,
        normalized_unit=matcher_candidate.normalized_unit,
        candidate_signals=matcher_candidate.candidate_signals,
        classification=classification,
    )


def _difference(
    code: str,
    description: str,
    *,
    severity: str = "notable",
    consent_required: bool = False,
) -> dict[str, object]:
    return {
        "code": code,
        "description": description,
        "severity": severity,
        "consentRequired": consent_required,
    }


def _group(
    label: str,
    *offer_ids: str,
    differences: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "label": label,
        "memberOfferIds": list(offer_ids),
        "differences": differences or [],
    }


def _proposal(
    *,
    family: str,
    groups: list[dict[str, object]],
    selected_offer_id: str | None,
    status: str = "resolved",
    confidence: float = 0.93,
    reason_codes: list[str] | None = None,
    clarification: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "productFamily": family,
        "groups": groups,
        "selectedOfferId": selected_offer_id,
        "status": status,
        "confidence": confidence,
        "reasonCodes": reason_codes or ["variant_meaning_resolved"],
        "clarification": clarification,
    }


def _resolve(
    *,
    intent: ShoppingIntent,
    candidates: tuple[VariantCandidateInput, ...],
    proposal_payload: dict[str, object] | None,
):
    proposal = None
    if proposal_payload is not None:
        proposal = VariantOutputValidator().validate(
            proposal_payload,
            expected_offer_ids=[
                candidate.offer_id for candidate in candidates
            ],
        )
    return ProductVariantResolver().resolve(
        ResolverInput(
            intent=intent,
            candidates=candidates,
            proposal=proposal,
        )
    )


def _selected_ids(resolution) -> tuple[str, ...]:
    return resolution.selected_offer_ids()


def _milk_candidates() -> tuple[VariantCandidateInput, ...]:
    return (
        _candidate(
            "milk-pasteurized",
            "Молоко пастеризованное 2,5% БЗМЖ 930 мл",
            quantity="0.93",
        ),
        _candidate(
            "milk-ultra",
            "Молоко ультрапастеризованное 2,5% БЗМЖ 800 мл",
            classification=CandidateClassification.ACCEPTABLE_SUBSTITUTE,
            quantity="0.8",
        ),
        _candidate(
            "milk-unknown",
            "Молоко 2,5% БЗМЖ 900 мл",
            quantity="0.9",
        ),
        _candidate(
            "milk-szmzh",
            "Молоко 2,5% СЗМЖ 1 л",
            classification=CandidateClassification.ACCEPTABLE_SUBSTITUTE,
        ),
    )


def test_milk_resolution_is_order_independent_and_prefers_pasteurized() -> None:
    candidates = _milk_candidates()
    intent = _intent("молоко 2,5%", "молоко")

    direct = _resolve(
        intent=intent,
        candidates=candidates,
        proposal_payload=None,
    )
    reverse = _resolve(
        intent=intent,
        candidates=tuple(reversed(candidates)),
        proposal_payload=None,
    )

    assert direct.to_dict() == reverse.to_dict()
    assert _selected_ids(direct) == ("milk-pasteurized",)
    assert direct.status == VariantResolutionStatus.RESOLVED
    assert "generic_milk_prefers_ordinary_processing" in direct.reason_codes
    assert direct.clarification is None


@pytest.mark.parametrize(
    ("names", "expected_offer_id", "expected_reason", "explanation"),
    (
        (
            (("unknown", "Молоко 2,5% 900 мл"),),
            "unknown",
            "generic_milk_processing_not_stated",
            f"{UNKNOWN_PROCESSING_EXPLANATION}.",
        ),
        (
            (
                ("unknown", "Молоко 2,5% 900 мл"),
                (
                    "ultra",
                    "Молоко ультрапастеризованное 2,5% 1 л",
                ),
            ),
            "unknown",
            "generic_milk_processing_not_stated",
            f"{UNKNOWN_PROCESSING_EXPLANATION}.",
        ),
        (
            (
                (
                    "pasteurized",
                    "Молоко пастеризованное 2,5% 930 мл",
                ),
                ("unknown", "Молоко 2,5% 900 мл"),
                (
                    "ultra",
                    "Молоко ультрапастеризованное 2,5% 1 л",
                ),
            ),
            "pasteurized",
            "generic_milk_prefers_ordinary_processing",
            None,
        ),
    ),
)
def test_generic_milk_unknown_processing_is_described_honestly(
    names: tuple[tuple[str, str], ...],
    expected_offer_id: str,
    expected_reason: str,
    explanation: str | None,
) -> None:
    resolution = _resolve(
        intent=_intent("молоко 2,5%", "молоко"),
        candidates=tuple(
            _candidate(offer_id, name) for offer_id, name in names
        ),
        proposal_payload=None,
    )

    assert _selected_ids(resolution) == (expected_offer_id,)
    assert expected_reason in resolution.reason_codes
    assert resolution.user_explanation == explanation
    if expected_offer_id == "unknown":
        assert (
            "generic_milk_prefers_ordinary_processing"
            not in resolution.reason_codes
        )


def test_explicit_ultra_milk_selects_ultra_without_clarification() -> None:
    candidates = (
        _candidate(
            "pasteurized",
            "Молоко пастеризованное 2,5% 930 мл",
        ),
        _candidate(
            "ultra",
            "Молоко ультрапастеризованное 2,5% 1 л",
        ),
    )

    resolution = _resolve(
        intent=_intent(
            "молоко ультрапастеризованное 2,5%",
            "молоко",
        ),
        candidates=candidates,
        proposal_payload=None,
    )

    assert _selected_ids(resolution) == ("ultra",)
    assert "explicit_milk_variant_respected" in resolution.reason_codes
    assert resolution.clarification is None


def test_milk_differences_keep_ultra_notable_and_szmzh_material() -> None:
    resolution = _resolve(
        intent=_intent("молоко 2,5%", "молоко"),
        candidates=_milk_candidates(),
        proposal_payload=None,
    )
    groups_by_member = {
        group.member_offer_ids: group for group in resolution.groups
    }
    ultra = groups_by_member[("milk-ultra",)]
    szmzh = groups_by_member[("milk-szmzh",)]

    assert any(
        difference.code == "ultra_pasteurized_processing"
        and difference.severity == DifferenceSeverity.NOTABLE
        and difference.consent_required is False
        for difference in ultra.differences
    )
    assert any(
        difference.code == "contains_milk_fat_substitute"
        and difference.severity == DifferenceSeverity.MATERIAL
        and difference.consent_required is True
        for difference in szmzh.differences
    )


def _cucumber_candidates() -> tuple[VariantCandidateInput, ...]:
    return (
        _candidate("cucumber-fresh", "Огурцы свежие среднеплодные"),
        _candidate("cucumber-pickled", "Огурцы маринованные"),
        _candidate("cucumber-salted", "Огурцы солёные"),
    )


def _cucumber_proposal(selected: str) -> dict[str, object]:
    return _proposal(
        family="огурцы",
        groups=[
            _group("Свежие", "cucumber-fresh"),
            _group(
                "Маринованные",
                "cucumber-pickled",
                differences=[
                    _difference(
                        "pickled",
                        "маринованные вместо свежих",
                    )
                ],
            ),
            _group(
                "Солёные",
                "cucumber-salted",
                differences=[
                    _difference(
                        "salted",
                        "солёные вместо свежих",
                    )
                ],
            ),
        ],
        selected_offer_id=selected,
        reason_codes=["ordinary_cucumber_meaning_selected"],
    )


def test_generic_cucumber_requires_app_owned_clarification() -> None:
    candidates = _cucumber_candidates()
    proposal = _cucumber_proposal("cucumber-fresh")

    direct = _resolve(
        intent=_intent("огурцы", "огурцы"),
        candidates=candidates,
        proposal_payload=proposal,
    )
    reverse = _resolve(
        intent=_intent("огурцы", "огурцы"),
        candidates=tuple(reversed(candidates)),
        proposal_payload=proposal,
    )

    assert direct.to_dict() == reverse.to_dict()
    assert _selected_ids(direct) == ()
    assert direct.status == VariantResolutionStatus.CLARIFICATION_REQUIRED
    assert direct.clarification is not None
    assert direct.clarification.question == "Какой вариант вам нужен?"


def test_explicit_pickled_cucumber_selects_pickled_group() -> None:
    resolution = _resolve(
        intent=_intent("огурцы маринованные", "огурцы"),
        candidates=_cucumber_candidates(),
        proposal_payload=_cucumber_proposal("cucumber-pickled"),
    )

    assert _selected_ids(resolution) == ("cucumber-pickled",)
    assert resolution.status == VariantResolutionStatus.RESOLVED
    assert resolution.clarification is None


def test_provider_cannot_create_blocking_consent_without_verified_policy() -> None:
    payload = _cucumber_proposal("cucumber-fresh")
    payload["groups"][1]["differences"][0][
        "consentRequired"
    ] = True
    payload["groups"][1]["differences"][0]["severity"] = "material"

    resolution = _resolve(
        intent=_intent("огурцы", "огурцы"),
        candidates=_cucumber_candidates(),
        proposal_payload=payload,
    )
    pickled = next(
        group
        for group in resolution.groups
        if group.member_offer_ids == ("cucumber-pickled",)
    )

    assert pickled.differences == ()


def _coffee_candidates() -> tuple[VariantCandidateInput, ...]:
    return (
        _candidate("coffee-instant", "Кофе растворимый"),
        _candidate("coffee-ground", "Кофе молотый"),
        _candidate("coffee-beans", "Кофе в зёрнах"),
        _candidate("coffee-capsules", "Кофе в капсулах"),
    )


def _coffee_groups() -> list[dict[str, object]]:
    return [
        _group("Растворимый", "coffee-instant"),
        _group("Молотый", "coffee-ground"),
        _group("В зёрнах", "coffee-beans"),
        _group("Капсулы", "coffee-capsules"),
    ]


def test_ambiguous_coffee_requires_one_plain_clarification() -> None:
    candidates = _coffee_candidates()
    payload = _proposal(
        family="кофе",
        groups=_coffee_groups(),
        selected_offer_id=None,
        status="clarification_required",
        confidence=0.55,
        reason_codes=["coffee_form_is_ambiguous"],
        clarification={
            "question": "Какой кофе вам нужен?",
            "options": [
                {
                    "label": "Растворимый",
                    "memberOfferIds": ["coffee-instant"],
                    "chooseBestValue": False,
                },
                {
                    "label": "Молотый",
                    "memberOfferIds": ["coffee-ground"],
                    "chooseBestValue": False,
                },
                {
                    "label": "В зёрнах",
                    "memberOfferIds": ["coffee-beans"],
                    "chooseBestValue": False,
                },
                {
                    "label": "Капсулы",
                    "memberOfferIds": ["coffee-capsules"],
                    "chooseBestValue": False,
                },
                {
                    "label": "Неважно — выберите выгоднее",
                    "memberOfferIds": [],
                    "chooseBestValue": True,
                },
            ],
        },
    )

    direct = _resolve(
        intent=_intent("кофе", "кофе"),
        candidates=candidates,
        proposal_payload=payload,
    )
    reverse = _resolve(
        intent=_intent("кофе", "кофе"),
        candidates=tuple(reversed(candidates)),
        proposal_payload=payload,
    )

    assert direct.to_dict() == reverse.to_dict()
    assert direct.status == VariantResolutionStatus.CLARIFICATION_REQUIRED
    assert direct.selected_group_id is None
    assert direct.clarification is not None
    assert direct.clarification.question == "Какой вариант вам нужен?"
    assert len(direct.clarification.options) == 5


def test_explicit_ground_coffee_resolves_without_question() -> None:
    resolution = _resolve(
        intent=_intent("кофе молотый", "кофе"),
        candidates=_coffee_candidates(),
        proposal_payload=_proposal(
            family="кофе",
            groups=_coffee_groups(),
            selected_offer_id="coffee-ground",
            reason_codes=["explicit_ground_coffee_selected"],
        ),
    )

    assert _selected_ids(resolution) == ("coffee-ground",)
    assert resolution.clarification is None


def _fish_candidates() -> tuple[VariantCandidateInput, ...]:
    return (
        _candidate("fish-chilled", "Форель охлаждённая"),
        _candidate("fish-frozen", "Форель замороженная"),
        _candidate("fish-smoked", "Форель копчёная"),
        _candidate("fish-salted", "Форель солёная"),
    )


def _fish_proposal(selected: str) -> dict[str, object]:
    return _proposal(
        family="рыба",
        groups=[
            _group("Свежая или охлаждённая", "fish-chilled"),
            _group("Замороженная", "fish-frozen"),
            _group("Копчёная", "fish-smoked"),
            _group("Солёная", "fish-salted"),
        ],
        selected_offer_id=selected,
        reason_codes=["fish_preparation_selected"],
    )


def test_explicit_chilled_fish_resolves_and_is_order_independent() -> None:
    candidates = _fish_candidates()
    payload = _fish_proposal("fish-chilled")

    direct = _resolve(
        intent=_intent("рыба охлаждённая", "рыба"),
        candidates=candidates,
        proposal_payload=payload,
    )
    reverse = _resolve(
        intent=_intent("рыба охлаждённая", "рыба"),
        candidates=tuple(reversed(candidates)),
        proposal_payload=payload,
    )

    assert direct.to_dict() == reverse.to_dict()
    assert _selected_ids(direct) == ("fish-chilled",)
    assert direct.clarification is None


def test_explicit_smoked_fish_selects_smoked_group() -> None:
    resolution = _resolve(
        intent=_intent("рыба копчёная", "рыба"),
        candidates=_fish_candidates(),
        proposal_payload=_fish_proposal("fish-smoked"),
    )

    assert _selected_ids(resolution) == ("fish-smoked",)
    assert resolution.clarification is None


def test_group_ids_are_application_computed_stable_and_not_provider_fields() -> None:
    candidates = _cucumber_candidates()
    payload = _cucumber_proposal("cucumber-fresh")

    first = _resolve(
        intent=_intent("огурцы", "огурцы"),
        candidates=candidates,
        proposal_payload=payload,
    )
    renamed = copy.deepcopy(payload)
    renamed["groups"][0]["label"] = "Огурцы свежие"
    second = _resolve(
        intent=_intent("огурцы", "огурцы"),
        candidates=tuple(reversed(candidates)),
        proposal_payload=renamed,
    )

    assert {
        group.member_offer_ids: group.group_id for group in first.groups
    } == {
        group.member_offer_ids: group.group_id for group in second.groups
    }
    assert all(
        group.group_id.startswith("variant-")
        and len(group.group_id) == len("variant-") + 20
        for group in first.groups
    )
    assert first.policy_version == PRODUCT_VARIANT_RESOLVER_VERSION

    malicious = copy.deepcopy(payload)
    malicious["groups"][0]["groupId"] = "provider-controlled"
    with pytest.raises(MatcherValidationError):
        VariantOutputValidator().validate(
            malicious,
            expected_offer_ids=[
                candidate.offer_id for candidate in candidates
            ],
        )


@pytest.mark.parametrize(
    "membership",
    (
        [
            _group("Свежие", "cucumber-fresh"),
            _group("Маринованные", "cucumber-pickled"),
        ],
        [
            _group("Свежие", "cucumber-fresh", "cucumber-fresh"),
            _group("Маринованные", "cucumber-pickled"),
            _group("Солёные", "cucumber-salted"),
        ],
        [
            _group("Свежие", "cucumber-fresh"),
            _group(
                "Маринованные и свежие",
                "cucumber-pickled",
                "cucumber-fresh",
            ),
            _group("Солёные", "cucumber-salted"),
        ],
    ),
)
def test_validator_requires_every_offer_exactly_once(
    membership: list[dict[str, object]],
) -> None:
    with pytest.raises(MatcherValidationError):
        VariantOutputValidator().validate(
            _proposal(
                family="огурцы",
                groups=membership,
                selected_offer_id="cucumber-fresh",
            ),
            expected_offer_ids=[
                candidate.offer_id
                for candidate in _cucumber_candidates()
            ],
        )


def test_candidate_signals_are_immutable_and_provider_cannot_replace_them() -> None:
    candidates = _milk_candidates()
    original_signals = {
        candidate.offer_id: candidate.candidate_signals
        for candidate in candidates
    }
    resolution = _resolve(
        intent=_intent("молоко 2,5%", "молоко"),
        candidates=candidates,
        proposal_payload=None,
    )

    assert {
        assignment.offer_id: assignment.candidate_signals
        for assignment in resolution.candidate_assignments
    } == original_signals

    payload = _cucumber_proposal("cucumber-fresh")
    payload["groups"][0]["candidateSignals"] = {
        "processingMethod": "ultra_pasteurized"
    }
    with pytest.raises(MatcherValidationError):
        VariantOutputValidator().validate(
            payload,
            expected_offer_ids=[
                candidate.offer_id
                for candidate in _cucumber_candidates()
            ],
        )


def test_resolver_semantic_input_contains_no_prices_or_catalog_position() -> None:
    forbidden = {
        "price",
        "discount",
        "available",
        "url",
        "image",
        "store",
        "sourceindex",
        "position",
    }
    for candidate in (
        *_milk_candidates(),
        *_cucumber_candidates(),
        *_coffee_candidates(),
        *_fish_candidates(),
    ):
        semantic_payload = candidate.to_semantic_dict()
        flattened_keys = {
            str(key).replace("_", "").casefold()
            for key in semantic_payload
        }

        assert forbidden.isdisjoint(flattened_keys)
