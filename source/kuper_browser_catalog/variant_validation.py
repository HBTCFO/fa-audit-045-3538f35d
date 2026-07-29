from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Mapping, Sequence

from .matcher_errors import MatcherValidationError
from .variant_models import (
    DifferenceSeverity,
    DifferenceSource,
    ValidatedVariantProposal,
    VariantDifference,
    VariantProposalClarification,
    VariantProposalGroup,
    VariantProposalOption,
    VariantResolutionStatus,
)


PROPOSAL_KEYS = {
    "productFamily",
    "groups",
    "selectedOfferId",
    "status",
    "confidence",
    "reasonCodes",
    "clarification",
}
GROUP_KEYS = {"label", "memberOfferIds", "differences"}
DIFFERENCE_KEYS = {
    "code",
    "description",
    "severity",
    "consentRequired",
}
CLARIFICATION_KEYS = {"question", "options"}
OPTION_KEYS = {"label", "memberOfferIds", "chooseBestValue"}
CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,79}$")
TECHNICAL_USER_TEXT_PATTERNS = (
    re.compile(r"(?<!\w)resolver(?!\w)", re.IGNORECASE),
    re.compile(r"(?<!\w)confidence(?!\w)", re.IGNORECASE),
    re.compile(r"(?<!\w)variant[\s_-]*group(?!\w)", re.IGNORECASE),
    re.compile(r"(?<!\w)group[\s_-]*id(?!\w)", re.IGNORECASE),
    re.compile(r"(?<!\w)offer[\s_-]*id(?!\w)", re.IGNORECASE),
    re.compile(r"(?<!\w)fallback(?!\w)", re.IGNORECASE),
    re.compile(r"(?<!\w)processing[\s_-]*method(?!\w)", re.IGNORECASE),
    re.compile(r"(?<!\w)classification(?!\w)", re.IGNORECASE),
)
CHOOSE_BEST_LABEL_PATTERN = re.compile(
    r"(?<!\w)выбер(?:и|ите)\s+выгоднее(?!\w)",
    re.IGNORECASE,
)


def normalize_user_text(value: str) -> str:
    """Normalize harmless Unicode/case/spacing differences for comparison."""

    normalized = unicodedata.normalize("NFKC", value)
    normalized = "".join(
        character
        for character in normalized
        if unicodedata.category(character) != "Cf"
    )
    return " ".join(normalized.split()).casefold()


def _normalize_option_label(value: str) -> str:
    """Ignore case and all spacing when checking answer-label uniqueness."""

    return "".join(normalize_user_text(value).split())


def contains_technical_user_text(value: str) -> bool:
    normalized = normalize_user_text(value)
    return any(
        pattern.search(normalized)
        for pattern in TECHNICAL_USER_TEXT_PATTERNS
    )


def _text(
    value: object,
    *,
    field: str,
    errors: list[str],
    maximum: int = 300,
) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
    ):
        errors.append(f"{field} must be a non-empty bounded string.")
        return ""
    if any(
        unicodedata.category(character) == "Cf"
        for character in value
    ):
        errors.append(
            f"{field} contains invisible formatting characters."
        )
    return value.strip()


def _offer_ids(
    value: object,
    *,
    field: str,
    expected_ids: set[str],
    errors: list[str],
    allow_empty: bool = False,
) -> tuple[str, ...]:
    if not isinstance(value, list):
        errors.append(f"{field} must be an array.")
        return ()
    if not value and not allow_empty:
        errors.append(f"{field} must not be empty.")
    parsed: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or item not in expected_ids:
            errors.append(f"{field}[{index}] is an unknown offerId.")
        else:
            parsed.append(item)
    if len(parsed) != len(set(parsed)):
        errors.append(f"{field} contains duplicate offerId values.")
    return tuple(sorted(parsed))


