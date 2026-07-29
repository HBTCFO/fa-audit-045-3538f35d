from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from decimal import Decimal, getcontext
from functools import lru_cache
import json
import re
from typing import Any, Callable, Mapping

import pytest

from kuper_browser_catalog.basket_pipeline import _matcher_run_payload
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.clarification_models import UserVariantDecision
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.models import QuantityStatus
from kuper_browser_catalog.recommendation_models import OptimizationPolicy
from kuper_browser_catalog.offline_variant_fixtures import (
    COFFEE_FIXTURE,
    CUCUMBER_FIXTURE,
    MILK_FIXTURE,
    RETAILER_NAME,
    RETAILER_SLUG,
    SyntheticSemanticDecisionProvider,
    SyntheticVariantFixture,
    SyntheticVariantItem,
)
from kuper_browser_catalog.semantic_trace import (
    RankingKeyTrace,
    RankingStage,
    SemanticDecisionTrace,
    TraceQuantityContext,
    TraceValidationError,
    build_semantic_decision_trace,
    replay_semantic_decision_trace,
    semantic_trace_schema,
)
from tests.test_semantic_decision_trace_v039 import (
    _resolved_trace,
    _unknown_trace,
)
from tests.test_semantic_trace_artifacts_v039 import _milk_trace


Mutation = Callable[[dict[str, Any]], None]


def _json_type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
        )
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    raise AssertionError(f"unsupported test schema type: {expected}")


