from __future__ import annotations

from dataclasses import replace
from itertools import permutations

import pytest

from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.clarification_models import (
    InvalidClarificationDecisionError,
    SzmzhQueryState,
    UserVariantDecision,
    parse_szmzh_query_state,
)
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_variant_fixtures import (
    COFFEE_FIXTURE,
    CREATED_AT,
    CUCUMBER_FIXTURE,
    FISH_FIXTURE,
    MILK_FIXTURE,
    RETAILER_SLUG,
    STORE_ID,
    SyntheticCatalogClient,
    SyntheticCombinedMatcherProvider,
    SyntheticVariantFixture,
)
from kuper_browser_catalog.pipeline_models import (
    PipelineMode,
    ShoppingListLineRequest,
    ShoppingListRequest,
)
from kuper_browser_catalog.product_variant_resolver import (
    ProductVariantResolver,
)
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.recommendation_models import OptimizationPolicy
from kuper_browser_catalog.trusted_attributes import (
    SAFETY_STOP_CODE,
    TrustedIntentBuilder,
    detect_product_family,
    requires_manual_safety_check,
)
from kuper_browser_catalog.variant_family_policy import (
    candidate_variant_code,
    requested_variant_code,
)
from kuper_browser_catalog.variant_models import (
    VariantResolutionStatus,
)


def _pipeline(
    fixture: SyntheticVariantFixture,
) -> tuple[
    FoodAgentBasketPipeline,
    ShoppingListRequest,
    SyntheticCatalogClient,
    SyntheticCombinedMatcherProvider,
]:
    catalog = SyntheticCatalogClient(fixture)
    provider = SyntheticCombinedMatcherProvider(fixture)
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    request = ShoppingListRequest(
        store_id=STORE_ID,
        retailer_slug=RETAILER_SLUG,
        lines=(
            ShoppingListLineRequest(
                line_id=f"line-{fixture.key}",
                original_text=fixture.original_query,
                requested_packages=1,
            ),
        ),
        policy=OptimizationPolicy(),
        created_at=CREATED_AT,
    )
    return pipeline, request, catalog, provider


def test_provider_no_suitable_is_terminal_even_after_typed_answer() -> None:
    resolver_input = CUCUMBER_FIXTURE.resolver_input()
    initial = ProductVariantResolver().resolve(resolver_input)
    assert initial.clarification is not None
    chosen = next(
        option
        for option in initial.clarification.options
        if option.group_ids
    )
    terminal_proposal = replace(
        resolver_input.proposal,
        selected_offer_id=None,
        status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        clarification=None,
    )

    resolution = ProductVariantResolver().resolve(
        replace(
            resolver_input,
            proposal=terminal_proposal,
            user_decision=UserVariantDecision(
                allowed_group_ids=chosen.group_ids,
            ),
        )
    )

    assert resolution.status == VariantResolutionStatus.NO_SUITABLE_GROUP
    assert resolution.selected_group_id is None


@pytest.mark.parametrize("keep_groups", (False, True))
def test_unknown_family_no_suitable_is_terminal_for_every_candidate_order(
    keep_groups: bool,
) -> None:
    resolver_input = CUCUMBER_FIXTURE.resolver_input()
    assert resolver_input.proposal is not None
    proposal = replace(
        resolver_input.proposal,
        groups=(
            resolver_input.proposal.groups if keep_groups else ()
        ),
        selected_offer_id=None,
        status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        clarification=None,
    )
    unknown_intent = TrustedIntentBuilder().build("бумага")

    for candidate_order in permutations(resolver_input.candidates):
        resolution = ProductVariantResolver().resolve(
            replace(
                resolver_input,
                intent=unknown_intent,
                candidates=tuple(candidate_order),
                proposal=proposal,
            )
        )
        assert resolution.status == (
            VariantResolutionStatus.NO_SUITABLE_GROUP
        )
        assert resolution.selected_group_id is None
        assert resolution.selected_offer_ids() == ()
        assert {
            assignment.offer_id
            for assignment in resolution.candidate_assignments
        } == {
            candidate.offer_id
            for candidate in resolver_input.candidates
        }


def test_provider_no_suitable_is_terminal_for_milk_too() -> None:
    resolver_input = MILK_FIXTURE.resolver_input()
    terminal_proposal = replace(
        resolver_input.proposal,
        selected_offer_id=None,
        status=VariantResolutionStatus.NO_SUITABLE_GROUP,
        clarification=None,
    )

    resolution = ProductVariantResolver().resolve(
        replace(
            resolver_input,
            proposal=terminal_proposal,
            user_decision=UserVariantDecision(
                choose_best=True,
                allowed_group_ids=("forged",),
            ),
        )
    )

    assert resolution.status == VariantResolutionStatus.NO_SUITABLE_GROUP
    assert resolution.selected_group_id is None


