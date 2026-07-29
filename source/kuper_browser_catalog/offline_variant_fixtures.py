from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Sequence

from .matcher_models import (
    CandidateClassification,
    MatcherCandidate,
    ShoppingIntent,
    SubstitutionPolicy,
)
from .codex_transport_schema import CODEX_SEMANTIC_DECISION_VERSION
from .models import CatalogSearchResult, NormalizedCatalogOffer
from .normalization import normalize_product
from .variant_models import ResolverInput, VariantCandidateInput
from .variant_validation import VariantOutputValidator


SYNTHETIC_VARIANT_FIXTURE_PROVENANCE = {
    "kind": "synthetic_offline_variant_fixture",
    "basis": (
        "Обезличенные синтетические товары для проверки семантических "
        "групп; данные не являются свежим или одновременно полученным "
        "каталогом Купера."
    ),
    "networkCalls": 0,
    "cdpCalls": 0,
    "subprocessCalls": 0,
    "aiCalls": 0,
}
STORE_ID = "6659"
RETAILER_SLUG = "magnit_express"
RETAILER_NAME = "Магнит Экспресс"
FETCHED_AT = "2026-07-25T00:00:00Z"
CREATED_AT = "2026-07-25T00:01:00Z"


@dataclass(frozen=True)
class SyntheticVariantItem:
    offer_id: str
    name: str
    volume: str
    price: str
    classification: CandidateClassification
    semantic_score: int
    matched_attributes: tuple[str, ...]
    differing_attributes: tuple[str, ...] = ()
    material_differences: tuple[str, ...] = ()
    consumer_warnings: tuple[str, ...] = ()
    substitution_changes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SyntheticVariantFixture:
    key: str
    original_query: str
    product_type: str
    explicit_attributes: tuple[str, ...]
    items: tuple[SyntheticVariantItem, ...]
    variant_proposal: Mapping[str, Any]
    clarification_needed: bool = False
    clarification_question: str | None = None

    def intent(self) -> ShoppingIntent:
        return ShoppingIntent(
            original_query=self.original_query,
            product_type=self.product_type,
            explicit_attributes=self.explicit_attributes,
            preferences=(),
            safety_constraints=(),
            requested_quantity=None,
            substitution_policy=SubstitutionPolicy.UNSPECIFIED,
            interpretation_confidence=0.98,
            clarification_needed=self.clarification_needed,
            clarification_question=self.clarification_question,
        )

    def normalized_offers(
        self,
        *,
        reverse: bool = False,
    ) -> tuple[NormalizedCatalogOffer, ...]:
        values: Sequence[SyntheticVariantItem] = self.items
        if reverse:
            values = tuple(reversed(values))
        return tuple(_normalized_offer(self, item) for item in values)

    def matcher_candidates(
        self,
        *,
        reverse: bool = False,
    ) -> tuple[MatcherCandidate, ...]:
        return tuple(
            MatcherCandidate.from_offer(offer)
            for offer in self.normalized_offers(reverse=reverse)
        )

    def resolver_input(
        self,
        *,
        reverse: bool = False,
    ) -> ResolverInput:
        candidates = self.matcher_candidates(reverse=reverse)
        proposal = VariantOutputValidator().validate(
            self.variant_proposal,
            expected_offer_ids=[
                candidate.offer_id for candidate in candidates
            ],
        )
        classification_by_id = {
            item.offer_id: item.classification for item in self.items
        }
        return ResolverInput(
            intent=self.intent(),
            candidates=tuple(
                VariantCandidateInput(
                    offer_id=candidate.offer_id,
                    name=candidate.name,
                    volume_raw=candidate.volume_raw,
                    volume_from_name_raw=(
                        candidate.volume_from_name_raw
                    ),
                    normalized_quantity=(
                        candidate.normalized_quantity
                    ),
                    normalized_unit=candidate.normalized_unit,
                    candidate_signals=candidate.candidate_signals,
                    classification=classification_by_id[
                        candidate.offer_id
                    ],
                )
                for candidate in candidates
            ),
            proposal=proposal,
        )

    def combined_matcher_payload(self) -> dict[str, Any]:
        matches = []
        for item in sorted(self.items, key=lambda value: value.offer_id):
            matches.append(
                {
                    "offerId": item.offer_id,
                    "classification": item.classification.value,
                    "semanticScore": item.semantic_score,
                    "confidence": 0.97,
                    "materialDifferences": list(
                        item.material_differences
                    ),
                    "consumerWarnings": list(item.consumer_warnings),
                    "matchedAttributes": list(
                        item.matched_attributes
                    ),
                    "differingAttributes": list(
                        item.differing_attributes
                    ),
                    "substitutionChanges": list(
                        item.substitution_changes
                    ),
                    "shortReason": (
                        "Детерминированный synthetic offline fixture."
                    ),
                }
            )
        return {
            "shoppingIntent": self.intent().to_dict(),
            "matches": matches,
            "variantProposal": json.loads(
                json.dumps(
                    self.variant_proposal,
                    ensure_ascii=False,
                    sort_keys=True,
                )
            ),
        }

    def semantic_decision_v2_payload(self) -> dict[str, Any]:
        """Return only the machine decisions allowed at the v2 AI boundary."""

        return {
            "matches": [
                {
                    "offerId": item.offer_id,
                    "classification": item.classification.value,
                    "semanticScore": item.semantic_score,
                    "confidence": 0.97,
                }
                for item in sorted(
                    self.items,
                    key=lambda value: value.offer_id,
                )
            ],
            "variantDecision": {
                "groups": [
                    {
                        "memberOfferIds": sorted(
                            group["memberOfferIds"]
                        ),
                    }
                    for group in sorted(
                        self.variant_proposal["groups"],
                        key=lambda value: tuple(
                            sorted(value["memberOfferIds"])
                        ),
                    )
                ],
                "status": self.variant_proposal["status"],
                "confidence": self.variant_proposal["confidence"],
            },
        }


