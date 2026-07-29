from __future__ import annotations

import copy
import json
import re
import socket
import subprocess
from dataclasses import replace
from typing import Any, Mapping

import pytest

from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from foodagent_local_backend.plan_contract import validate_pwa_plan_v11
from kuper_browser_catalog.basket_pipeline import FoodAgentBasketPipeline
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.cdp import StdlibCdpBackend
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_errors import MatcherValidationError
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.offline_variant_fixtures import (
    COFFEE_FIXTURE,
    CREATED_AT,
    MILK_FIXTURE,
    RETAILER_NAME,
    RETAILER_SLUG,
    STORE_ID,
    SyntheticCatalogClient,
    SyntheticSemanticDecisionProvider,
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
from kuper_browser_catalog.variant_family_policy import (
    APP_CLARIFICATION_QUESTION,
)
from kuper_browser_catalog.variant_models import (
    ResolverInput,
    VariantCandidateInput,
    VariantResolutionStatus,
)
from kuper_browser_catalog.variant_validation import VariantOutputValidator

from test_trust_safety_blockers_v033 import (
    PROVIDER_SENTINEL,
    _milk_fixture,
)


CONTRACT_V2 = "codex-semantic-decision-v2"
SENTINEL = "PROVIDER_V1_PROSE_SENTINEL_037"


def _legacy_payload() -> dict[str, Any]:
    return copy.deepcopy(MILK_FIXTURE.combined_matcher_payload())


def _legacy_internal_payload() -> dict[str, Any]:
    payload = _legacy_payload()
    signals_by_id = {
        candidate.offer_id: candidate.candidate_signals.to_dict()
        for candidate in MILK_FIXTURE.matcher_candidates()
    }
    for row in payload["matches"]:
        row["candidateSignals"] = signals_by_id[row["offerId"]]
    return payload


def _minimal_payload() -> dict[str, Any]:
    return {
        "matches": [
            {
                "offerId": item.offer_id,
                "classification": item.classification.value,
                "semanticScore": item.semantic_score,
                "confidence": 0.97,
            }
            for item in sorted(
                MILK_FIXTURE.items,
                key=lambda value: value.offer_id,
            )
        ],
        "variantDecision": {
            "groups": [
                {
                    "memberOfferIds": list(group["memberOfferIds"]),
                }
                for group in MILK_FIXTURE.variant_proposal["groups"]
            ],
            "status": "resolved",
            "confidence": 0.97,
        },
    }


class _V2CapturingProvider:
    name = "offline_v2_red_first"
    version = "test-v2"
    semantic_contract_version = CONTRACT_V2

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = copy.deepcopy(dict(payload))
        self.call_count = 0
        self.prompts: list[str] = []
        self.schemas: list[dict[str, Any]] = []

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        self.call_count += 1
        self.prompts.append(prompt)
        self.schemas.append(copy.deepcopy(dict(output_schema)))
        return json.dumps(
            self.payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )


def _mapping_keys(value: object) -> set[str]:
    result: set[str] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            result.add(str(key))
            result.update(_mapping_keys(item))
    elif isinstance(value, list):
        for item in value:
            result.update(_mapping_keys(item))
    return result


def _recommend(payload: Mapping[str, Any]):
    return SingleItemRecommendationEngine().recommend(
        normalized_products=MILK_FIXTURE.normalized_offers(),
        matcher_payload=payload,
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )


def _v2_error(
    payload: Mapping[str, Any],
    *,
    fixture=MILK_FIXTURE,
) -> MatcherValidationError:
    provider = _V2CapturingProvider(payload)
    with pytest.raises(MatcherValidationError) as caught:
        NeuralCandidateMatcher(provider).analyze(
            original_query=fixture.original_query,
            candidates=fixture.matcher_candidates(),
        )
    assert provider.call_count == 1
    return caught.value


def _resolver_input_from_run(run, fixture=MILK_FIXTURE) -> ResolverInput:
    classification_by_id = {
        match.offer_id: match.classification for match in run.matches
    }
    return ResolverInput(
        intent=run.shopping_intent,
        candidates=tuple(
            VariantCandidateInput(
                offer_id=candidate.offer_id,
                name=candidate.name,
                volume_raw=candidate.volume_raw,
                volume_from_name_raw=candidate.volume_from_name_raw,
                normalized_quantity=candidate.normalized_quantity,
                normalized_unit=candidate.normalized_unit,
                candidate_signals=candidate.candidate_signals,
                classification=classification_by_id[candidate.offer_id],
            )
            for candidate in fixture.matcher_candidates()
        ),
        proposal=run.variant_proposal,
    )


def _run_v2_pipeline(fixture, *, reverse: bool = False):
    class _Catalog(SyntheticCatalogClient):
        def search(self, **kwargs):
            result = super().search(**kwargs)
            if reverse:
                return replace(
                    result,
                    offers=tuple(reversed(result.offers)),
                )
            return result

    catalog = _Catalog(fixture)
    provider = SyntheticSemanticDecisionProvider(fixture)
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    result = pipeline.run(
        ShoppingListRequest(
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            lines=(
                ShoppingListLineRequest(
                    line_id=f"line-v037-{fixture.key}",
                    original_text=fixture.original_query,
                    requested_packages=1,
                ),
            ),
            policy=OptimizationPolicy(),
            created_at=CREATED_AT,
        ),
        mode=PipelineMode.LIVE,
    )
    return result, catalog, provider


def test_v1_resolved_with_null_selected_offer_is_rejected() -> None:
    proposal = copy.deepcopy(MILK_FIXTURE.variant_proposal)
    proposal["selectedOfferId"] = None

    with pytest.raises(
        MatcherValidationError,
        match="requires selectedOfferId",
    ):
        VariantOutputValidator().validate(
            proposal,
            expected_offer_ids=[
                item.offer_id for item in MILK_FIXTURE.items
            ],
        )


def test_legacy_selected_offer_is_not_used_by_resolver() -> None:
    resolver_input = MILK_FIXTURE.resolver_input()
    assert resolver_input.proposal is not None
    first = ProductVariantResolver().resolve(resolver_input)
    changed = ProductVariantResolver().resolve(
        replace(
            resolver_input,
            proposal=replace(
                resolver_input.proposal,
                selected_offer_id=MILK_FIXTURE.items[-1].offer_id,
            ),
        )
    )

    assert first.to_dict() == changed.to_dict()


def test_legacy_selected_offer_does_not_change_recommendation() -> None:
    direct = _legacy_internal_payload()
    changed = _legacy_internal_payload()
    direct["variantProposal"]["selectedOfferId"] = (
        MILK_FIXTURE.items[0].offer_id
    )
    changed["variantProposal"]["selectedOfferId"] = (
        MILK_FIXTURE.items[-1].offer_id
    )

    first = _recommend(direct)
    second = _recommend(changed)

    assert first.recommended is not None
    assert second.recommended is not None
    assert first.recommended.offer_id == second.recommended.offer_id
    assert (
        first.variant_resolution.selected_group_id
        == second.variant_resolution.selected_group_id
    )


def test_legacy_provider_prose_is_discarded_from_recommendation() -> None:
    payload = _legacy_internal_payload()
    payload["shoppingIntent"]["productType"] = SENTINEL
    payload["shoppingIntent"]["explicitAttributes"] = [SENTINEL]
    for row in payload["matches"]:
        row["materialDifferences"] = [SENTINEL]
        row["consumerWarnings"] = [SENTINEL]
        row["matchedAttributes"] = [SENTINEL]
        row["differingAttributes"] = [SENTINEL]
        row["substitutionChanges"] = [SENTINEL]
        row["shortReason"] = SENTINEL
    for group in payload["variantProposal"]["groups"]:
        group["label"] = SENTINEL
        group["differences"] = []

    result = _recommend(payload)
    serialized = json.dumps(
        result.to_dict(),
        ensure_ascii=False,
        sort_keys=True,
    )

    assert SENTINEL not in serialized


def test_v1_mismatched_clarification_questions_are_rejected() -> None:
    payload = COFFEE_FIXTURE.combined_matcher_payload()
    payload["shoppingIntent"]["clarificationQuestion"] = (
        "Один provider-вопрос"
    )
    payload["variantProposal"]["clarification"]["question"] = (
        "Другой provider-вопрос"
    )

    with pytest.raises(MatcherValidationError, match="must match"):
        from kuper_browser_catalog.matcher_validation import (
            MatcherOutputValidator,
        )

        MatcherOutputValidator().validate_combined_with_variant(
            json.dumps(payload, ensure_ascii=False),
            original_query=COFFEE_FIXTURE.original_query,
            candidates=COFFEE_FIXTURE.matcher_candidates(),
        )


def test_v1_invalid_reason_code_is_rejected_before_it_is_discarded() -> None:
    payload = _legacy_payload()
    payload["variantProposal"]["reasonCodes"] = ["INVALID PROVIDER CODE"]

    with pytest.raises(MatcherValidationError, match="reasonCodes"):
        from kuper_browser_catalog.matcher_validation import (
            MatcherOutputValidator,
        )

        MatcherOutputValidator().validate_combined_with_variant(
            json.dumps(payload, ensure_ascii=False),
            original_query=MILK_FIXTURE.original_query,
            candidates=MILK_FIXTURE.matcher_candidates(),
        )


def test_production_v2_output_creates_matcher_run() -> None:
    provider = _V2CapturingProvider(_minimal_payload())

    run = NeuralCandidateMatcher(provider).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=MILK_FIXTURE.matcher_candidates(),
    )

    assert run.ai_call_count == 1
    assert [match.offer_id for match in run.matches] == [
        item.offer_id
        for item in sorted(
            MILK_FIXTURE.items,
            key=lambda value: value.offer_id,
        )
    ]
    assert run.variant_proposal is not None
    # The stable value is synthesized only for the legacy internal/replay
    # bridge. It was absent from provider output and is ignored by the resolver.
    assert run.variant_proposal.selected_offer_id == "2101"
    assert "selectedOfferId" not in json.dumps(_minimal_payload())