def _schema_subset_errors(
    value: Any,
    schema: Mapping[str, Any],
    *,
    path: str = "$",
) -> list[str]:
    """Evaluate the dependency-free JSON Schema subset used by trace v1.

    This intentionally mirrors JSON Schema's unanchored ``pattern`` semantics
    through ``re.search``. Unknown documentation-only keywords are ignored.
    The helper exists solely to exercise schema/runtime parity without adding
    a validation dependency to the project.
    """

    errors: list[str] = []
    if "anyOf" in schema:
        branches = schema["anyOf"]
        if not isinstance(branches, list) or not any(
            not _schema_subset_errors(value, branch, path=path)
            for branch in branches
        ):
            errors.append(f"{path}:anyOf")
        return errors

    if "const" in schema and (
        type(value) is not type(schema["const"])
        or value != schema["const"]
    ):
        errors.append(f"{path}:const")
    if "enum" in schema and not any(
        type(value) is type(item) and value == item
        for item in schema["enum"]
    ):
        errors.append(f"{path}:enum")

    expected_type = schema.get("type")
    if expected_type is not None:
        accepted_types = (
            expected_type
            if isinstance(expected_type, list)
            else [expected_type]
        )
        if not any(
            _json_type_matches(value, item) for item in accepted_types
        ):
            errors.append(f"{path}:type")
            return errors

    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}:minLength")
        if len(value) > schema.get("maxLength", len(value)):
            errors.append(f"{path}:maxLength")
        pattern = schema.get("pattern")
        if pattern is not None and re.search(pattern, value) is None:
            errors.append(f"{path}:pattern")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}:minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}:maximum")

    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}:minItems")
        if len(value) > schema.get("maxItems", len(value)):
            errors.append(f"{path}:maxItems")
        if schema.get("uniqueItems"):
            encoded = [
                json.dumps(
                    item,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                for item in value
            ]
            if len(encoded) != len(set(encoded)):
                errors.append(f"{path}:uniqueItems")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                errors.extend(
                    _schema_subset_errors(
                        item,
                        item_schema,
                        path=f"{path}[{index}]",
                    )
                )

    if isinstance(value, Mapping):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        for name in required:
            if name not in value:
                errors.append(f"{path}.{name}:required")
        if schema.get("additionalProperties") is False:
            for name in value:
                if name not in properties:
                    errors.append(f"{path}.{name}:additionalProperties")
        for name, child_schema in properties.items():
            if name in value:
                errors.extend(
                    _schema_subset_errors(
                        value[name],
                        child_schema,
                        path=f"{path}.{name}",
                    )
                )
    return errors


def _schema_accepts(payload: Mapping[str, Any]) -> bool:
    return not _schema_subset_errors(payload, semantic_trace_schema())


@lru_cache(maxsize=1)
def _valid_trace_payload_cached() -> dict[str, Any]:
    trace, _recommendation = _milk_trace()
    return trace.to_dict()


def _valid_trace_payload() -> dict[str, Any]:
    return deepcopy(_valid_trace_payload_cached())


def _set_trace_id_prefix(payload: dict[str, Any]) -> None:
    payload["traceId"] = f"!{payload['traceId']}"


def _set_trace_id_suffix(payload: dict[str, Any]) -> None:
    payload["traceId"] = f"{payload['traceId']}!"


def _set_fixture_id_prefix(payload: dict[str, Any]) -> None:
    payload["fixtureId"] = f"!{payload['fixtureId']}"


def _set_line_id_suffix(payload: dict[str, Any]) -> None:
    payload["lineId"] = f"{payload['lineId']}!"


def _set_offer_id_prefix(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["offerId"] = (
        f"!{payload['candidates'][0]['offerId']}"
    )


def _set_group_id_suffix(payload: dict[str, Any]) -> None:
    payload["variantGroups"][0]["groupId"] = (
        f"{payload['variantGroups'][0]['groupId']}!"
    )


def _set_reason_code_prefix(payload: dict[str, Any]) -> None:
    payload["variantReasonCodes"][0] = (
        f"!{payload['variantReasonCodes'][0]}"
    )


def _set_reason_code_suffix(payload: dict[str, Any]) -> None:
    payload["variantReasonCodes"][0] = (
        f"{payload['variantReasonCodes'][0]}!"
    )


def _set_evidence_code_prefix(payload: dict[str, Any]) -> None:
    payload["meaningObservations"][0]["evidenceSources"][0] = (
        f"!{payload['meaningObservations'][0]['evidenceSources'][0]}"
    )


def _set_evidence_code_suffix(payload: dict[str, Any]) -> None:
    payload["meaningObservations"][0]["evidenceSources"][0] = (
        f"{payload['meaningObservations'][0]['evidenceSources'][0]}!"
    )


def _set_hash_prefix(payload: dict[str, Any]) -> None:
    payload["queryHash"] = f"x{payload['queryHash']}"


def _set_hash_suffix(payload: dict[str, Any]) -> None:
    payload["queryHash"] = f"{payload['queryHash']}x"


def _set_empty_timestamp(payload: dict[str, Any]) -> None:
    payload["catalogFetchedAt"] = ""


def _set_noncanonical_fractional_timestamp(
    payload: dict[str, Any],
) -> None:
    payload["catalogFetchedAt"] = "2026-07-25T00:00:00.120Z"


def _set_empty_candidate_name(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["name"] = ""


def _set_overlong_candidate_sku(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["sku"] = "x" * 161


def _set_empty_provider_name(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["providerName"] = ""


def _set_overlong_provider_version(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["providerVersion"] = "v" * 161


def _set_overlong_variant_code(payload: dict[str, Any]) -> None:
    payload["meaningObservations"][0]["variantCode"] = "v" * 97


def _set_empty_variant_code(payload: dict[str, Any]) -> None:
    payload["meaningObservations"][0]["variantCode"] = ""


def _set_zero_normalized_quantity(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["normalizedQuantity"] = "0"


def _set_negative_package_price(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["packagePriceRub"] = "-1"


def _set_negative_computed_unit_price(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["computedUnitPriceRub"] = "-1"


def _set_match_score_above_range(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["matches"][0]["semanticScore"] = "101"


def _set_match_confidence_above_range(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["matches"][0]["confidence"] = "1.01"


def _set_decision_confidence_above_range(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["confidence"] = "1.01"


def _set_ranking_score_above_range(payload: dict[str, Any]) -> None:
    payload["rankingPools"][0]["entries"][0]["semanticScore"] = "101"


def _set_milk_fat_percent_above_range(payload: dict[str, Any]) -> None:
    payload["decisionContext"]["milkIntent"]["fatPercent"] = "101"


def _duplicate_allowed_group_id(payload: dict[str, Any]) -> None:
    group_id = payload["selectedGroupId"]
    payload["decisionContext"]["allowedGroupIds"] = [
        group_id,
        group_id,
    ]


def _set_numeric_decimal(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["matches"][0]["semanticScore"] = 99


def _set_exponent_decimal(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["matches"][0]["semanticScore"] = "1e0"


def _set_leading_zero_decimal(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["matches"][0]["semanticScore"] = "099"


def _set_negative_zero_decimal(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["packagePriceRub"] = "-0"


def _set_trailing_zero_decimal(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["matches"][0]["confidence"] = "0.970"


def _set_overlong_decimal(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["packagePriceRub"] = "1" * 129


def _set_duration_above_bound(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["durationMs"] = 86_400_001


def _set_runtime_counter_above_bound(payload: dict[str, Any]) -> None:
    payload["runtimeCounters"]["providerCallCount"] = 1_000_001


def _set_control_in_candidate_name(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["name"] += "\t"


def _set_nul_in_candidate_volume(payload: dict[str, Any]) -> None:
    payload["candidates"][0]["volumeRaw"] += "\x00"


def _set_bidi_override_in_provider_name(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["providerName"] += "\u202e"


def _set_format_in_provider_name(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["providerName"] += "\u200b"


def _set_non_bmp_format_in_provider_name(
    payload: dict[str, Any],
) -> None:
    payload["providerDecision"]["providerName"] += "\U0001bca0"


def _set_control_in_policy_version(payload: dict[str, Any]) -> None:
    payload["policyVersions"]["matcherContract"] += "\n"


def _duplicate_reason_code(payload: dict[str, Any]) -> None:
    payload["variantReasonCodes"].append(
        payload["variantReasonCodes"][0]
    )


def _duplicate_evidence_code(payload: dict[str, Any]) -> None:
    payload["meaningObservations"][0]["evidenceSources"].append(
        payload["meaningObservations"][0]["evidenceSources"][0]
    )


def _duplicate_candidate(payload: dict[str, Any]) -> None:
    payload["candidates"].append(deepcopy(payload["candidates"][0]))


def _duplicate_provider_match(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["matches"].append(
        deepcopy(payload["providerDecision"]["matches"][0])
    )


def _duplicate_provider_group(payload: dict[str, Any]) -> None:
    payload["providerDecision"]["groups"].append(
        deepcopy(payload["providerDecision"]["groups"][0])
    )


def _duplicate_meaning_observation(payload: dict[str, Any]) -> None:
    payload["meaningObservations"].append(
        deepcopy(payload["meaningObservations"][0])
    )


def _duplicate_variant_group(payload: dict[str, Any]) -> None:
    payload["variantGroups"].append(
        deepcopy(payload["variantGroups"][0])
    )


def _duplicate_rejected_candidate(payload: dict[str, Any]) -> None:
    payload["rejectedCandidates"].append(
        deepcopy(payload["rejectedCandidates"][0])
    )


def _duplicate_ranking_entry(payload: dict[str, Any]) -> None:
    payload["rankingPools"][0]["entries"].append(
        deepcopy(payload["rankingPools"][0]["entries"][0])
    )


def _duplicate_ranking_pool(payload: dict[str, Any]) -> None:
    payload["rankingPools"].append(deepcopy(payload["rankingPools"][0]))


SCHEMA_RUNTIME_PARITY_MUTATIONS: tuple[
    tuple[str, Mutation],
    ...,
] = (
    ("trace_id_prefix", _set_trace_id_prefix),
    ("trace_id_suffix", _set_trace_id_suffix),
    ("fixture_id_prefix", _set_fixture_id_prefix),
    ("line_id_suffix", _set_line_id_suffix),
    ("offer_id_prefix", _set_offer_id_prefix),
    ("group_id_suffix", _set_group_id_suffix),
    ("reason_code_prefix", _set_reason_code_prefix),
    ("reason_code_suffix", _set_reason_code_suffix),
    ("evidence_code_prefix", _set_evidence_code_prefix),
    ("evidence_code_suffix", _set_evidence_code_suffix),
    ("query_hash_prefix", _set_hash_prefix),
    ("query_hash_suffix", _set_hash_suffix),
    ("empty_timestamp", _set_empty_timestamp),
    (
        "noncanonical_fractional_timestamp",
        _set_noncanonical_fractional_timestamp,
    ),
    ("empty_candidate_name", _set_empty_candidate_name),
    ("overlong_candidate_sku", _set_overlong_candidate_sku),
    ("empty_provider_name", _set_empty_provider_name),
    ("overlong_provider_version", _set_overlong_provider_version),
    ("empty_variant_code", _set_empty_variant_code),
    ("overlong_variant_code", _set_overlong_variant_code),
    ("zero_normalized_quantity", _set_zero_normalized_quantity),
    ("negative_package_price", _set_negative_package_price),
    ("negative_computed_unit_price", _set_negative_computed_unit_price),
    ("match_score_above_range", _set_match_score_above_range),
    ("match_confidence_above_range", _set_match_confidence_above_range),
    ("decision_confidence_above_range", _set_decision_confidence_above_range),
    ("ranking_score_above_range", _set_ranking_score_above_range),
    ("milk_fat_percent_above_range", _set_milk_fat_percent_above_range),
    ("duplicate_allowed_group_id", _duplicate_allowed_group_id),
    ("numeric_decimal", _set_numeric_decimal),
    ("exponent_decimal", _set_exponent_decimal),
    ("leading_zero_decimal", _set_leading_zero_decimal),
    ("negative_zero_decimal", _set_negative_zero_decimal),
    ("trailing_zero_decimal", _set_trailing_zero_decimal),
    ("overlong_decimal", _set_overlong_decimal),
    ("duration_above_bound", _set_duration_above_bound),
    ("runtime_counter_above_bound", _set_runtime_counter_above_bound),
    ("control_in_candidate_name", _set_control_in_candidate_name),
    ("nul_in_candidate_volume", _set_nul_in_candidate_volume),
    ("bidi_override_in_provider_name", _set_bidi_override_in_provider_name),
    ("format_in_provider_name", _set_format_in_provider_name),
    (
        "non_bmp_format_in_provider_name",
        _set_non_bmp_format_in_provider_name,
    ),
    ("control_in_policy_version", _set_control_in_policy_version),
    ("duplicate_reason_code", _duplicate_reason_code),
    ("duplicate_evidence_code", _duplicate_evidence_code),
    ("duplicate_candidate", _duplicate_candidate),
    ("duplicate_provider_match", _duplicate_provider_match),
    ("duplicate_provider_group", _duplicate_provider_group),
    ("duplicate_meaning_observation", _duplicate_meaning_observation),
    ("duplicate_variant_group", _duplicate_variant_group),
    ("duplicate_rejected_candidate", _duplicate_rejected_candidate),
    ("duplicate_ranking_entry", _duplicate_ranking_entry),
    ("duplicate_ranking_pool", _duplicate_ranking_pool),
)


def test_schema_subset_accepts_the_canonical_runtime_payload() -> None:
    payload = _valid_trace_payload()

    assert _schema_subset_errors(payload, semantic_trace_schema()) == []
    assert SemanticDecisionTrace.from_dict(payload).to_dict() == payload


@pytest.mark.parametrize(
    ("case_name", "mutate"),
    SCHEMA_RUNTIME_PARITY_MUTATIONS,
    ids=[item[0] for item in SCHEMA_RUNTIME_PARITY_MUTATIONS],
)
def test_schema_and_runtime_reject_the_same_primitive_mutations(
    case_name: str,
    mutate: Mutation,
) -> None:
    del case_name
    payload = _valid_trace_payload()
    mutate(payload)

    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError):
        SemanticDecisionTrace.from_dict(payload)


def test_all_non_bmp_format_characters_are_rejected_by_both_boundaries() -> None:
    non_bmp_cf = tuple(
        (
            0x110BD,
            0x110CD,
            *range(0x13430, 0x13440),
            *range(0x1BCA0, 0x1BCA4),
            *range(0x1D173, 0x1D17B),
            0xE0001,
            *range(0xE0020, 0xE0080),
        )
    )
    assert len(non_bmp_cf) == 127

    for codepoint in non_bmp_cf:
        payload = _valid_trace_payload()
        payload["providerDecision"]["providerName"] += chr(codepoint)

        assert not _schema_accepts(payload)
        with pytest.raises(TraceValidationError) as raised:
            SemanticDecisionTrace.from_dict(payload)
        assert "text_control_character_invalid" in raised.value.issue_codes


def test_substitution_pool_without_primary_winner_is_rejected() -> None:
    payload = _valid_trace_payload()
    payload["rankingPools"] = [
        pool
        for pool in payload["rankingPools"]
        if pool["stage"] == "substitution"
    ]
    payload["winnerOfferId"] = None
    payload["completionStage"] = "terminal_unresolved"
    payload["unresolvedReason"] = "no_suitable_product"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_winner_pool_invalid" in raised.value.issue_codes


def test_resolved_rankable_trace_cannot_be_relabelled_unresolved() -> None:
    payload = _valid_trace_payload()
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["substitutionEligibleOfferIds"] = []
    payload["completionStage"] = "terminal_unresolved"
    payload["unresolvedReason"] = "no_suitable_product"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "completion_outcome_invalid" in raised.value.issue_codes


def test_resolved_semantic_pool_cannot_be_erased_into_false_terminal() -> None:
    payload = _resolved_trace().to_dict()
    payload["primaryEligibleOfferIds"] = []
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["completionStage"] = "terminal_unresolved"
    payload["unresolvedReason"] = "no_suitable_product"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "completion_outcome_invalid" in raised.value.issue_codes


def test_terminal_unresolved_cannot_use_clarification_reason() -> None:
    payload = _unknown_trace().to_dict()
    payload["unresolvedReason"] = "clarification_required"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "completion_outcome_invalid" in raised.value.issue_codes


def test_variant_policy_must_match_app_owned_product_family() -> None:
    payload = _valid_trace_payload()
    payload["policyVersions"][
        "variantPolicy"
    ] = "product-variant-resolver-v1.6"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "policy_version_mismatch" in raised.value.issue_codes


@pytest.mark.parametrize(
    "fallback_stage",
    ("quantity_fallback", "package_fallback"),
)
def test_primary_ranking_stage_cannot_be_relabelled(
    fallback_stage: str,
) -> None:
    payload = _valid_trace_payload()
    payload["rankingPools"][0]["stage"] = fallback_stage

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_stage_invalid" in raised.value.issue_codes


def test_primary_ranking_pool_cannot_omit_cheaper_eligible_offer() -> None:
    payload = _resolved_trace().to_dict()
    pool = payload["rankingPools"][0]
    pool["entries"] = pool["entries"][1:]
    payload["winnerOfferId"] = pool["entries"][0]["offerId"]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_pool_incomplete" in raised.value.issue_codes


def test_fallback_pool_cannot_omit_definitely_eligible_cheaper_offer() -> None:
    payload = _resolved_trace().to_dict()
    pool = payload["rankingPools"][0]
    pool["stage"] = "package_fallback"
    pool["entries"] = pool["entries"][1:]
    payload["primaryEligibleOfferIds"] = []
    payload["winnerOfferId"] = pool["entries"][0]["offerId"]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_pool_incomplete" in raised.value.issue_codes


def test_acceptable_fallback_pool_cannot_omit_cheaper_eligible_offer() -> None:
    payload = _resolved_trace().to_dict()
    for match in payload["providerDecision"]["matches"]:
        match["classification"] = "acceptable_substitute"
    pool = payload["rankingPools"][0]
    pool["stage"] = "package_fallback"
    pool["entries"] = pool["entries"][1:]
    payload["primaryEligibleOfferIds"] = []
    payload["winnerOfferId"] = pool["entries"][0]["offerId"]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_pool_incomplete" in raised.value.issue_codes


def test_primary_candidates_cannot_be_downgraded_by_rank_marker() -> None:
    payload = _resolved_trace().to_dict()
    pool = payload["rankingPools"][0]
    pool["stage"] = "package_fallback"
    for entry in pool["entries"]:
        entry["comparableRank"] = 1
    payload["primaryEligibleOfferIds"] = []

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_key_source_mismatch" in raised.value.issue_codes


def test_cheaper_proven_primary_cannot_be_demoted_to_substitution() -> None:
    payload = _resolved_trace().to_dict()
    primary_pool = payload["rankingPools"][0]
    cheaper, more_expensive = primary_pool["entries"]
    payload["primaryEligibleOfferIds"] = [more_expensive["offerId"]]
    payload["substitutionEligibleOfferIds"] = [cheaper["offerId"]]
    primary_pool["entries"] = [more_expensive]
    payload["rankingPools"].append(
        {
            "stage": "substitution",
            "entries": [cheaper],
        }
    )
    payload["winnerOfferId"] = more_expensive["offerId"]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "primary_eligibility_invalid" in raised.value.issue_codes


def test_acceptable_substitute_cannot_be_promoted_to_primary() -> None:
    payload = _resolved_trace().to_dict()
    winner_id = payload["winnerOfferId"]
    match = next(
        item
        for item in payload["providerDecision"]["matches"]
        if item["offerId"] == winner_id
    )
    match["classification"] = "acceptable_substitute"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "primary_eligibility_invalid" in raised.value.issue_codes


def test_substitution_comparable_rank_is_derived_from_quantity_context() -> None:
    payload = _valid_trace_payload()
    substitution_pool = next(
        pool
        for pool in payload["rankingPools"]
        if pool["stage"] == "substitution"
    )
    substitution_pool["entries"][0]["comparableRank"] = (
        1 - substitution_pool["entries"][0]["comparableRank"]
    )

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_key_source_mismatch" in raised.value.issue_codes


def test_generic_milk_cannot_hide_material_substitute_in_primary() -> None:
    trace, _recommendation = _milk_trace()
    payload = trace.to_dict()
    winner = next(
        item
        for item in payload["candidates"]
        if item["offerId"] == payload["winnerOfferId"]
    )
    winner["name"] = (
        "Молоко с заменителем молочного жира 2,5% 930 мл"
    )

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "primary_eligibility_invalid" in raised.value.issue_codes


@pytest.mark.parametrize(
    "reason_code",
    (
        "typed_user_variant_decision_applied",
        "explicit_milk_variant_respected",
    ),
)
def test_reason_code_does_not_authorize_material_milk(
    reason_code: str,
) -> None:
    trace, _recommendation = _milk_trace()
    payload = trace.to_dict()
    payload["variantReasonCodes"].append(reason_code)
    winner = next(
        item
        for item in payload["candidates"]
        if item["offerId"] == payload["winnerOfferId"]
    )
    winner["name"] = (
        "Молоко с заменителем молочного жира 2,5% 930 мл"
    )

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "primary_eligibility_invalid" in raised.value.issue_codes


def test_irrelevant_candidate_cannot_be_ranked_as_winner() -> None:
    payload = _resolved_trace().to_dict()
    winner_id = payload["winnerOfferId"]
    winner_match = next(
        item
        for item in payload["providerDecision"]["matches"]
        if item["offerId"] == winner_id
    )
    winner_match["classification"] = "irrelevant"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_classification_invalid" in raised.value.issue_codes


def test_primary_and_substitution_eligibility_cannot_overlap() -> None:
    payload = _valid_trace_payload()
    winner_id = payload["winnerOfferId"]
    primary_entry = deepcopy(payload["rankingPools"][0]["entries"][0])
    payload["substitutionEligibleOfferIds"].append(winner_id)
    substitution_pool = next(
        pool
        for pool in payload["rankingPools"]
        if pool["stage"] == "substitution"
    )
    substitution_pool["entries"].append(primary_entry)

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "eligibility_partition_invalid" in raised.value.issue_codes


def test_semantic_partition_has_no_unclassified_extra_ids() -> None:
    payload = _valid_trace_payload()
    payload["substitutionEligibleOfferIds"] = []
    payload["rankingPools"] = [
        pool
        for pool in payload["rankingPools"]
        if pool["stage"] != "substitution"
    ]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "eligibility_partition_invalid" in raised.value.issue_codes


def test_provider_no_suitable_group_cannot_replay_as_resolved() -> None:
    payload = _valid_trace_payload()
    payload["providerDecision"]["status"] = "no_suitable_group"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "provider_status_inconsistent" in raised.value.issue_codes


def test_provider_clarification_cannot_resolve_without_typed_user_decision() -> None:
    payload = _valid_trace_payload()
    payload["providerDecision"]["status"] = "clarification_required"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "provider_status_inconsistent" in raised.value.issue_codes


def test_provider_clarification_can_resolve_after_typed_user_decision() -> None:
    payload = _valid_trace_payload()
    payload["providerDecision"]["status"] = "clarification_required"
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [item["offerId"]]}
        for item in payload["candidates"]
    ]
    payload["decisionContext"]["allowedGroupIds"] = [
        payload["selectedGroupId"]
    ]

    trace = SemanticDecisionTrace.from_dict(payload)

    assert trace.variant_status.value == "resolved"


def test_provider_clarification_requires_multiple_provider_groups() -> None:
    payload = _valid_trace_payload()
    payload["providerDecision"]["status"] = "clarification_required"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "provider_status_inconsistent" in raised.value.issue_codes


def test_critical_variant_groups_cannot_split_one_meaning_for_clarification() -> None:
    payload = _resolved_trace().to_dict()
    offer_ids = [item["offerId"] for item in payload["candidates"]]
    payload["providerDecision"]["status"] = "clarification_required"
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [offer_id]} for offer_id in offer_ids
    ]
    payload["variantGroups"] = [
        {
            "groupId": f"app-group-fresh-{index}",
            "memberOfferIds": [offer_id],
            "variantCode": "fresh",
            "criticalMeaningStatus": "resolved",
            "semanticUsable": True,
            "rejectionCodes": [],
        }
        for index, offer_id in enumerate(offer_ids, start=1)
    ]
    payload["variantStatus"] = "clarification_required"
    payload["selectedGroupId"] = None
    payload["variantReasonCodes"] = [
        "multiple_meanings_require_clarification"
    ]
    payload["semanticEligibleOfferIds"] = []
    payload["primaryEligibleOfferIds"] = []
    payload["substitutionEligibleOfferIds"] = []
    payload["rejectedCandidates"] = [
        {
            "offerId": offer_id,
            "reasonCodes": ["clarification_required"],
        }
        for offer_id in offer_ids
    ]
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["completionStage"] = "awaiting_clarification"
    payload["unresolvedReason"] = "clarification_required"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_group_consistency_invalid" in raised.value.issue_codes


def test_critical_variant_group_cannot_mix_distinct_app_meanings() -> None:
    payload = _resolved_trace().to_dict()
    changed_offer_id = payload["candidates"][0]["offerId"]
    payload["candidates"][0]["name"] = "Огурцы маринованные 500 г"
    observation = next(
        item
        for item in payload["meaningObservations"]
        if item["offerId"] == changed_offer_id
    )
    observation["variantCode"] = "pickled"
    observation["criticalMeaningStatus"] = "resolved"
    payload["variantGroups"][0]["variantCode"] = "mixed"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_group_consistency_invalid" in raised.value.issue_codes


def test_fish_group_cannot_mix_distinct_forms_without_scoped_policy() -> None:
    payload = _resolved_trace().to_dict()
    payload["candidates"][0]["name"] = (
        "Филе минтая охлаждённое 500 г"
    )
    payload["candidates"][1]["name"] = (
        "Рыба целая замороженная 600 г"
    )
    observation_by_id = {
        item["offerId"]: item for item in payload["meaningObservations"]
    }
    first_id = payload["candidates"][0]["offerId"]
    second_id = payload["candidates"][1]["offerId"]
    observation_by_id[first_id].update(
        {
            "family": "fish",
            "variantCode": "fillet:chilled",
            "criticalMeaningStatus": "not_applicable",
        }
    )
    observation_by_id[second_id].update(
        {
            "family": "fish",
            "variantCode": "whole:frozen",
            "criticalMeaningStatus": "not_applicable",
        }
    )
    payload["variantGroups"][0]["variantCode"] = "mixed"
    payload["variantGroups"][0][
        "criticalMeaningStatus"
    ] = "not_applicable"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_group_consistency_invalid" in raised.value.issue_codes


def test_unknown_family_app_partition_must_match_provider_partition() -> None:
    payload = _resolved_trace().to_dict()
    offer_ids = [item["offerId"] for item in payload["candidates"]]
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [offer_id]} for offer_id in offer_ids
    ]
    for observation in payload["meaningObservations"]:
        observation["family"] = "other"
        observation["variantCode"] = "unknown"
        observation["criticalMeaningStatus"] = "not_applicable"
    payload["variantGroups"][0]["variantCode"] = "unknown"
    payload["variantGroups"][0][
        "criticalMeaningStatus"
    ] = "not_applicable"
    payload["policyVersions"][
        "variantPolicy"
    ] = "product-variant-resolver-v1.6"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_group_consistency_invalid" in raised.value.issue_codes


def test_clarification_requires_two_semantically_usable_groups() -> None:
    payload = _resolved_trace().to_dict()
    offer_ids = [item["offerId"] for item in payload["candidates"]]
    payload["providerDecision"]["status"] = "clarification_required"
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [offer_id]} for offer_id in offer_ids
    ]
    payload["providerDecision"]["matches"][1][
        "classification"
    ] = "irrelevant"
    for observation in payload["meaningObservations"]:
        observation["family"] = "other"
        observation["variantCode"] = "unknown"
        observation["criticalMeaningStatus"] = "not_applicable"
    payload["variantGroups"] = [
        {
            "groupId": "app-group-usable",
            "memberOfferIds": [offer_ids[0]],
            "variantCode": "unknown",
            "criticalMeaningStatus": "not_applicable",
            "semanticUsable": True,
            "rejectionCodes": [],
        },
        {
            "groupId": "app-group-ineligible",
            "memberOfferIds": [offer_ids[1]],
            "variantCode": "unknown",
            "criticalMeaningStatus": "not_applicable",
            "semanticUsable": False,
            "rejectionCodes": ["classification_not_usable"],
        },
    ]
    payload["variantStatus"] = "clarification_required"
    payload["selectedGroupId"] = None
    payload["variantReasonCodes"] = [
        "provider_status_requires_clarification"
    ]
    payload["semanticEligibleOfferIds"] = []
    payload["primaryEligibleOfferIds"] = []
    payload["substitutionEligibleOfferIds"] = []
    payload["rejectedCandidates"] = [
        {
            "offerId": offer_ids[0],
            "reasonCodes": ["clarification_required"],
        },
        {
            "offerId": offer_ids[1],
            "reasonCodes": ["classification_not_usable"],
        },
    ]
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["completionStage"] = "awaiting_clarification"
    payload["unresolvedReason"] = "clarification_required"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_group_consistency_invalid" in raised.value.issue_codes


def test_unknown_family_cannot_expose_automatic_clarification() -> None:
    payload = _resolved_trace().to_dict()
    offer_ids = [item["offerId"] for item in payload["candidates"]]
    payload["providerDecision"]["status"] = "clarification_required"
    payload["providerDecision"]["groups"] = [
        {"memberOfferIds": [offer_id]} for offer_id in offer_ids
    ]
    for observation in payload["meaningObservations"]:
        observation["family"] = "other"
        observation["variantCode"] = "unknown"
        observation["criticalMeaningStatus"] = "not_applicable"
    payload["variantGroups"] = [
        {
            "groupId": f"app-group-other-{index}",
            "memberOfferIds": [offer_id],
            "variantCode": "unknown",
            "criticalMeaningStatus": "not_applicable",
            "semanticUsable": True,
            "rejectionCodes": [],
        }
        for index, offer_id in enumerate(offer_ids, start=1)
    ]
    payload["variantStatus"] = "clarification_required"
    payload["selectedGroupId"] = None
    payload["variantReasonCodes"] = [
        "provider_status_requires_clarification"
    ]
    payload["semanticEligibleOfferIds"] = []
    payload["primaryEligibleOfferIds"] = []
    payload["substitutionEligibleOfferIds"] = []
    payload["rejectedCandidates"] = [
        {
            "offerId": offer_id,
            "reasonCodes": ["clarification_required"],
        }
        for offer_id in offer_ids
    ]
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["completionStage"] = "awaiting_clarification"
    payload["unresolvedReason"] = "clarification_required"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "provider_status_inconsistent" in raised.value.issue_codes


def test_unresolved_reason_uses_closed_app_owned_contract() -> None:
    payload = _unknown_trace().to_dict()
    payload["unresolvedReason"] = "provider_private_sentinel"

    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "reason_code_unsupported" in raised.value.issue_codes


def test_variant_reason_codes_use_closed_app_owned_contract() -> None:
    payload = _resolved_trace().to_dict()
    payload["variantReasonCodes"].append("provider_private_sentinel")

    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "reason_code_unsupported" in raised.value.issue_codes


def test_runtime_provider_counter_matches_provider_decision() -> None:
    payload = _valid_trace_payload()
    payload["runtimeCounters"]["providerCallCount"] += 1

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "runtime_counter_invalid" in raised.value.issue_codes


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("catalogRequestCount", 0),
        ("catalogRetries", 1),
        ("providerRetries", 1),
    ),
)
def test_runtime_retry_counters_have_coherent_attempt_bounds(
    field: str,
    value: int,
) -> None:
    payload = _valid_trace_payload()
    payload["runtimeCounters"][field] = value

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "runtime_counter_invalid" in raised.value.issue_codes


def test_rejected_reason_is_reconstructed_from_app_owned_state() -> None:
    payload = _valid_trace_payload()
    payload["rejectedCandidates"][0]["reasonCodes"] = ["arbitrary_safe_code"]

    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "reason_code_unsupported" in raised.value.issue_codes


def test_legacy_schema_version_is_rejected_instead_of_reinterpreted() -> None:
    payload = _valid_trace_payload()
    payload["schemaVersion"] = "foodagent-semantic-decision-trace-v1"

    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert raised.value.issue_codes == ("schema_version_invalid",)


def test_unavailable_quantity_context_cannot_retain_partial_unit_state() -> None:
    raw = {
        "kind": "unavailable",
        "referenceQuantity": None,
        "referenceUnit": "liter",
        "comparableMinimum": None,
        "comparableMaximum": None,
        "comparableUnit": None,
    }

    with pytest.raises(TraceValidationError) as raised:
        TraceQuantityContext.from_dict(raw)

    assert raised.value.issue_codes == ("quantity_context_invalid",)


def test_unavailable_quantity_context_builder_emits_only_null_facts() -> None:
    payload = _valid_trace_payload()
    payload["quantityContext"] = {
        "kind": "unavailable",
        "referenceQuantity": None,
        "referenceUnit": None,
        "comparableMinimum": None,
        "comparableMaximum": None,
        "comparableUnit": None,
    }

    parsed = TraceQuantityContext.from_dict(payload["quantityContext"])

    assert parsed.to_dict() == payload["quantityContext"]


def test_terminal_unresolved_cannot_hide_typed_acceptable_fallback() -> None:
    offers = CUCUMBER_FIXTURE.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(CUCUMBER_FIXTURE)
    ).analyze(
        original_query=CUCUMBER_FIXTURE.original_query,
        candidates=CUCUMBER_FIXTURE.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    engine = SingleItemRecommendationEngine()
    initial = engine.recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    assert initial.variant_resolution.clarification is not None
    pickled = next(
        option
        for option in initial.variant_resolution.clarification.options
        if option.group_ids
        and any(
            group.member_offer_ids == ("2202",)
            for group in initial.variant_resolution.groups
            if group.group_id in option.group_ids
        )
    )
    recommendation = engine.recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=pickled.group_ids,
        ),
    )
    assert recommendation.recommended is not None
    assert recommendation.recommended.offer_id == "2202"
    assert "typed_user_variant_decision_applied" in (
        recommendation.variant_resolution.reason_codes
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-typed-fallback-v0310",
        fixture_id="typed-fallback-v0310",
        line_id="line-typed-fallback-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )
    payload = trace.to_dict()
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["completionStage"] = "terminal_unresolved"
    payload["unresolvedReason"] = "no_suitable_product"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "completion_outcome_invalid" in raised.value.issue_codes


def test_non_milk_cross_group_substitution_cannot_be_forged() -> None:
    offers = CUCUMBER_FIXTURE.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(CUCUMBER_FIXTURE)
    ).analyze(
        original_query=CUCUMBER_FIXTURE.original_query,
        candidates=CUCUMBER_FIXTURE.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    engine = SingleItemRecommendationEngine()
    initial = engine.recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    assert initial.variant_resolution.clarification is not None
    fresh = next(
        option
        for option in initial.variant_resolution.clarification.options
        if option.group_ids
        and any(
            group.member_offer_ids == ("2201",)
            for group in initial.variant_resolution.groups
            if group.group_id in option.group_ids
        )
    )
    recommendation = engine.recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=fresh.group_ids,
        ),
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-forged-cucumber-substitution-v0310",
        fixture_id="forged-cucumber-substitution-v0310",
        line_id="line-forged-cucumber-substitution-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )
    payload = trace.to_dict()
    candidate = next(
        item for item in trace.candidates if item.offer_id == "2202"
    )
    provider_match = next(
        item
        for item in trace.provider_decision.matches
        if item.offer_id == "2202"
    )
    assert candidate.normalized_quantity is not None
    forged_entry = RankingKeyTrace(
        offer_id="2202",
        comparable_rank=(
            0
            if trace.quantity_context.candidate_is_comparable(candidate)
            else 1
        ),
        unit_price_missing_rank=0,
        unit_price_rub=(
            candidate.package_price_rub
            / candidate.normalized_quantity
        ),
        package_price_rub=candidate.package_price_rub,
        semantic_score=provider_match.semantic_score,
    )
    payload["semanticEligibleOfferIds"] = ["2201", "2202"]
    payload["substitutionEligibleOfferIds"] = ["2202"]
    payload["rejectedCandidates"] = [
        item
        for item in payload["rejectedCandidates"]
        if item["offerId"] != "2202"
    ]
    payload["rankingPools"].append(
        {
            "stage": RankingStage.SUBSTITUTION.value,
            "entries": [forged_entry.to_dict()],
        }
    )

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "substitution_policy_invalid" in raised.value.issue_codes


@pytest.mark.parametrize("invalid_rank", (True, False, 0.0, 1.0))
def test_rank_markers_require_real_integers(invalid_rank: object) -> None:
    payload = _valid_trace_payload()
    payload["rankingPools"][0]["entries"][0][
        "comparableRank"
    ] = invalid_rank

    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "ranking_key_invalid" in raised.value.issue_codes


def test_query_hash_is_not_coerced_from_json_number() -> None:
    payload = _valid_trace_payload()
    payload["queryHash"] = int("1" * 64)

    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "query_hash_invalid" in raised.value.issue_codes


def test_long_canonical_decimal_round_trips_without_context_rounding() -> None:
    payload = _valid_trace_payload()
    candidate = payload["candidates"][-1]
    exact_value = "123456789012345678901234567890"
    candidate.update(
        {
            "quantityStatus": "exact",
            "normalizedQuantity": "1",
            "normalizedUnit": "liter",
            "packagePriceRub": exact_value,
            "computedUnitPriceRub": exact_value,
            "computedUnitBasis": "liter",
        }
    )
    payload["quantityContext"] = {
        "kind": "inferred_typical_pack",
        "referenceQuantity": "0.965",
        "referenceUnit": "liter",
        "comparableMinimum": "0.72375",
        "comparableMaximum": "1.20625",
        "comparableUnit": "liter",
    }

    trace = SemanticDecisionTrace.from_dict(payload)

    assert trace.to_dict()["candidates"][-1]["packagePriceRub"] == exact_value


def test_validation_is_independent_of_ambient_decimal_precision() -> None:
    payload = _valid_trace_payload()
    original_precision = getcontext().prec
    try:
        canonical_results = []
        for precision in (10, 28, 50):
            getcontext().prec = precision
            canonical_results.append(
                SemanticDecisionTrace.from_dict(payload).to_dict()
            )
    finally:
        getcontext().prec = original_precision

    assert canonical_results[0] == canonical_results[1] == canonical_results[2]


@pytest.mark.parametrize(
    "completion_stage",
    (
        "catalog_normalized",
        "matcher_validated",
        "variant_resolved",
        "failed",
    ),
)
def test_only_terminal_persisted_completion_stages_are_accepted(
    completion_stage: str,
) -> None:
    payload = _valid_trace_payload()
    payload["completionStage"] = completion_stage
    payload["rankingPools"] = []
    payload["winnerOfferId"] = None
    payload["unresolvedReason"] = "no_suitable_product"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "completion_stage_invalid" in raised.value.issue_codes
    assert not _schema_accepts(payload)


@pytest.mark.parametrize(
    "mutate",
    (
        lambda payload: payload["candidates"][0].update(
            {"computedUnitPriceRub": "85.91"}
        ),
        lambda payload: payload["candidates"][0].update(
            {"computedUnitBasis": "kilogram"}
        ),
        lambda payload: payload["candidates"][0].update(
            {"quantityStatus": "unknown"}
        ),
        lambda payload: payload["candidates"][0].update(
            {"normalizedQuantity": None}
        ),
        lambda payload: payload["candidates"][0].update(
            {"normalizedUnit": None}
        ),
        lambda payload: payload["candidates"][0].update(
            {
                "quantityStatus": "unknown",
                "normalizedQuantity": None,
                "normalizedUnit": None,
                "computedUnitPriceRub": "85.9",
                "computedUnitBasis": "liter",
            }
        ),
    ),
    ids=(
        "tampered_computed_unit_price",
        "computed_basis_differs_from_normalized_unit",
        "unknown_quantity_retains_computed_price",
        "missing_quantity_retains_computed_price",
        "missing_unit_retains_computed_price",
        "unknown_quantity_retains_derived_fields",
    ),
)
def test_candidate_unit_price_and_quantity_state_are_consistent(
    mutate: Mutation,
) -> None:
    payload = _valid_trace_payload()
    mutate(payload)

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "candidate_unit_price_invalid" in raised.value.issue_codes


@pytest.mark.parametrize(
    "field",
    (
        "matcherContract",
        "variantPolicy",
        "recommendationCalculation",
    ),
)
def test_unknown_policy_versions_fail_closed(field: str) -> None:
    payload = _valid_trace_payload()
    payload["policyVersions"][field] = "unknown-policy-v999"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "policy_version_unsupported" in raised.value.issue_codes
    assert not _schema_accepts(payload)


@pytest.mark.parametrize(
    "timestamp",
    (
        "2026-07-25",
        "2026-07-25T00:00:00",
        "2026-07-25T00:00:00+00:00",
        "2026-07-25T03:00:00+03:00",
        "2026-07-25 00:00:00Z",
        "2026-07-25T00:00:00 UTC",
    ),
)
def test_persisted_catalog_timestamp_is_canonical_utc_rfc3339(
    timestamp: str,
) -> None:
    payload = _valid_trace_payload()
    payload["catalogFetchedAt"] = timestamp

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "catalog_timestamp_invalid" in raised.value.issue_codes
    assert not _schema_accepts(payload)


@pytest.mark.parametrize(
    "timestamp",
    (
        "2026-02-30T00:00:00Z",
        "2026-13-01T00:00:00Z",
        "2026-07-25T25:00:00Z",
    ),
)
def test_calendar_invalid_timestamp_fails_runtime_domain_validation(
    timestamp: str,
) -> None:
    payload = _valid_trace_payload()
    payload["catalogFetchedAt"] = timestamp

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "catalog_timestamp_invalid" in raised.value.issue_codes


def _milk_build_parts():
    offers = MILK_FIXTURE.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(MILK_FIXTURE)
    ).analyze(
        original_query=MILK_FIXTURE.original_query,
        candidates=MILK_FIXTURE.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    return offers, matcher_run, recommendation


def _build_fixture_trace(
    fixture: SyntheticVariantFixture,
) -> SemanticDecisionTrace:
    offers = fixture.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(fixture)
    ).analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
    )
    return build_semantic_decision_trace(
        trace_id=f"trace-{fixture.key}-v0310",
        fixture_id=f"fixture-{fixture.key}-v0310",
        line_id=f"line-{fixture.key}-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )


def _fallback_fixture(
    *,
    key: str,
    volume: str,
    classification: CandidateClassification,
) -> SyntheticVariantFixture:
    return SyntheticVariantFixture(
        key=key,
        original_query="молоко 2,5%",
        product_type="молоко",
        explicit_attributes=("жирность 2,5%",),
        items=(
            SyntheticVariantItem(
                offer_id=f"{key}-offer",
                name="Молоко пастеризованное 2,5% БЗМЖ",
                volume=volume,
                price="70",
                classification=classification,
                semantic_score=90,
                matched_attributes=("молоко", "жирность 2,5%"),
            ),
        ),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Пастеризованное молоко",
                    "memberOfferIds": [f"{key}-offer"],
                    "differences": [],
                },
            ],
            "selectedOfferId": f"{key}-offer",
            "status": "resolved",
            "confidence": 0.9,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )


def test_explicit_required_szmzh_trace_preserves_typed_authorization() -> None:
    fixture = SyntheticVariantFixture(
        key="explicit-required-szmzh-trace",
        original_query="только молоко 2,5% СЗМЖ",
        product_type="молоко",
        explicit_attributes=("жирность 2,5%", "СЗМЖ"),
        items=(
            SyntheticVariantItem(
                offer_id="explicit-required-szmzh",
                name=(
                    "Молоко пастеризованное 2,5% с частичной заменой "
                    "молочного жира растительным жиром 1 л"
                ),
                volume="1 л",
                price="50",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=99,
                matched_attributes=("молоко", "жирность 2,5%"),
            ),
        ),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Synthetic material milk group",
                    "memberOfferIds": ["explicit-required-szmzh"],
                    "differences": [],
                },
            ],
            "selectedOfferId": "explicit-required-szmzh",
            "status": "resolved",
            "confidence": 0.99,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )

    trace = _build_fixture_trace(fixture)

    assert trace.winner_offer_id == "explicit-required-szmzh"
    assert trace.decision_context.effective_szmzh_state.value == "required"
    assert trace.decision_context.szmzh_state_source.value == "query"


@pytest.mark.parametrize(
    ("fixture", "expected_stage"),
    (
        (
            _fallback_fixture(
                key="quantity-fallback",
                volume="упаковка",
                classification=CandidateClassification.EXACT_MATCH,
            ),
            "quantity_fallback",
        ),
        (
            _fallback_fixture(
                key="package-fallback",
                volume="1 л",
                classification=(
                    CandidateClassification.ACCEPTABLE_SUBSTITUTE
                ),
            ),
            "package_fallback",
        ),
    ),
)
def test_valid_fallback_trace_round_trips_and_replays(
    fixture: SyntheticVariantFixture,
    expected_stage: str,
) -> None:
    trace = _build_fixture_trace(fixture)
    payload = trace.to_dict()

    restored = SemanticDecisionTrace.from_dict(payload)
    replay = replay_semantic_decision_trace(restored)

    assert payload["completionStage"] == "ranked"
    assert payload["rankingPools"][0]["stage"] == expected_stage
    assert replay.winner_offer_id == f"{fixture.key}-offer"


def test_valid_awaiting_clarification_trace_round_trips() -> None:
    trace = _build_fixture_trace(COFFEE_FIXTURE)
    payload = trace.to_dict()

    restored = SemanticDecisionTrace.from_dict(payload)
    replay = replay_semantic_decision_trace(restored)

    assert payload["completionStage"] == "awaiting_clarification"
    assert payload["variantStatus"] == "clarification_required"
    assert payload["unresolvedReason"] == "clarification_required"
    assert replay.winner_offer_id is None


@pytest.mark.parametrize(
    ("field", "different_value"),
    (
        ("source", "different_source"),
        ("store_id", "different_store"),
        ("retailer_slug", "different_retailer"),
        ("query", "different_query"),
        ("fetched_at", "2026-07-25T00:00:01Z"),
    ),
)
def test_trace_builder_requires_one_coherent_catalog_source_context(
    field: str,
    different_value: str,
) -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    inconsistent = (
        offers[0],
        replace(offers[1], **{field: different_value}),
        *offers[2:],
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-context-boundary-v0310",
            fixture_id="context-boundary-v0310",
            line_id="line-context-boundary-v0310",
            normalized_products=inconsistent,
            matcher_run=matcher_run,
            recommendation=recommendation,
            catalog_request_count=1,
        )

    assert "catalog_context_invalid" in raised.value.issue_codes


def test_trace_builder_binds_matcher_intent_to_catalog_query() -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    mismatched_matcher = replace(
        matcher_run,
        shopping_intent=replace(
            matcher_run.shopping_intent,
            original_query="кофе",
        ),
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-matcher-context-v0310",
            fixture_id="matcher-context-v0310",
            line_id="line-matcher-context-v0310",
            normalized_products=offers,
            matcher_run=mismatched_matcher,
            recommendation=recommendation,
            catalog_request_count=1,
        )

    assert "catalog_context_invalid" in raised.value.issue_codes


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("original_query", "кофе"),
        ("retailer_slug", "different-retailer"),
        ("candidate_count", 999),
    ),
)
def test_trace_builder_binds_optimization_scope_to_catalog_context(
    field: str,
    value: object,
) -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    mismatched_recommendation = replace(
        recommendation,
        optimization_scope=replace(
            recommendation.optimization_scope,
            **{field: value},
        ),
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-optimization-context-v0310",
            fixture_id="optimization-context-v0310",
            line_id="line-optimization-context-v0310",
            normalized_products=offers,
            matcher_run=matcher_run,
            recommendation=mismatched_recommendation,
            catalog_request_count=1,
        )

    assert "catalog_context_invalid" in raised.value.issue_codes


def test_trace_builder_rejects_missing_variant_assignment_safely() -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    assert recommendation.variant_resolution is not None
    malformed = replace(
        recommendation,
        variant_resolution=replace(
            recommendation.variant_resolution,
            candidate_assignments=(
                recommendation.variant_resolution.candidate_assignments[1:]
            ),
        ),
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-missing-assignment-v0310",
            fixture_id="missing-assignment-v0310",
            line_id="line-missing-assignment-v0310",
            normalized_products=offers,
            matcher_run=matcher_run,
            recommendation=malformed,
            catalog_request_count=1,
        )

    assert "offer_bijection_invalid" in raised.value.issue_codes


def test_trace_builder_rejects_missing_evaluated_candidate_safely() -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    malformed = replace(
        recommendation,
        evaluated_candidates=recommendation.evaluated_candidates[1:],
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-missing-evaluated-v0310",
            fixture_id="missing-evaluated-v0310",
            line_id="line-missing-evaluated-v0310",
            normalized_products=offers,
            matcher_run=matcher_run,
            recommendation=malformed,
            catalog_request_count=1,
        )

    assert "offer_bijection_invalid" in raised.value.issue_codes


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("store_id", "different-store"),
        ("retailer_slug", "different-retailer"),
        ("catalog_fetched_at", "2020-01-01T00:00:00Z"),
        ("sku", "different-sku"),
        ("name", "Подменённое название"),
        ("package_price_rub", 1),
        ("available", False),
        ("source_index", 999),
        ("volume_raw", "999 мл"),
        ("volume_from_name_raw", "999 мл"),
        ("quantity_status", QuantityStatus.UNKNOWN),
        ("quantity_conflict", True),
        ("classification", CandidateClassification.IRRELEVANT),
        ("semantic_score", Decimal("1")),
        ("confidence", Decimal("0.01")),
        ("normalized_unit_price_rub", Decimal("1")),
        ("unit_price_exact_rub", Decimal("1")),
    ),
)
def test_trace_builder_binds_evaluated_candidates_to_catalog_source(
    field: str,
    value: object,
) -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    malformed = replace(
        recommendation,
        evaluated_candidates=tuple(
            replace(candidate, **{field: value})
            for candidate in recommendation.evaluated_candidates
        ),
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-evaluated-context-v0310",
            fixture_id="evaluated-context-v0310",
            line_id="line-evaluated-context-v0310",
            normalized_products=offers,
            matcher_run=matcher_run,
            recommendation=malformed,
            catalog_request_count=1,
        )

    assert "catalog_context_invalid" in raised.value.issue_codes


def test_trace_builder_rejects_unknown_recommended_offer_safely() -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    assert recommendation.recommended is not None
    malformed = replace(
        recommendation,
        recommended=replace(
            recommendation.recommended,
            offer_id="unknown-offer",
        ),
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-unknown-winner-v0310",
            fixture_id="unknown-winner-v0310",
            line_id="line-unknown-winner-v0310",
            normalized_products=offers,
            matcher_run=matcher_run,
            recommendation=malformed,
            catalog_request_count=1,
        )

    assert "ranking_winner_invalid" in raised.value.issue_codes


def test_trace_builder_canonicalizes_equivalent_offset_timestamp() -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    offset_offers = tuple(
        replace(offer, fetched_at="2026-07-25T03:00:00+03:00")
        for offer in offers
    )

    trace = build_semantic_decision_trace(
        trace_id="trace-canonical-time-v0310",
        fixture_id="canonical-time-v0310",
        line_id="line-canonical-time-v0310",
        normalized_products=offset_offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert trace.catalog_fetched_at == "2026-07-25T00:00:00Z"


def _fixture_run(
    fixture: SyntheticVariantFixture,
    *,
    user_decision: UserVariantDecision | None = None,
    policy: OptimizationPolicy | None = None,
):
    offers = fixture.normalized_offers()
    matcher_run = NeuralCandidateMatcher(
        SyntheticSemanticDecisionProvider(fixture)
    ).analyze(
        original_query=fixture.original_query,
        candidates=fixture.matcher_candidates(),
    )
    matcher_run = replace(matcher_run, duration_ms=0)
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        user_decision=user_decision,
        policy=policy,
    )
    return offers, matcher_run, recommendation


def _material_milk_fixture(
    *,
    key: str,
    original_query: str = "молоко 2,5%",
) -> SyntheticVariantFixture:
    return SyntheticVariantFixture(
        key=key,
        original_query=original_query,
        product_type="молоко",
        explicit_attributes=("жирность 2,5%",),
        items=(
            SyntheticVariantItem(
                offer_id=f"{key}-offer",
                name=(
                    "Молоко пастеризованное 2,5% с заменителем "
                    "молочного жира 1 л"
                ),
                volume="1 л",
                price="50",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("молоко", "жирность 2,5%"),
            ),
        ),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Synthetic milk group",
                    "memberOfferIds": [f"{key}-offer"],
                    "differences": [],
                }
            ],
            "selectedOfferId": f"{key}-offer",
            "status": "resolved",
            "confidence": 0.95,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )


