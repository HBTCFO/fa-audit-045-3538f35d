from __future__ import annotations

import copy
import json
from decimal import Decimal
from typing import Any, Mapping

import pytest

from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.catalog_context import CatalogContextBuilder
from kuper_browser_catalog.matcher_errors import MatcherValidationError
from kuper_browser_catalog.matcher_models import (
    MatcherCandidate,
    ShoppingIntent,
    SubstitutionPolicy,
)
from kuper_browser_catalog.models import NormalizedUnit
from kuper_browser_catalog.matcher_schemas import combined_matcher_schema


QUERY = "молоко 2,5%"
FORBIDDEN_PROVIDER_FIELDS = {
    "price",
    "currentPriceRub",
    "originalPriceRub",
    "discount",
    "discountAmountRub",
    "discountPercent",
    "available",
    "url",
    "productUrl",
    "candidateWebUrl",
    "sourcePermalink",
    "image",
    "firstImage",
    "store",
    "storeId",
    "retailerName",
    "retailerSlug",
    "sourceIndex",
    "position",
    "sku",
}


class CapturingFakeProvider:
    name = "offline_fake"
    version = "test-v1"

    def __init__(self, response: Mapping[str, Any]) -> None:
        self.response = response
        self.call_count = 0
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        self.call_count += 1
        self.calls.append((prompt, copy.deepcopy(dict(output_schema))))
        return json.dumps(
            self.response,
            ensure_ascii=False,
            separators=(",", ":"),
        )


def _candidate(offer_id: str, name: str) -> MatcherCandidate:
    return MatcherCandidate(
        offer_id=offer_id,
        name=name,
        volume_raw="1 л",
        volume_from_name_raw="1 л",
        brand_candidate=None,
        candidate_signals=CandidateSignalExtractor().extract(name),
        normalized_quantity=Decimal("1"),
        normalized_unit=NormalizedUnit.LITER,
    )


def _candidates() -> tuple[MatcherCandidate, ...]:
    return (
        _candidate("20", "Молоко пастеризованное 2,5% 1 л"),
        _candidate("10", "Молоко 2,5% 1 л"),
        _candidate("30", "Молоко ультрапастеризованное 2,5% 1 л"),
    )


def _match(offer_id: str) -> dict[str, Any]:
    return {
        "offerId": offer_id,
        "classification": "exact_match",
        "semanticScore": 90,
        "confidence": 0.9,
        "materialDifferences": [],
        "consumerWarnings": [],
        "matchedAttributes": ["молоко", "2,5%"],
        "differingAttributes": [],
        "substitutionChanges": [],
        "shortReason": "Соответствует запросу.",
    }


def _response() -> dict[str, Any]:
    return {
        "shoppingIntent": {
            "originalQuery": QUERY,
            "productType": "молоко",
            "explicitAttributes": ["2,5%"],
            "preferences": [],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.95,
            "clarificationNeeded": False,
            "clarificationQuestion": None,
        },
        # The fake deliberately emits canonical order. The trust boundary must
        # restore the caller's source order after validating the bijection.
        "matches": [_match("10"), _match("20"), _match("30")],
        "variantProposal": {
            "productFamily": "молоко",
            "groups": [
                {
                    "label": "Молоко без указанного способа обработки",
                    "memberOfferIds": ["10"],
                    "differences": [],
                },
                {
                    "label": "Пастеризованное молоко",
                    "memberOfferIds": ["20"],
                    "differences": [],
                },
                {
                    "label": "Ультрапастеризованное молоко",
                    "memberOfferIds": ["30"],
                    "differences": [
                        {
                            "code": "different_processing",
                            "description": "Другой способ обработки",
                            "severity": "notable",
                            "consentRequired": False,
                        }
                    ],
                },
            ],
            "selectedOfferId": "20",
            "status": "resolved",
            "confidence": 0.9,
            "reasonCodes": ["household_default_selected"],
            "clarification": None,
        },
    }


def _untrusted_data(prompt: str) -> dict[str, Any]:
    start_tag = "<UNTRUSTED_MATCHER_DATA>"
    end_tag = "</UNTRUSTED_MATCHER_DATA>"
    start = prompt.index(start_tag) + len(start_tag)
    end = prompt.index(end_tag, start)
    return json.loads(prompt[start:end].strip())


def _all_mapping_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            keys.add(str(key))
            keys.update(_all_mapping_keys(item))
    elif isinstance(value, list):
        for item in value:
            keys.update(_all_mapping_keys(item))
    return keys