def _normalized_offer(
    fixture: SyntheticVariantFixture,
    item: SyntheticVariantItem,
) -> NormalizedCatalogOffer:
    sku = f"8{item.offer_id}"
    current = Decimal(item.price)
    raw = {
        "id": item.offer_id,
        "sku": sku,
        "name": item.name,
        "price": str(current),
        "originalPrice": str(current),
        "discount": "0",
        "volume": item.volume,
        "available": True,
        "permalink": (
            f"https://sbermarket.ru/products/{sku}-synthetic-"
            f"{fixture.key}-{item.offer_id}"
        ),
        "firstImage": (
            f"https://imgproxy.kuper.ru/synthetic/variant/"
            f"{item.offer_id}.jpg"
        ),
        "unit_price": str(current),
    }
    return normalize_product(
        raw,
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        query=fixture.original_query,
        fetched_at=FETCHED_AT,
    )


def _group(
    label: str,
    offer_ids: Sequence[str],
    *,
    differences: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    return {
        "label": label,
        "memberOfferIds": sorted(offer_ids),
        "differences": [dict(value) for value in differences],
    }


def _difference(
    code: str,
    description: str,
    *,
    severity: str = "notable",
    consent_required: bool = False,
) -> dict[str, Any]:
    return {
        "code": code,
        "description": description,
        "severity": severity,
        "consentRequired": consent_required,
    }


MILK_FIXTURE = SyntheticVariantFixture(
    key="milk",
    original_query="молоко 2,5%",
    product_type="молоко",
    explicit_attributes=("жирность 2,5%",),
    items=(
        SyntheticVariantItem(
            offer_id="2101",
            name=(
                "Молоко пастеризованное «Простоквашино» 2,5% "
                "БЗМЖ охлажденное 930 мл"
            ),
            volume="930 мл",
            price="79.89",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=99,
            matched_attributes=("молоко", "жирность 2,5%"),
        ),
        SyntheticVariantItem(
            offer_id="2102",
            name=(
                "Молоко 2,5% ультрапастеризованное 800 мл "
                "Моя цена БЗМЖ"
            ),
            volume="800 мл",
            price="49.99",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=100,
            matched_attributes=("молоко", "жирность 2,5%"),
        ),
        SyntheticVariantItem(
            offer_id="2103",
            name="Молоко 2,5% БЗМЖ 900 мл",
            volume="900 мл",
            price="64.00",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=98,
            matched_attributes=("молоко", "жирность 2,5%"),
        ),
    ),
    variant_proposal={
        "productFamily": "молоко",
        "groups": [
            _group("Пастеризованное молоко", ("2101",)),
            _group(
                "Ультрапастеризованное молоко",
                ("2102",),
                differences=(
                    _difference(
                        "ultra_pasteurized_processing",
                        (
                            "ультрапастеризованное вместо обычного "
                            "пастеризованного"
                        ),
                    ),
                ),
            ),
            _group(
                "Молоко без указанного способа обработки",
                ("2103",),
                differences=(
                    _difference(
                        "processing_not_stated",
                        (
                            "Способ обработки в названии товара "
                            "не указан"
                        ),
                        severity="info",
                    ),
                ),
            ),
        ],
        "selectedOfferId": "2101",
        "status": "resolved",
        "confidence": 0.99,
        "reasonCodes": ["generic_household_milk"],
        "clarification": None,
    },
)


CUCUMBER_FIXTURE = SyntheticVariantFixture(
    key="cucumber",
    original_query="огурцы",
    product_type="огурцы",
    explicit_attributes=(),
    items=(
        SyntheticVariantItem(
            offer_id="2201",
            name="Огурцы среднеплодные свежие 600 г",
            volume="600 г",
            price="119.90",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=99,
            matched_attributes=("огурцы", "свежие"),
        ),
        SyntheticVariantItem(
            offer_id="2202",
            name="Огурцы маринованные хрустящие 680 г",
            volume="680 г",
            price="149.90",
            classification=(
                CandidateClassification.ACCEPTABLE_SUBSTITUTE
            ),
            semantic_score=72,
            matched_attributes=("огурцы",),
            differing_attributes=("маринованные",),
            substitution_changes=("свежие → маринованные",),
        ),
        SyntheticVariantItem(
            offer_id="2203",
            name="Огурцы солёные бочковые 500 г",
            volume="500 г",
            price="139.90",
            classification=CandidateClassification.DISTANT_ALTERNATIVE,
            semantic_score=58,
            matched_attributes=("огурцы",),
            differing_attributes=("солёные",),
        ),
    ),
    variant_proposal={
        "productFamily": "огурцы",
        "groups": [
            _group("Свежие огурцы", ("2201",)),
            _group(
                "Маринованные огурцы",
                ("2202",),
                differences=(
                    _difference(
                        "marinated_instead_of_fresh",
                        "маринованные вместо свежих",
                    ),
                ),
            ),
            _group(
                "Солёные огурцы",
                ("2203",),
                differences=(
                    _difference(
                        "salted_instead_of_fresh",
                        "солёные вместо свежих",
                    ),
                ),
            ),
        ],
        "selectedOfferId": "2201",
        "status": "resolved",
        "confidence": 0.96,
        "reasonCodes": ["fresh_is_household_default"],
        "clarification": None,
    },
)


COFFEE_FIXTURE = SyntheticVariantFixture(
    key="coffee",
    original_query="кофе",
    product_type="кофе",
    explicit_attributes=(),
    items=(
        SyntheticVariantItem(
            offer_id="2301",
            name="Кофе растворимый сублимированный 95 г",
            volume="95 г",
            price="299.00",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=84,
            matched_attributes=("кофе",),
            differing_attributes=("растворимый",),
        ),
        SyntheticVariantItem(
            offer_id="2302",
            name="Кофе молотый для турки 200 г",
            volume="200 г",
            price="329.00",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=84,
            matched_attributes=("кофе",),
            differing_attributes=("молотый",),
        ),
        SyntheticVariantItem(
            offer_id="2303",
            name="Кофе в зёрнах средней обжарки 250 г",
            volume="250 г",
            price="449.00",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=84,
            matched_attributes=("кофе",),
            differing_attributes=("зерновой",),
        ),
        SyntheticVariantItem(
            offer_id="2304",
            name="Кофе в капсулах 10 шт",
            volume="10 шт",
            price="399.00",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=84,
            matched_attributes=("кофе",),
            differing_attributes=("капсулы",),
        ),
    ),
    variant_proposal={
        "productFamily": "кофе",
        "groups": [
            _group("Растворимый кофе", ("2301",)),
            _group("Молотый кофе", ("2302",)),
            _group("Кофе в зёрнах", ("2303",)),
            _group("Кофе в капсулах", ("2304",)),
        ],
        "selectedOfferId": None,
        "status": "clarification_required",
        "confidence": 0.62,
        "reasonCodes": ["preparation_method_changes_product"],
        "clarification": {
            "question": "Какой кофе вам нужен?",
            "options": [
                {
                    "label": "Растворимый",
                    "memberOfferIds": ["2301"],
                    "chooseBestValue": False,
                },
                {
                    "label": "Молотый",
                    "memberOfferIds": ["2302"],
                    "chooseBestValue": False,
                },
                {
                    "label": "В зёрнах",
                    "memberOfferIds": ["2303"],
                    "chooseBestValue": False,
                },
                {
                    "label": "Капсулы",
                    "memberOfferIds": ["2304"],
                    "chooseBestValue": False,
                },
                {
                    "label": "Неважно — выберите выгоднее",
                    "memberOfferIds": [],
                    "chooseBestValue": True,
                },
            ],
        },
    },
    clarification_needed=True,
    clarification_question="Какой кофе вам нужен?",
)


FISH_FIXTURE = SyntheticVariantFixture(
    key="fish",
    original_query="рыба охлаждённая",
    product_type="рыба",
    explicit_attributes=("охлаждённая",),
    items=(
        SyntheticVariantItem(
            offer_id="2401",
            name="Форель охлаждённая филе 400 г",
            volume="400 г",
            price="549.00",
            classification=CandidateClassification.EXACT_MATCH,
            semantic_score=98,
            matched_attributes=("рыба", "охлаждённая"),
        ),
        SyntheticVariantItem(
            offer_id="2402",
            name="Минтай замороженный филе 600 г",
            volume="600 г",
            price="299.00",
            classification=(
                CandidateClassification.ACCEPTABLE_SUBSTITUTE
            ),
            semantic_score=72,
            matched_attributes=("рыба",),
            differing_attributes=("замороженная",),
        ),
        SyntheticVariantItem(
            offer_id="2403",
            name="Скумбрия горячего копчения 300 г",
            volume="300 г",
            price="279.00",
            classification=CandidateClassification.DISTANT_ALTERNATIVE,
            semantic_score=48,
            matched_attributes=("рыба",),
            differing_attributes=("копчёная",),
        ),
        SyntheticVariantItem(
            offer_id="2404",
            name="Сельдь солёная филе 250 г",
            volume="250 г",
            price="199.00",
            classification=CandidateClassification.DISTANT_ALTERNATIVE,
            semantic_score=45,
            matched_attributes=("рыба",),
            differing_attributes=("солёная",),
        ),
    ),
    variant_proposal={
        "productFamily": "рыба",
        "groups": [
            _group("Охлаждённая рыба", ("2401",)),
            _group(
                "Замороженная рыба",
                ("2402",),
                differences=(
                    _difference(
                        "frozen_instead_of_chilled",
                        "замороженная вместо охлаждённой",
                    ),
                ),
            ),
            _group(
                "Копчёная рыба",
                ("2403",),
                differences=(
                    _difference(
                        "smoked_instead_of_chilled",
                        "копчёная вместо охлаждённой",
                    ),
                ),
            ),
            _group(
                "Солёная рыба",
                ("2404",),
                differences=(
                    _difference(
                        "salted_instead_of_chilled",
                        "солёная вместо охлаждённой",
                    ),
                ),
            ),
        ],
        "selectedOfferId": "2401",
        "status": "resolved",
        "confidence": 0.99,
        "reasonCodes": ["explicit_chilled_variant"],
        "clarification": None,
    },
)


VARIANT_FIXTURES = (
    MILK_FIXTURE,
    CUCUMBER_FIXTURE,
    COFFEE_FIXTURE,
    FISH_FIXTURE,
)


class SyntheticCatalogClient:
    """In-memory catalog adapter used only by deterministic offline checks."""

    def __init__(self, fixture: SyntheticVariantFixture) -> None:
        self.fixture = fixture
        self.call_count = 0

    def search(
        self,
        *,
        store_id: str,
        query: str,
        page: int,
        per_page: int,
    ) -> CatalogSearchResult:
        self.call_count += 1
        if (
            store_id != STORE_ID
            or query != self.fixture.original_query
            or page != 1
            or per_page != 24
        ):
            raise AssertionError("Unexpected synthetic catalog request.")
        return CatalogSearchResult(
            source="synthetic_offline_fixture",
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            query=query,
            fetched_at=FETCHED_AT,
            http_status=200,
            content_type="application/json",
            offers=self.fixture.normalized_offers(),
            request_count=1,
            retries=0,
        )


class SyntheticCombinedMatcherProvider:
    """One-call fake provider; it performs no I/O and stores no prompt."""

    name = "synthetic_combined_matcher"
    version = "offline-v1"

    def __init__(self, fixture: SyntheticVariantFixture) -> None:
        self.fixture = fixture
        self.call_count = 0

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        del prompt, output_schema
        self.call_count += 1
        payload = self.fixture.combined_matcher_payload()
        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )


class SyntheticSemanticDecisionProvider:
    """One-call v2 fake using the same production contract as Codex CLI."""

    name = "synthetic_semantic_decision"
    version = "offline-v2"
    semantic_contract_version = CODEX_SEMANTIC_DECISION_VERSION

    def __init__(self, fixture: SyntheticVariantFixture) -> None:
        self.fixture = fixture
        self.call_count = 0

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        del prompt, output_schema
        self.call_count += 1
        return json.dumps(
            self.fixture.semantic_decision_v2_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
