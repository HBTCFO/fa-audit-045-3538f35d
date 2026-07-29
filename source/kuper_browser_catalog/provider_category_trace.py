"""Price-free replay trace for provider category semantic evidence."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any, Final

from .matcher_models import CandidateClassification
from .models import NormalizedCatalogOffer
from .product_variant_resolver import _group_id
from .provider_category_evidence import (
    OBSERVED_CATALOG_CAPTURE_SHA256,
    OBSERVED_IDENTITY_ARTIFACT_SHA256,
    OBSERVED_MEMBERSHIP_ARTIFACT_SHA256,
    PROVIDER_CATEGORY_EVIDENCE_SOURCE,
    PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA,
    ProviderCategoryMembershipEvidence,
    provider_offer_identity_sha256,
)
from .recommendation_models import ItemRecommendationResult
from .variant_family_policy import (
    candidate_variant_code,
    provider_category_claim_conflicts,
)
from .variant_models import VariantResolutionStatus


PROVIDER_CATEGORY_TRACE_SCHEMA_VERSION: Final = (
    "foodagent-provider-category-decision-trace-v1.1"
)
PROVIDER_CATEGORY_VARIANT_POLICY_VERSION: Final = (
    "provider-category-meaning-policy-v1.1"
)
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SAFE_CODE = re.compile(r"[a-z][a-z0-9_]{0,95}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_MAX_CANDIDATES: Final = 24
_USABLE_CLASSIFICATIONS: Final = {
    CandidateClassification.EXACT_MATCH.value,
    CandidateClassification.ACCEPTABLE_SUBSTITUTE.value,
}


class ProviderCategoryTraceError(ValueError):
    """Value-free trace validation failure."""

    def __init__(self, code: str) -> None:
        self.code = (
            code
            if _SAFE_CODE.fullmatch(code)
            else "provider_category_trace_invalid"
        )
        super().__init__(self.code)


def _fail(code: str) -> None:
    raise ProviderCategoryTraceError(code)


def _safe_id(value: object) -> str:
    if not isinstance(value, str) or _SAFE_ID.fullmatch(value) is None:
        _fail("provider_category_trace_identifier_invalid")
    return value


def _safe_code(value: object) -> str:
    if not isinstance(value, str) or _SAFE_CODE.fullmatch(value) is None:
        _fail("provider_category_trace_code_invalid")
    return value


def _closed(
    value: object,
    keys: set[str],
) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or set(value) != keys:
        _fail("provider_category_trace_shape_invalid")
    return value


def _sequence(value: object, *, maximum: int) -> Sequence[object]:
    if (
        isinstance(value, (str, bytes, bytearray))
        or not isinstance(value, Sequence)
        or len(value) > maximum
    ):
        _fail("provider_category_trace_shape_invalid")
    return value


@dataclass(frozen=True)
class ProviderCategoryReplayResult:
    status: VariantResolutionStatus
    selected_group_id: str | None
    selected_offer_ids: tuple[str, ...]
    reason_codes: tuple[str, ...]


def _selection(
    groups: Sequence[Mapping[str, object]],
) -> ProviderCategoryReplayResult:
    usable = tuple(
        group for group in groups if group["semanticUsable"] is True
    )
    if not usable:
        has_unresolved_critical = any(
            "critical_variant_meaning_unresolved"
            in group["rejectionCodes"]
            for group in groups
        )
        return ProviderCategoryReplayResult(
            status=VariantResolutionStatus.NO_SUITABLE_GROUP,
            selected_group_id=None,
            selected_offer_ids=(),
            reason_codes=(
                (
                    "critical_variant_meaning_unresolved"
                    if has_unresolved_critical
                    else "no_suitable_semantic_group"
                ),
            ),
        )
    if len(usable) == 1:
        selected = usable[0]
        return ProviderCategoryReplayResult(
            status=VariantResolutionStatus.RESOLVED,
            selected_group_id=str(selected["groupId"]),
            selected_offer_ids=tuple(selected["memberOfferIds"]),
            reason_codes=("single_suitable_group_selected",),
        )
    return ProviderCategoryReplayResult(
        status=VariantResolutionStatus.CLARIFICATION_REQUIRED,
        selected_group_id=None,
        selected_offer_ids=(),
        reason_codes=("multiple_meanings_require_clarification",),
    )


def validate_provider_category_decision_trace(
    value: object,
    *,
    evidence: ProviderCategoryMembershipEvidence,
) -> dict[str, Any]:
    if not isinstance(evidence, ProviderCategoryMembershipEvidence):
        _fail("provider_category_trace_artifact_binding_invalid")
    root = _closed(
        value,
        {
            "schemaVersion",
            "artifactSha256",
            "identityArtifactSha256",
            "catalogCaptureSha256",
            "providerContext",
            "evidenceMemberOfferIds",
            "evidenceMemberIdentities",
            "negativeEvidenceAllowed",
            "candidates",
            "variantGroups",
            "variantStatus",
            "selectedGroupId",
            "selectedOfferIds",
            "variantReasonCodes",
            "policyVersion",
        },
    )
    if (
        root.get("schemaVersion")
        != PROVIDER_CATEGORY_TRACE_SCHEMA_VERSION
        or root.get("artifactSha256")
        != OBSERVED_MEMBERSHIP_ARTIFACT_SHA256
        or root.get("identityArtifactSha256")
        != OBSERVED_IDENTITY_ARTIFACT_SHA256
        or root.get("catalogCaptureSha256")
        != OBSERVED_CATALOG_CAPTURE_SHA256
        or root.get("negativeEvidenceAllowed") is not False
        or root.get("policyVersion")
        != PROVIDER_CATEGORY_VARIANT_POLICY_VERSION
    ):
        _fail("provider_category_trace_contract_invalid")
    context = _closed(
        root.get("providerContext"),
        {
            "provider",
            "retailerSlug",
            "storeId",
            "family",
            "observationCode",
            "semanticDimension",
            "semanticValue",
            "variantCode",
            "categoryPath",
            "categoryPermalink",
            "appOwnedMeaning",
            "evidenceSource",
            "identitySchemaVersion",
        },
    )
    expected_context = {
        "provider": "kuper",
        "retailerSlug": "magnit_express",
        "storeId": "6659",
        "family": "огурцы",
        "observationCode": "cucumber_fresh_category",
        "semanticDimension": "preservationState",
        "semanticValue": "fresh",
        "variantCode": "fresh",
        "categoryPath": (
            "/magnit_express/c/"
            "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
        ),
        "categoryPermalink": (
            "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
        ),
        "appOwnedMeaning": "fresh_vegetables",
        "evidenceSource": PROVIDER_CATEGORY_EVIDENCE_SOURCE.value,
        "identitySchemaVersion": (
            PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA
        ),
    }
    if context != expected_context:
        _fail("provider_category_trace_contract_invalid")

    member_ids = tuple(
        _safe_id(item)
        for item in _sequence(
            root.get("evidenceMemberOfferIds"),
            maximum=_MAX_CANDIDATES,
        )
    )
    if (
        not member_ids
        or member_ids != tuple(sorted(set(member_ids)))
    ):
        _fail("provider_category_trace_membership_invalid")
    raw_member_identities = _sequence(
        root.get("evidenceMemberIdentities"),
        maximum=_MAX_CANDIDATES,
    )
    member_identities: list[dict[str, str]] = []
    for raw_identity in raw_member_identities:
        identity = _closed(
            raw_identity,
            {"offerId", "identitySha256"},
        )
        offer_id = _safe_id(identity.get("offerId"))
        identity_sha256 = identity.get("identitySha256")
        if (
            not isinstance(identity_sha256, str)
            or _SHA256.fullmatch(identity_sha256) is None
        ):
            _fail("provider_category_trace_identity_invalid")
        member_identities.append(
            {
                "offerId": offer_id,
                "identitySha256": identity_sha256,
            }
        )
    if tuple(
        item["offerId"] for item in member_identities
    ) != member_ids:
        _fail("provider_category_trace_identity_invalid")
    member_identity_by_id = {
        item["offerId"]: item["identitySha256"]
        for item in member_identities
    }
    expected_member_identities = [
        {
            "offerId": offer_id,
            "identitySha256": identity_sha256,
        }
        for offer_id, identity_sha256
        in evidence.member_identity_sha256s
    ]
    if (
        root["artifactSha256"] != evidence.artifact_sha256
        or root["identityArtifactSha256"]
        != evidence.identity_artifact_sha256
        or root["catalogCaptureSha256"]
        != evidence.catalog_capture_sha256
        or member_ids != evidence.member_offer_ids
        or member_identities != expected_member_identities
        or context["provider"] != evidence.provider
        or context["retailerSlug"] != evidence.retailer_slug
        or context["storeId"] != evidence.store_id
        or context["family"] != evidence.family
        or context["observationCode"] != evidence.observation_code
        or context["semanticDimension"]
        != evidence.semantic_dimension
        or context["semanticValue"] != evidence.semantic_value
        or context["variantCode"] != evidence.variant_code
        or context["categoryPath"] != evidence.category_path
        or context["categoryPermalink"]
        != evidence.category_permalink
        or context["appOwnedMeaning"] != evidence.app_owned_meaning
    ):
        _fail("provider_category_trace_artifact_binding_invalid")

    raw_candidates = _sequence(
        root.get("candidates"),
        maximum=_MAX_CANDIDATES,
    )
    candidates: list[dict[str, object]] = []
    candidate_ids: list[str] = []
    for raw in raw_candidates:
        candidate = _closed(
            raw,
            {
                "offerId",
                "sku",
                "name",
                "offerIdentitySha256",
                "titleVariantCode",
                "evidenceApplied",
                "effectiveVariantCode",
                "classification",
            },
        )
        offer_id = _safe_id(candidate.get("offerId"))
        sku = _safe_id(candidate.get("sku"))
        name = candidate.get("name")
        offer_identity_sha256 = candidate.get(
            "offerIdentitySha256"
        )
        classification = candidate.get("classification")
        if (
            not isinstance(name, str)
            or not name
            or len(name) > 1000
            or not isinstance(offer_identity_sha256, str)
            or _SHA256.fullmatch(offer_identity_sha256) is None
            or classification
            not in {item.value for item in CandidateClassification}
        ):
            _fail("provider_category_trace_candidate_invalid")
        title_code = candidate_variant_code("огурцы", name)
        applied = offer_id in set(member_ids)
        effective = "fresh" if applied else title_code
        computed_identity = provider_offer_identity_sha256(
            offer_id=offer_id,
            sku=sku,
            name=name,
        )
        if (
            offer_identity_sha256 != computed_identity
            or candidate.get("titleVariantCode") != title_code
            or candidate.get("evidenceApplied") is not applied
            or candidate.get("effectiveVariantCode") != effective
            or (
                applied
                and member_identity_by_id.get(offer_id)
                != computed_identity
            )
            or (
                applied
                and provider_category_claim_conflicts(
                    family="огурцы",
                    name=name,
                    claimed_variant_code="fresh",
                )
            )
        ):
            _fail("provider_category_trace_candidate_invalid")
        candidate_ids.append(offer_id)
        candidates.append(dict(candidate))
    if (
        not candidate_ids
        or candidate_ids != sorted(candidate_ids)
        or len(candidate_ids) != len(set(candidate_ids))
        or not set(member_ids) <= set(candidate_ids)
    ):
        _fail("provider_category_trace_candidate_invalid")

    expected_group_members: dict[str, list[str]] = {}
    classifications: dict[str, str] = {}
    for candidate in candidates:
        code = str(candidate["effectiveVariantCode"])
        expected_group_members.setdefault(code, []).append(
            str(candidate["offerId"])
        )
        classifications[str(candidate["offerId"])] = str(
            candidate["classification"]
        )
    expected_groups = []
    for code, members in sorted(expected_group_members.items()):
        member_tuple = tuple(sorted(members))
        has_usable_classification = any(
            classifications[offer_id] in _USABLE_CLASSIFICATIONS
            for offer_id in member_tuple
        )
        rejection_codes = (
            ["classification_not_usable"]
            if not has_usable_classification
            else (
                ["critical_variant_meaning_unresolved"]
                if code == "unknown"
                else []
            )
        )
        expected_groups.append(
            {
                "groupId": _group_id("огурцы", member_tuple),
                "variantCode": code,
                "memberOfferIds": list(member_tuple),
                "semanticUsable": not rejection_codes,
                "rejectionCodes": rejection_codes,
            }
        )
    raw_groups = _sequence(
        root.get("variantGroups"),
        maximum=_MAX_CANDIDATES,
    )
    groups = [
        dict(
            _closed(
                item,
                {
                    "groupId",
                    "variantCode",
                    "memberOfferIds",
                    "semanticUsable",
                    "rejectionCodes",
                },
            )
        )
        for item in raw_groups
    ]
    if groups != expected_groups:
        _fail("provider_category_trace_group_invalid")

    replay = _selection(groups)
    raw_status = root.get("variantStatus")
    try:
        status = VariantResolutionStatus(raw_status)
    except (TypeError, ValueError):
        _fail("provider_category_trace_outcome_invalid")
    selected_group = root.get("selectedGroupId")
    if selected_group is not None:
        selected_group = _safe_id(selected_group)
    selected_ids = tuple(
        _safe_id(item)
        for item in _sequence(
            root.get("selectedOfferIds"),
            maximum=_MAX_CANDIDATES,
        )
    )
    reasons = tuple(
        _safe_code(item)
        for item in _sequence(
            root.get("variantReasonCodes"),
            maximum=8,
        )
    )
    if (
        status != replay.status
        or selected_group != replay.selected_group_id
        or selected_ids != replay.selected_offer_ids
        or reasons != replay.reason_codes
    ):
        _fail("provider_category_trace_outcome_invalid")
    return dict(root)


def replay_provider_category_decision_trace(
    value: object,
    *,
    evidence: ProviderCategoryMembershipEvidence,
) -> ProviderCategoryReplayResult:
    checked = validate_provider_category_decision_trace(
        value,
        evidence=evidence,
    )
    return ProviderCategoryReplayResult(
        status=VariantResolutionStatus(checked["variantStatus"]),
        selected_group_id=checked["selectedGroupId"],
        selected_offer_ids=tuple(checked["selectedOfferIds"]),
        reason_codes=tuple(checked["variantReasonCodes"]),
    )


def build_provider_category_decision_trace(
    *,
    normalized_products: Sequence[NormalizedCatalogOffer],
    recommendation: ItemRecommendationResult,
    evidence: ProviderCategoryMembershipEvidence,
) -> dict[str, Any]:
    products = tuple(normalized_products)
    resolution = recommendation.variant_resolution
    if resolution is None:
        _fail("provider_category_trace_outcome_invalid")
    evidence.validate_catalog_context(
        offers=products,
        retailer_slug=recommendation.optimization_scope.retailer_slug,
        product_family=resolution.product_family,
    )
    evaluated_by_id = {
        item.offer_id: item
        for item in recommendation.evaluated_candidates
    }
    if (
        len(evaluated_by_id) != len(products)
        or set(evaluated_by_id)
        != {item.offer_id for item in products}
    ):
        _fail("provider_category_trace_candidate_invalid")
    candidates = []
    groups_by_code: dict[str, list[str]] = {}
    classification_by_id: dict[str, str] = {}
    member_set = set(evidence.member_offer_ids)
    for product in sorted(products, key=lambda item: item.offer_id):
        evaluated = evaluated_by_id[product.offer_id]
        expected_evidence = evidence.meaning_evidence_for(
            product.offer_id
        )
        if evaluated.meaning_evidence != expected_evidence:
            _fail("provider_category_trace_evidence_link_invalid")
        title_code = candidate_variant_code("огурцы", product.name)
        applied = product.offer_id in member_set
        effective = evidence.variant_code if applied else title_code
        if applied and provider_category_claim_conflicts(
            family="огурцы",
            name=product.name,
            claimed_variant_code=effective,
        ):
            _fail("provider_category_trace_candidate_invalid")
        classification = evaluated.classification.value
        candidates.append(
            {
                "offerId": product.offer_id,
                "sku": product.sku,
                "name": product.name,
                "offerIdentitySha256": (
                    provider_offer_identity_sha256(
                        offer_id=product.offer_id,
                        sku=product.sku,
                        name=product.name,
                    )
                ),
                "titleVariantCode": title_code,
                "evidenceApplied": applied,
                "effectiveVariantCode": effective,
                "classification": classification,
            }
        )
        groups_by_code.setdefault(effective, []).append(product.offer_id)
        classification_by_id[product.offer_id] = classification
    groups = []
    for code, members in sorted(groups_by_code.items()):
        member_ids = tuple(sorted(members))
        has_usable_classification = any(
            classification_by_id[offer_id]
            in _USABLE_CLASSIFICATIONS
            for offer_id in member_ids
        )
        rejection_codes = (
            ["classification_not_usable"]
            if not has_usable_classification
            else (
                ["critical_variant_meaning_unresolved"]
                if code == "unknown"
                else []
            )
        )
        groups.append(
            {
                "groupId": _group_id("огурцы", member_ids),
                "variantCode": code,
                "memberOfferIds": list(member_ids),
                "semanticUsable": not rejection_codes,
                "rejectionCodes": rejection_codes,
            }
        )
    value = {
        "schemaVersion": PROVIDER_CATEGORY_TRACE_SCHEMA_VERSION,
        "artifactSha256": evidence.artifact_sha256,
        "identityArtifactSha256": (
            evidence.identity_artifact_sha256
        ),
        "catalogCaptureSha256": evidence.catalog_capture_sha256,
        "providerContext": {
            "provider": evidence.provider,
            "retailerSlug": evidence.retailer_slug,
            "storeId": evidence.store_id,
            "family": evidence.family,
            "observationCode": evidence.observation_code,
            "semanticDimension": evidence.semantic_dimension,
            "semanticValue": evidence.semantic_value,
            "variantCode": evidence.variant_code,
            "categoryPath": evidence.category_path,
            "categoryPermalink": evidence.category_permalink,
            "appOwnedMeaning": evidence.app_owned_meaning,
            "evidenceSource": PROVIDER_CATEGORY_EVIDENCE_SOURCE.value,
            "identitySchemaVersion": (
                PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA
            ),
        },
        "evidenceMemberOfferIds": list(evidence.member_offer_ids),
        "evidenceMemberIdentities": [
            {
                "offerId": offer_id,
                "identitySha256": identity_sha256,
            }
            for offer_id, identity_sha256
            in evidence.member_identity_sha256s
        ],
        "negativeEvidenceAllowed": False,
        "candidates": candidates,
        "variantGroups": groups,
        "variantStatus": resolution.status.value,
        "selectedGroupId": resolution.selected_group_id,
        "selectedOfferIds": list(resolution.selected_offer_ids()),
        "variantReasonCodes": list(resolution.reason_codes),
        "policyVersion": PROVIDER_CATEGORY_VARIANT_POLICY_VERSION,
    }
    return validate_provider_category_decision_trace(
        value,
        evidence=evidence,
    )


def canonical_provider_category_trace_bytes(
    value: object,
    *,
    evidence: ProviderCategoryMembershipEvidence,
) -> bytes:
    checked = validate_provider_category_decision_trace(
        value,
        evidence=evidence,
    )
    return (
        json.dumps(
            checked,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def provider_category_decision_trace_schema() -> dict[str, Any]:
    safe_id = {
        "type": "string",
        "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$",
    }
    safe_code = {
        "type": "string",
        "pattern": r"^[a-z][a-z0-9_]{0,95}$",
    }
    candidate = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "offerId",
            "sku",
            "name",
            "offerIdentitySha256",
            "titleVariantCode",
            "evidenceApplied",
            "effectiveVariantCode",
            "classification",
        ],
        "properties": {
            "offerId": safe_id,
            "sku": safe_id,
            "name": {
                "type": "string",
                "minLength": 1,
                "maxLength": 300,
            },
            "offerIdentitySha256": {
                "type": "string",
                "pattern": "^[0-9a-f]{64}$",
            },
            "titleVariantCode": safe_code,
            "evidenceApplied": {"type": "boolean"},
            "effectiveVariantCode": safe_code,
            "classification": {
                "enum": [
                    item.value for item in CandidateClassification
                ]
            },
        },
    }
    group = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "groupId",
            "variantCode",
            "memberOfferIds",
            "semanticUsable",
            "rejectionCodes",
        ],
        "properties": {
            "groupId": safe_id,
            "variantCode": safe_code,
            "memberOfferIds": {
                "type": "array",
                "minItems": 1,
                "maxItems": _MAX_CANDIDATES,
                "uniqueItems": True,
                "items": safe_id,
            },
            "semanticUsable": {"type": "boolean"},
            "rejectionCodes": {
                "type": "array",
                "maxItems": 1,
                "uniqueItems": True,
                "items": {
                    "enum": [
                        "classification_not_usable",
                        "critical_variant_meaning_unresolved",
                    ]
                },
            },
        },
    }
    context_properties = {
        "provider": {"const": "kuper"},
        "retailerSlug": {"const": "magnit_express"},
        "storeId": {"const": "6659"},
        "family": {"const": "огурцы"},
        "observationCode": {"const": "cucumber_fresh_category"},
        "semanticDimension": {"const": "preservationState"},
        "semanticValue": {"const": "fresh"},
        "variantCode": {"const": "fresh"},
        "categoryPath": {
            "const": (
                "/magnit_express/c/"
                "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
            )
        },
        "categoryPermalink": {
            "const": "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
        },
        "appOwnedMeaning": {"const": "fresh_vegetables"},
        "evidenceSource": {
            "const": PROVIDER_CATEGORY_EVIDENCE_SOURCE.value
        },
        "identitySchemaVersion": {
            "const": PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA
        },
    }
    properties = {
        "schemaVersion": {
            "const": PROVIDER_CATEGORY_TRACE_SCHEMA_VERSION
        },
        "artifactSha256": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$",
        },
        "identityArtifactSha256": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$",
        },
        "catalogCaptureSha256": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$",
        },
        "providerContext": {
            "type": "object",
            "additionalProperties": False,
            "required": list(context_properties),
            "properties": context_properties,
        },
        "evidenceMemberOfferIds": {
            "type": "array",
            "minItems": 1,
            "maxItems": _MAX_CANDIDATES,
            "uniqueItems": True,
            "items": safe_id,
        },
        "evidenceMemberIdentities": {
            "type": "array",
            "minItems": 1,
            "maxItems": _MAX_CANDIDATES,
            "uniqueItems": True,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["offerId", "identitySha256"],
                "properties": {
                    "offerId": safe_id,
                    "identitySha256": {
                        "type": "string",
                        "pattern": "^[0-9a-f]{64}$",
                    },
                },
            },
        },
        "negativeEvidenceAllowed": {"const": False},
        "candidates": {
            "type": "array",
            "minItems": 1,
            "maxItems": _MAX_CANDIDATES,
            "uniqueItems": True,
            "items": candidate,
        },
        "variantGroups": {
            "type": "array",
            "minItems": 1,
            "maxItems": _MAX_CANDIDATES,
            "uniqueItems": True,
            "items": group,
        },
        "variantStatus": {
            "enum": [item.value for item in VariantResolutionStatus]
        },
        "selectedGroupId": {
            "anyOf": [safe_id, {"type": "null"}]
        },
        "selectedOfferIds": {
            "type": "array",
            "maxItems": _MAX_CANDIDATES,
            "uniqueItems": True,
            "items": safe_id,
        },
        "variantReasonCodes": {
            "type": "array",
            "minItems": 1,
            "maxItems": 8,
            "uniqueItems": True,
            "items": safe_code,
        },
        "policyVersion": {
            "const": PROVIDER_CATEGORY_VARIANT_POLICY_VERSION
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": (
            "https://foodagent.local/schemas/"
            "provider-category-decision-trace-v1.1.schema.json"
        ),
        "title": "FoodAgent Provider Category Decision Trace v1.1",
        "type": "object",
        "additionalProperties": False,
        "required": list(properties),
        "properties": properties,
    }


def provider_category_trace_sha256(
    value: object,
    *,
    evidence: ProviderCategoryMembershipEvidence,
) -> str:
    return hashlib.sha256(
        canonical_provider_category_trace_bytes(
            value,
            evidence=evidence,
        )
    ).hexdigest()


__all__ = [
    "PROVIDER_CATEGORY_TRACE_SCHEMA_VERSION",
    "PROVIDER_CATEGORY_VARIANT_POLICY_VERSION",
    "ProviderCategoryReplayResult",
    "ProviderCategoryTraceError",
    "build_provider_category_decision_trace",
    "canonical_provider_category_trace_bytes",
    "provider_category_decision_trace_schema",
    "provider_category_trace_sha256",
    "replay_provider_category_decision_trace",
    "validate_provider_category_decision_trace",
]