def test_production_v2_schema_has_only_minimal_fields() -> None:
    provider = _V2CapturingProvider(_minimal_payload())
    NeuralCandidateMatcher(provider).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=MILK_FIXTURE.matcher_candidates(),
    )

    schema = provider.schemas[0]
    assert set(schema["properties"]) == {"matches", "variantDecision"}
    assert set(schema["required"]) == {"matches", "variantDecision"}
    assert set(
        schema["properties"]["matches"]["items"]["properties"]
    ) == {
        "offerId",
        "classification",
        "semanticScore",
        "confidence",
    }
    schema_keys = _mapping_keys(schema)
    for forbidden in (
        "shoppingIntent",
        "variantProposal",
        "selectedOfferId",
        "productFamily",
        "label",
        "differences",
        "reasonCodes",
        "clarification",
        "materialDifferences",
        "consumerWarnings",
        "matchedAttributes",
        "differingAttributes",
        "substitutionChanges",
        "shortReason",
    ):
        assert forbidden not in schema_keys


@pytest.mark.parametrize(
    "mutation",
    (
        lambda payload: payload["matches"].pop(),
        lambda payload: payload["matches"][1].update(
            offerId=payload["matches"][0]["offerId"]
        ),
        lambda payload: payload["matches"][0].update(
            offerId="invented-offer"
        ),
    ),
)
def test_v2_matches_require_exact_offer_bijection(mutation) -> None:
    payload = _minimal_payload()
    mutation(payload)

    error = _v2_error(payload)

    assert error.stage == "matches_validation"
    assert "match_offer_bijection_invalid" in error.issue_codes