def test_only_uht_generic_milk_uses_effective_fallback_classification() -> None:
    fixture = SyntheticVariantFixture(
        key="only-uht-effective-classification",
        original_query="молоко 2,5%",
        product_type="молоко",
        explicit_attributes=("жирность 2,5%",),
        items=(
            SyntheticVariantItem(
                offer_id="only-uht",
                name="Молоко ультрапастеризованное 2,5% БЗМЖ 1 л",
                volume="1 л",
                price="70",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("молоко", "жирность 2,5%"),
            ),
        ),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Synthetic UHT group",
                    "memberOfferIds": ["only-uht"],
                    "differences": [],
                }
            ],
            "selectedOfferId": "only-uht",
            "status": "resolved",
            "confidence": 0.95,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    offers, matcher_run, recommendation = _fixture_run(fixture)

    assert recommendation.recommended is not None
    assert (
        recommendation.evaluated_candidates[0].classification.value
        == "acceptable_substitute"
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-only-uht-v0310",
        fixture_id="only-uht-v0310",
        line_id="line-only-uht-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert trace.winner_offer_id == "only-uht"
    assert trace.primary_eligible_offer_ids == ()
    assert trace.ranking_pools[0].stage.value == "package_fallback"


def test_generic_milk_cannot_graft_typed_group_selection() -> None:
    offers, matcher_run, generic = _milk_build_parts()
    assert generic.variant_resolution is not None
    alternative_group = next(
        group
        for group in generic.variant_resolution.groups
        if group.group_id != generic.variant_resolution.selected_group_id
        and any(
            assignment.group_id == group.group_id
            and assignment.classification
            in {
                CandidateClassification.EXACT_MATCH,
                CandidateClassification.ACCEPTABLE_SUBSTITUTE,
            }
            for assignment in generic.variant_resolution.candidate_assignments
        )
    )
    typed = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=(alternative_group.group_id,),
        ),
    )
    generic_trace = build_semantic_decision_trace(
        trace_id="trace-generic-milk-binding-v0310",
        fixture_id="generic-milk-binding-v0310",
        line_id="line-generic-milk-binding-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=generic,
        catalog_request_count=1,
    )
    typed_trace = build_semantic_decision_trace(
        trace_id="trace-typed-milk-binding-v0310",
        fixture_id="typed-milk-binding-v0310",
        line_id="line-typed-milk-binding-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=typed,
        catalog_request_count=1,
    )
    payload = generic_trace.to_dict()
    typed_payload = typed_trace.to_dict()
    for field in (
        "variantGroups",
        "variantStatus",
        "selectedGroupId",
        "variantReasonCodes",
        "semanticEligibleOfferIds",
        "primaryEligibleOfferIds",
        "substitutionEligibleOfferIds",
        "rejectedCandidates",
        "rankingPools",
        "winnerOfferId",
        "unresolvedReason",
        "completionStage",
    ):
        payload[field] = typed_payload[field]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_status_invalid" in raised.value.issue_codes


