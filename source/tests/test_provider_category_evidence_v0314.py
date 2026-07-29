from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.matcher_models import CandidateClassification
from kuper_browser_catalog.offline_milk_fixture import (
    RETAILER_NAME,
    RETAILER_SLUG,
    make_offer,
)
from kuper_browser_catalog.product_variant_resolver import _group_id
from kuper_browser_catalog.provider_category_evidence import (
    ProviderCategoryEvidenceError,
    load_provider_category_membership_evidence,
    provider_offer_identity_sha256,
)
from kuper_browser_catalog.provider_category_trace import (
    ProviderCategoryTraceError,
    build_provider_category_decision_trace,
    canonical_provider_category_trace_bytes,
    provider_category_decision_trace_schema,
    replay_provider_category_decision_trace,
)
from kuper_browser_catalog.variant_models import VariantResolutionStatus


ARTIFACT = (
    Path(__file__).resolve().parents[1]
    / "artifacts"
    / "provider-category-membership-v1.json"
)
ARTIFACT_SHA256 = (
    "c7d72a5d707d79765c80e0fe9cc0ebbf"
    "9e467373287102e49a912cdb18740843"
)
IDENTITY_ARTIFACT = (
    Path(__file__).resolve().parents[1]
    / "artifacts"
    / "provider-category-member-identities-v1.json"
)
IDENTITY_ARTIFACT_SHA256 = (
    "d2beb796eb8ec2755a370f04cfed19ec"
    "1ce54c07a2f2615f18086ad406d34afa"
)


def _load():
    raw = ARTIFACT.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == ARTIFACT_SHA256
    return load_provider_category_membership_evidence(
        raw,
        expected_sha256=ARTIFACT_SHA256,
        identity_raw=IDENTITY_ARTIFACT.read_bytes(),
        expected_identity_sha256=IDENTITY_ARTIFACT_SHA256,
    )


def _load_bytes(
    raw: bytes,
    *,
    expected_sha256: str,
    identity_raw: bytes | None = None,
    expected_identity_sha256: str = IDENTITY_ARTIFACT_SHA256,
):
    return load_provider_category_membership_evidence(
        raw,
        expected_sha256=expected_sha256,
        identity_raw=(
            IDENTITY_ARTIFACT.read_bytes()
            if identity_raw is None
            else identity_raw
        ),
        expected_identity_sha256=expected_identity_sha256,
    )


def _offer(
    offer_id: str,
    *,
    name: str,
    price: str,
    volume: str = "500 г",
    sku: str | None = None,
):
    offer = make_offer(
        offer_id,
        query="огурцы",
        name=name,
        price=price,
        volume=volume,
    )
    return replace(offer, sku=sku) if sku is not None else offer


def _matcher_payload(offers) -> dict[str, object]:
    extractor = CandidateSignalExtractor()
    query = offers[0].query
    return {
        "shoppingIntent": {
            "originalQuery": query,
            "productType": "огурцы",
            "explicitAttributes": [],
            "preferences": [],
            "safetyConstraints": [],
            "requestedQuantity": None,
            "substitutionPolicy": "unspecified",
            "interpretationConfidence": 0.98,
            "clarificationNeeded": False,
            "clarificationQuestion": None,
        },
        "matches": [
            {
                "offerId": offer.offer_id,
                "candidateSignals": extractor.extract(
                    offer.name
                ).to_dict(),
                "materialDifferences": [],
                "consumerWarnings": [],
                "classification": (
                    CandidateClassification.EXACT_MATCH.value
                ),
                "semanticScore": 99,
                "confidence": 0.98,
                "matchedAttributes": ["огурцы"],
                "differingAttributes": [],
                "substitutionChanges": [],
                "shortReason": "Synthetic offline fixture.",
            }
            for offer in offers
        ],
    }


def _recommend(offers, *, evidence=None):
    return SingleItemRecommendationEngine().recommend(
        normalized_products=offers,
        matcher_payload=_matcher_payload(offers),
        retailer_name=RETAILER_NAME,
        retailer_slug=RETAILER_SLUG,
        provider_category_evidence=evidence,
    )


def _observed_offers():
    return (
        _offer(
            "1000143746",
            name="Огурцы короткоплодные пупырчатые",
            price="49.50",
            sku="15177219",
        ),
        _offer(
            "1000227406",
            name="Огурцы короткоплодные тепличные 450 г",
            price="95",
            volume="450 г",
            sku="15169413",
        ),
    )


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def test_exact_observation_artifact_loads_with_expected_digest() -> None:
    evidence = _load()

    assert evidence.member_offer_ids == ("1000143746", "1000227406")
    assert evidence.variant_code == "fresh"
    assert evidence.artifact_sha256 == ARTIFACT_SHA256
    assert (
        evidence.identity_artifact_sha256
        == IDENTITY_ARTIFACT_SHA256
    )
    assert tuple(
        item[0] for item in evidence.member_identity_sha256s
    ) == evidence.member_offer_ids