def test_forward_and_reverse_inputs_have_byte_identical_provider_contract() -> None:
    candidates = _candidates()
    direct_provider = CapturingFakeProvider(_response())
    reverse_provider = CapturingFakeProvider(_response())

    direct = NeuralCandidateMatcher(direct_provider).analyze(
        original_query=QUERY,
        candidates=candidates,
    )
    reverse = NeuralCandidateMatcher(reverse_provider).analyze(
        original_query=QUERY,
        candidates=tuple(reversed(candidates)),
    )

    assert direct_provider.call_count == 1
    assert reverse_provider.call_count == 1
    direct_prompt, direct_schema = direct_provider.calls[0]
    reverse_prompt, reverse_schema = reverse_provider.calls[0]
    assert direct_prompt == reverse_prompt
    assert json.dumps(
        direct_schema,
        ensure_ascii=False,
        separators=(",", ":"),
    ) == json.dumps(
        reverse_schema,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    assert [
        item["offerId"]
        for item in _untrusted_data(direct_prompt)["candidates"]
    ] == ["10", "20", "30"]

    assert [match.offer_id for match in direct.matches] == [
        "20",
        "10",
        "30",
    ]
    assert [match.offer_id for match in reverse.matches] == [
        "30",
        "10",
        "20",
    ]


def test_combined_analysis_uses_exactly_one_logical_provider_call() -> None:
    provider = CapturingFakeProvider(_response())

    run = NeuralCandidateMatcher(provider).analyze(
        original_query=QUERY,
        candidates=_candidates(),
    )

    assert provider.call_count == 1
    assert len(provider.calls) == 1
    assert run.ai_call_count == 1
    assert run.variant_proposal.selected_offer_id == "20"


def test_standalone_match_call_is_canonical_and_restores_source_order() -> None:
    candidates = _candidates()
    intent = ShoppingIntent(
        original_query=QUERY,
        product_type="молоко",
        explicit_attributes=("2,5%",),
        preferences=(),
        safety_constraints=(),
        requested_quantity=None,
        substitution_policy=SubstitutionPolicy.UNSPECIFIED,
        interpretation_confidence=0.95,
        clarification_needed=False,
        clarification_question=None,
    )
    direct_provider = CapturingFakeProvider(
        {"matches": _response()["matches"]}
    )
    reverse_provider = CapturingFakeProvider(
        {"matches": _response()["matches"]}
    )

    direct = NeuralCandidateMatcher(direct_provider).match(
        intent=intent,
        candidates=candidates,
    )
    reverse = NeuralCandidateMatcher(reverse_provider).match(
        intent=intent,
        candidates=tuple(reversed(candidates)),
    )

    assert direct_provider.calls[0] == reverse_provider.calls[0]
    assert [match.offer_id for match in direct] == ["20", "10", "30"]
    assert [match.offer_id for match in reverse] == ["30", "10", "20"]


def test_provider_data_and_schema_exclude_economic_and_catalog_position_fields() -> None:
    provider = CapturingFakeProvider(_response())

    NeuralCandidateMatcher(provider).analyze(
        original_query=QUERY,
        candidates=_candidates(),
    )

    prompt, schema = provider.calls[0]
    untrusted = _untrusted_data(prompt)
    assert FORBIDDEN_PROVIDER_FIELDS.isdisjoint(
        _all_mapping_keys(untrusted)
    )
    assert FORBIDDEN_PROVIDER_FIELDS.isdisjoint(_all_mapping_keys(schema))
    assert untrusted["catalogContext"] is None
    assert set(untrusted["candidates"][0]) == {
        "offerId",
        "name",
        "volumeRaw",
        "volumeFromNameRaw",
        "brandCandidate",
        "normalizedQuantity",
        "candidateSignals",
    }


def test_nonempty_catalog_context_excludes_retailer_identity() -> None:
    candidates = _candidates()
    direct_context = CatalogContextBuilder().build(
        retailer_name="Не должен попасть в provider payload",
        retailer_slug="private_retailer_slug",
        original_query=QUERY,
        product_type="молоко",
        candidates=candidates,
    )
    reverse_context = CatalogContextBuilder().build(
        retailer_name="Не должен попасть в provider payload",
        retailer_slug="private_retailer_slug",
        original_query=QUERY,
        product_type="молоко",
        candidates=tuple(reversed(candidates)),
    )
    direct_provider = CapturingFakeProvider(_response())
    reverse_provider = CapturingFakeProvider(_response())

    NeuralCandidateMatcher(direct_provider).analyze(
        original_query=QUERY,
        candidates=candidates,
        catalog_context=direct_context,
    )
    NeuralCandidateMatcher(reverse_provider).analyze(
        original_query=QUERY,
        candidates=tuple(reversed(candidates)),
        catalog_context=reverse_context,
    )

    prompt, schema = direct_provider.calls[0]
    assert direct_provider.calls[0] == reverse_provider.calls[0]
    untrusted = _untrusted_data(prompt)
    assert untrusted["catalogContext"] is not None
    assert FORBIDDEN_PROVIDER_FIELDS.isdisjoint(
        _all_mapping_keys(untrusted)
    )
    assert FORBIDDEN_PROVIDER_FIELDS.isdisjoint(_all_mapping_keys(schema))
    assert "Не должен попасть в provider payload" not in prompt
    assert "private_retailer_slug" not in prompt


@pytest.mark.parametrize(
    ("groups", "message_fragment"),
    (
        (
            [
                {
                    "label": "Группа 1",
                    "memberOfferIds": ["10", "20"],
                    "differences": [],
                },
                {
                    "label": "Группа 2",
                    "memberOfferIds": ["20", "30"],
                    "differences": [],
                },
            ],
            "duplicate offerId",
        ),
        (
            [
                {
                    "label": "Неполная группа",
                    "memberOfferIds": ["10", "20"],
                    "differences": [],
                }
            ],
            "omit offerId",
        ),
        (
            [
                {
                    "label": "Неизвестный товар",
                    "memberOfferIds": ["10", "20", "999"],
                    "differences": [],
                }
            ],
            "unknown offerId",
        ),
    ),
)
def test_variant_proposal_requires_exact_offer_id_bijection(
    groups: list[dict[str, Any]],
    message_fragment: str,
) -> None:
    response = _response()
    response["variantProposal"]["groups"] = groups
    provider = CapturingFakeProvider(response)

    with pytest.raises(MatcherValidationError) as exc_info:
        NeuralCandidateMatcher(provider).analyze(
            original_query=QUERY,
            candidates=_candidates(),
        )

    assert message_fragment in str(exc_info.value)
    assert provider.call_count == 1


def test_provider_cannot_return_application_group_identifier() -> None:
    response = _response()
    response["variantProposal"]["groups"][0]["groupId"] = "model-made-id"
    provider = CapturingFakeProvider(response)

    with pytest.raises(MatcherValidationError, match="invalid fields"):
        NeuralCandidateMatcher(provider).analyze(
            original_query=QUERY,
            candidates=_candidates(),
        )

    assert "groupId" not in json.dumps(
        provider.calls[0][1],
        ensure_ascii=False,
        separators=(",", ":"),
    )


@pytest.mark.parametrize(
    ("query", "names"),
    (
        (
            "молоко 2,5%",
            (
                "Молоко пастеризованное 2,5% 1 л",
                "Молоко ультрапастеризованное 2,5% 1 л",
                "Молоко 2,5% 1 л",
            ),
        ),
        (
            "огурцы",
            (
                "Огурцы свежие",
                "Огурцы маринованные",
                "Огурцы солёные",
            ),
        ),
        (
            "кофе",
            (
                "Кофе растворимый",
                "Кофе молотый",
                "Кофе в зёрнах",
                "Кофе в капсулах",
            ),
        ),
        (
            "рыба",
            (
                "Рыба охлаждённая",
                "Рыба замороженная",
                "Рыба копчёная",
                "Рыба солёная",
            ),
        ),
    ),
)
def test_every_variant_fixture_has_canonical_prompt_and_schema(
    query: str,
    names: tuple[str, ...],
) -> None:
    candidates = tuple(
        _candidate(str(index + 1), name)
        for index, name in enumerate(names)
    )
    reverse = tuple(reversed(candidates))

    direct_prompt = NeuralCandidateMatcher.build_combined_prompt(
        original_query=query,
        candidates=candidates,
    )
    reverse_prompt = NeuralCandidateMatcher.build_combined_prompt(
        original_query=query,
        candidates=reverse,
    )
    direct_schema = combined_matcher_schema(
        query,
        tuple(sorted(candidates, key=lambda value: value.offer_id)),
    )
    reverse_schema = combined_matcher_schema(
        query,
        tuple(sorted(reverse, key=lambda value: value.offer_id)),
    )

    assert direct_prompt == reverse_prompt
    assert json.dumps(
        direct_schema,
        ensure_ascii=False,
        separators=(",", ":"),
    ) == json.dumps(
        reverse_schema,
        ensure_ascii=False,
        separators=(",", ":"),
    )