def test_typed_cucumber_group_is_bound_to_decision_context() -> None:
    offers, matcher_run, initial = _fixture_run(CUCUMBER_FIXTURE)
    assert initial.variant_resolution is not None
    fresh_group = next(
        group
        for group in initial.variant_resolution.groups
        if group.member_offer_ids == ("2201",)
    )
    pickled_group = next(
        group
        for group in initial.variant_resolution.groups
        if group.member_offer_ids == ("2202",)
    )
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=(fresh_group.group_id,),
        ),
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-cucumber-decision-binding-v0310",
        fixture_id="cucumber-decision-binding-v0310",
        line_id="line-cucumber-decision-binding-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )
    payload = trace.to_dict()
    payload["decisionContext"]["allowedGroupIds"] = [
        pickled_group.group_id
    ]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_status_invalid" in raised.value.issue_codes


def test_custom_material_policy_is_explicitly_bound_in_trace() -> None:
    fixture = _material_milk_fixture(key="custom-material-policy")
    offers, matcher_run, recommendation = _fixture_run(
        fixture,
        policy=OptimizationPolicy(allow_material_substitutions=True),
    )

    trace = build_semantic_decision_trace(
        trace_id="trace-custom-material-policy-v0310",
        fixture_id="custom-material-policy-v0310",
        line_id="line-custom-material-policy-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert trace.winner_offer_id == "custom-material-policy-offer"
    assert trace.decision_context.allow_material_substitutions is True


def test_typed_szmzh_answer_is_bound_without_reason_prose() -> None:
    fixture = _material_milk_fixture(
        key="typed-required-szmzh",
        original_query="молоко 2,5%, можно ли СЗМЖ?",
    )
    offers, matcher_run, recommendation = _fixture_run(
        fixture,
        user_decision=UserVariantDecision(
            szmzh_state="required",
        ),
    )

    trace = build_semantic_decision_trace(
        trace_id="trace-typed-required-szmzh-v0310",
        fixture_id="typed-required-szmzh-v0310",
        line_id="line-typed-required-szmzh-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )

    assert trace.winner_offer_id == "typed-required-szmzh-offer"
    assert trace.decision_context.szmzh_state_source.value == "user_action"
    assert trace.decision_context.effective_szmzh_state.value == "required"


def test_typed_szmzh_answer_cannot_mix_allowed_variant_groups() -> None:
    fixture = _material_milk_fixture(
        key="typed-required-szmzh-mixed-answer",
        original_query="молоко 2,5%, можно ли СЗМЖ?",
    )
    offers, matcher_run, recommendation = _fixture_run(
        fixture,
        user_decision=UserVariantDecision(
            szmzh_state="required",
        ),
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-typed-required-szmzh-mixed-v0310",
        fixture_id="typed-required-szmzh-mixed-v0310",
        line_id="line-typed-required-szmzh-mixed-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )
    assert trace.selected_group_id is not None
    payload = trace.to_dict()
    payload["decisionContext"]["allowedGroupIds"] = [
        trace.selected_group_id
    ]

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert raised.value.issue_codes == ("decision_context_invalid",)


def test_app_owned_group_id_cannot_flip_equal_priority_milk_winner() -> None:
    fixture = SyntheticVariantFixture(
        key="milk-group-id-tie-break",
        original_query="молоко безлактозное",
        product_type="молоко",
        explicit_attributes=("безлактозное",),
        items=(
            SyntheticVariantItem(
                offer_id="milk-a",
                name="Молоко безлактозное 2,5% 1 л",
                volume="1 л",
                price="100",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("молоко", "безлактозное"),
            ),
            SyntheticVariantItem(
                offer_id="milk-b",
                name=(
                    "Молоко безлактозное витаминизированное "
                    "2,5% 1 л"
                ),
                volume="1 л",
                price="90",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=94,
                matched_attributes=("молоко", "безлактозное"),
            ),
        ),
        variant_proposal={
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Synthetic lactose-free milk",
                    "memberOfferIds": ["milk-a"],
                    "differences": [],
                },
                {
                    "label": "Synthetic vitamin milk",
                    "memberOfferIds": ["milk-b"],
                    "differences": [],
                },
            ],
            "selectedOfferId": "milk-a",
            "status": "resolved",
            "confidence": 0.95,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    offers, matcher_run, recommendation = _fixture_run(fixture)
    trace = build_semantic_decision_trace(
        trace_id="trace-milk-group-id-tie-break-v0310",
        fixture_id="milk-group-id-tie-break-v0310",
        line_id="line-milk-group-id-tie-break-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )
    assert trace.winner_offer_id == "milk-b"
    payload = trace.to_dict()
    for group in payload["variantGroups"]:
        group["groupId"] = (
            "variant-0000"
            if group["memberOfferIds"] == ["milk-a"]
            else "variant-zzzz"
        )
    payload["selectedGroupId"] = "variant-0000"
    payload["semanticEligibleOfferIds"] = ["milk-a"]
    payload["primaryEligibleOfferIds"] = ["milk-a"]
    payload["substitutionEligibleOfferIds"] = []
    payload["rejectedCandidates"] = [
        {
            "offerId": "milk-b",
            "reasonCodes": ["variant_group_not_selected"],
        }
    ]
    payload["rankingPools"] = [
        {
            "stage": "primary",
            "entries": [
                {
                    "offerId": "milk-a",
                    "comparableRank": 0,
                    "unitPriceMissingRank": 0,
                    "unitPriceRub": "100",
                    "packagePriceRub": "100",
                    "semanticScore": "95",
                }
            ],
        }
    ]
    payload["winnerOfferId"] = "milk-a"

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "variant_group_consistency_invalid" in raised.value.issue_codes


def test_trace_builder_rejects_unrepresented_policy_configuration() -> None:
    offers, matcher_run, recommendation = _milk_build_parts()
    unsupported = replace(
        recommendation,
        policy=replace(recommendation.policy, maximum_alternatives=0),
    )

    with pytest.raises(TraceValidationError) as raised:
        build_semantic_decision_trace(
            trace_id="trace-unsupported-policy-v0310",
            fixture_id="unsupported-policy-v0310",
            line_id="line-unsupported-policy-v0310",
            normalized_products=offers,
            matcher_run=matcher_run,
            recommendation=unsupported,
            catalog_request_count=1,
        )

    assert raised.value.issue_codes == (
        "policy_configuration_unsupported",
    )


def test_decision_context_schema_matches_runtime_bounds() -> None:
    payload = _valid_trace_payload()
    assert _schema_accepts(payload)

    payload["decisionContext"]["milkIntent"]["fatPercent"] = "101"
    assert not _schema_accepts(payload)
    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)
    assert "decision_context_invalid" in raised.value.issue_codes


def test_scoped_fish_choice_requires_typed_choose_best_context() -> None:
    fixture = SyntheticVariantFixture(
        key="trace-scoped-fish-context",
        original_query="рыба охлаждённая",
        product_type="рыба",
        explicit_attributes=("охлаждённая",),
        items=(
            SyntheticVariantItem(
                offer_id="fish-chilled",
                name="Рыба охлаждённая филе 400 г",
                volume="400 г",
                price="90",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=95,
                matched_attributes=("рыба", "филе"),
            ),
            SyntheticVariantItem(
                offer_id="fish-frozen",
                name="Рыба замороженная филе 400 г",
                volume="400 г",
                price="70",
                classification=CandidateClassification.EXACT_MATCH,
                semantic_score=94,
                matched_attributes=("рыба", "филе"),
            ),
        ),
        variant_proposal={
            "productFamily": "рыба",
            "groups": [
                {
                    "label": "Synthetic chilled fillet",
                    "memberOfferIds": ["fish-chilled"],
                    "differences": [],
                },
                {
                    "label": "Synthetic frozen fillet",
                    "memberOfferIds": ["fish-frozen"],
                    "differences": [],
                },
            ],
            "selectedOfferId": "fish-chilled",
            "status": "resolved",
            "confidence": 0.9,
            "reasonCodes": ["synthetic_resolved"],
            "clarification": None,
        },
    )
    offers, matcher_run, initial = _fixture_run(fixture)
    assert initial.variant_resolution is not None
    allowed = tuple(
        group.group_id for group in initial.variant_resolution.groups
    )
    recommendation = SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_run_payload(matcher_run),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        user_decision=UserVariantDecision(
            allowed_group_ids=allowed,
            choose_best=True,
        ),
    )
    trace = build_semantic_decision_trace(
        trace_id="trace-scoped-fish-context-v0310",
        fixture_id="scoped-fish-context-v0310",
        line_id="line-scoped-fish-context-v0310",
        normalized_products=offers,
        matcher_run=matcher_run,
        recommendation=recommendation,
        catalog_request_count=1,
    )
    payload = trace.to_dict()
    payload["decisionContext"]["allowedGroupIds"] = []
    payload["decisionContext"]["chooseBest"] = False

    with pytest.raises(TraceValidationError) as raised:
        SemanticDecisionTrace.from_dict(payload)

    assert "decision_context_invalid" in raised.value.issue_codes