def test_observed_membership_resolves_unknown_titles_as_fresh() -> None:
    offers = _observed_offers()

    result = _recommend(offers, evidence=_load())

    assert result.variant_resolution is not None
    assert (
        result.variant_resolution.status
        == VariantResolutionStatus.RESOLVED
    )
    assert set(result.variant_resolution.selected_offer_ids()) == {
        "1000143746",
        "1000227406",
    }
    assert result.recommended is not None
    assert result.recommended.offer_id == "1000143746"
    evidence_by_id = {
        item.offer_id: item.meaning_evidence
        for item in result.evaluated_candidates
    }
    assert all(evidence_by_id.values())
    assert {
        item.variant_code
        for item in evidence_by_id.values()
        if item is not None
    } == {"fresh"}


def test_same_unknown_titles_remain_unresolved_without_evidence() -> None:
    result = _recommend(_observed_offers())

    assert result.variant_resolution is not None
    assert (
        result.variant_resolution.status
        == VariantResolutionStatus.NO_SUITABLE_GROUP
    )
    assert result.recommended is None


def test_nonmember_is_not_treated_as_negative_or_promoted() -> None:
    nonmember = _offer(
        "1000000000",
        name="Огурцы короткоплодные отборные",
        price="1",
    )
    result = _recommend(
        (*_observed_offers(), nonmember),
        evidence=_load(),
    )

    assert result.recommended is not None
    assert result.recommended.offer_id != nonmember.offer_id
    evaluated = {
        item.offer_id: item for item in result.evaluated_candidates
    }
    assert evaluated[nonmember.offer_id].meaning_evidence is None
    assert not evaluated[nonmember.offer_id].primary_eligible


def test_evidence_does_not_overwrite_prices_or_availability() -> None:
    offers = list(_observed_offers())
    offers[0] = replace(
        offers[0],
        current_price_rub=offers[0].current_price_rub + 1000,
        available=False,
    )

    result = _recommend(tuple(offers), evidence=_load())

    evaluated = {
        item.offer_id: item for item in result.evaluated_candidates
    }
    assert evaluated["1000143746"].package_price_rub == 1049.50
    assert not evaluated["1000143746"].available
    assert result.recommended is not None
    assert result.recommended.offer_id == "1000227406"


@pytest.mark.parametrize(
    "processed_name",
    (
        "Огурцы маринованные 680 г",
        "Огурцы солёные 680 г",
        "Огурцы малосольные 500 г",
        "Огурцы слабосолёные 500 г",
        "Огурцы в рассоле 500 г",
        "Огурцы квашеные 500 г",
        "Огурцы консервированные 500 г",
        "Огурцы бочковые 500 г",
        "Огурцы домашнего засола 500 г",
        "Огурцы-соленья 500 г",
    ),
)
def test_member_processing_conflict_fails_closed(
    processed_name: str,
) -> None:
    offers = list(_observed_offers())
    offers[0] = replace(
        offers[0],
        name=processed_name,
    )

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_evidence_conflict",
    ):
        _recommend(tuple(offers), evidence=_load())


def test_v0312_malosolnye_price_winner_regression_fails_before_ranking() -> None:
    offers = list(_observed_offers())
    offers[0] = replace(
        offers[0],
        name="Огурцы малосольные 500 г",
        current_price_rub=Decimal("1"),
    )

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_evidence_conflict",
    ):
        _recommend(tuple(offers), evidence=_load())


def test_member_benign_rename_fails_identity_binding() -> None:
    offers = list(_observed_offers())
    offers[0] = replace(
        offers[0],
        name="Огурцы короткоплодные отборные",
    )

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_identity_mismatch",
    ):
        _recommend(tuple(offers), evidence=_load())


def test_member_sku_change_fails_identity_binding() -> None:
    offers = list(_observed_offers())
    offers[0] = replace(offers[0], sku="15177219-renamed")

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_identity_mismatch",
    ):
        _recommend(tuple(offers), evidence=_load())


def test_membership_must_exist_in_current_catalog_context() -> None:
    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_context_mismatch",
    ):
        _recommend((_observed_offers()[0],), evidence=_load())


def test_store_context_mismatch_fails_closed() -> None:
    offers = tuple(
        replace(offer, store_id="other-store")
        for offer in _observed_offers()
    )

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_context_mismatch",
    ):
        _recommend(offers, evidence=_load())


def test_query_context_mismatch_fails_closed() -> None:
    offers = tuple(
        replace(offer, query="огурцы свежие")
        for offer in _observed_offers()
    )

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_context_mismatch",
    ):
        _recommend(offers, evidence=_load())