def test_provider_clarification_needs_typed_answer_before_resolution() -> None:
    resolver_input = COFFEE_FIXTURE.resolver_input()
    explicit_intent = TrustedIntentBuilder().build("кофе молотый")
    unresolved = ProductVariantResolver().resolve(
        replace(resolver_input, intent=explicit_intent)
    )

    assert unresolved.status == VariantResolutionStatus.CLARIFICATION_REQUIRED
    assert unresolved.selected_group_id is None
    ground_group = next(
        group
        for group in unresolved.groups
        if group.member_offer_ids == ("2302",)
    )

    resolved = ProductVariantResolver().resolve(
        replace(
            resolver_input,
            intent=explicit_intent,
            user_decision=UserVariantDecision(
                allowed_group_ids=(ground_group.group_id,),
            ),
        )
    )
    assert resolved.status == VariantResolutionStatus.RESOLVED
    assert resolved.selected_offer_ids() == ("2302",)


def test_unknown_family_clarification_stays_fail_closed() -> None:
    resolver_input = COFFEE_FIXTURE.resolver_input()
    resolution = ProductVariantResolver().resolve(
        replace(
            resolver_input,
            intent=TrustedIntentBuilder().build("бумажный товар"),
        )
    )

    assert resolution.status == VariantResolutionStatus.NO_SUITABLE_GROUP
    assert resolution.selected_group_id is None
    assert resolution.clarification is None


