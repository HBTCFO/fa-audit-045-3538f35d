from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
import re
from typing import Any

from .clarification_models import UserVariantDecision
from .matcher_models import (
    CandidateClassification,
    CandidateSignals,
    ShoppingIntent,
)
from .models import NormalizedUnit, decimal_to_json


class VariantResolutionStatus(str, Enum):
    RESOLVED = "resolved"
    CLARIFICATION_REQUIRED = "clarification_required"
    NO_SUITABLE_GROUP = "no_suitable_group"


class VariantIntentStatus(str, Enum):
    RESOLVED = "resolved"
    CLARIFICATION_REQUIRED = "clarification_required"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True)
class VariantIntentConstraints:
    """App-owned polarity-aware variant intent.

    Merely mentioning a variant is not permission to select it. Positive,
    excluded and ambiguous meanings are represented independently.
    """

    required_variant_codes: tuple[str, ...] = ()
    excluded_variant_codes: tuple[str, ...] = ()
    ambiguous_variant_codes: tuple[str, ...] = ()
    status: VariantIntentStatus = VariantIntentStatus.RESOLVED

    def __post_init__(self) -> None:
        required = set(self.required_variant_codes)
        excluded = set(self.excluded_variant_codes)
        ambiguous = set(self.ambiguous_variant_codes)
        if (
            len(required) != len(self.required_variant_codes)
            or len(excluded) != len(self.excluded_variant_codes)
            or len(ambiguous) != len(self.ambiguous_variant_codes)
            or required & excluded
            or ambiguous & excluded
            or (self.status is VariantIntentStatus.RESOLVED and ambiguous)
            or (
                self.status
                is VariantIntentStatus.CLARIFICATION_REQUIRED
                and len(ambiguous) < 2
            )
        ):
            raise ValueError("variant_intent_constraints_invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "requiredVariantCodes": list(self.required_variant_codes),
            "excludedVariantCodes": list(self.excluded_variant_codes),
            "ambiguousVariantCodes": list(self.ambiguous_variant_codes),
            "status": self.status.value,
        }


CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON = (
    "critical_variant_meaning_unresolved"
)


class DifferenceSeverity(str, Enum):
    INFO = "info"
    NOTABLE = "notable"
    MATERIAL = "material"


class DifferenceSource(str, Enum):
    """Trust provenance for a semantic difference.

    Provider advisories are useful for grouping, but are never sufficient to
    block a recommendation or request consent. Only application-verified
    domain facts and explicit critical user constraints may do that.
    """

    VERIFIED_DOMAIN = "verified_domain"
    EXPLICIT_USER_CONSTRAINT = "explicit_user_constraint"
    PROVIDER_ADVISORY = "provider_advisory"


class MeaningEvidenceSource(str, Enum):
    """Application-approved sources that may resolve a product meaning."""

    PROVIDER_CATEGORY_MEMBERSHIP = "provider_category_membership"


@dataclass(frozen=True)
class VariantMeaningEvidence:
    """Positive semantic fact linked to one validated external artifact."""

    offer_id: str
    family: str
    variant_code: str
    source: MeaningEvidenceSource
    artifact_sha256: str
    schema_version: str
    provider: str
    retailer_slug: str
    store_id: str
    observation_code: str
    semantic_dimension: str
    semantic_value: str
    category_path: str
    category_permalink: str
    app_owned_meaning: str
    identity_artifact_sha256: str
    offer_identity_sha256: str

    def __post_init__(self) -> None:
        if (
            self.source
            != MeaningEvidenceSource.PROVIDER_CATEGORY_MEMBERSHIP
            or re.fullmatch(r"[0-9]{1,20}", self.offer_id) is None
            or self.family != "огурцы"
            or self.variant_code != "fresh"
            or re.fullmatch(r"[0-9a-f]{64}", self.artifact_sha256)
            is None
            or self.schema_version
            != "provider-category-membership-v1"
            or self.provider != "kuper"
            or self.retailer_slug != "magnit_express"
            or self.store_id != "6659"
            or self.observation_code != "cucumber_fresh_category"
            or self.semantic_dimension != "preservationState"
            or self.semantic_value != "fresh"
            or self.category_path
            != (
                "/magnit_express/c/"
                "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
            )
            or self.category_permalink
            != "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
            or self.app_owned_meaning != "fresh_vegetables"
            or re.fullmatch(
                r"[0-9a-f]{64}",
                self.identity_artifact_sha256,
            )
            is None
            or re.fullmatch(
                r"[0-9a-f]{64}",
                self.offer_identity_sha256,
            )
            is None
        ):
            raise ValueError("provider_category_evidence_state_invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "family": self.family,
            "variantCode": self.variant_code,
            "source": self.source.value,
            "artifactSha256": self.artifact_sha256,
            "schemaVersion": self.schema_version,
            "provider": self.provider,
            "retailerSlug": self.retailer_slug,
            "storeId": self.store_id,
            "observationCode": self.observation_code,
            "semanticDimension": self.semantic_dimension,
            "semanticValue": self.semantic_value,
            "categoryPath": self.category_path,
            "categoryPermalink": self.category_permalink,
            "appOwnedMeaning": self.app_owned_meaning,
            "identityArtifactSha256": (
                self.identity_artifact_sha256
            ),
            "offerIdentitySha256": self.offer_identity_sha256,
        }


@dataclass(frozen=True)
class VariantDifference:
    code: str
    description: str
    severity: DifferenceSeverity
    consent_required: bool
    source: DifferenceSource = DifferenceSource.PROVIDER_ADVISORY

    @property
    def is_trusted_for_consent(self) -> bool:
        return self.source in {
            DifferenceSource.VERIFIED_DOMAIN,
            DifferenceSource.EXPLICIT_USER_CONSTRAINT,
        }

    @property
    def trusted_consent_required(self) -> bool:
        return self.is_trusted_for_consent and self.consent_required

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "userDescription": self.description,
            "severity": self.severity.value,
            "consentRequired": self.consent_required,
            "source": self.source.value,
        }