@pytest.mark.parametrize(
    "mutation",
    (
        lambda payload: payload["variantDecision"]["groups"].pop(),
        lambda payload: payload["variantDecision"]["groups"][0][
            "memberOfferIds"
        ].append("2102"),
        lambda payload: payload["variantDecision"]["groups"][0].update(
            memberOfferIds=["invented-offer"]
        ),
        lambda payload: payload["variantDecision"]["groups"][0].update(
            memberOfferIds=[]
        ),
    ),
)
def test_v2_groups_require_exact_nonoverlapping_offer_bijection(
    mutation,
) -> None:
    payload = _minimal_payload()
    mutation(payload)

    error = _v2_error(payload)

    assert error.stage == "variant_groups_validation"
    assert "variant_group_offer_bijection_invalid" in error.issue_codes


def test_v2_group_overlap_has_a_specific_safe_issue_code() -> None:
    payload = _minimal_payload()
    payload["variantDecision"]["groups"][1]["memberOfferIds"].append(
        "2101"
    )

    error = _v2_error(payload)

    assert "variant_group_overlap" in error.issue_codes
    assert error.issue_count >= 1


@pytest.mark.parametrize(
    ("field", "value", "issue_code"),
    (
        ("classification", "invented", "match_classification_invalid"),
        ("semanticScore", -1, "match_score_out_of_range"),
        ("semanticScore", 101, "match_score_out_of_range"),
        ("confidence", -0.01, "match_confidence_out_of_range"),
        ("confidence", 1.01, "match_confidence_out_of_range"),
    ),
)
def test_v2_match_enums_and_ranges_are_application_validated(
    field: str,
    value: object,
    issue_code: str,
) -> None:
    payload = _minimal_payload()
    payload["matches"][0][field] = value

    error = _v2_error(payload)

    assert error.stage == "matches_validation"
    assert issue_code in error.issue_codes