def test_wrong_digest_is_rejected_before_json_is_trusted() -> None:
    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_evidence_digest_mismatch",
    ):
        load_provider_category_membership_evidence(
            ARTIFACT.read_bytes(),
            expected_sha256="0" * 64,
            identity_raw=IDENTITY_ARTIFACT.read_bytes(),
            expected_identity_sha256=IDENTITY_ARTIFACT_SHA256,
        )


@pytest.mark.parametrize(
    "mutator",
    (
        lambda value: value["semanticClaim"].update(value="pickled"),
        lambda value: value.update(negativeEvidenceAllowed=True),
        lambda value: value["categoryDescriptor"].update(
            requestLinkConfirmed=False
        ),
        lambda value: value["externalActivity"].update(
            catalogRequestsInitiatedByTool=1
        ),
        lambda value: value["privacy"].update(cookiesRead=True),
        lambda value: value["responseSummary"].update(currentPage=2),
        lambda value: value["responseSummary"].update(perPage=12),
    ),
)
def test_semantic_and_provenance_mutations_fail_closed(mutator) -> None:
    value = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    mutator(value)
    raw = _canonical(value)
    digest = hashlib.sha256(raw).hexdigest()

    with pytest.raises(ProviderCategoryEvidenceError):
        _load_bytes(
            raw,
            expected_sha256=digest,
        )


def test_duplicate_json_keys_cannot_bypass_pinned_artifact_digest() -> None:
    raw = ARTIFACT.read_bytes().replace(
        b'{"categoryApplicationConfirmed":true,',
        b'{"categoryApplicationConfirmed":true,'
        b'"categoryApplicationConfirmed":true,',
        1,
    )

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_evidence_digest_mismatch",
    ):
        _load_bytes(
            raw,
            expected_sha256=hashlib.sha256(raw).hexdigest(),
        )


def test_identity_artifact_mutation_cannot_use_recomputed_digest() -> None:
    value = json.loads(
        IDENTITY_ARTIFACT.read_text(encoding="utf-8")
    )
    value["members"][0]["identitySha256"] = "0" * 64
    raw = _canonical(value)

    with pytest.raises(
        ProviderCategoryEvidenceError,
        match="provider_category_identity_digest_mismatch",
    ):
        _load_bytes(
            ARTIFACT.read_bytes(),
            expected_sha256=ARTIFACT_SHA256,
            identity_raw=raw,
            expected_identity_sha256=hashlib.sha256(raw).hexdigest(),
        )


def test_candidate_order_does_not_change_semantic_result() -> None:
    offers = _observed_offers()
    direct = _recommend(offers, evidence=_load())
    reverse = _recommend(tuple(reversed(offers)), evidence=_load())

    assert direct.variant_resolution is not None
    assert reverse.variant_resolution is not None
    assert direct.variant_resolution.to_dict() == (
        reverse.variant_resolution.to_dict()
    )


def test_category_decision_trace_replays_semantic_pool() -> None:
    offers = _observed_offers()
    evidence = _load()
    recommendation = _recommend(offers, evidence=evidence)

    trace = build_provider_category_decision_trace(
        normalized_products=offers,
        recommendation=recommendation,
        evidence=evidence,
    )
    replay = replay_provider_category_decision_trace(
        trace,
        evidence=evidence,
    )

    assert replay.status == VariantResolutionStatus.RESOLVED
    assert set(replay.selected_offer_ids) == {
        "1000143746",
        "1000227406",
    }
    assert trace["artifactSha256"] == ARTIFACT_SHA256
    assert (
        trace["identityArtifactSha256"]
        == IDENTITY_ARTIFACT_SHA256
    )
    assert all(
        candidate["offerIdentitySha256"]
        for candidate in trace["candidates"]
    )
    assert trace["negativeEvidenceAllowed"] is False
    assert all(
        candidate["evidenceApplied"]
        for candidate in trace["candidates"]
    )


def test_category_decision_trace_is_price_free() -> None:
    offers = _observed_offers()
    evidence = _load()
    trace = build_provider_category_decision_trace(
        normalized_products=offers,
        recommendation=_recommend(offers, evidence=evidence),
        evidence=evidence,
    )
    encoded = canonical_provider_category_trace_bytes(
        trace,
        evidence=evidence,
    )

    for forbidden in (
        b"price",
        b"availability",
        b"unitPrice",
        b"discount",
    ):
        assert forbidden not in encoded


def test_category_trace_tampering_fails_replay() -> None:
    offers = _observed_offers()
    evidence = _load()
    trace = build_provider_category_decision_trace(
        normalized_products=offers,
        recommendation=_recommend(offers, evidence=evidence),
        evidence=evidence,
    )
    trace["candidates"][0]["evidenceApplied"] = False

    with pytest.raises(
        ProviderCategoryTraceError,
        match="provider_category_trace_candidate_invalid",
    ):
        replay_provider_category_decision_trace(
            trace,
            evidence=evidence,
        )