@dataclass(frozen=True)
class VariantProposalGroup:
    """Validated provider proposal without an application group identifier."""

    label: str
    member_offer_ids: tuple[str, ...]
    differences: tuple[VariantDifference, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "memberOfferIds": list(self.member_offer_ids),
            "differences": [
                {
                    "code": difference.code,
                    "description": difference.description,
                    "severity": difference.severity.value,
                    "consentRequired": difference.consent_required,
                }
                for difference in self.differences
            ],
        }


@dataclass(frozen=True)
class VariantProposalOption:
    label: str
    member_offer_ids: tuple[str, ...]
    choose_best_value: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "memberOfferIds": list(self.member_offer_ids),
            "chooseBestValue": self.choose_best_value,
        }


@dataclass(frozen=True)
class VariantProposalClarification:
    question: str
    options: tuple[VariantProposalOption, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "options": [option.to_dict() for option in self.options],
        }


@dataclass(frozen=True)
class ValidatedVariantProposal:
    product_family: str
    groups: tuple[VariantProposalGroup, ...]
    selected_offer_id: str | None
    status: VariantResolutionStatus
    confidence: float
    reason_codes: tuple[str, ...]
    clarification: VariantProposalClarification | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "productFamily": self.product_family,
            "groups": [group.to_dict() for group in self.groups],
            "selectedOfferId": self.selected_offer_id,
            "status": self.status.value,
            "confidence": self.confidence,
            "reasonCodes": list(self.reason_codes),
            "clarification": (
                self.clarification.to_dict()
                if self.clarification is not None
                else None
            ),
        }


@dataclass(frozen=True)
class VariantCandidateInput:
    """Exclusive, price-free input boundary of ProductVariantResolver."""

    offer_id: str
    name: str
    volume_raw: str | None
    volume_from_name_raw: str | None
    normalized_quantity: Decimal | None
    normalized_unit: NormalizedUnit | None
    candidate_signals: CandidateSignals
    classification: CandidateClassification
    meaning_evidence: VariantMeaningEvidence | None = None

    def to_semantic_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "name": self.name,
            "volumeRaw": self.volume_raw,
            "volumeFromNameRaw": self.volume_from_name_raw,
            "normalizedQuantity": (
                {
                    "quantity": decimal_to_json(self.normalized_quantity),
                    "unit": self.normalized_unit.value,
                }
                if (
                    self.normalized_quantity is not None
                    and self.normalized_unit is not None
                )
                else None
            ),
            "candidateSignals": self.candidate_signals.to_dict(),
            "classification": self.classification.value,
            **(
                {"meaningEvidence": self.meaning_evidence.to_dict()}
                if self.meaning_evidence is not None
                else {}
            ),
        }


@dataclass(frozen=True)
class VariantCandidateAssignment:
    offer_id: str
    group_id: str
    candidate_signals: CandidateSignals
    classification: CandidateClassification

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "groupId": self.group_id,
            "candidateSignals": self.candidate_signals.to_dict(),
            "classification": self.classification.value,
        }


@dataclass(frozen=True)
class VariantGroup:
    group_id: str
    label: str
    member_offer_ids: tuple[str, ...]
    differences: tuple[VariantDifference, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "groupId": self.group_id,
            "label": self.label,
            "memberOfferIds": list(self.member_offer_ids),
            "differences": [
                difference.to_dict() for difference in self.differences
            ],
        }


@dataclass(frozen=True)
class VariantClarificationOption:
    label: str
    group_ids: tuple[str, ...]
    choose_best_value: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "groupIds": list(self.group_ids),
            "chooseBestValue": self.choose_best_value,
        }


@dataclass(frozen=True)
class VariantClarification:
    question: str
    options: tuple[VariantClarificationOption, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "options": [option.to_dict() for option in self.options],
        }


@dataclass(frozen=True)
class VariantResolution:
    product_family: str
    groups: tuple[VariantGroup, ...]
    candidate_assignments: tuple[VariantCandidateAssignment, ...]
    selected_group_id: str | None
    status: VariantResolutionStatus
    confidence: float
    reason_codes: tuple[str, ...]
    group_differences: tuple[VariantDifference, ...]
    clarification: VariantClarification | None
    user_explanation: str | None
    policy_version: str

    def selected_offer_ids(self) -> tuple[str, ...]:
        if (
            self.status != VariantResolutionStatus.RESOLVED
            or self.selected_group_id is None
        ):
            return ()
        for group in self.groups:
            if group.group_id == self.selected_group_id:
                return group.member_offer_ids
        return ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "productFamily": self.product_family,
            "groups": [group.to_dict() for group in self.groups],
            "candidateAssignments": [
                assignment.to_dict()
                for assignment in self.candidate_assignments
            ],
            "selectedGroupId": self.selected_group_id,
            "status": self.status.value,
            "confidence": self.confidence,
            "reasonCodes": list(self.reason_codes),
            "groupDifferences": [
                difference.to_dict()
                for difference in self.group_differences
            ],
            "clarification": (
                self.clarification.to_dict()
                if self.clarification is not None
                else None
            ),
            "userExplanation": self.user_explanation,
            "policyVersion": self.policy_version,
        }


@dataclass(frozen=True)
class ResolverInput:
    intent: ShoppingIntent
    candidates: tuple[VariantCandidateInput, ...]
    proposal: ValidatedVariantProposal | None
    user_decision: UserVariantDecision | None = None