@pytest.mark.parametrize("value", (-0.1, 1.1, "high"))
def test_v2_variant_confidence_is_application_validated(value: object) -> None:
    payload = _minimal_payload()
    payload["variantDecision"]["confidence"] = value

    error = _v2_error(payload)

    assert error.stage == "variant_status_validation"
    assert "variant_confidence_out_of_range" in error.issue_codes


def test_v2_unknown_status_is_application_validated() -> None:
    payload = _minimal_payload()
    payload["variantDecision"]["status"] = "provider_decides"

    error = _v2_error(payload)

    assert error.stage == "variant_status_validation"
    assert error.issue_codes == ("variant_status_invalid",)


def test_v2_clarification_requires_two_groups() -> None:
    payload = _minimal_payload()
    payload["variantDecision"]["groups"] = [
        {
            "memberOfferIds": [
                item.offer_id for item in MILK_FIXTURE.items
            ]
        }
    ]
    payload["variantDecision"]["status"] = "clarification_required"

    error = _v2_error(payload)

    assert error.stage == "variant_status_validation"
    assert (
        "clarification_requires_multiple_groups" in error.issue_codes
    )


def test_v2_clarification_copy_and_options_are_application_owned() -> None:
    provider = _V2CapturingProvider(
        COFFEE_FIXTURE.semantic_decision_v2_payload()
    )

    run = NeuralCandidateMatcher(provider).analyze(
        original_query=COFFEE_FIXTURE.original_query,
        candidates=COFFEE_FIXTURE.matcher_candidates(),
    )

    assert run.shopping_intent.clarification_needed is True
    assert (
        run.shopping_intent.clarification_question
        == APP_CLARIFICATION_QUESTION
    )
    assert run.variant_proposal is not None
    assert run.variant_proposal.clarification is not None
    assert (
        run.variant_proposal.clarification.question
        == APP_CLARIFICATION_QUESTION
    )
    assert len(run.variant_proposal.clarification.options) == 4
    assert all(
        option.choose_best_value is False
        for option in run.variant_proposal.clarification.options
    )


def test_v2_resolved_group_is_selected_by_application_policy() -> None:
    provider = _V2CapturingProvider(_minimal_payload())
    run = NeuralCandidateMatcher(provider).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=MILK_FIXTURE.matcher_candidates(),
    )

    resolution = ProductVariantResolver().resolve(
        _resolver_input_from_run(run)
    )

    assert resolution.status == VariantResolutionStatus.RESOLVED
    assert resolution.selected_group_id is not None
    selected_ids = resolution.selected_offer_ids()
    assert selected_ids == ("2101",)


def test_v2_no_suitable_group_remains_terminal() -> None:
    payload = _minimal_payload()
    payload["variantDecision"]["status"] = "no_suitable_group"
    provider = _V2CapturingProvider(payload)
    run = NeuralCandidateMatcher(provider).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=MILK_FIXTURE.matcher_candidates(),
    )

    resolution = ProductVariantResolver().resolve(
        _resolver_input_from_run(run)
    )

    assert resolution.status == VariantResolutionStatus.NO_SUITABLE_GROUP
    assert resolution.selected_group_id is None
    assert resolution.selected_offer_ids() == ()