@pytest.mark.parametrize(
    ("query", "expected"),
    (
        ("молоко", SzmzhQueryState.UNSPECIFIED),
        ("молоко БЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("молоко без СЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("молоко не СЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("не хочу СЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("СЗМЖ недопустимо", SzmzhQueryState.FORBIDDEN),
        ("СЗМЖ не допускается", SzmzhQueryState.FORBIDDEN),
        (
            "молоко не должно содержать СЗМЖ",
            SzmzhQueryState.FORBIDDEN,
        ),
        (
            "молоко без заменителя молочного жира",
            SzmzhQueryState.FORBIDDEN,
        ),
        ("не нужен СЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("не допускаю СЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("не разрешаю СЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("без содержания СЗМЖ", SzmzhQueryState.FORBIDDEN),
        ("СЗМЖ не требуется", SzmzhQueryState.FORBIDDEN),
        ("молоко, можно СЗМЖ", SzmzhQueryState.PERMITTED),
        ("молоко, СЗМЖ допустимо", SzmzhQueryState.PERMITTED),
        ("молоко, СЗМЖ допускается", SzmzhQueryState.PERMITTED),
        ("молоко СЗМЖ", SzmzhQueryState.REQUIRED),
        ("только молоко СЗМЖ", SzmzhQueryState.REQUIRED),
        (
            "молоко, можно ли СЗМЖ?",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "молоко СЗМЖ БЗМЖ",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "СЗМЖ нельзя, но СЗМЖ допустимо",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "не хочу СЗМЖ, но можно СЗМЖ",
            SzmzhQueryState.CLARIFICATION_REQUIRED,
        ),
        (
            "молоко С\u200bЗМЖ",
            SzmzhQueryState.REQUIRED,
        ),
    ),
)
def test_szmzh_query_state_is_typed_and_unicode_safe(
    query: str,
    expected: SzmzhQueryState,
) -> None:
    assert parse_szmzh_query_state(query) == expected


def _szmzh_question_fixture() -> SyntheticVariantFixture:
    return replace(
        MILK_FIXTURE,
        key="szmzh-question",
        original_query="молоко 2,5%, можно ли СЗМЖ?",
        explicit_attributes=("жирность 2,5%",),
        items=(
            MILK_FIXTURE.items[0],
            replace(
                MILK_FIXTURE.items[1],
                name="Молоко пастеризованное 2,5% СЗМЖ 800 мл",
                classification=CandidateClassification.ACCEPTABLE_SUBSTITUTE,
            ),
            MILK_FIXTURE.items[2],
        ),
    )


def test_szmzh_permission_pauses_then_reranks_locally_once() -> None:
    pipeline, request, catalog, provider = _pipeline(
        _szmzh_question_fixture()
    )
    seen = []

    def answer(clarification):
        seen.append(clarification)
        return next(
            option.decision
            for option in clarification.options
            if option.label == "Да, можно"
        )

    result = pipeline.run(
        request,
        mode=PipelineMode.LIVE,
        clarification_callback=answer,
    )

    assert len(seen) == 1
    assert seen[0].question == "Можно ли подбирать молоко с СЗМЖ?"
    assert result.pwa_plan["items"]
    assert catalog.call_count == provider.call_count == 1
    assert result.api_call_count == result.ai_call_count == 1


def _sequential_fish_fixture() -> SyntheticVariantFixture:
    items = tuple(
        replace(item, classification=CandidateClassification.EXACT_MATCH)
        for item in FISH_FIXTURE.items
    )
    return replace(
        FISH_FIXTURE,
        key="sequential-fish",
        original_query="рыба",
        explicit_attributes=(),
        items=(
            items[0],
            replace(
                items[1],
                name="Минтай замороженный филе 400 г",
                volume="400 г",
            ),
            items[2],
            items[3],
        ),
    )


@pytest.mark.parametrize(
    "state_label",
    ("Замороженная", "Не имеет значения — выберите выгоднее"),
)
def test_fish_form_then_state_continues_without_external_repeat(
    state_label: str,
) -> None:
    pipeline, request, catalog, provider = _pipeline(
        _sequential_fish_fixture()
    )
    questions: list[str] = []
    option_counts: list[int] = []

    def answer(clarification):
        questions.append(clarification.question)
        option_counts.append(len(clarification.options))
        wanted = "Филе" if len(questions) == 1 else state_label
        return next(
            option.decision
            for option in clarification.options
            if option.label == wanted
        )

    result = pipeline.run(
        request,
        mode=PipelineMode.LIVE,
        clarification_callback=answer,
    )

    assert questions == [
        "В каком виде нужна рыба?",
        "Какой способ хранения или приготовления нужен?",
    ]
    assert all(2 <= count <= 4 for count in option_counts)
    assert result.pwa_plan["items"][0]["offerId"] == "2402"
    assert catalog.call_count == provider.call_count == 1
    assert result.api_call_count == result.ai_call_count == 1


def test_forged_clarification_decision_is_rejected() -> None:
    pipeline, request, catalog, provider = _pipeline(COFFEE_FIXTURE)

    with pytest.raises(InvalidClarificationDecisionError):
        pipeline.run(
            request,
            mode=PipelineMode.LIVE,
            clarification_callback=lambda _request: UserVariantDecision(
                allowed_group_ids=("forged-group-id",),
            ),
        )

    assert catalog.call_count == provider.call_count == 1


@pytest.mark.parametrize(
    "query",
    (
        "мне нельзя арахис по здоровью",
        "ребёнку нельзя молоко по здоровью",
        "врач запретил глютен",
        "не могу есть арахис",
        "плохо переношу лактозу",
        "лактоза не переносится",
        "опасная реакция на орехи",
        "врачом запрещён глютен",
        "педиатр запретил молоко",
        "врач сказал не есть арахис",
        "по назначению врача исключить молоко",
        "медицинский запрет на лактозу",
        "не могу пить молоко",
        "врач не рекомендует арахис",
        "молоко запрещено врачом",
        "доктор велел не есть орехи",
        "врач назначил диету без глютена",
        "не могу переносить лактозу",
        "аллергия на арахис",
        "риск анафилаксии",
        "целиакия",
        "непереносимость лактозы",
    ),
)
def test_expanded_medical_guard_stops_before_catalog(query: str) -> None:
    fixture = replace(MILK_FIXTURE, key="medical-v030", original_query=query)
    pipeline, request, catalog, provider = _pipeline(fixture)

    result = pipeline.run(request, mode=PipelineMode.LIVE)

    assert requires_manual_safety_check(query)
    assert result.basket.unresolved_lines[0].reason == SAFETY_STOP_CODE
    assert catalog.call_count == provider.call_count == 0
    assert result.api_call_count == result.ai_call_count == 0


@pytest.mark.parametrize(
    "query",
    (
        "безлактозное молоко",
        "печенье без арахиса",
        "безглютеновый хлеб",
        "детское молоко с 6 месяцев",
        "не люблю кинзу",
    ),
)
def test_medical_guard_does_not_promote_product_preferences(query: str) -> None:
    assert not requires_manual_safety_check(query)


@pytest.mark.parametrize(
    ("query", "family"),
    (
        ("сёмга охлаждённая", "рыба"),
        ("треска филе", "рыба"),
        ("скумбрия копчёная", "рыба"),
        ("сельдь солёная", "рыба"),
        ("тунец охлаждённый", "рыба"),
        ("куриное филе", "товар"),
    ),
)
def test_bounded_fish_family_recognition(query: str, family: str) -> None:
    assert detect_product_family(query) == family


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("Кофе сублимированный", "instant"),
        ("Кофе сублимат", "instant"),
        ("Кофе зерно", "beans"),
        ("Кофе в зерне", "beans"),
        ("Кофе в зёрнах", "beans"),
        ("Кофе зернистый растворимый", "instant"),
        ("Рыба готовая охлаждённая филе", "prepared:chilled"),
    ),
)
def test_candidate_variant_recognition_is_precise(
    text: str,
    expected: str,
) -> None:
    family = "рыба" if "Рыба" in text else "кофе"
    assert candidate_variant_code(family, text) == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    (
        ("кофе сублимированный", "instant"),
        ("кофе зерно", "beans"),
        ("готовая рыба охлаждённая", "prepared:chilled"),
    ),
)
def test_requested_variant_recognition_matches_candidates(
    query: str,
    expected: str,
) -> None:
    family = TrustedIntentBuilder().build(query).product_type
    assert requested_variant_code(family, query) == expected
