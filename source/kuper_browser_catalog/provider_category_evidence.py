"""Strict ingestion boundary for positive provider category membership.

The observer artifact is not a catalog and does not carry prices, quantities,
availability, or negative evidence. It can only add one app-owned semantic
fact to offers positively observed in the confirmed category response.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Final

from .family_role_policy import (
    ProviderFamilyRole,
    classify_provider_family_role,
    has_standalone_provider_family_role,
)
from .models import NormalizedCatalogOffer
from .text_normalization import normalize_boundary_text
from .variant_family_policy import provider_category_claim_conflicts
from .variant_models import MeaningEvidenceSource, VariantMeaningEvidence


PROVIDER_CATEGORY_MEMBERSHIP_SCHEMA: Final = (
    "provider-category-membership-v1"
)
PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA: Final = (
    "provider-category-member-identities-v1"
)
OBSERVED_MEMBERSHIP_ARTIFACT_SHA256: Final = (
    "c7d72a5d707d79765c80e0fe9cc0ebbf"
    "9e467373287102e49a912cdb18740843"
)
OBSERVED_IDENTITY_ARTIFACT_SHA256: Final = (
    "d2beb796eb8ec2755a370f04cfed19ec"
    "1ce54c07a2f2615f18086ad406d34afa"
)
OBSERVED_CATALOG_CAPTURE_SHA256: Final = (
    "e72ed5bf2e6ad9829729b148d98df255"
    "db2912fb1c617c00cc7f4c5766caf6ba"
)
PROVIDER_CATEGORY_EVIDENCE_SOURCE: Final = (
    MeaningEvidenceSource.PROVIDER_CATEGORY_MEMBERSHIP
)
_MAX_ARTIFACT_BYTES: Final = 256_000
_MAX_EQUIVALENT_REQUESTS: Final = 4
_MAX_PRODUCTS: Final = 100
_MAX_TOTAL: Final = 100_000
_MAX_PAGES: Final = 10_000
_MAX_PER_PAGE: Final = 100
_MAX_ACCEPTED_TITLE_CHARACTERS: Final = 1000
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_OFFER_ID = re.compile(r"[0-9]{1,20}\Z")
_SKU = re.compile(r"[0-9A-Za-z._:-]{1,160}\Z")
_CATEGORY_PERMALINK = re.compile(
    r"[a-z0-9]+(?:-[a-z0-9]+)*"
    r"(?:/[a-z0-9]+(?:-[a-z0-9]+)*)*\Z"
)
_ROOT_KEYS: Final = frozenset(
    {
        "schemaVersion",
        "provider",
        "retailerSlug",
        "storeId",
        "queryFamily",
        "observationCode",
        "semanticClaim",
        "categoryApplicationConfirmed",
        "categoryDescriptor",
        "requestSummary",
        "membership",
        "responseSummary",
        "negativeEvidenceAllowed",
        "observationCount",
        "retries",
        "externalActivity",
        "privacy",
    }
)
_IDENTITY_ROOT_KEYS: Final = frozenset(
    {
        "schemaVersion",
        "membershipArtifactSha256",
        "catalogCaptureSha256",
        "provider",
        "retailerSlug",
        "storeId",
        "query",
        "members",
    }
)
_EXPECTED_PRIVACY: Final = {
    "rawRequestPersisted": False,
    "rawResponsePersisted": False,
    "headersPersisted": False,
    "cookiesRead": False,
    "storageRead": False,
    "unknownCategoryValuesPersisted": False,
}
_OBSERVED_CATEGORY: Final = {
    "provider": "kuper",
    "retailerSlug": "magnit_express",
    "storeId": "6659",
    "queryFamily": "cucumber",
    "family": "огурцы",
    "observationCode": "cucumber_fresh_category",
    "dimension": "preservationState",
    "value": "fresh",
    "variantCode": "fresh",
    "path": (
        "/magnit_express/c/"
        "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
    ),
    "permalink": "ovoshchi-frukti-orekhi-3f70c12/ovoshchi",
    "appOwnedMeaning": "fresh_vegetables",
    "catalogCaptureSha256": OBSERVED_CATALOG_CAPTURE_SHA256,
}
_TRUSTED_EVIDENCE_CONSTRUCTION_TOKEN: Final = object()


class ProviderCategoryEvidenceError(ValueError):
    """Safe, value-free error raised at the evidence trust boundary."""

    def __init__(self, code: str) -> None:
        self.code = (
            code
            if re.fullmatch(r"[a-z][a-z0-9_]{0,95}", code)
            else "provider_category_evidence_invalid"
        )
        super().__init__(self.code)


def _fail(code: str) -> None:
    raise ProviderCategoryEvidenceError(code)


def _strict_json(raw: bytes) -> Mapping[str, object]:
    if (
        not isinstance(raw, bytes)
        or not 1 <= len(raw) <= _MAX_ARTIFACT_BYTES
    ):
        _fail("provider_category_evidence_size_invalid")

    def reject_duplicates(
        pairs: list[tuple[str, object]],
    ) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        decoded = raw.decode("utf-8", errors="strict")
        value = json.loads(
            decoded,
            object_pairs_hook=reject_duplicates,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ValueError("non-finite number")
            ),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError):
        _fail("provider_category_evidence_json_invalid")
    if not isinstance(value, Mapping):
        _fail("provider_category_evidence_shape_invalid")
    return value


def _closed_mapping(
    value: object,
    keys: set[str] | frozenset[str],
) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or set(value) != set(keys):
        _fail("provider_category_evidence_shape_invalid")
    return value


def _bounded_int(
    value: object,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        _fail("provider_category_evidence_shape_invalid")
    return value


def provider_offer_identity_sha256(
    *,
    offer_id: str,
    sku: str,
    name: str,
) -> str:
    """Hash the app-owned identity fields without retaining provider prose."""

    normalized_name = normalize_boundary_text(
        name,
        casefold=True,
    )
    if (
        _OFFER_ID.fullmatch(offer_id) is None
        or _SKU.fullmatch(sku) is None
        or not normalized_name
        or len(normalized_name) > _MAX_ACCEPTED_TITLE_CHARACTERS
    ):
        _fail("provider_category_identity_invalid")
    payload = (
        json.dumps(
            {
                "name": normalized_name,
                "offerId": offer_id,
                "sku": sku,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def classify_provider_category_family_role(
    *,
    family: str,
    name: str,
) -> ProviderFamilyRole:
    """Classify a title without treating missing blacklist words as proof.

    The current cucumber scope is intentionally narrow: the observed Kuper
    identities name the base product first and use a bounded set of modifiers.
    Explicit coordination or composition is rejected. Any other unrecognised
    structure stays unknown and therefore cannot receive family evidence.
    """

    return classify_provider_family_role(family=family, name=name)


def provider_category_title_matches_family(
    *,
    family: str,
    name: str,
) -> bool:
    """Return true only for a positively recognised standalone family role."""

    return has_standalone_provider_family_role(
        family=family,
        name=name,
    )


@dataclass(frozen=True)
class ProviderCategoryMembershipEvidence:
    """Validated positive-only evidence linked to one immutable artifact."""

    artifact_sha256: str
    provider: str
    retailer_slug: str
    store_id: str
    query_family: str
    family: str
    observation_code: str
    semantic_dimension: str
    semantic_value: str
    variant_code: str
    category_path: str
    category_permalink: str
    app_owned_meaning: str
    member_offer_ids: tuple[str, ...]
    identity_artifact_sha256: str
    catalog_capture_sha256: str
    member_identity_sha256s: tuple[tuple[str, str], ...]
    _construction_token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if (
            _SHA256.fullmatch(self.artifact_sha256) is None
            or self.provider != _OBSERVED_CATEGORY["provider"]
            or self.retailer_slug
            != _OBSERVED_CATEGORY["retailerSlug"]
            or self.store_id != _OBSERVED_CATEGORY["storeId"]
            or self.query_family != _OBSERVED_CATEGORY["queryFamily"]
            or self.family != _OBSERVED_CATEGORY["family"]
            or self.observation_code
            != _OBSERVED_CATEGORY["observationCode"]
            or self.semantic_dimension
            != _OBSERVED_CATEGORY["dimension"]
            or self.semantic_value != _OBSERVED_CATEGORY["value"]
            or self.variant_code != _OBSERVED_CATEGORY["variantCode"]
            or self.category_path != _OBSERVED_CATEGORY["path"]
            or self.category_permalink
            != _OBSERVED_CATEGORY["permalink"]
            or self.app_owned_meaning
            != _OBSERVED_CATEGORY["appOwnedMeaning"]
            or not self.member_offer_ids
            or self.member_offer_ids
            != tuple(sorted(set(self.member_offer_ids)))
            or any(
                _OFFER_ID.fullmatch(item) is None
                for item in self.member_offer_ids
            )
            or _SHA256.fullmatch(self.identity_artifact_sha256) is None
            or _SHA256.fullmatch(self.catalog_capture_sha256) is None
            or tuple(item[0] for item in self.member_identity_sha256s)
            != self.member_offer_ids
            or any(
                _SHA256.fullmatch(identity_sha256) is None
                for _, identity_sha256 in self.member_identity_sha256s
            )
            or self._construction_token
            is not _TRUSTED_EVIDENCE_CONSTRUCTION_TOKEN
        ):
            _fail("provider_category_evidence_state_invalid")

    def validate_catalog_context(
        self,
        *,
        offers: Sequence[NormalizedCatalogOffer],
        retailer_slug: str,
        product_family: str,
    ) -> None:
        if (
            not offers
            or retailer_slug != self.retailer_slug
            or product_family != self.family
        ):
            _fail("provider_category_context_mismatch")
        offer_by_id = {offer.offer_id: offer for offer in offers}
        if (
            len(offer_by_id) != len(offers)
            or not set(self.member_offer_ids) <= set(offer_by_id)
            or any(
                offer.retailer_slug != self.retailer_slug
                or offer.store_id != self.store_id
                or offer.source != self.provider
                or normalize_boundary_text(
                    offer.query,
                    casefold=True,
                    maximum=300,
                )
                != "огурцы"
                for offer in offers
            )
        ):
            _fail("provider_category_context_mismatch")
        identity_by_id = dict(self.member_identity_sha256s)
        for offer_id in self.member_offer_ids:
            offer = offer_by_id[offer_id]
            if (
                not provider_category_title_matches_family(
                    family=self.family,
                    name=offer.name,
                )
                or provider_category_claim_conflicts(
                family=self.family,
                name=offer.name,
                claimed_variant_code=self.variant_code,
                )
            ):
                _fail("provider_category_evidence_conflict")
            if provider_offer_identity_sha256(
                offer_id=offer.offer_id,
                sku=offer.sku,
                name=offer.name,
            ) != identity_by_id[offer_id]:
                _fail("provider_category_identity_mismatch")

    def meaning_evidence_for(
        self,
        offer_id: str,
    ) -> VariantMeaningEvidence | None:
        if offer_id not in self.member_offer_ids:
            return None
        return VariantMeaningEvidence(
            offer_id=offer_id,
            family=self.family,
            variant_code=self.variant_code,
            source=PROVIDER_CATEGORY_EVIDENCE_SOURCE,
            artifact_sha256=self.artifact_sha256,
            schema_version=PROVIDER_CATEGORY_MEMBERSHIP_SCHEMA,
            provider=self.provider,
            retailer_slug=self.retailer_slug,
            store_id=self.store_id,
            observation_code=self.observation_code,
            semantic_dimension=self.semantic_dimension,
            semantic_value=self.semantic_value,
            category_path=self.category_path,
            category_permalink=self.category_permalink,
            app_owned_meaning=self.app_owned_meaning,
            identity_artifact_sha256=self.identity_artifact_sha256,
            offer_identity_sha256=dict(
                self.member_identity_sha256s
            )[offer_id],
        )


def _load_member_identity_binding(
    raw: bytes,
    *,
    expected_sha256: str,
    membership_artifact_sha256: str,
    member_offer_ids: tuple[str, ...],
) -> tuple[str, tuple[tuple[str, str], ...]]:
    if (
        not isinstance(expected_sha256, str)
        or _SHA256.fullmatch(expected_sha256) is None
        or expected_sha256 != OBSERVED_IDENTITY_ARTIFACT_SHA256
        or hashlib.sha256(raw).hexdigest() != expected_sha256
    ):
        _fail("provider_category_identity_digest_mismatch")
    value = _strict_json(raw)
    if set(value) != _IDENTITY_ROOT_KEYS:
        _fail("provider_category_identity_shape_invalid")
    if (
        value.get("schemaVersion")
        != PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA
        or value.get("membershipArtifactSha256")
        != membership_artifact_sha256
        or value.get("catalogCaptureSha256")
        != _OBSERVED_CATEGORY["catalogCaptureSha256"]
        or value.get("provider") != _OBSERVED_CATEGORY["provider"]
        or value.get("retailerSlug")
        != _OBSERVED_CATEGORY["retailerSlug"]
        or value.get("storeId") != _OBSERVED_CATEGORY["storeId"]
        or value.get("query") != "огурцы"
    ):
        _fail("provider_category_identity_contract_mismatch")
    members = value.get("members")
    if (
        not isinstance(members, list)
        or len(members) != len(member_offer_ids)
    ):
        _fail("provider_category_identity_shape_invalid")
    identities: list[tuple[str, str]] = []
    for raw_member in members:
        member = _closed_mapping(
            raw_member,
            {"offerId", "identitySha256"},
        )
        offer_id = member.get("offerId")
        identity_sha256 = member.get("identitySha256")
        if (
            not isinstance(offer_id, str)
            or not isinstance(identity_sha256, str)
            or _OFFER_ID.fullmatch(offer_id) is None
            or _SHA256.fullmatch(identity_sha256) is None
        ):
            _fail("provider_category_identity_shape_invalid")
        identities.append((offer_id, identity_sha256))
    result = tuple(identities)
    if (
        tuple(item[0] for item in result) != member_offer_ids
        or len(result) != len(set(result))
    ):
        _fail("provider_category_identity_contract_mismatch")
    return str(value["catalogCaptureSha256"]), result


def load_provider_category_membership_evidence(
    raw: bytes,
    *,
    expected_sha256: str,
    identity_raw: bytes,
    expected_identity_sha256: str,
) -> ProviderCategoryMembershipEvidence:
    """Validate exact artifact bytes and return an internal trusted value."""

    if (
        not isinstance(expected_sha256, str)
        or _SHA256.fullmatch(expected_sha256) is None
        or expected_sha256 != OBSERVED_MEMBERSHIP_ARTIFACT_SHA256
        or hashlib.sha256(raw).hexdigest() != expected_sha256
    ):
        _fail("provider_category_evidence_digest_mismatch")
    value = _strict_json(raw)
    if set(value) != _ROOT_KEYS:
        _fail("provider_category_evidence_shape_invalid")
    expected_scalars = {
        "schemaVersion": PROVIDER_CATEGORY_MEMBERSHIP_SCHEMA,
        "provider": _OBSERVED_CATEGORY["provider"],
        "retailerSlug": _OBSERVED_CATEGORY["retailerSlug"],
        "storeId": _OBSERVED_CATEGORY["storeId"],
        "queryFamily": _OBSERVED_CATEGORY["queryFamily"],
        "observationCode": _OBSERVED_CATEGORY["observationCode"],
        "categoryApplicationConfirmed": True,
        "negativeEvidenceAllowed": False,
        "observationCount": 1,
        "retries": 0,
    }
    if any(
        value.get(key) != expected
        for key, expected in expected_scalars.items()
    ):
        _fail("provider_category_evidence_contract_mismatch")
    if value.get("semanticClaim") != {
        "dimension": _OBSERVED_CATEGORY["dimension"],
        "value": _OBSERVED_CATEGORY["value"],
    }:
        _fail("provider_category_evidence_contract_mismatch")

    descriptor = _closed_mapping(
        value.get("categoryDescriptor"),
        {
            "path",
            "permalink",
            "appOwnedMeaning",
            "requestLinkConfirmed",
        },
    )
    if descriptor != {
        "path": _OBSERVED_CATEGORY["path"],
        "permalink": _OBSERVED_CATEGORY["permalink"],
        "appOwnedMeaning": _OBSERVED_CATEGORY["appOwnedMeaning"],
        "requestLinkConfirmed": True,
    } or _CATEGORY_PERMALINK.fullmatch(
        str(descriptor.get("permalink"))
    ) is None:
        _fail("provider_category_evidence_contract_mismatch")

    request = _closed_mapping(
        value.get("requestSummary"),
        {
            "page",
            "perPage",
            "shapeFingerprint",
            "equivalentRequestCount",
        },
    )
    equivalent_requests = _bounded_int(
        request.get("equivalentRequestCount"),
        minimum=1,
        maximum=_MAX_EQUIVALENT_REQUESTS,
    )
    if (
        request.get("page") != 1
        or request.get("perPage") != 24
        or not isinstance(request.get("shapeFingerprint"), str)
        or _SHA256.fullmatch(request["shapeFingerprint"]) is None
    ):
        _fail("provider_category_evidence_contract_mismatch")

    membership = value.get("membership")
    if (
        not isinstance(membership, list)
        or not 1 <= len(membership) <= 24
    ):
        _fail("provider_category_evidence_membership_invalid")
    member_ids: list[str] = []
    for item in membership:
        member = _closed_mapping(
            item,
            {"offerId", "evidenceStatus"},
        )
        offer_id = member.get("offerId")
        if (
            not isinstance(offer_id, str)
            or _OFFER_ID.fullmatch(offer_id) is None
            or member.get("evidenceStatus") != "confirmed_present"
        ):
            _fail("provider_category_evidence_membership_invalid")
        member_ids.append(offer_id)
    if (
        member_ids != sorted(member_ids)
        or len(member_ids) != len(set(member_ids))
    ):
        _fail("provider_category_evidence_membership_invalid")

    response = _closed_mapping(
        value.get("responseSummary"),
        {
            "productCount",
            "currentPage",
            "perPage",
            "totalCount",
            "totalPages",
            "responseComplete",
        },
    )
    product_count = _bounded_int(
        response.get("productCount"),
        minimum=0,
        maximum=_MAX_PRODUCTS,
    )
    current_page = _bounded_int(
        response.get("currentPage"),
        minimum=1,
        maximum=100,
    )
    _bounded_int(
        response.get("perPage"),
        minimum=1,
        maximum=_MAX_PER_PAGE,
    )
    total_count = _bounded_int(
        response.get("totalCount"),
        minimum=0,
        maximum=_MAX_TOTAL,
    )
    total_pages = _bounded_int(
        response.get("totalPages"),
        minimum=1,
        maximum=_MAX_PAGES,
    )
    complete = response.get("responseComplete")
    if (
        not isinstance(complete, bool)
        or current_page != 1
        or response.get("perPage") != 24
        or product_count > total_count
        or len(member_ids) > product_count
        or total_pages < current_page
        or complete
        != (
            current_page == 1
            and total_pages == 1
            and total_count == product_count
        )
    ):
        _fail("provider_category_evidence_response_invalid")

    activity = _closed_mapping(
        value.get("externalActivity"),
        {
            "catalogRequestsInitiatedByTool",
            "observedCatalogRequestCount",
            "evidenceSourceRequestCount",
            "cdpConnectionCount",
        },
    )
    if (
        activity.get("catalogRequestsInitiatedByTool") != 0
        or activity.get("observedCatalogRequestCount")
        != equivalent_requests
        or activity.get("evidenceSourceRequestCount") != 1
        or activity.get("cdpConnectionCount") != 1
        or value.get("privacy") != _EXPECTED_PRIVACY
    ):
        _fail("provider_category_evidence_provenance_invalid")

    catalog_capture_sha256, member_identities = (
        _load_member_identity_binding(
            identity_raw,
            expected_sha256=expected_identity_sha256,
            membership_artifact_sha256=expected_sha256,
            member_offer_ids=tuple(member_ids),
        )
    )
    return ProviderCategoryMembershipEvidence(
        artifact_sha256=expected_sha256,
        provider=str(value["provider"]),
        retailer_slug=str(value["retailerSlug"]),
        store_id=str(value["storeId"]),
        query_family=str(value["queryFamily"]),
        family=str(_OBSERVED_CATEGORY["family"]),
        observation_code=str(value["observationCode"]),
        semantic_dimension=str(_OBSERVED_CATEGORY["dimension"]),
        semantic_value=str(_OBSERVED_CATEGORY["value"]),
        variant_code=str(_OBSERVED_CATEGORY["variantCode"]),
        category_path=str(descriptor["path"]),
        category_permalink=str(descriptor["permalink"]),
        app_owned_meaning=str(descriptor["appOwnedMeaning"]),
        member_offer_ids=tuple(member_ids),
        identity_artifact_sha256=expected_identity_sha256,
        catalog_capture_sha256=catalog_capture_sha256,
        member_identity_sha256s=member_identities,
        _construction_token=_TRUSTED_EVIDENCE_CONSTRUCTION_TOKEN,
    )


def _canonical_live_artifact_bytes(value: object) -> bytes:
    try:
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
    except (TypeError, ValueError, UnicodeError):
        _fail("provider_category_live_artifact_invalid")


def build_live_provider_category_membership_evidence(
    *,
    offers: Sequence[NormalizedCatalogOffer],
    category_members: Sequence[tuple[str, str, str]],
    category_fetched_at: str,
    current_page: int,
    per_page: int,
    total_count: int,
    total_pages: int,
) -> ProviderCategoryMembershipEvidence | None:
    """Bind a current search result to a current category response.

    Only exact identity intersections become positive evidence. Missing
    products, conflicting titles and category-only products remain unknown;
    they never become negative evidence.
    """

    if (
        not offers
        or any(
            offer.source != _OBSERVED_CATEGORY["provider"]
            or offer.retailer_slug
            != _OBSERVED_CATEGORY["retailerSlug"]
            or offer.store_id != _OBSERVED_CATEGORY["storeId"]
            or normalize_boundary_text(
                offer.query,
                casefold=True,
                maximum=300,
            )
            != "огурцы"
            for offer in offers
        )
        or not isinstance(category_fetched_at, str)
        or not category_fetched_at.endswith("Z")
        or not 1 <= len(category_fetched_at) <= 40
        or isinstance(current_page, bool)
        or current_page != 1
        or isinstance(per_page, bool)
        or per_page != 24
        or isinstance(total_count, bool)
        or not 0 <= total_count <= _MAX_TOTAL
        or isinstance(total_pages, bool)
        or not 1 <= total_pages <= _MAX_PAGES
    ):
        _fail("provider_category_live_context_invalid")

    category_by_id: dict[str, tuple[str, str]] = {}
    canonical_category_members: list[dict[str, str]] = []
    if not 1 <= len(category_members) <= _MAX_PRODUCTS:
        _fail("provider_category_live_members_invalid")
    for raw_member in category_members:
        if (
            not isinstance(raw_member, tuple)
            or len(raw_member) != 3
            or not all(isinstance(item, str) for item in raw_member)
        ):
            _fail("provider_category_live_members_invalid")
        offer_id, sku, name = raw_member
        identity_sha256 = provider_offer_identity_sha256(
            offer_id=offer_id,
            sku=sku,
            name=name,
        )
        if offer_id in category_by_id:
            _fail("provider_category_live_members_invalid")
        category_by_id[offer_id] = (sku, identity_sha256)
        canonical_category_members.append(
            {
                "identitySha256": identity_sha256,
                "offerId": offer_id,
            }
        )
    if total_count < len(category_by_id) or total_pages < current_page:
        _fail("provider_category_live_response_invalid")

    offer_by_id = {offer.offer_id: offer for offer in offers}
    if len(offer_by_id) != len(offers):
        _fail("provider_category_live_context_invalid")

    identities: list[tuple[str, str]] = []
    for offer_id in sorted(set(offer_by_id) & set(category_by_id)):
        offer = offer_by_id[offer_id]
        category_sku, category_identity_sha256 = category_by_id[offer_id]
        search_identity_sha256 = provider_offer_identity_sha256(
            offer_id=offer.offer_id,
            sku=offer.sku,
            name=offer.name,
        )
        if (
            offer.sku != category_sku
            or search_identity_sha256 != category_identity_sha256
            or not provider_category_title_matches_family(
                family=str(_OBSERVED_CATEGORY["family"]),
                name=offer.name,
            )
            or provider_category_claim_conflicts(
                family=str(_OBSERVED_CATEGORY["family"]),
                name=offer.name,
                claimed_variant_code=str(
                    _OBSERVED_CATEGORY["variantCode"]
                ),
            )
        ):
            continue
        identities.append((offer_id, search_identity_sha256))

    if not identities:
        return None

    canonical_category_members.sort(key=lambda item: item["offerId"])
    catalog_capture = {
        "categoryDescriptor": {
            "path": _OBSERVED_CATEGORY["path"],
            "permalink": _OBSERVED_CATEGORY["permalink"],
        },
        "fetchedAt": category_fetched_at,
        "members": canonical_category_members,
        "provider": _OBSERVED_CATEGORY["provider"],
        "responseSummary": {
            "currentPage": current_page,
            "perPage": per_page,
            "totalCount": total_count,
            "totalPages": total_pages,
        },
        "retailerSlug": _OBSERVED_CATEGORY["retailerSlug"],
        "storeId": _OBSERVED_CATEGORY["storeId"],
    }
    catalog_capture_sha256 = hashlib.sha256(
        _canonical_live_artifact_bytes(catalog_capture)
    ).hexdigest()

    identity_artifact = {
        "catalogCaptureSha256": catalog_capture_sha256,
        "members": [
            {
                "identitySha256": identity_sha256,
                "offerId": offer_id,
            }
            for offer_id, identity_sha256 in identities
        ],
        "provider": _OBSERVED_CATEGORY["provider"],
        "query": "огурцы",
        "retailerSlug": _OBSERVED_CATEGORY["retailerSlug"],
        "schemaVersion": PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA,
        "storeId": _OBSERVED_CATEGORY["storeId"],
    }
    identity_bytes = _canonical_live_artifact_bytes(identity_artifact)
    identity_artifact_sha256 = hashlib.sha256(identity_bytes).hexdigest()

    membership_artifact = {
        "catalogCaptureSha256": catalog_capture_sha256,
        "categoryApplicationConfirmed": True,
        "categoryDescriptor": {
            "appOwnedMeaning": _OBSERVED_CATEGORY["appOwnedMeaning"],
            "path": _OBSERVED_CATEGORY["path"],
            "permalink": _OBSERVED_CATEGORY["permalink"],
        },
        "identityArtifactSha256": identity_artifact_sha256,
        "membership": [
            {
                "evidenceStatus": "confirmed_present",
                "offerId": offer_id,
            }
            for offer_id, _ in identities
        ],
        "negativeEvidenceAllowed": False,
        "observationCode": _OBSERVED_CATEGORY["observationCode"],
        "provider": _OBSERVED_CATEGORY["provider"],
        "queryFamily": _OBSERVED_CATEGORY["queryFamily"],
        "retailerSlug": _OBSERVED_CATEGORY["retailerSlug"],
        "schemaVersion": PROVIDER_CATEGORY_MEMBERSHIP_SCHEMA,
        "semanticClaim": {
            "dimension": _OBSERVED_CATEGORY["dimension"],
            "value": _OBSERVED_CATEGORY["value"],
        },
        "storeId": _OBSERVED_CATEGORY["storeId"],
    }
    artifact_sha256 = hashlib.sha256(
        _canonical_live_artifact_bytes(membership_artifact)
    ).hexdigest()

    return ProviderCategoryMembershipEvidence(
        artifact_sha256=artifact_sha256,
        provider=str(_OBSERVED_CATEGORY["provider"]),
        retailer_slug=str(_OBSERVED_CATEGORY["retailerSlug"]),
        store_id=str(_OBSERVED_CATEGORY["storeId"]),
        query_family=str(_OBSERVED_CATEGORY["queryFamily"]),
        family=str(_OBSERVED_CATEGORY["family"]),
        observation_code=str(_OBSERVED_CATEGORY["observationCode"]),
        semantic_dimension=str(_OBSERVED_CATEGORY["dimension"]),
        semantic_value=str(_OBSERVED_CATEGORY["value"]),
        variant_code=str(_OBSERVED_CATEGORY["variantCode"]),
        category_path=str(_OBSERVED_CATEGORY["path"]),
        category_permalink=str(_OBSERVED_CATEGORY["permalink"]),
        app_owned_meaning=str(_OBSERVED_CATEGORY["appOwnedMeaning"]),
        member_offer_ids=tuple(item[0] for item in identities),
        identity_artifact_sha256=identity_artifact_sha256,
        catalog_capture_sha256=catalog_capture_sha256,
        member_identity_sha256s=tuple(identities),
        _construction_token=_TRUSTED_EVIDENCE_CONSTRUCTION_TOKEN,
    )


__all__ = [
    "PROVIDER_CATEGORY_EVIDENCE_SOURCE",
    "PROVIDER_CATEGORY_MEMBER_IDENTITIES_SCHEMA",
    "PROVIDER_CATEGORY_MEMBERSHIP_SCHEMA",
    "OBSERVED_CATALOG_CAPTURE_SHA256",
    "OBSERVED_IDENTITY_ARTIFACT_SHA256",
    "OBSERVED_MEMBERSHIP_ARTIFACT_SHA256",
    "ProviderCategoryEvidenceError",
    "ProviderFamilyRole",
    "ProviderCategoryMembershipEvidence",
    "build_live_provider_category_membership_evidence",
    "classify_provider_category_family_role",
    "load_provider_category_membership_evidence",
    "provider_category_title_matches_family",
    "provider_offer_identity_sha256",
]