@pytest.mark.parametrize(
    ("location", "field"),
    (
        ("root", SENTINEL),
        ("match", "shortReason"),
        ("decision", "selectedOfferId"),
        ("group", "label"),
    ),
)
def test_v2_rejects_every_additional_field(
    location: str,
    field: str,
) -> None:
    payload = _minimal_payload()
    if location == "root":
        payload[field] = SENTINEL
    elif location == "match":
        payload["matches"][0][field] = SENTINEL
    elif location == "decision":
        payload["variantDecision"][field] = "2101"
    else:
        payload["variantDecision"]["groups"][0][field] = SENTINEL

    error = _v2_error(payload)

    assert SENTINEL not in str(error)
    assert all(
        re.fullmatch(r"[a-z][a-z0-9_]*", code)
        for code in error.issue_codes
    )


def test_v2_issue_codes_never_contain_provider_or_user_data() -> None:
    payload = _minimal_payload()
    payload[SENTINEL] = MILK_FIXTURE.original_query

    error = _v2_error(payload)
    safe = json.dumps(
        {
            "stage": error.stage,
            "issueCodes": error.issue_codes,
            "issueCount": error.issue_count,
        },
        ensure_ascii=False,
    )

    assert SENTINEL not in safe
    assert MILK_FIXTURE.original_query not in safe
    assert "2101" not in safe
    assert error.stage == "root_shape"
    assert error.issue_codes == ("root_fields_invalid",)