class VariantOutputValidator:
    """Strictly validates provider semantics before the resolver can use them."""

    def validate(
        self,
        payload: object,
        *,
        expected_offer_ids: Sequence[str],
    ) -> ValidatedVariantProposal:
        errors: list[str] = []
        if not isinstance(payload, Mapping):
            raise MatcherValidationError(
                ["variantProposal must be a JSON object."]
            )
        if set(payload) != PROPOSAL_KEYS:
            unknown = sorted(set(payload) - PROPOSAL_KEYS)
            missing = sorted(PROPOSAL_KEYS - set(payload))
            if unknown:
                errors.append(
                    "variantProposal has unknown fields: "
                    + ", ".join(unknown)
                    + "."
                )
            if missing:
                errors.append(
                    "variantProposal is missing fields: "
                    + ", ".join(missing)
                    + "."
                )

        expected = tuple(expected_offer_ids)
        expected_set = set(expected)
        if not expected or len(expected) != len(expected_set):
            raise MatcherValidationError(
                ["Resolver input offerId values are empty or duplicated."]
            )

        family = _text(
            payload.get("productFamily"),
            field="variantProposal.productFamily",
            errors=errors,
            maximum=160,
        )
        try:
            status = VariantResolutionStatus(payload.get("status"))
        except (TypeError, ValueError):
            errors.append("variantProposal.status is unknown.")
            status = VariantResolutionStatus.NO_SUITABLE_GROUP

        confidence_raw = payload.get("confidence")
        if (
            not isinstance(confidence_raw, (int, float))
            or isinstance(confidence_raw, bool)
            or not math.isfinite(float(confidence_raw))
            or not 0 <= float(confidence_raw) <= 1
        ):
            errors.append("variantProposal.confidence must be within 0..1.")
            confidence = 0.0
        else:
            confidence = float(confidence_raw)

        reason_payload = payload.get("reasonCodes")
        reason_codes: list[str] = []
        if not isinstance(reason_payload, list):
            errors.append("variantProposal.reasonCodes must be an array.")
        else:
            for index, value in enumerate(reason_payload):
                if not isinstance(value, str) or not CODE_PATTERN.fullmatch(
                    value
                ):
                    errors.append(
                        f"variantProposal.reasonCodes[{index}] is invalid."
                    )
                else:
                    reason_codes.append(value)

        groups_payload = payload.get("groups")
        groups: list[VariantProposalGroup] = []
        all_members: list[str] = []
        if not isinstance(groups_payload, list) or not groups_payload:
            errors.append("variantProposal.groups must be a non-empty array.")
            groups_payload = []
        if len(groups_payload) > len(expected):
            errors.append("variantProposal.groups contains too many groups.")
        for group_index, group_payload in enumerate(groups_payload):
            prefix = f"variantProposal.groups[{group_index}]"
            if not isinstance(group_payload, Mapping):
                errors.append(f"{prefix} must be an object.")
                continue
            if set(group_payload) != GROUP_KEYS:
                errors.append(f"{prefix} has invalid fields.")
            label = _text(
                group_payload.get("label"),
                field=f"{prefix}.label",
                errors=errors,
                maximum=160,
            )
            members = _offer_ids(
                group_payload.get("memberOfferIds"),
                field=f"{prefix}.memberOfferIds",
                expected_ids=expected_set,
                errors=errors,
            )
            all_members.extend(members)

            differences_payload = group_payload.get("differences")
            differences: list[VariantDifference] = []
            if not isinstance(differences_payload, list):
                errors.append(f"{prefix}.differences must be an array.")
                differences_payload = []
            for difference_index, difference_payload in enumerate(
                differences_payload
            ):
                difference_prefix = (
                    f"{prefix}.differences[{difference_index}]"
                )
                if not isinstance(difference_payload, Mapping):
                    errors.append(
                        f"{difference_prefix} must be an object."
                    )
                    continue
                if set(difference_payload) != DIFFERENCE_KEYS:
                    errors.append(
                        f"{difference_prefix} has invalid fields."
                    )
                code = difference_payload.get("code")
                if not isinstance(code, str) or not CODE_PATTERN.fullmatch(
                    code
                ):
                    errors.append(f"{difference_prefix}.code is invalid.")
                    code = "invalid"
                description = _text(
                    difference_payload.get("description"),
                    field=f"{difference_prefix}.description",
                    errors=errors,
                )
                try:
                    severity = DifferenceSeverity(
                        difference_payload.get("severity")
                    )
                except (TypeError, ValueError):
                    errors.append(
                        f"{difference_prefix}.severity is unknown."
                    )
                    severity = DifferenceSeverity.INFO
                consent = difference_payload.get("consentRequired")
                if not isinstance(consent, bool):
                    errors.append(
                        f"{difference_prefix}.consentRequired must be boolean."
                    )
                    consent = False
                differences.append(
                    VariantDifference(
                        code=code,
                        description=description,
                        severity=severity,
                        consent_required=consent,
                        source=DifferenceSource.PROVIDER_ADVISORY,
                    )
                )
            groups.append(
                VariantProposalGroup(
                    label=label,
                    member_offer_ids=members,
                    differences=tuple(
                        sorted(
                            differences,
                            key=lambda item: (
                                item.code,
                                item.description.casefold(),
                            ),
                        )
                    ),
                )
            )

        counts = Counter(all_members)
        duplicates = sorted(
            offer_id for offer_id, count in counts.items() if count != 1
        )
        missing = sorted(expected_set - set(all_members))
        if duplicates:
            errors.append(
                "variantProposal groups duplicate offerId values: "
                + ", ".join(duplicates)
                + "."
            )
        if missing:
            errors.append(
                "variantProposal groups omit offerId values: "
                + ", ".join(missing)
                + "."
            )
        if len(all_members) != len(expected):
            errors.append(
                "variantProposal group membership count differs from input."
            )

        selected = payload.get("selectedOfferId")
        if selected is not None and (
            not isinstance(selected, str) or selected not in expected_set
        ):
            errors.append("variantProposal.selectedOfferId is unknown.")
            selected = None
        if status == VariantResolutionStatus.RESOLVED and selected is None:
            errors.append(
                "resolved variantProposal requires selectedOfferId."
            )
        if (
            status != VariantResolutionStatus.RESOLVED
            and selected is not None
        ):
            errors.append(
                "Only resolved variantProposal may select an offerId."
            )

        clarification_payload = payload.get("clarification")
        clarification: VariantProposalClarification | None = None
        if status == VariantResolutionStatus.CLARIFICATION_REQUIRED:
            if len(groups) < 2:
                errors.append(
                    "clarification_required requires at least two "
                    "semantic groups."
                )
            if not isinstance(clarification_payload, Mapping):
                errors.append(
                    "clarification_required requires clarification."
                )
            else:
                if set(clarification_payload) != CLARIFICATION_KEYS:
                    errors.append(
                        "variantProposal.clarification has invalid fields."
                    )
                question = _text(
                    clarification_payload.get("question"),
                    field="variantProposal.clarification.question",
                    errors=errors,
                )
                if contains_technical_user_text(question):
                    errors.append(
                        "Clarification question contains technical language."
                    )
                options_payload = clarification_payload.get("options")
                options: list[VariantProposalOption] = []
                if (
                    not isinstance(options_payload, list)
                    or not 2 <= len(options_payload) <= 6
                ):
                    errors.append(
                        "Clarification must contain 2..6 options."
                    )
                    options_payload = []
                ordinary_option_group_indexes: list[set[int]] = []
                normalized_option_labels: list[str] = []
                choose_best_count = 0
                group_member_sets = [
                    frozenset(group.member_offer_ids)
                    for group in groups
                ]
                for option_index, option_payload in enumerate(
                    options_payload
                ):
                    option_prefix = (
                        "variantProposal.clarification.options"
                        f"[{option_index}]"
                    )
                    if not isinstance(option_payload, Mapping):
                        errors.append(f"{option_prefix} must be an object.")
                        continue
                    if set(option_payload) != OPTION_KEYS:
                        errors.append(
                            f"{option_prefix} has invalid fields."
                        )
                    label = _text(
                        option_payload.get("label"),
                        field=f"{option_prefix}.label",
                        errors=errors,
                        maximum=120,
                    )
                    normalized_option_labels.append(
                        _normalize_option_label(label)
                    )
                    if contains_technical_user_text(label):
                        errors.append(
                            f"{option_prefix}.label contains technical "
                            "language."
                        )
                    choose_best = option_payload.get("chooseBestValue")
                    if not isinstance(choose_best, bool):
                        errors.append(
                            f"{option_prefix}.chooseBestValue must be boolean."
                        )
                        choose_best = False
                    option_members = _offer_ids(
                        option_payload.get("memberOfferIds"),
                        field=f"{option_prefix}.memberOfferIds",
                        expected_ids=expected_set,
                        errors=errors,
                        allow_empty=choose_best,
                    )
                    option_member_set = frozenset(option_members)
                    if choose_best:
                        choose_best_count += 1
                        if option_members:
                            errors.append(
                                f"{option_prefix}.memberOfferIds must be "
                                "empty for chooseBestValue."
                            )
                        if not CHOOSE_BEST_LABEL_PATTERN.search(
                            normalize_user_text(label)
                        ):
                            errors.append(
                                f"{option_prefix}.label must clearly say "
                                "«выберите выгоднее»."
                            )
                    else:
                        touched_group_indexes = {
                            group_index
                            for group_index, member_set in enumerate(
                                group_member_sets
                            )
                            if member_set & option_member_set
                        }
                        expected_option_members = frozenset().union(
                            *(
                                group_member_sets[group_index]
                                for group_index in touched_group_indexes
                            )
                        )
                        if option_member_set != expected_option_members:
                            errors.append(
                                f"{option_prefix}.memberOfferIds must contain "
                                "complete semantic groups."
                            )
                        if len(touched_group_indexes) != 1:
                            errors.append(
                                f"{option_prefix} must represent exactly one "
                                "semantic group."
                            )
                        ordinary_option_group_indexes.append(
                            touched_group_indexes
                        )
                    options.append(
                        VariantProposalOption(
                            label=label,
                            member_offer_ids=option_members,
                            choose_best_value=choose_best,
                        )
                    )
                duplicate_labels = sorted(
                    label
                    for label, count in Counter(
                        normalized_option_labels
                    ).items()
                    if label and count > 1
                )
                if duplicate_labels:
                    errors.append(
                        "Clarification option labels must be unique "
                        "regardless of case and spaces."
                    )
                if choose_best_count > 1:
                    errors.append(
                        "Clarification may contain at most one "
                        "chooseBestValue option."
                    )
                if len(ordinary_option_group_indexes) < 2:
                    errors.append(
                        "Clarification must provide at least two ordinary "
                        "semantic choices."
                    )
                ordinary_group_counts = Counter(
                    group_index
                    for group_indexes in ordinary_option_group_indexes
                    for group_index in group_indexes
                )
                overlapping_group_indexes = sorted(
                    group_index
                    for group_index, count in ordinary_group_counts.items()
                    if count > 1
                )
                if overlapping_group_indexes:
                    errors.append(
                        "Clarification ordinary options must not overlap "
                        "semantic groups."
                    )
                missing_group_indexes = sorted(
                    set(range(len(group_member_sets)))
                    - set(ordinary_group_counts)
                )
                if missing_group_indexes:
                    errors.append(
                        "Clarification ordinary options must cover every "
                        "semantic group."
                    )
                clarification = VariantProposalClarification(
                    question=question,
                    options=tuple(options),
                )
        elif clarification_payload is not None:
            errors.append(
                "clarification must be null unless clarification is required."
            )

        if errors:
            raise MatcherValidationError(errors)

        return ValidatedVariantProposal(
            product_family=family,
            groups=tuple(
                sorted(
                    groups,
                    key=lambda group: (
                        group.member_offer_ids,
                        group.label.casefold(),
                    ),
                )
            ),
            selected_offer_id=selected,
            status=status,
            confidence=confidence,
            reason_codes=tuple(sorted(set(reason_codes))),
            clarification=clarification,
        )