@pytest.mark.parametrize(
    ("path", "replacement"),
    (
        (("artifactSha256",), "0" * 64),
        (("identityArtifactSha256",), "0" * 64),
        (("catalogCaptureSha256",), "0" * 64),
        (("candidates", 0, "name"), "Огурцы малосольные 500 г"),
        (("candidates", 0, "sku"), "changed-sku"),
        (
            ("candidates", 0, "offerIdentitySha256"),
            "0" * 64,
        ),
        (
            ("evidenceMemberIdentities", 0, "identitySha256"),
            "0" * 64,
        ),
    ),
)
def test_category_trace_identity_tampering_fails_replay(
    path: tuple[object, ...],
    replacement: str,
) -> None:
    offers = _observed_offers()
    evidence = _load()
    trace = build_provider_category_decision_trace(
        normalized_products=offers,
        recommendation=_recommend(offers, evidence=evidence),
        evidence=evidence,
    )
    target: object = trace
    for part in path[:-1]:
        target = target[part]  # type: ignore[index]
    target[path[-1]] = replacement  # type: ignore[index]

    with pytest.raises(ProviderCategoryTraceError):
        replay_provider_category_decision_trace(
            trace,
            evidence=evidence,
        )


def test_coordinated_rename_cannot_reuse_pinned_identity_digest() -> None:
    offers = _observed_offers()
    evidence = _load()
    trace = build_provider_category_decision_trace(
        normalized_products=offers,
        recommendation=_recommend(offers, evidence=evidence),
        evidence=evidence,
    )
    candidate = trace["candidates"][0]
    renamed = "Огурцы короткоплодные отборные 500 г"
    rewritten_identity = provider_offer_identity_sha256(
        offer_id=candidate["offerId"],
        sku=candidate["sku"],
        name=renamed,
    )
    candidate["name"] = renamed
    candidate["offerIdentitySha256"] = rewritten_identity
    trace["evidenceMemberIdentities"][0]["identitySha256"] = (
        rewritten_identity
    )

    with pytest.raises(
        ProviderCategoryTraceError,
        match="provider_category_trace_artifact_binding_invalid",
    ):
        replay_provider_category_decision_trace(
            trace,
            evidence=evidence,
        )


def test_coordinated_arbitrary_membership_rewrite_is_rejected() -> None:
    offers = _observed_offers()
    evidence = _load()
    trace = build_provider_category_decision_trace(
        normalized_products=offers,
        recommendation=_recommend(offers, evidence=evidence),
        evidence=evidence,
    )
    replacements = (
        ("9999999998", "sku-9998", "Огурцы короткоплодные отборные"),
        ("9999999999", "sku-9999", "Огурцы тепличные отборные"),
    )
    rewritten_identities = []
    for candidate, (offer_id, sku, name) in zip(
        trace["candidates"],
        replacements,
        strict=True,
    ):
        identity = provider_offer_identity_sha256(
            offer_id=offer_id,
            sku=sku,
            name=name,
        )
        candidate.update(
            {
                "offerId": offer_id,
                "sku": sku,
                "name": name,
                "offerIdentitySha256": identity,
                "titleVariantCode": "unknown",
                "evidenceApplied": True,
                "effectiveVariantCode": "fresh",
            }
        )
        rewritten_identities.append(
            {
                "offerId": offer_id,
                "identitySha256": identity,
            }
        )
    rewritten_ids = [item[0] for item in replacements]
    rewritten_group_id = _group_id("огурцы", tuple(rewritten_ids))
    trace["evidenceMemberOfferIds"] = rewritten_ids
    trace["evidenceMemberIdentities"] = rewritten_identities
    trace["variantGroups"][0]["groupId"] = rewritten_group_id
    trace["variantGroups"][0]["memberOfferIds"] = rewritten_ids
    trace["selectedGroupId"] = rewritten_group_id
    trace["selectedOfferIds"] = rewritten_ids

    with pytest.raises(
        ProviderCategoryTraceError,
        match="provider_category_trace_artifact_binding_invalid",
    ):
        replay_provider_category_decision_trace(
            trace,
            evidence=evidence,
        )


def test_category_trace_schema_has_closed_bounded_collections() -> None:
    schema = provider_category_decision_trace_schema()

    assert schema["additionalProperties"] is False
    assert schema["properties"]["candidates"]["maxItems"] == 24
    assert (
        schema["properties"]["evidenceMemberOfferIds"]["uniqueItems"]
        is True
    )
    assert (
        schema["properties"]["negativeEvidenceAllowed"]["const"]
        is False
    )
    assert schema["properties"]["identityArtifactSha256"] == {
        "type": "string",
        "pattern": "^[0-9a-f]{64}$",
    }