def test_v2_candidate_and_group_order_are_canonical() -> None:
    direct_payload = _minimal_payload()
    reverse_payload = copy.deepcopy(direct_payload)
    reverse_payload["matches"].reverse()
    reverse_payload["variantDecision"]["groups"].reverse()
    direct_provider = _V2CapturingProvider(direct_payload)
    reverse_provider = _V2CapturingProvider(reverse_payload)

    direct = NeuralCandidateMatcher(direct_provider).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=MILK_FIXTURE.matcher_candidates(),
    )
    reverse = NeuralCandidateMatcher(reverse_provider).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=tuple(reversed(MILK_FIXTURE.matcher_candidates())),
    )

    assert direct_provider.prompts == reverse_provider.prompts
    assert direct_provider.schemas == reverse_provider.schemas
    assert json.dumps(
        {
            "intent": direct.shopping_intent.to_dict(),
            "matches": [match.to_dict() for match in direct.matches],
            "proposal": direct.variant_proposal.to_dict(),
        },
        ensure_ascii=False,
        sort_keys=True,
    ) == json.dumps(
        {
            "intent": reverse.shopping_intent.to_dict(),
            "matches": [match.to_dict() for match in reverse.matches],
            "proposal": reverse.variant_proposal.to_dict(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def test_v2_full_fake_pipeline_preserves_milk_recommendation() -> None:
    result, catalog, provider = _run_v2_pipeline(MILK_FIXTURE)

    validate_pwa_plan_v11(result.pwa_plan)
    assert catalog.call_count == 1
    assert provider.call_count == 1
    assert result.api_call_count == 1
    assert result.ai_call_count == 1
    assert result.pwa_plan["items"][0]["offerId"] == "2101"


def test_v2_full_pipeline_is_byte_stable_for_candidate_order() -> None:
    direct, _, _ = _run_v2_pipeline(MILK_FIXTURE, reverse=False)
    reverse, _, _ = _run_v2_pipeline(MILK_FIXTURE, reverse=True)

    assert json.dumps(
        direct.pwa_plan,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ) == json.dumps(
        reverse.pwa_plan,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def test_v2_medical_guard_stops_before_catalog_and_provider() -> None:
    class _ForbiddenCatalog:
        call_count = 0

        def search(self, **_kwargs):
            self.call_count += 1
            raise AssertionError("catalog must not be called")

    class _ForbiddenProvider(_V2CapturingProvider):
        def generate(self, **_kwargs):
            self.call_count += 1
            raise AssertionError("provider must not be called")

    catalog = _ForbiddenCatalog()
    provider = _ForbiddenProvider(_minimal_payload())
    pipeline = FoodAgentBasketPipeline(
        catalog_client=catalog,
        candidate_matcher=NeuralCandidateMatcher(provider),
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
    )
    result = pipeline.run(
        ShoppingListRequest(
            store_id=STORE_ID,
            retailer_slug=RETAILER_SLUG,
            lines=(
                ShoppingListLineRequest(
                    line_id="medical-v037",
                    original_text="врач запретил молоко",
                    requested_packages=1,
                ),
            ),
            policy=OptimizationPolicy(),
            created_at=CREATED_AT,
        ),
        mode=PipelineMode.LIVE,
    )

    assert catalog.call_count == 0
    assert provider.call_count == 0
    assert result.api_call_count == 0
    assert result.ai_call_count == 0
    assert result.pwa_plan["unresolvedLines"][0]["reason"] == (
        "safety_constraint_requires_manual_check"
    )


def test_v2_full_pipeline_blocks_external_effects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*_args, **_kwargs):
        raise AssertionError("external effect is forbidden")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(StdlibCdpBackend, "list_pages", forbidden)
    monkeypatch.setattr(KuperBrowserCatalogClient, "search", forbidden)
    monkeypatch.setattr(CodexCliMatcherProvider, "generate", forbidden)

    result, catalog, provider = _run_v2_pipeline(MILK_FIXTURE)

    assert result.pwa_plan["items"][0]["offerId"] == "2101"
    assert catalog.call_count == provider.call_count == 1


def test_v2_szmzh_remains_material_and_requires_consent() -> None:
    fixture = _milk_fixture(
        query="только молоко 2,5% СЗМЖ",
        unsafe_name=(
            "Молоко 2,5% с частичной заменой молочного жира "
            "растительным жиром 1 л"
        ),
        safe=False,
        unsafe_classification=(
            CandidateClassification.EXACT_MATCH
        ),
    )

    result, catalog, provider = _run_v2_pipeline(fixture)
    plan = result.pwa_plan

    validate_pwa_plan_v11(plan)
    assert plan["items"] == []
    assert plan["unresolvedLines"][0]["reason"] == (
        "material_difference_requires_consent"
    )
    consent = plan["consentRequiredLines"][0]
    assert consent["proposedOfferId"] == "3302"
    assert consent["materialDifferences"]
    assert consent["consumerWarnings"]
    assert catalog.call_count == provider.call_count == 1


def test_v2_cheaper_szmzh_is_only_a_disclosed_substitution() -> None:
    fixture = _milk_fixture(
        unsafe_name=(
            "Молоко 2,5% с частичной заменой молочного жира "
            "растительным жиром 1 л"
        )
    )

    result, _, provider = _run_v2_pipeline(fixture)
    plan = result.pwa_plan

    assert plan["items"][0]["offerId"] == "3301"
    substitution = plan["items"][0][
        "economicallyUsefulSubstitutions"
    ][0]
    assert substitution["offerId"] == "3302"
    assert substitution["consentRequired"] is True
    assert substitution["materialDifferences"]
    assert substitution["consumerWarnings"]
    assert PROVIDER_SENTINEL not in json.dumps(
        fixture.semantic_decision_v2_payload(),
        ensure_ascii=False,
    )
    assert PROVIDER_SENTINEL not in json.dumps(
        plan,
        ensure_ascii=False,
    )
    assert provider.call_count == 1


@pytest.mark.parametrize("marker", ("ЗМЖ", "С-З-М-Ж"))
def test_v2_suspected_marker_is_not_primary_or_substitution(
    marker: str,
) -> None:
    fixture = _milk_fixture(
        unsafe_name=f"Молоко пастеризованное 2,5% {marker} 1 л"
    )

    result, _, _ = _run_v2_pipeline(fixture)
    serialized = json.dumps(result.pwa_plan, ensure_ascii=False)

    assert result.pwa_plan["items"][0]["offerId"] == "3301"
    assert "3302" not in serialized
    validate_pwa_plan_v11(result.pwa_plan)
