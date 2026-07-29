"""Strict, behavior-neutral semantic decision traces and offline replay.

This module observes already completed app-owned decisions.  It does not call
the catalog, browser, CDP, subprocesses, or a provider, and nothing in the
recommendation path consumes a trace to make a decision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import (
    Decimal,
    DecimalException,
    InvalidOperation,
    ROUND_HALF_UP,
    localcontext,
)
from enum import Enum
import hashlib
import json
import re
from typing import Any, Final, Mapping, Sequence
import unicodedata

from .codex_transport_schema import CODEX_SEMANTIC_DECISION_VERSION
from .candidate_signals import CandidateSignalExtractor
from .clarification_models import SzmzhQueryState
from .item_recommendation_engine import (
    CALCULATION_VERSION,
    _fallback_primary_sort_key,
    _is_comparable,
    _package_quantity,
    _primary_sort_key,
    _substitution_sort_key,
)
from .matcher_models import (
    CandidateClassification,
    MatcherRun,
    MilkFatSubstitute,
    MilkProcessingMethod,
)
from .milk_variant_policy import (
    MILK_VARIANT_POLICY_VERSION,
    MilkVariantIntent,
    explicitly_requires_szmzh,
    parse_milk_variant_intent,
    primary_group_priority,
)
from .models import (
    NormalizedCatalogOffer,
    NormalizedUnit,
    QuantityStatus,
)
from .product_variant_resolver import (
    PRODUCT_VARIANT_RESOLVER_VERSION,
    _group_id,
    _milk_group_key,
)
from .recommendation_policy import money
from .recommendation_models import (
    EvaluatedCandidate,
    ItemRecommendationResult,
    QuantityAssumption,
    QuantityAssumptionKind,
    SzmzhStateSource,
)
from .variant_family_policy import (
    candidate_variant_code,
    has_resolved_critical_variant_meaning,
    requested_variant_code,
    requested_variant_constraints,
    requires_resolved_critical_variant_meaning,
    variant_code_matches,
)
from .variant_models import (
    CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
    VariantIntentStatus,
    VariantResolutionStatus,
)


SEMANTIC_TRACE_SCHEMA_VERSION: Final = (
    "foodagent-semantic-decision-trace-v1.1"
)
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_SAFE_CODE = re.compile(r"[a-z][a-z0-9_]{0,95}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CANONICAL_DECIMAL = re.compile(
    r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?"
)
_CANONICAL_NONNEGATIVE_DECIMAL = re.compile(
    r"(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?"
)
_CANONICAL_POSITIVE_DECIMAL = re.compile(
    r"(?:[1-9][0-9]*(?:\.[0-9]*[1-9])?|0\.[0-9]*[1-9])"
)
_CANONICAL_ZERO_TO_ONE = re.compile(
    r"(?:0(?:\.[0-9]*[1-9])?|1)"
)
_CANONICAL_ZERO_TO_ONE_HUNDRED = re.compile(
    r"(?:100|(?:0|[1-9]|[1-9][0-9])(?:\.[0-9]*[1-9])?)"
)
_RFC3339_OFFSET = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})"
)
_CANONICAL_UTC_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(?:\.\d{0,5}[1-9])?Z"
)
_DISALLOWED_TEXT_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs"})
_SCHEMA_CONTROL_FREE_PATTERN: Final = (
    r"^(?!.*[\u0000-\u001f\u007f-\u009f\u00ad\u0600-\u0605"
    r"\u061c\u06dd\u070f\u0890-\u0891\u08e2\u180e\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u2064\u2066-\u206f\ud800-\udfff"
    r"\ufeff\ufff9-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0001\U000e0020-\U000e007f]).*$"
)
_MAX_PROVIDER_DURATION_MS: Final = 86_400_000
_MAX_RUNTIME_COUNTER: Final = 1_000_000
_MAX_DECIMAL_TEXT_LENGTH: Final = 128
_TRACE_DECIMAL_PRECISION: Final = 28
_MAX_TRACE_CANDIDATES: Final = 24
_MAX_TRACE_GROUPS: Final = 24
_MAX_TRACE_SUBSTITUTIONS: Final = 5
_MAX_TRACE_RANKING_POOLS: Final = 2
_MAX_TRACE_VARIANT_REASONS: Final = 8
_MAX_TRACE_REJECTION_REASONS: Final = 4
_MAX_TRACE_EVIDENCE_SOURCES: Final = 1
_SUPPORTED_MATCHER_CONTRACTS: Final = frozenset(
    {CODEX_SEMANTIC_DECISION_VERSION}
)
_SUPPORTED_VARIANT_POLICIES: Final = frozenset(
    {
        PRODUCT_VARIANT_RESOLVER_VERSION,
        MILK_VARIANT_POLICY_VERSION,
    }
)
_SUPPORTED_RECOMMENDATION_CALCULATIONS: Final = frozenset(
    {CALCULATION_VERSION}
)
_TRACE_MONEY_QUANTUM: Final = Decimal("0.01")
_TRACE_FAMILY_CODES: Final = {
    "огурцы": "cucumber",
    "кофе": "coffee",
    "рыба": "fish",
    "молоко": "milk",
}
_TRACE_FAMILY_NAMES: Final = {
    **{code: name for name, code in _TRACE_FAMILY_CODES.items()},
    "other": "other",
}
_APP_VARIANT_REASON_CODES: Final = frozenset(
    {
        CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
        "clarification_has_fewer_than_two_safe_options",
        "explicit_milk_variant_respected",
        "explicit_variant_not_found",
        "explicit_variant_selected_by_application",
        "generic_milk_prefers_ordinary_processing",
        "generic_milk_processing_not_stated",
        "milk_deterministic_policy_applied",
        "multiple_groups_match_explicit_variant",
        "multiple_meanings_require_clarification",
        "no_suitable_semantic_group",
        "ordinary_milk_unavailable_ultra_fallback",
        "provider_reported_no_suitable_group",
        "provider_status_requires_clarification",
        "scoped_fish_economic_choice_authorized",
        "selected_processing_pasteurized",
        "selected_processing_sterilized",
        "selected_processing_ultra_pasteurized",
        "selected_processing_unknown",
        "single_suitable_group_selected",
        "typed_user_variant_decision_applied",
        "unknown_family_clarification_is_not_supported",
        "variant_proposal_unavailable",
    }
)
_APP_REJECTION_REASON_CODES: Final = frozenset(
    {
        CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
        "clarification_required",
        "classification_not_usable",
        "variant_group_not_selected",
    }
)
_APP_UNRESOLVED_REASONS: Final = frozenset(
    {
        CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
        "clarification_required",
        "no_suitable_product",
    }
)
_APP_EVIDENCE_SOURCES: Final = frozenset(
    {"app_owned_title_grammar"}
)


class TraceCompletionStage(str, Enum):
    CATALOG_NORMALIZED = "catalog_normalized"
    MATCHER_VALIDATED = "matcher_validated"
    VARIANT_RESOLVED = "variant_resolved"
    AWAITING_CLARIFICATION = "awaiting_clarification"
    RANKED = "ranked"
    TERMINAL_UNRESOLVED = "terminal_unresolved"
    FAILED = "failed"


class CriticalMeaningStatus(str, Enum):
    RESOLVED = "resolved"
    UNRESOLVED_CRITICAL = "unresolved_critical"
    NOT_APPLICABLE = "not_applicable"


class RankingStage(str, Enum):
    PRIMARY = "primary"
    QUANTITY_FALLBACK = "quantity_fallback"
    PACKAGE_FALLBACK = "package_fallback"
    SUBSTITUTION = "substitution"


_RANKING_STAGE_ORDER: Final = {
    RankingStage.PRIMARY: 0,
    RankingStage.QUANTITY_FALLBACK: 1,
    RankingStage.PACKAGE_FALLBACK: 2,
    RankingStage.SUBSTITUTION: 3,
}


class TraceValidationError(ValueError):
    """Typed safe validation failure without rejected values or provider text."""

    def __init__(self, issue_codes: Sequence[str]) -> None:
        safe = tuple(
            dict.fromkeys(
                code if _SAFE_CODE.fullmatch(code) else "trace_invalid"
                for code in issue_codes
            )
        )
        self.issue_codes = safe or ("trace_invalid",)
        self.issue_count = len(self.issue_codes)
        super().__init__("semantic decision trace validation failed")


def _fail(*codes: str) -> None:
    raise TraceValidationError(codes)


def _decimal(value: Any, issue: str = "number_invalid") -> Decimal:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_DECIMAL_TEXT_LENGTH
        or not _CANONICAL_DECIMAL.fullmatch(value)
    ):
        _fail(issue)
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        _fail(issue)
    if not result.is_finite() or _decimal_text(result) != value:
        _fail(issue)
    return result


def _decimal_text(
    value: Decimal | None,
    *,
    issue: str = "number_invalid",
) -> str | None:
    if value is None:
        return None
    if not value.is_finite():
        _fail(issue)
    if value == 0:
        return "0"
    sign, raw_digits, exponent = value.as_tuple()
    digits = list(raw_digits)
    while exponent < 0 and len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exponent += 1
    digit_text = "".join(str(item) for item in digits)
    sign_text = "-" if sign else ""
    if exponent >= 0:
        output_length = len(sign_text) + len(digit_text) + exponent
        if output_length > _MAX_DECIMAL_TEXT_LENGTH:
            _fail(issue)
        result = sign_text + digit_text + ("0" * exponent)
    else:
        point = len(digit_text) + exponent
        if point > 0:
            output_length = len(sign_text) + len(digit_text) + 1
            if output_length > _MAX_DECIMAL_TEXT_LENGTH:
                _fail(issue)
            result = (
                sign_text
                + digit_text[:point]
                + "."
                + digit_text[point:]
            )
        else:
            zero_count = -point
            output_length = (
                len(sign_text) + 2 + zero_count + len(digit_text)
            )
            if output_length > _MAX_DECIMAL_TEXT_LENGTH:
                _fail(issue)
            result = (
                sign_text + "0." + ("0" * zero_count) + digit_text
            )
    if not _CANONICAL_DECIMAL.fullmatch(result):
        _fail(issue)
    return result


def _require_decimal(
    value: Any,
    issue: str,
    *,
    minimum: Decimal | None = None,
    maximum: Decimal | None = None,
) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        _fail(issue)
    if minimum is not None and value < minimum:
        _fail(issue)
    if maximum is not None and value > maximum:
        _fail(issue)
    _decimal_text(value, issue=issue)
    return value


def _required_fields(
    value: Mapping[str, Any],
    expected: set[str],
) -> None:
    if set(value) != expected:
        _fail("extra_fields_invalid")


def _mapping(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail("shape_invalid")
    return value


def _sequence(value: Any) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(
        value, Sequence
    ):
        _fail("shape_invalid")
    return value


def _bounded_sequence(
    value: Any,
    *,
    maximum: int,
) -> Sequence[Any]:
    sequence = _sequence(value)
    if len(sequence) > maximum:
        _fail("collection_size_invalid")
    return sequence


def _require_collection_bound(
    value: Sequence[Any],
    *,
    maximum: int,
) -> None:
    if len(value) > maximum:
        _fail("collection_size_invalid")


def _safe_identifier(value: Any) -> str:
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        _fail("identifier_invalid")
    return value


def _safe_code(value: Any) -> str:
    if not isinstance(value, str) or not _SAFE_CODE.fullmatch(value):
        _fail("reason_code_invalid")
    return value


def _contains_disallowed_text_character(value: str) -> bool:
    return any(
        unicodedata.category(character) in _DISALLOWED_TEXT_CATEGORIES
        for character in value
    )


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    return _string(value)


def _string(
    value: Any,
    *,
    issue: str = "shape_invalid",
    maximum: int = 300,
    allow_empty: bool = True,
) -> str:
    if (
        not isinstance(value, str)
        or len(value) > maximum
        or (not allow_empty and not value)
    ):
        _fail(issue)
    if _contains_disallowed_text_character(value):
        _fail("text_control_character_invalid")
    return value


def _canonical_catalog_timestamp(
    value: Any,
    *,
    require_canonical: bool,
) -> str:
    text = _string(
        value,
        issue="catalog_timestamp_invalid",
        maximum=64,
        allow_empty=False,
    )
    if (
        not _RFC3339_OFFSET.fullmatch(text)
        or text.endswith("-00:00")
    ):
        _fail("catalog_timestamp_invalid")
    try:
        parsed = datetime.fromisoformat(
            text[:-1] + "+00:00" if text.endswith("Z") else text
        )
        offset = parsed.utcoffset()
    except (TypeError, ValueError, OverflowError):
        _fail("catalog_timestamp_invalid")
    if parsed.tzinfo is None or offset is None:
        _fail("catalog_timestamp_invalid")
    utc = parsed.astimezone(timezone.utc)
    canonical = utc.strftime("%Y-%m-%dT%H:%M:%S")
    if utc.microsecond:
        canonical += "." + f"{utc.microsecond:06d}".rstrip("0")
    canonical += "Z"
    if (
        not _CANONICAL_UTC_TIMESTAMP.fullmatch(canonical)
        or (require_canonical and canonical != text)
    ):
        _fail("catalog_timestamp_invalid")
    return canonical


def _enum(value: Any, enum_type: type[Enum], issue: str) -> Any:
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        _fail(issue)


@dataclass(frozen=True)
class TraceCatalogCandidate:
    offer_id: str
    sku: str
    name: str
    brand_candidate: str | None
    volume_raw: str | None
    normalized_quantity: Decimal | None
    normalized_unit: str | None
    quantity_status: str
    available: bool
    package_price_rub: Decimal
    computed_unit_price_rub: Decimal | None
    computed_unit_basis: str | None

    def __post_init__(self) -> None:
        _safe_identifier(self.offer_id)
        _string(
            self.sku,
            issue="candidate_shape_invalid",
            maximum=160,
        )
        _string(
            self.name,
            issue="candidate_shape_invalid",
            allow_empty=False,
        )
        for optional in (
            self.brand_candidate,
            self.volume_raw,
            self.normalized_unit,
            self.computed_unit_basis,
        ):
            _optional_string(optional)
        if self.quantity_status not in {
            item.value for item in QuantityStatus
        }:
            _fail("candidate_shape_invalid")
        if self.normalized_unit is not None and self.normalized_unit not in {
            item.value for item in NormalizedUnit
        }:
            _fail("candidate_shape_invalid")
        if (
            self.computed_unit_basis is not None
            and self.computed_unit_basis
            not in {item.value for item in NormalizedUnit}
        ):
            _fail("candidate_shape_invalid")
        if (
            self.normalized_quantity is not None
            and (
                not isinstance(self.normalized_quantity, Decimal)
                or not self.normalized_quantity.is_finite()
                or self.normalized_quantity <= 0
            )
        ):
            _fail("candidate_shape_invalid")
        if not isinstance(self.available, bool):
            _fail("candidate_shape_invalid")
        _require_decimal(
            self.package_price_rub,
            "candidate_price_invalid",
            minimum=Decimal("0"),
        )
        if self.computed_unit_price_rub is not None:
            _require_decimal(
                self.computed_unit_price_rub,
                "candidate_price_invalid",
                minimum=Decimal("0"),
            )
        has_resolved_quantity = self.quantity_status in {
            QuantityStatus.EXACT.value,
            QuantityStatus.COMPATIBLE_APPROXIMATION.value,
        }
        if has_resolved_quantity:
            if (
                self.normalized_quantity is None
                or self.normalized_unit is None
                or self.computed_unit_price_rub is None
                or self.computed_unit_basis is None
                or self.computed_unit_basis != self.normalized_unit
            ):
                _fail("candidate_unit_price_invalid")
            try:
                with localcontext() as context:
                    context.prec = _MAX_DECIMAL_TEXT_LENGTH * 2 + 16
                    expected = (
                        self.package_price_rub
                        / self.normalized_quantity
                    ).quantize(
                        _TRACE_MONEY_QUANTUM,
                        rounding=ROUND_HALF_UP,
                    )
            except (DecimalException, ZeroDivisionError):
                _fail("candidate_unit_price_invalid")
            if self.computed_unit_price_rub != expected:
                _fail("candidate_unit_price_invalid")
        elif any(
            value is not None
            for value in (
                self.normalized_quantity,
                self.normalized_unit,
                self.computed_unit_price_rub,
                self.computed_unit_basis,
            )
        ):
            _fail("candidate_unit_price_invalid")

    @classmethod
    def from_offer(cls, offer: NormalizedCatalogOffer) -> "TraceCatalogCandidate":
        return cls(
            offer_id=offer.offer_id,
            sku=offer.sku,
            name=offer.name,
            brand_candidate=offer.brand_candidate,
            volume_raw=offer.volume_raw,
            normalized_quantity=offer.normalized_quantity,
            normalized_unit=(
                offer.normalized_unit.value
                if offer.normalized_unit is not None
                else None
            ),
            quantity_status=offer.quantity_status.value,
            available=offer.available,
            package_price_rub=offer.current_price_rub,
            computed_unit_price_rub=offer.computed_unit_price_rub,
            computed_unit_basis=(
                offer.computed_unit_basis.value
                if offer.computed_unit_basis is not None
                else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "sku": self.sku,
            "name": self.name,
            "brandCandidate": self.brand_candidate,
            "volumeRaw": self.volume_raw,
            "normalizedQuantity": _decimal_text(self.normalized_quantity),
            "normalizedUnit": self.normalized_unit,
            "quantityStatus": self.quantity_status,
            "available": self.available,
            "packagePriceRub": _decimal_text(self.package_price_rub),
            "computedUnitPriceRub": _decimal_text(
                self.computed_unit_price_rub
            ),
            "computedUnitBasis": self.computed_unit_basis,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceCatalogCandidate":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "offerId",
                "sku",
                "name",
                "brandCandidate",
                "volumeRaw",
                "normalizedQuantity",
                "normalizedUnit",
                "quantityStatus",
                "available",
                "packagePriceRub",
                "computedUnitPriceRub",
                "computedUnitBasis",
            },
        )
        return cls(
            offer_id=_safe_identifier(value["offerId"]),
            sku=_string(
                value["sku"],
                issue="candidate_shape_invalid",
                maximum=160,
            ),
            name=_string(
                value["name"],
                issue="candidate_shape_invalid",
                allow_empty=False,
            ),
            brand_candidate=_optional_string(value["brandCandidate"]),
            volume_raw=_optional_string(value["volumeRaw"]),
            normalized_quantity=(
                None
                if value["normalizedQuantity"] is None
                else _decimal(value["normalizedQuantity"])
            ),
            normalized_unit=_optional_string(value["normalizedUnit"]),
            quantity_status=_string(
                value["quantityStatus"],
                issue="candidate_shape_invalid",
            ),
            available=value["available"],
            package_price_rub=_decimal(
                value["packagePriceRub"],
                "candidate_price_invalid",
            ),
            computed_unit_price_rub=(
                None
                if value["computedUnitPriceRub"] is None
                else _decimal(
                    value["computedUnitPriceRub"],
                    "candidate_price_invalid",
                )
            ),
            computed_unit_basis=_optional_string(
                value["computedUnitBasis"]
            ),
        )

    def semantic_dict(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in self.to_dict().items()
            if key
            not in {
                "available",
                "packagePriceRub",
                "computedUnitPriceRub",
                "computedUnitBasis",
            }
        }


@dataclass(frozen=True)
class TraceQuantityContext:
    """Safe app-owned quantity facts required to verify ranking keys."""

    kind: QuantityAssumptionKind
    reference_quantity: Decimal | None
    reference_unit: str | None
    comparable_minimum: Decimal | None
    comparable_maximum: Decimal | None
    comparable_unit: str | None

    def __post_init__(self) -> None:
        kind = _enum(
            self.kind,
            QuantityAssumptionKind,
            "quantity_context_invalid",
        )
        for unit in (self.reference_unit, self.comparable_unit):
            if unit is not None and unit not in {
                item.value for item in NormalizedUnit
            }:
                _fail("quantity_context_invalid")
        for value in (
            self.reference_quantity,
            self.comparable_minimum,
            self.comparable_maximum,
        ):
            if value is not None:
                _require_decimal(
                    value,
                    "quantity_context_invalid",
                    minimum=Decimal("0"),
                )
                if value <= 0:
                    _fail("quantity_context_invalid")
        range_values = (
            self.comparable_minimum,
            self.comparable_maximum,
            self.comparable_unit,
        )
        if any(value is None for value in range_values) != all(
            value is None for value in range_values
        ):
            _fail("quantity_context_invalid")
        if (
            self.comparable_minimum is not None
            and (
                self.comparable_minimum > self.comparable_maximum
                or self.reference_unit != self.comparable_unit
            )
        ):
            _fail("quantity_context_invalid")
        if kind in {
            QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY,
            QuantityAssumptionKind.INFERRED_TYPICAL_PACK,
        } and (
            self.reference_quantity is None
            or self.reference_unit is None
            or self.comparable_minimum is None
        ):
            _fail("quantity_context_invalid")
        if (
            kind == QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY
            and (
                self.comparable_minimum != self.reference_quantity
                or self.comparable_maximum != self.reference_quantity
            )
        ):
            _fail("quantity_context_invalid")
        if (
            kind == QuantityAssumptionKind.UNAVAILABLE
            and any(
                value is not None
                for value in (
                    self.reference_quantity,
                    self.reference_unit,
                    self.comparable_minimum,
                    self.comparable_maximum,
                    self.comparable_unit,
                )
            )
        ):
            _fail("quantity_context_invalid")
        object.__setattr__(self, "kind", kind)

    @classmethod
    def from_assumption(
        cls,
        assumption: QuantityAssumption,
    ) -> "TraceQuantityContext":
        comparable = assumption.comparable_range
        unavailable = (
            assumption.kind == QuantityAssumptionKind.UNAVAILABLE
        )
        return cls(
            kind=assumption.kind,
            reference_quantity=(
                None if unavailable else assumption.reference_quantity
            ),
            reference_unit=(
                assumption.reference_unit.value
                if not unavailable
                and assumption.reference_unit is not None
                else None
            ),
            comparable_minimum=(
                comparable.minimum if comparable is not None else None
            ),
            comparable_maximum=(
                comparable.maximum if comparable is not None else None
            ),
            comparable_unit=(
                comparable.unit.value if comparable is not None else None
            ),
        )

    def candidate_is_comparable(
        self,
        candidate: TraceCatalogCandidate,
    ) -> bool:
        if (
            candidate.normalized_quantity is None
            or candidate.normalized_unit is None
            or self.reference_quantity is None
            or self.reference_unit is None
            or candidate.normalized_unit != self.reference_unit
        ):
            return False
        if (
            self.kind
            == QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY
        ):
            return True
        if (
            self.comparable_minimum is None
            or self.comparable_maximum is None
        ):
            return False
        return (
            self.comparable_minimum
            <= candidate.normalized_quantity
            <= self.comparable_maximum
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "referenceQuantity": _decimal_text(
                self.reference_quantity
            ),
            "referenceUnit": self.reference_unit,
            "comparableMinimum": _decimal_text(
                self.comparable_minimum
            ),
            "comparableMaximum": _decimal_text(
                self.comparable_maximum
            ),
            "comparableUnit": self.comparable_unit,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceQuantityContext":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "kind",
                "referenceQuantity",
                "referenceUnit",
                "comparableMinimum",
                "comparableMaximum",
                "comparableUnit",
            },
        )

        def optional_decimal(raw_value: Any) -> Decimal | None:
            return (
                None
                if raw_value is None
                else _decimal(raw_value, "quantity_context_invalid")
            )

        return cls(
            kind=_enum(
                value["kind"],
                QuantityAssumptionKind,
                "quantity_context_invalid",
            ),
            reference_quantity=optional_decimal(
                value["referenceQuantity"]
            ),
            reference_unit=_optional_string(value["referenceUnit"]),
            comparable_minimum=optional_decimal(
                value["comparableMinimum"]
            ),
            comparable_maximum=optional_decimal(
                value["comparableMaximum"]
            ),
            comparable_unit=_optional_string(value["comparableUnit"]),
        )


def _reconstruct_derived_quantity_context(
    *,
    candidates: Sequence[TraceCatalogCandidate],
    effective_classification_by_id: Mapping[str, str],
    scoped_offer_ids: set[str],
) -> TraceQuantityContext:
    """Recompute the fixed inferred/unavailable production quantity policy."""

    by_unit: dict[str, list[Decimal]] = {
        item.value: [] for item in NormalizedUnit
    }
    for candidate in candidates:
        if (
            candidate.offer_id not in scoped_offer_ids
            or effective_classification_by_id.get(candidate.offer_id)
            != CandidateClassification.EXACT_MATCH.value
            or candidate.quantity_status
            in {
                QuantityStatus.CONFLICT.value,
                QuantityStatus.UNKNOWN.value,
            }
            or candidate.normalized_quantity is None
            or candidate.normalized_unit is None
            or candidate.normalized_quantity <= 0
        ):
            continue
        by_unit[candidate.normalized_unit].append(
            candidate.normalized_quantity
        )

    unit_priority = {
        NormalizedUnit.LITER.value: 0,
        NormalizedUnit.KILOGRAM.value: 1,
        NormalizedUnit.ITEM.value: 2,
    }
    reference_unit = min(
        by_unit,
        key=lambda unit: (-len(by_unit[unit]), unit_priority[unit]),
    )
    quantities = sorted(by_unit[reference_unit])
    if not quantities:
        return TraceQuantityContext(
            kind=QuantityAssumptionKind.UNAVAILABLE,
            reference_quantity=None,
            reference_unit=None,
            comparable_minimum=None,
            comparable_maximum=None,
            comparable_unit=None,
        )
    middle = len(quantities) // 2
    reference = (
        quantities[middle]
        if len(quantities) % 2
        else (
            quantities[middle - 1] + quantities[middle]
        )
        / Decimal("2")
    )
    tolerance = Decimal("0.25")
    return TraceQuantityContext(
        kind=QuantityAssumptionKind.INFERRED_TYPICAL_PACK,
        reference_quantity=reference,
        reference_unit=reference_unit,
        comparable_minimum=reference * (Decimal("1") - tolerance),
        comparable_maximum=reference * (Decimal("1") + tolerance),
        comparable_unit=reference_unit,
    )


@dataclass(frozen=True)
class TraceProviderMatch:
    offer_id: str
    classification: str
    semantic_score: Decimal
    confidence: Decimal

    def __post_init__(self) -> None:
        _safe_identifier(self.offer_id)
        if self.classification not in {
            item.value for item in CandidateClassification
        }:
            _fail("provider_classification_invalid")
        _require_decimal(
            self.semantic_score,
            "provider_score_invalid",
            minimum=Decimal("0"),
            maximum=Decimal("100"),
        )
        _require_decimal(
            self.confidence,
            "provider_confidence_invalid",
            minimum=Decimal("0"),
            maximum=Decimal("1"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "classification": self.classification,
            "semanticScore": _decimal_text(self.semantic_score),
            "confidence": _decimal_text(self.confidence),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceProviderMatch":
        value = _mapping(raw)
        _required_fields(
            value,
            {"offerId", "classification", "semanticScore", "confidence"},
        )
        return cls(
            offer_id=_safe_identifier(value["offerId"]),
            classification=str(value["classification"]),
            semantic_score=_decimal(
                value["semanticScore"], "provider_score_invalid"
            ),
            confidence=_decimal(
                value["confidence"], "provider_confidence_invalid"
            ),
        )


@dataclass(frozen=True)
class ProviderMachineGroup:
    member_offer_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        members = tuple(sorted(self.member_offer_ids))
        _require_collection_bound(
            members,
            maximum=_MAX_TRACE_CANDIDATES,
        )
        if not members or len(members) != len(set(members)):
            _fail("provider_group_bijection_invalid")
        for offer_id in members:
            _safe_identifier(offer_id)
        object.__setattr__(self, "member_offer_ids", members)

    def to_dict(self) -> dict[str, Any]:
        return {"memberOfferIds": list(self.member_offer_ids)}

    @classmethod
    def from_dict(cls, raw: Any) -> "ProviderMachineGroup":
        value = _mapping(raw)
        _required_fields(value, {"memberOfferIds"})
        return cls(
            member_offer_ids=tuple(
                _safe_identifier(item)
                for item in _bounded_sequence(
                    value["memberOfferIds"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            )
        )


@dataclass(frozen=True)
class ProviderMachineDecision:
    status: VariantResolutionStatus
    confidence: Decimal
    matches: tuple[TraceProviderMatch, ...]
    groups: tuple[ProviderMachineGroup, ...]
    provider_name: str = "offline"
    provider_version: str = "offline"
    contract_version: str = CODEX_SEMANTIC_DECISION_VERSION
    duration_ms: int = 0
    ai_call_count: int = 0

    def __post_init__(self) -> None:
        status = _enum(
            self.status,
            VariantResolutionStatus,
            "provider_status_invalid",
        )
        _require_decimal(
            self.confidence,
            "provider_confidence_invalid",
            minimum=Decimal("0"),
            maximum=Decimal("1"),
        )
        if (
            isinstance(self.duration_ms, bool)
            or not isinstance(self.duration_ms, int)
            or self.duration_ms < 0
            or self.duration_ms > _MAX_PROVIDER_DURATION_MS
            or isinstance(self.ai_call_count, bool)
            or not isinstance(self.ai_call_count, int)
            or self.ai_call_count < 0
            or self.ai_call_count > _MAX_RUNTIME_COUNTER
        ):
            _fail("provider_metadata_invalid")
        for metadata in (
            self.provider_name,
            self.provider_version,
            self.contract_version,
        ):
            _string(
                metadata,
                issue="provider_metadata_invalid",
                maximum=160,
                allow_empty=False,
            )
        matches = tuple(sorted(self.matches, key=lambda item: item.offer_id))
        groups = tuple(
            sorted(self.groups, key=lambda item: item.member_offer_ids)
        )
        _require_collection_bound(
            matches,
            maximum=_MAX_TRACE_CANDIDATES,
        )
        _require_collection_bound(
            groups,
            maximum=_MAX_TRACE_GROUPS,
        )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "matches", matches)
        object.__setattr__(self, "groups", groups)

    def to_dict(self) -> dict[str, Any]:
        return {
            "providerName": self.provider_name,
            "providerVersion": self.provider_version,
            "contractVersion": self.contract_version,
            "durationMs": self.duration_ms,
            "aiCallCount": self.ai_call_count,
            "status": self.status.value,
            "confidence": _decimal_text(self.confidence),
            "matches": [match.to_dict() for match in self.matches],
            "groups": [group.to_dict() for group in self.groups],
        }

    def semantic_dict(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in self.to_dict().items()
            if key not in {"durationMs", "aiCallCount"}
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "ProviderMachineDecision":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "providerName",
                "providerVersion",
                "contractVersion",
                "durationMs",
                "aiCallCount",
                "status",
                "confidence",
                "matches",
                "groups",
            },
        )
        return cls(
            provider_name=_string(
                value["providerName"],
                issue="provider_metadata_invalid",
                maximum=160,
                allow_empty=False,
            ),
            provider_version=_string(
                value["providerVersion"],
                issue="provider_metadata_invalid",
                maximum=160,
                allow_empty=False,
            ),
            contract_version=_string(
                value["contractVersion"],
                issue="provider_metadata_invalid",
                maximum=160,
                allow_empty=False,
            ),
            duration_ms=value["durationMs"],
            ai_call_count=value["aiCallCount"],
            status=_enum(
                value["status"],
                VariantResolutionStatus,
                "provider_status_invalid",
            ),
            confidence=_decimal(
                value["confidence"], "provider_confidence_invalid"
            ),
            matches=tuple(
                TraceProviderMatch.from_dict(item)
                for item in _bounded_sequence(
                    value["matches"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            ),
            groups=tuple(
                ProviderMachineGroup.from_dict(item)
                for item in _bounded_sequence(
                    value["groups"],
                    maximum=_MAX_TRACE_GROUPS,
                )
            ),
        )


@dataclass(frozen=True)
class TraceMeaningObservation:
    offer_id: str
    family: str
    variant_code: str
    critical_meaning_status: CriticalMeaningStatus
    evidence_sources: tuple[str, ...] = ("app_owned_title_grammar",)

    def __post_init__(self) -> None:
        _safe_identifier(self.offer_id)
        _safe_code(self.family)
        _safe_code(self.variant_code.replace(":", "_"))
        status = _enum(
            self.critical_meaning_status,
            CriticalMeaningStatus,
            "critical_meaning_status_invalid",
        )
        raw_sources = tuple(self.evidence_sources)
        _require_collection_bound(
            raw_sources,
            maximum=_MAX_TRACE_EVIDENCE_SOURCES,
        )
        if len(raw_sources) != len(set(raw_sources)):
            _fail("reason_code_invalid")
        sources = tuple(sorted(raw_sources))
        for code in sources:
            _safe_code(code)
        if not set(sources) <= _APP_EVIDENCE_SOURCES:
            _fail("reason_code_unsupported")
        object.__setattr__(self, "critical_meaning_status", status)
        object.__setattr__(self, "evidence_sources", sources)

    @classmethod
    def from_app_policy(
        cls,
        *,
        family: str,
        offer_id: str,
        name: str,
    ) -> "TraceMeaningObservation":
        variant = (
            _milk_group_key(
                CandidateSignalExtractor().extract(name)
            ).replace("|", ":")
            if family == "молоко"
            else candidate_variant_code(family, name)
        )
        if not requires_resolved_critical_variant_meaning(family):
            status = CriticalMeaningStatus.NOT_APPLICABLE
        elif has_resolved_critical_variant_meaning(
            family=family,
            name=name,
        ):
            status = CriticalMeaningStatus.RESOLVED
        else:
            status = CriticalMeaningStatus.UNRESOLVED_CRITICAL
        return cls(
            offer_id=offer_id,
            family=_TRACE_FAMILY_CODES.get(family, "other"),
            variant_code=variant,
            critical_meaning_status=status,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "family": self.family,
            "variantCode": self.variant_code,
            "criticalMeaningStatus": self.critical_meaning_status.value,
            "evidenceSources": list(self.evidence_sources),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceMeaningObservation":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "offerId",
                "family",
                "variantCode",
                "criticalMeaningStatus",
                "evidenceSources",
            },
        )
        return cls(
            offer_id=_safe_identifier(value["offerId"]),
            family=_safe_code(value["family"]),
            variant_code=_string(
                value["variantCode"],
                issue="critical_meaning_status_invalid",
                maximum=96,
                allow_empty=False,
            ),
            critical_meaning_status=_enum(
                value["criticalMeaningStatus"],
                CriticalMeaningStatus,
                "critical_meaning_status_invalid",
            ),
            evidence_sources=tuple(
                _safe_code(item)
                for item in _bounded_sequence(
                    value["evidenceSources"],
                    maximum=_MAX_TRACE_EVIDENCE_SOURCES,
                )
            ),
        )


@dataclass(frozen=True)
class TraceVariantGroup:
    group_id: str
    member_offer_ids: tuple[str, ...]
    variant_code: str
    critical_meaning_status: CriticalMeaningStatus
    semantic_usable: bool
    rejection_codes: tuple[str, ...]

    def __post_init__(self) -> None:
        _safe_identifier(self.group_id)
        _safe_code(self.variant_code.replace(":", "_"))
        status = _enum(
            self.critical_meaning_status,
            CriticalMeaningStatus,
            "critical_meaning_status_invalid",
        )
        members = tuple(sorted(self.member_offer_ids))
        _require_collection_bound(
            members,
            maximum=_MAX_TRACE_CANDIDATES,
        )
        if not members or len(members) != len(set(members)):
            _fail("variant_group_bijection_invalid")
        for item in members:
            _safe_identifier(item)
        if not isinstance(self.semantic_usable, bool):
            _fail("variant_group_shape_invalid")
        raw_reasons = tuple(self.rejection_codes)
        _require_collection_bound(
            raw_reasons,
            maximum=_MAX_TRACE_REJECTION_REASONS,
        )
        if len(raw_reasons) != len(set(raw_reasons)):
            _fail("reason_code_invalid")
        reasons = tuple(sorted(raw_reasons))
        for code in reasons:
            _safe_code(code)
        if not set(reasons) <= _APP_REJECTION_REASON_CODES:
            _fail("reason_code_unsupported")
        object.__setattr__(self, "critical_meaning_status", status)
        object.__setattr__(self, "member_offer_ids", members)
        object.__setattr__(self, "rejection_codes", reasons)

    def to_dict(self) -> dict[str, Any]:
        return {
            "groupId": self.group_id,
            "memberOfferIds": list(self.member_offer_ids),
            "variantCode": self.variant_code,
            "criticalMeaningStatus": self.critical_meaning_status.value,
            "semanticUsable": self.semantic_usable,
            "rejectionCodes": list(self.rejection_codes),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceVariantGroup":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "groupId",
                "memberOfferIds",
                "variantCode",
                "criticalMeaningStatus",
                "semanticUsable",
                "rejectionCodes",
            },
        )
        return cls(
            group_id=_safe_identifier(value["groupId"]),
            member_offer_ids=tuple(
                _safe_identifier(item)
                for item in _bounded_sequence(
                    value["memberOfferIds"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            ),
            variant_code=_string(
                value["variantCode"],
                issue="variant_group_shape_invalid",
                maximum=96,
                allow_empty=False,
            ),
            critical_meaning_status=_enum(
                value["criticalMeaningStatus"],
                CriticalMeaningStatus,
                "critical_meaning_status_invalid",
            ),
            semantic_usable=value["semanticUsable"],
            rejection_codes=tuple(
                _safe_code(item)
                for item in _bounded_sequence(
                    value["rejectionCodes"],
                    maximum=_MAX_TRACE_REJECTION_REASONS,
                )
            ),
        )


@dataclass(frozen=True)
class RejectedCandidateTrace:
    offer_id: str
    reason_codes: tuple[str, ...]

    def __post_init__(self) -> None:
        _safe_identifier(self.offer_id)
        raw_reasons = tuple(self.reason_codes)
        _require_collection_bound(
            raw_reasons,
            maximum=_MAX_TRACE_REJECTION_REASONS,
        )
        if len(raw_reasons) != len(set(raw_reasons)):
            _fail("reason_code_invalid")
        reasons = tuple(sorted(raw_reasons))
        if not reasons:
            _fail("rejection_reason_missing")
        for code in reasons:
            _safe_code(code)
        if not set(reasons) <= _APP_REJECTION_REASON_CODES:
            _fail("reason_code_unsupported")
        object.__setattr__(self, "reason_codes", reasons)

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "reasonCodes": list(self.reason_codes),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "RejectedCandidateTrace":
        value = _mapping(raw)
        _required_fields(value, {"offerId", "reasonCodes"})
        return cls(
            offer_id=_safe_identifier(value["offerId"]),
            reason_codes=tuple(
                _safe_code(item)
                for item in _bounded_sequence(
                    value["reasonCodes"],
                    maximum=_MAX_TRACE_REJECTION_REASONS,
                )
            ),
        )


@dataclass(frozen=True)
class RankingKeyTrace:
    offer_id: str
    comparable_rank: int
    unit_price_missing_rank: int
    unit_price_rub: Decimal | None
    package_price_rub: Decimal
    semantic_score: Decimal

    def __post_init__(self) -> None:
        _safe_identifier(self.offer_id)
        if (
            isinstance(self.comparable_rank, bool)
            or not isinstance(self.comparable_rank, int)
            or self.comparable_rank not in {0, 1}
        ):
            _fail("ranking_key_invalid")
        if (
            isinstance(self.unit_price_missing_rank, bool)
            or not isinstance(self.unit_price_missing_rank, int)
            or self.unit_price_missing_rank not in {0, 1}
        ):
            _fail("ranking_key_invalid")
        if (self.unit_price_rub is None) != (
            self.unit_price_missing_rank == 1
        ):
            _fail("ranking_key_invalid")
        if self.unit_price_rub is not None:
            _require_decimal(
                self.unit_price_rub,
                "ranking_key_invalid",
                minimum=Decimal("0"),
            )
        _require_decimal(
            self.package_price_rub,
            "ranking_key_invalid",
            minimum=Decimal("0"),
        )
        _require_decimal(
            self.semantic_score,
            "ranking_key_invalid",
            minimum=Decimal("0"),
            maximum=Decimal("100"),
        )

    def sort_key(self, stage: RankingStage) -> tuple[Any, ...]:
        missing_price = (
            self.unit_price_rub
            if self.unit_price_rub is not None
            else Decimal("Infinity")
        )
        if stage == RankingStage.PRIMARY:
            if self.unit_price_rub is None:
                _fail("ranking_key_invalid")
            return (
                self.unit_price_rub,
                self.package_price_rub,
                -self.semantic_score,
                self.offer_id,
            )
        if stage in {
            RankingStage.QUANTITY_FALLBACK,
            RankingStage.PACKAGE_FALLBACK,
        }:
            return (
                self.unit_price_missing_rank,
                missing_price,
                self.package_price_rub,
                -self.semantic_score,
                self.offer_id,
            )
        return (
            self.comparable_rank,
            missing_price,
            -self.semantic_score,
            self.package_price_rub,
            self.offer_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerId": self.offer_id,
            "comparableRank": self.comparable_rank,
            "unitPriceMissingRank": self.unit_price_missing_rank,
            "unitPriceRub": _decimal_text(self.unit_price_rub),
            "packagePriceRub": _decimal_text(self.package_price_rub),
            "semanticScore": _decimal_text(self.semantic_score),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "RankingKeyTrace":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "offerId",
                "comparableRank",
                "unitPriceMissingRank",
                "unitPriceRub",
                "packagePriceRub",
                "semanticScore",
            },
        )
        return cls(
            offer_id=_safe_identifier(value["offerId"]),
            comparable_rank=value["comparableRank"],
            unit_price_missing_rank=value["unitPriceMissingRank"],
            unit_price_rub=(
                None
                if value["unitPriceRub"] is None
                else _decimal(value["unitPriceRub"], "ranking_key_invalid")
            ),
            package_price_rub=_decimal(
                value["packagePriceRub"], "ranking_key_invalid"
            ),
            semantic_score=_decimal(
                value["semanticScore"], "ranking_key_invalid"
            ),
        )


@dataclass(frozen=True)
class RankingPoolTrace:
    stage: RankingStage
    entries: tuple[RankingKeyTrace, ...]

    def __post_init__(self) -> None:
        stage = _enum(self.stage, RankingStage, "ranking_stage_invalid")
        maximum_entries = (
            _MAX_TRACE_SUBSTITUTIONS
            if stage == RankingStage.SUBSTITUTION
            else _MAX_TRACE_CANDIDATES
        )
        _require_collection_bound(
            self.entries,
            maximum=maximum_entries,
        )
        if len({item.offer_id for item in self.entries}) != len(self.entries):
            _fail("ranking_offer_bijection_invalid")
        entries = tuple(
            sorted(self.entries, key=lambda item: item.sort_key(stage))
        )
        object.__setattr__(self, "stage", stage)
        object.__setattr__(self, "entries", entries)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage.value,
            "entries": [entry.to_dict() for entry in self.entries],
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "RankingPoolTrace":
        value = _mapping(raw)
        _required_fields(value, {"stage", "entries"})
        return cls(
            stage=_enum(
                value["stage"], RankingStage, "ranking_stage_invalid"
            ),
            entries=tuple(
                RankingKeyTrace.from_dict(item)
                for item in _bounded_sequence(
                    value["entries"],
                    maximum=(
                        _MAX_TRACE_SUBSTITUTIONS
                        if value["stage"] == RankingStage.SUBSTITUTION.value
                        else _MAX_TRACE_CANDIDATES
                    ),
                )
            ),
        )


@dataclass(frozen=True)
class TracePolicyVersions:
    matcher_contract: str
    variant_policy: str
    recommendation_calculation: str

    def __post_init__(self) -> None:
        for value in (
            self.matcher_contract,
            self.variant_policy,
            self.recommendation_calculation,
        ):
            _string(
                value,
                issue="policy_version_invalid",
                maximum=160,
                allow_empty=False,
            )
        if (
            self.matcher_contract not in _SUPPORTED_MATCHER_CONTRACTS
            or self.variant_policy not in _SUPPORTED_VARIANT_POLICIES
            or self.recommendation_calculation
            not in _SUPPORTED_RECOMMENDATION_CALCULATIONS
        ):
            _fail("policy_version_unsupported")

    def to_dict(self) -> dict[str, Any]:
        return {
            "matcherContract": self.matcher_contract,
            "variantPolicy": self.variant_policy,
            "recommendationCalculation": self.recommendation_calculation,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TracePolicyVersions":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "matcherContract",
                "variantPolicy",
                "recommendationCalculation",
            },
        )
        return cls(
            matcher_contract=_string(
                value["matcherContract"],
                issue="policy_version_invalid",
                maximum=160,
                allow_empty=False,
            ),
            variant_policy=_string(
                value["variantPolicy"],
                issue="policy_version_invalid",
                maximum=160,
                allow_empty=False,
            ),
            recommendation_calculation=_string(
                value["recommendationCalculation"],
                issue="policy_version_invalid",
                maximum=160,
                allow_empty=False,
            ),
        )


@dataclass(frozen=True)
class TraceMilkIntent:
    """Bounded app-owned milk intent needed to replay group selection."""

    processing_method: MilkProcessingMethod
    processing_explicit: bool
    baked: bool
    lactose_free: bool
    child_product: bool
    vitamin_enriched: bool
    requested_age_months: int | None
    fat_percent: Decimal | None
    szmzh_query_state: SzmzhQueryState

    def __post_init__(self) -> None:
        processing = _enum(
            self.processing_method,
            MilkProcessingMethod,
            "decision_context_invalid",
        )
        state = _enum(
            self.szmzh_query_state,
            SzmzhQueryState,
            "decision_context_invalid",
        )
        boolean_values = (
            self.processing_explicit,
            self.baked,
            self.lactose_free,
            self.child_product,
            self.vitamin_enriched,
        )
        if (
            any(not isinstance(value, bool) for value in boolean_values)
            or (
                self.processing_explicit
                != (processing != MilkProcessingMethod.UNKNOWN)
            )
            or (
                self.requested_age_months is not None
                and (
                    isinstance(self.requested_age_months, bool)
                    or not isinstance(self.requested_age_months, int)
                    or not 0 <= self.requested_age_months <= 1200
                    or not self.child_product
                )
            )
            or (
                self.fat_percent is not None
                and (
                    not isinstance(self.fat_percent, Decimal)
                    or not self.fat_percent.is_finite()
                    or not Decimal("0") <= self.fat_percent <= Decimal("100")
                )
            )
        ):
            _fail("decision_context_invalid")
        object.__setattr__(self, "processing_method", processing)
        object.__setattr__(self, "szmzh_query_state", state)

    @classmethod
    def from_intent(cls, intent: MilkVariantIntent) -> "TraceMilkIntent":
        if not intent.is_milk_query:
            _fail("decision_context_invalid")
        return cls(
            processing_method=intent.processing_method,
            processing_explicit=intent.processing_explicit,
            baked=intent.baked,
            lactose_free=intent.lactose_free,
            child_product=intent.child_product,
            vitamin_enriched=intent.vitamin_enriched,
            requested_age_months=intent.requested_age_months,
            fat_percent=intent.fat_percent,
            szmzh_query_state=intent.szmzh_query_state,
        )

    def to_policy_intent(self) -> MilkVariantIntent:
        state = self.szmzh_query_state
        return MilkVariantIntent(
            is_milk_query=True,
            processing_method=self.processing_method,
            processing_explicit=self.processing_explicit,
            baked=self.baked,
            lactose_free=self.lactose_free,
            child_product=self.child_product,
            vitamin_enriched=self.vitamin_enriched,
            requested_age_months=self.requested_age_months,
            fat_percent=self.fat_percent,
            szmzh_query_state=state,
            milk_fat_substitute=(
                MilkFatSubstitute.CONTAINS
                if state == SzmzhQueryState.REQUIRED
                else (
                    MilkFatSubstitute.NONE
                    if state == SzmzhQueryState.FORBIDDEN
                    else MilkFatSubstitute.UNKNOWN
                )
            ),
            fat_substitute_explicit=state
            in {
                SzmzhQueryState.FORBIDDEN,
                SzmzhQueryState.REQUIRED,
            },
            fat_substitute_permitted=(
                state == SzmzhQueryState.PERMITTED
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "processingMethod": self.processing_method.value,
            "processingExplicit": self.processing_explicit,
            "baked": self.baked,
            "lactoseFree": self.lactose_free,
            "childProduct": self.child_product,
            "vitaminEnriched": self.vitamin_enriched,
            "requestedAgeMonths": self.requested_age_months,
            "fatPercent": _decimal_text(self.fat_percent),
            "szmzhQueryState": self.szmzh_query_state.value,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceMilkIntent":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "processingMethod",
                "processingExplicit",
                "baked",
                "lactoseFree",
                "childProduct",
                "vitaminEnriched",
                "requestedAgeMonths",
                "fatPercent",
                "szmzhQueryState",
            },
        )
        return cls(
            processing_method=_enum(
                value["processingMethod"],
                MilkProcessingMethod,
                "decision_context_invalid",
            ),
            processing_explicit=value["processingExplicit"],
            baked=value["baked"],
            lactose_free=value["lactoseFree"],
            child_product=value["childProduct"],
            vitamin_enriched=value["vitaminEnriched"],
            requested_age_months=value["requestedAgeMonths"],
            fat_percent=(
                None
                if value["fatPercent"] is None
                else _decimal(
                    value["fatPercent"],
                    "decision_context_invalid",
                )
            ),
            szmzh_query_state=_enum(
                value["szmzhQueryState"],
                SzmzhQueryState,
                "decision_context_invalid",
            ),
        )


@dataclass(frozen=True)
class TraceDecisionContext:
    """Typed app-owned inputs needed to replay semantic selection."""

    milk_intent: TraceMilkIntent | None
    szmzh_state_source: SzmzhStateSource
    requested_variant_code: str | None
    allowed_group_ids: tuple[str, ...]
    choose_best: bool
    allow_material_substitutions: bool

    def __post_init__(self) -> None:
        source = _enum(
            self.szmzh_state_source,
            SzmzhStateSource,
            "decision_context_invalid",
        )
        if self.requested_variant_code is not None:
            requested = _string(
                self.requested_variant_code,
                issue="decision_context_invalid",
                maximum=96,
                allow_empty=False,
            )
            if re.fullmatch(
                r"(?:[a-z][a-z0-9_]*|\*)"
                r"(?::(?:[a-z][a-z0-9_]*|\*))?",
                requested,
            ) is None:
                _fail("decision_context_invalid")
        groups = tuple(sorted(self.allowed_group_ids))
        _require_collection_bound(
            groups,
            maximum=_MAX_TRACE_GROUPS,
        )
        for group_id in groups:
            _safe_identifier(group_id)
        if (
            not isinstance(self.choose_best, bool)
            or not isinstance(self.allow_material_substitutions, bool)
            or len(groups) != len(set(groups))
            or (
                self.milk_intent is None
                and source != SzmzhStateSource.NOT_APPLICABLE
            )
            or (
                self.milk_intent is not None
                and source == SzmzhStateSource.NOT_APPLICABLE
            )
            or (
                source == SzmzhStateSource.USER_ACTION
                and bool(groups)
            )
        ):
            _fail("decision_context_invalid")
        object.__setattr__(self, "szmzh_state_source", source)
        object.__setattr__(self, "allowed_group_ids", groups)

    @property
    def effective_szmzh_state(self) -> SzmzhQueryState | None:
        return (
            self.milk_intent.szmzh_query_state
            if self.milk_intent is not None
            else None
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "milkIntent": (
                self.milk_intent.to_dict()
                if self.milk_intent is not None
                else None
            ),
            "szmzhStateSource": self.szmzh_state_source.value,
            "requestedVariantCode": self.requested_variant_code,
            "allowedGroupIds": list(self.allowed_group_ids),
            "chooseBest": self.choose_best,
            "allowMaterialSubstitutions": (
                self.allow_material_substitutions
            ),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceDecisionContext":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "milkIntent",
                "szmzhStateSource",
                "requestedVariantCode",
                "allowedGroupIds",
                "chooseBest",
                "allowMaterialSubstitutions",
            },
        )
        return cls(
            milk_intent=(
                None
                if value["milkIntent"] is None
                else TraceMilkIntent.from_dict(value["milkIntent"])
            ),
            szmzh_state_source=_enum(
                value["szmzhStateSource"],
                SzmzhStateSource,
                "decision_context_invalid",
            ),
            requested_variant_code=(
                None
                if value["requestedVariantCode"] is None
                else _string(
                    value["requestedVariantCode"],
                    issue="decision_context_invalid",
                    maximum=96,
                    allow_empty=False,
                )
            ),
            allowed_group_ids=tuple(
                _safe_identifier(item)
                for item in _bounded_sequence(
                    value["allowedGroupIds"],
                    maximum=_MAX_TRACE_GROUPS,
                )
            ),
            choose_best=value["chooseBest"],
            allow_material_substitutions=value[
                "allowMaterialSubstitutions"
            ],
        )


def _effective_trace_classification(
    *,
    family_code: str | None,
    provider_classification: str,
    signals: Any,
    decision_context: TraceDecisionContext,
) -> str:
    """Reapply the app-owned milk demotion used before resolver/ranking."""

    if (
        family_code != "milk"
        or provider_classification
        != CandidateClassification.EXACT_MATCH.value
        or decision_context.milk_intent is None
    ):
        return provider_classification
    request = decision_context.milk_intent.to_policy_intent()
    priority = primary_group_priority(request, signals)
    remains_exact = (
        priority in {0, 1}
        if request.is_generic
        else priority == 0
    )
    return (
        provider_classification
        if remains_exact
        else CandidateClassification.ACCEPTABLE_SUBSTITUTE.value
    )


def _trace_variant_code_matches(actual: str, requested: str) -> bool:
    """Apply the app matcher without exposing malformed trace arity errors."""

    try:
        return variant_code_matches(actual, requested)
    except (TypeError, ValueError):
        return False


def _derive_unresolved_reason(
    *,
    winner_offer_id: str | None,
    variant_status: VariantResolutionStatus,
    variant_reason_codes: Sequence[str],
) -> str | None:
    """Reproduce the app-owned terminal reason without trusting persistence."""

    if winner_offer_id is not None:
        return None
    if CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON in variant_reason_codes:
        return CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
    if variant_status == VariantResolutionStatus.CLARIFICATION_REQUIRED:
        return "clarification_required"
    return "no_suitable_product"


def _provider_projection_could_be_proposal_absent(
    decision: ProviderMachineDecision,
    *,
    catalog_count: int,
) -> bool:
    """Recognize the exact synthetic grouping used when no proposal exists."""

    return (
        len(decision.groups) == catalog_count
        and all(len(group.member_offer_ids) == 1 for group in decision.groups)
    )


@dataclass(frozen=True)
class TraceRuntimeCounters:
    catalog_request_count: int
    catalog_retries: int
    provider_call_count: int
    provider_retries: int

    def __post_init__(self) -> None:
        values = (
            self.catalog_request_count,
            self.catalog_retries,
            self.provider_call_count,
            self.provider_retries,
        )
        if any(
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
            or value > _MAX_RUNTIME_COUNTER
            for value in values
        ):
            _fail("runtime_counter_invalid")
        if (
            self.catalog_request_count < 1
            or self.catalog_retries >= self.catalog_request_count
            or (
                self.provider_call_count == 0
                and self.provider_retries != 0
            )
            or (
                self.provider_call_count > 0
                and self.provider_retries
                >= self.provider_call_count
            )
        ):
            _fail("runtime_counter_invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "catalogRequestCount": self.catalog_request_count,
            "catalogRetries": self.catalog_retries,
            "providerCallCount": self.provider_call_count,
            "providerRetries": self.provider_retries,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceRuntimeCounters":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "catalogRequestCount",
                "catalogRetries",
                "providerCallCount",
                "providerRetries",
            },
        )
        return cls(
            catalog_request_count=value["catalogRequestCount"],
            catalog_retries=value["catalogRetries"],
            provider_call_count=value["providerCallCount"],
            provider_retries=value["providerRetries"],
        )


@dataclass(frozen=True)
class SemanticReplayResult:
    variant_status: VariantResolutionStatus
    selected_group_id: str | None
    semantic_eligible_offer_ids: tuple[str, ...]
    rejected_offer_ids: tuple[str, ...]
    winner_offer_id: str | None
    winner_ranking_stage: RankingStage | None
    unresolved_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "variantStatus": self.variant_status.value,
            "selectedGroupId": self.selected_group_id,
            "semanticEligibleOfferIds": list(
                self.semantic_eligible_offer_ids
            ),
            "rejectedOfferIds": list(self.rejected_offer_ids),
            "winnerOfferId": self.winner_offer_id,
            "winnerRankingStage": (
                self.winner_ranking_stage.value
                if self.winner_ranking_stage is not None
                else None
            ),
            "unresolvedReason": self.unresolved_reason,
        }


@dataclass(frozen=True)
class SemanticDecisionTrace:
    trace_id: str
    fixture_id: str
    query_hash: str
    line_id: str
    completion_stage: TraceCompletionStage
    catalog_fetched_at: str
    candidates: tuple[TraceCatalogCandidate, ...]
    quantity_context: TraceQuantityContext
    decision_context: TraceDecisionContext
    provider_decision: ProviderMachineDecision
    meaning_observations: tuple[TraceMeaningObservation, ...]
    variant_groups: tuple[TraceVariantGroup, ...]
    variant_status: VariantResolutionStatus
    selected_group_id: str | None
    variant_reason_codes: tuple[str, ...]
    semantic_eligible_offer_ids: tuple[str, ...]
    primary_eligible_offer_ids: tuple[str, ...]
    substitution_eligible_offer_ids: tuple[str, ...]
    rejected_candidates: tuple[RejectedCandidateTrace, ...]
    ranking_pools: tuple[RankingPoolTrace, ...]
    winner_offer_id: str | None
    unresolved_reason: str | None
    policy_versions: TracePolicyVersions
    runtime_counters: TraceRuntimeCounters

    def __post_init__(self) -> None:
        _safe_identifier(self.trace_id)
        _safe_identifier(self.fixture_id)
        _safe_identifier(self.line_id)
        canonical_timestamp = _canonical_catalog_timestamp(
            self.catalog_fetched_at,
            require_canonical=True,
        )
        if not isinstance(self.query_hash, str) or not _SHA256.fullmatch(
            self.query_hash
        ):
            _fail("query_hash_invalid")
        completion = _enum(
            self.completion_stage,
            TraceCompletionStage,
            "completion_stage_invalid",
        )
        if completion not in {
            TraceCompletionStage.RANKED,
            TraceCompletionStage.AWAITING_CLARIFICATION,
            TraceCompletionStage.TERMINAL_UNRESOLVED,
        }:
            _fail("completion_stage_invalid")
        status = _enum(
            self.variant_status,
            VariantResolutionStatus,
            "variant_status_invalid",
        )
        for collection, maximum in (
            (self.candidates, _MAX_TRACE_CANDIDATES),
            (self.meaning_observations, _MAX_TRACE_CANDIDATES),
            (self.variant_groups, _MAX_TRACE_GROUPS),
            (
                self.semantic_eligible_offer_ids,
                _MAX_TRACE_CANDIDATES,
            ),
            (
                self.primary_eligible_offer_ids,
                _MAX_TRACE_CANDIDATES,
            ),
            (
                self.substitution_eligible_offer_ids,
                _MAX_TRACE_SUBSTITUTIONS,
            ),
            (self.rejected_candidates, _MAX_TRACE_CANDIDATES),
            (self.ranking_pools, _MAX_TRACE_RANKING_POOLS),
            (
                self.variant_reason_codes,
                _MAX_TRACE_VARIANT_REASONS,
            ),
        ):
            _require_collection_bound(collection, maximum=maximum)
        candidates = tuple(sorted(self.candidates, key=lambda item: item.offer_id))
        observations = tuple(
            sorted(self.meaning_observations, key=lambda item: item.offer_id)
        )
        groups = tuple(sorted(self.variant_groups, key=lambda item: item.group_id))
        rejected = tuple(
            sorted(self.rejected_candidates, key=lambda item: item.offer_id)
        )
        ranking = tuple(
            sorted(
                self.ranking_pools,
                key=lambda item: _RANKING_STAGE_ORDER[item.stage],
            )
        )
        if self.winner_offer_id is not None:
            _safe_identifier(self.winner_offer_id)
        semantic_ids = tuple(sorted(self.semantic_eligible_offer_ids))
        primary_ids = tuple(sorted(self.primary_eligible_offer_ids))
        substitution_ids = tuple(sorted(self.substitution_eligible_offer_ids))
        raw_reasons = tuple(self.variant_reason_codes)
        if len(raw_reasons) != len(set(raw_reasons)):
            _fail("reason_code_invalid")
        reasons = tuple(sorted(raw_reasons))
        for reason in reasons:
            _safe_code(reason)
        if not set(reasons) <= _APP_VARIANT_REASON_CODES:
            _fail("reason_code_unsupported")
        if self.unresolved_reason is not None:
            _safe_code(self.unresolved_reason)
            if self.unresolved_reason not in _APP_UNRESOLVED_REASONS:
                _fail("reason_code_unsupported")
        object.__setattr__(self, "completion_stage", completion)
        object.__setattr__(self, "catalog_fetched_at", canonical_timestamp)
        object.__setattr__(self, "variant_status", status)
        object.__setattr__(self, "candidates", candidates)
        object.__setattr__(self, "meaning_observations", observations)
        object.__setattr__(self, "variant_groups", groups)
        object.__setattr__(self, "rejected_candidates", rejected)
        object.__setattr__(self, "ranking_pools", ranking)
        object.__setattr__(self, "semantic_eligible_offer_ids", semantic_ids)
        object.__setattr__(self, "primary_eligible_offer_ids", primary_ids)
        object.__setattr__(
            self,
            "substitution_eligible_offer_ids",
            substitution_ids,
        )
        object.__setattr__(self, "variant_reason_codes", reasons)
        self._validate_invariants()

    def _validate_invariants(self) -> None:
        catalog_ids = tuple(item.offer_id for item in self.candidates)
        catalog_set = set(catalog_ids)
        candidate_by_id = {
            item.offer_id: item for item in self.candidates
        }
        provider_by_id = {
            item.offer_id: item for item in self.provider_decision.matches
        }
        observation_by_id = {
            item.offer_id: item for item in self.meaning_observations
        }
        issues: list[str] = []
        if (
            self.provider_decision.contract_version
            != self.policy_versions.matcher_contract
        ):
            issues.append("policy_version_unsupported")
        if (
            self.provider_decision.status
            == VariantResolutionStatus.NO_SUITABLE_GROUP
            and self.variant_status
            != VariantResolutionStatus.NO_SUITABLE_GROUP
        ):
            issues.append("provider_status_inconsistent")
        if (
            self.provider_decision.status
            == VariantResolutionStatus.CLARIFICATION_REQUIRED
            and len(self.provider_decision.groups) < 2
        ):
            issues.append("provider_status_inconsistent")
        if (
            self.provider_decision.status
            == VariantResolutionStatus.CLARIFICATION_REQUIRED
            and self.variant_status == VariantResolutionStatus.RESOLVED
            and not (
                self.decision_context.allowed_group_ids
                or self.decision_context.choose_best
                or self.decision_context.szmzh_state_source
                == SzmzhStateSource.USER_ACTION
            )
        ):
            issues.append("provider_status_inconsistent")
        if (
            self.runtime_counters.provider_call_count
            != self.provider_decision.ai_call_count
        ):
            issues.append("runtime_counter_invalid")
        if len(catalog_set) != len(catalog_ids) or not catalog_ids:
            issues.append("offer_bijection_invalid")
        for sequence in (
            tuple(item.offer_id for item in self.provider_decision.matches),
            tuple(item.offer_id for item in self.meaning_observations),
        ):
            if len(sequence) != len(set(sequence)) or set(sequence) != catalog_set:
                issues.append("offer_bijection_invalid")
        provider_members = [
            item
            for group in self.provider_decision.groups
            for item in group.member_offer_ids
        ]
        if (
            len(provider_members) != len(set(provider_members))
            or set(provider_members) != catalog_set
        ):
            issues.append("provider_group_bijection_invalid")
        variant_members = [
            item
            for group in self.variant_groups
            for item in group.member_offer_ids
        ]
        if (
            len(variant_members) != len(set(variant_members))
            or set(variant_members) != catalog_set
        ):
            issues.append("variant_group_bijection_invalid")
        group_ids = {item.group_id for item in self.variant_groups}
        if len(group_ids) != len(self.variant_groups):
            issues.append("variant_group_bijection_invalid")

        observed_families = {
            item.family for item in self.meaning_observations
        }
        observed_family_code: str | None = None
        if (
            len(observed_families) != 1
            or not observed_families <= set(_TRACE_FAMILY_NAMES)
        ):
            issues.append("critical_meaning_consistency_invalid")
        else:
            observed_family_code = next(iter(observed_families))
            family = _TRACE_FAMILY_NAMES[observed_family_code]
            for offer_id, observation in observation_by_id.items():
                candidate = candidate_by_id.get(offer_id)
                if candidate is None:
                    continue
                expected = TraceMeaningObservation.from_app_policy(
                    family=family,
                    offer_id=offer_id,
                    name=candidate.name,
                )
                if (
                    observation.family != expected.family
                    or observation.variant_code != expected.variant_code
                    or observation.critical_meaning_status
                    != expected.critical_meaning_status
                    or observation.evidence_sources
                    != expected.evidence_sources
                ):
                    issues.append("critical_meaning_consistency_invalid")
        if observed_family_code == "milk":
            if (
                self.decision_context.effective_szmzh_state is None
                or self.decision_context.szmzh_state_source
                == SzmzhStateSource.NOT_APPLICABLE
                or self.decision_context.choose_best
            ):
                issues.append("decision_context_invalid")
        elif (
            self.decision_context.effective_szmzh_state is not None
            or self.decision_context.szmzh_state_source
            != SzmzhStateSource.NOT_APPLICABLE
        ):
            issues.append("decision_context_invalid")
        signals_by_id = {
            offer_id: CandidateSignalExtractor().extract(candidate.name)
            for offer_id, candidate in candidate_by_id.items()
        }
        effective_classification_by_id = {
            offer_id: _effective_trace_classification(
                family_code=observed_family_code,
                provider_classification=provider_match.classification,
                signals=signals_by_id[offer_id],
                decision_context=self.decision_context,
            )
            for offer_id, provider_match in provider_by_id.items()
            if offer_id in signals_by_id
        }
        if observed_family_code is not None:
            expected_variant_policy = (
                MILK_VARIANT_POLICY_VERSION
                if observed_family_code == "milk"
                else PRODUCT_VARIANT_RESOLVER_VERSION
            )
            if (
                self.policy_versions.variant_policy
                != expected_variant_policy
            ):
                issues.append("policy_version_mismatch")
            app_partition = {
                frozenset(group.member_offer_ids)
                for group in self.variant_groups
            }
            if observed_family_code in {
                "milk",
                "cucumber",
                "coffee",
                "fish",
            }:
                expected_by_variant: dict[str, set[str]] = {}
                for observation in self.meaning_observations:
                    expected_by_variant.setdefault(
                        observation.variant_code,
                        set(),
                    ).add(observation.offer_id)
                expected_partition = {
                    frozenset(member_ids)
                    for member_ids in expected_by_variant.values()
                }
                scoped_fish = (
                    observed_family_code == "fish"
                    and self.decision_context.choose_best
                )
                for group in self.variant_groups:
                    group_family = _TRACE_FAMILY_NAMES[
                        observed_family_code
                    ]
                    if (
                        scoped_fish
                        and group.group_id == self.selected_group_id
                    ):
                        group_family = "рыба:scoped-economic-choice"
                    if group.group_id != _group_id(
                        group_family,
                        group.member_offer_ids,
                    ):
                        issues.append(
                            "variant_group_consistency_invalid"
                        )
                scoped_reason_present = (
                    "scoped_fish_economic_choice_authorized"
                    in self.variant_reason_codes
                )
                if scoped_fish != scoped_reason_present:
                    issues.append("decision_context_invalid")
                if scoped_fish:
                    group_id_by_offer = {
                        offer_id: group.group_id
                        for group in self.variant_groups
                        for offer_id in group.member_offer_ids
                    }
                    if any(
                        len(
                            {
                                group_id_by_offer[offer_id]
                                for offer_id in member_ids
                            }
                        )
                        != 1
                        for member_ids in expected_by_variant.values()
                    ):
                        issues.append(
                            "variant_group_consistency_invalid"
                        )
                    for group in self.variant_groups:
                        codes = {
                            observation_by_id[offer_id].variant_code
                            for offer_id in group.member_offer_ids
                        }
                        if len(codes) <= 1:
                            continue
                        forms = {
                            code.split(":", 1)[0] for code in codes
                        }
                        if (
                            group.group_id != self.selected_group_id
                            or len(forms) != 1
                        ):
                            issues.append(
                                "variant_group_consistency_invalid"
                            )
                elif app_partition != expected_partition:
                    issues.append("variant_group_consistency_invalid")
                usable_variant_codes = {
                    group.variant_code
                    for group in self.variant_groups
                    if group.semantic_usable
                }
                if (
                    self.variant_status
                    == VariantResolutionStatus.CLARIFICATION_REQUIRED
                    and len(usable_variant_codes) < 2
                ):
                    issues.append("variant_group_consistency_invalid")
            elif observed_family_code == "other":
                if (
                    self.provider_decision.status
                    == VariantResolutionStatus.NO_SUITABLE_GROUP
                ):
                    expected_other_partition = {frozenset(catalog_set)}
                else:
                    expected_other_partition = {
                        frozenset(group.member_offer_ids)
                        for group in self.provider_decision.groups
                    }
                if app_partition != expected_other_partition:
                    issues.append("variant_group_consistency_invalid")
                if (
                    self.provider_decision.status
                    == VariantResolutionStatus.CLARIFICATION_REQUIRED
                    and (
                        self.variant_status
                        != VariantResolutionStatus.NO_SUITABLE_GROUP
                        or self.variant_reason_codes
                        != (
                            "unknown_family_clarification_is_not_supported",
                        )
                    )
                ):
                    issues.append("provider_status_inconsistent")
        if (
            self.variant_status
            == VariantResolutionStatus.CLARIFICATION_REQUIRED
            and sum(
                1 for group in self.variant_groups if group.semantic_usable
            )
            < 2
        ):
            issues.append("variant_group_consistency_invalid")

        for group in self.variant_groups:
            member_observations = [
                observation_by_id[offer_id]
                for offer_id in group.member_offer_ids
                if offer_id in observation_by_id
            ]
            if len(member_observations) != len(group.member_offer_ids):
                continue
            variant_codes = {
                item.variant_code for item in member_observations
            }
            expected_variant = (
                next(iter(variant_codes))
                if len(variant_codes) == 1
                else "mixed"
            )
            expected_status = (
                CriticalMeaningStatus.UNRESOLVED_CRITICAL
                if any(
                    item.critical_meaning_status
                    == CriticalMeaningStatus.UNRESOLVED_CRITICAL
                    for item in member_observations
                )
                else (
                    CriticalMeaningStatus.RESOLVED
                    if any(
                        item.critical_meaning_status
                        == CriticalMeaningStatus.RESOLVED
                        for item in member_observations
                    )
                    else CriticalMeaningStatus.NOT_APPLICABLE
                )
            )
            usable_classification = any(
                effective_classification_by_id.get(offer_id)
                in {
                    CandidateClassification.EXACT_MATCH.value,
                    CandidateClassification.ACCEPTABLE_SUBSTITUTE.value,
                }
                for offer_id in group.member_offer_ids
                if offer_id in provider_by_id
            )
            expected_rejections: tuple[str, ...] = ()
            if (
                expected_status
                == CriticalMeaningStatus.UNRESOLVED_CRITICAL
            ):
                expected_rejections = (
                    CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
                )
            elif not usable_classification:
                expected_rejections = ("classification_not_usable",)
            if (
                group.variant_code != expected_variant
                or group.critical_meaning_status != expected_status
                or group.semantic_usable != (not expected_rejections)
                or group.rejection_codes != expected_rejections
                or (
                    observed_family_code is not None
                    and requires_resolved_critical_variant_meaning(
                        _TRACE_FAMILY_NAMES[observed_family_code]
                    )
                    and len(variant_codes) != 1
                )
            ):
                issues.append("variant_group_consistency_invalid")

        group_by_id = {
            item.group_id: item for item in self.variant_groups
        }
        proposal_absence_is_observationally_possible = (
            _provider_projection_could_be_proposal_absent(
                self.provider_decision,
                catalog_count=len(catalog_set),
            )
        )
        expected_selected_group_id: str | None = None
        expected_variant_status: VariantResolutionStatus | None = None
        expected_variant_reason_options: set[tuple[str, ...]] | None = None
        if observed_family_code == "milk":
            request = (
                self.decision_context.milk_intent.to_policy_intent()
                if self.decision_context.milk_intent is not None
                else None
            )
            priorities: dict[str, int] = {}
            if request is not None:
                for group in self.variant_groups:
                    values = [
                        primary_group_priority(
                            request,
                            signals_by_id[offer_id],
                        )
                        for offer_id in group.member_offer_ids
                        if (
                            offer_id in signals_by_id
                            and effective_classification_by_id.get(offer_id)
                            not in {
                                CandidateClassification.DISTANT_ALTERNATIVE.value,
                                CandidateClassification.IRRELEVANT.value,
                            }
                        )
                    ]
                    usable_priorities = [
                        value for value in values if value is not None
                    ]
                    if usable_priorities:
                        priorities[group.group_id] = min(
                            usable_priorities
                        )
            allowed = set(self.decision_context.allowed_group_ids)
            if allowed:
                if not allowed <= group_ids:
                    issues.append("decision_context_invalid")
                priorities = {
                    group_id: priority
                    for group_id, priority in priorities.items()
                    if group_id in allowed
                }
            if priorities:
                expected_selected_group_id = min(
                    priorities,
                    key=lambda group_id: (
                        priorities[group_id],
                        group_id,
                    ),
                )
                expected_variant_status = VariantResolutionStatus.RESOLVED
            else:
                expected_variant_status = (
                    VariantResolutionStatus.NO_SUITABLE_GROUP
                )
            if (
                request is not None
                and request.szmzh_query_state
                == SzmzhQueryState.CLARIFICATION_REQUIRED
            ):
                expected_selected_group_id = None
                expected_variant_status = (
                    VariantResolutionStatus.CLARIFICATION_REQUIRED
                )
            milk_base_selected_group_id = expected_selected_group_id
            milk_base_status = expected_variant_status
            milk_base_reasons = ["milk_deterministic_policy_applied"]
            if (
                request is not None
                and milk_base_selected_group_id in group_by_id
            ):
                selected_group = group_by_id[
                    milk_base_selected_group_id
                ]
                selected_signals = signals_by_id[
                    selected_group.member_offer_ids[0]
                ]
                processing = selected_signals.processing_method
                milk_base_reasons.append(
                    f"selected_processing_{processing.value}"
                )
                if request.is_generic:
                    if processing == MilkProcessingMethod.PASTEURIZED:
                        milk_base_reasons.append(
                            "generic_milk_prefers_ordinary_processing"
                        )
                    elif processing == MilkProcessingMethod.UNKNOWN:
                        milk_base_reasons.append(
                            "generic_milk_processing_not_stated"
                        )
                    elif (
                        processing
                        == MilkProcessingMethod.ULTRA_PASTEURIZED
                        and priorities[milk_base_selected_group_id] >= 10
                    ):
                        milk_base_reasons.append(
                            "ordinary_milk_unavailable_ultra_fallback"
                        )
                else:
                    milk_base_reasons.append(
                        "explicit_milk_variant_respected"
                    )
            milk_base_reason_tuple = tuple(sorted(milk_base_reasons))
            typed_answer = bool(allowed) or (
                self.decision_context.szmzh_state_source
                == SzmzhStateSource.USER_ACTION
            )
            if (
                self.provider_decision.status
                == VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                expected_selected_group_id = None
                expected_variant_status = (
                    VariantResolutionStatus.NO_SUITABLE_GROUP
                )
            elif (
                self.provider_decision.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
                and not typed_answer
                and expected_variant_status
                != VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                expected_selected_group_id = None
                expected_variant_status = (
                    VariantResolutionStatus.CLARIFICATION_REQUIRED
                    if sum(
                        1
                        for group in self.variant_groups
                        if group.semantic_usable
                    )
                    >= 2
                    else VariantResolutionStatus.NO_SUITABLE_GROUP
                )
            if (
                self.provider_decision.status
                == VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                expected_variant_reason_options = {
                    ("provider_reported_no_suitable_group",)
                }
                if (
                    milk_base_status
                    == VariantResolutionStatus.NO_SUITABLE_GROUP
                    and proposal_absence_is_observationally_possible
                ):
                    # A v1.1 trace intentionally does not persist whether a
                    # proposal was absent. In that one indistinguishable case,
                    # provider status is synthesized from the app outcome.
                    expected_variant_reason_options.add(
                        milk_base_reason_tuple
                    )
            elif (
                self.provider_decision.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
                and not typed_answer
                and milk_base_status
                != VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                if (
                    milk_base_status
                    == VariantResolutionStatus.CLARIFICATION_REQUIRED
                ):
                    expected_variant_reason_options = {
                        milk_base_reason_tuple
                    }
                elif (
                    sum(
                        1
                        for group in self.variant_groups
                        if group.semantic_usable
                    )
                    >= 2
                ):
                    expected_variant_reason_options = {
                        ("provider_status_requires_clarification",)
                    }
                else:
                    expected_variant_reason_options = {
                        (
                            "clarification_has_fewer_than_two_safe_options",
                        )
                    }
            else:
                expected_variant_reason_options = {
                    milk_base_reason_tuple
                }
        elif observed_family_code in {"cucumber", "coffee", "fish"}:
            all_usable_ids = {
                group.group_id
                for group in self.variant_groups
                if group.semantic_usable
            }
            classification_usable_group_ids = {
                group.group_id
                for group in self.variant_groups
                if any(
                    effective_classification_by_id.get(offer_id)
                    in {
                        CandidateClassification.EXACT_MATCH.value,
                        CandidateClassification.ACCEPTABLE_SUBSTITUTE.value,
                    }
                    for offer_id in group.member_offer_ids
                )
            }
            allowed = set(self.decision_context.allowed_group_ids)
            if (
                allowed
                and not self.decision_context.choose_best
                and not allowed <= group_ids
            ):
                issues.append("decision_context_invalid")
            usable_ids = set(all_usable_ids)
            if allowed:
                usable_ids &= allowed
            usable_groups = [
                group
                for group in self.variant_groups
                if group.group_id in usable_ids
            ]

            def app_group_selection(
                *,
                force_clarification: bool,
            ) -> tuple[
                VariantResolutionStatus,
                str | None,
                tuple[str, ...],
            ]:
                if not usable_groups:
                    considered_ids = allowed or group_ids
                    critical_unresolved = any(
                        group.group_id in considered_ids
                        and group.group_id
                        in classification_usable_group_ids
                        and (
                            CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                            in group.rejection_codes
                        )
                        for group in self.variant_groups
                    )
                    return (
                        VariantResolutionStatus.NO_SUITABLE_GROUP,
                        None,
                        (
                            CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON
                            if critical_unresolved
                            else "no_suitable_semantic_group"
                        ,),
                    )
                if force_clarification:
                    if len(usable_groups) < 2:
                        return (
                            VariantResolutionStatus.NO_SUITABLE_GROUP,
                            None,
                            (
                                "clarification_has_fewer_than_two_safe_options",
                            ),
                        )
                    return (
                        VariantResolutionStatus.CLARIFICATION_REQUIRED,
                        None,
                        ("provider_status_requires_clarification",),
                    )
                if allowed and len(usable_groups) == 1:
                    return (
                        VariantResolutionStatus.RESOLVED,
                        usable_groups[0].group_id,
                        ("typed_user_variant_decision_applied",),
                    )
                requested_code = (
                    self.decision_context.requested_variant_code
                )
                if requested_code is not None:
                    matching = [
                        group
                        for group in usable_groups
                        if _trace_variant_code_matches(
                            group.variant_code,
                            requested_code,
                        )
                    ]
                    if len(matching) == 1:
                        return (
                            VariantResolutionStatus.RESOLVED,
                            matching[0].group_id,
                            (
                                "explicit_variant_selected_by_application",
                            ),
                        )
                    if not matching:
                        return (
                            VariantResolutionStatus.NO_SUITABLE_GROUP,
                            None,
                            ("explicit_variant_not_found",),
                        )
                    return (
                        VariantResolutionStatus.CLARIFICATION_REQUIRED,
                        None,
                        ("multiple_groups_match_explicit_variant",),
                    )
                if len(usable_groups) == 1:
                    return (
                        VariantResolutionStatus.RESOLVED,
                        usable_groups[0].group_id,
                        ("single_suitable_group_selected",),
                    )
                return (
                    VariantResolutionStatus.CLARIFICATION_REQUIRED,
                    None,
                    ("multiple_meanings_require_clarification",),
                )

            (
                app_status_without_provider_override,
                app_selected_without_provider_override,
                app_reasons_without_provider_override,
            ) = app_group_selection(force_clarification=False)
            if (
                self.provider_decision.status
                == VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                expected_variant_status = (
                    VariantResolutionStatus.NO_SUITABLE_GROUP
                )
                expected_variant_reason_options = {
                    ("provider_reported_no_suitable_group",)
                }
                if (
                    app_status_without_provider_override
                    == VariantResolutionStatus.NO_SUITABLE_GROUP
                    and proposal_absence_is_observationally_possible
                ):
                    # As for milk, v1.1 cannot distinguish an absent proposal
                    # from an explicit provider terminal status.
                    expected_variant_reason_options.add(
                        app_reasons_without_provider_override
                    )
            elif self.decision_context.choose_best:
                expected_by_variant: dict[str, set[str]] = {}
                for observation in self.meaning_observations:
                    expected_by_variant.setdefault(
                        observation.variant_code,
                        set(),
                    ).add(observation.offer_id)
                reconstructed_groups = {
                    _group_id(
                        _TRACE_FAMILY_NAMES[observed_family_code],
                        member_ids,
                    ): member_ids
                    for member_ids in expected_by_variant.values()
                }
                reconstructed_usable_groups = {
                    group_id
                    for group_id, member_ids in reconstructed_groups.items()
                    if any(
                        effective_classification_by_id.get(offer_id)
                        not in {
                            CandidateClassification.DISTANT_ALTERNATIVE.value,
                            CandidateClassification.IRRELEVANT.value,
                        }
                        for offer_id in member_ids
                    )
                }
                if (
                    observed_family_code != "fish"
                    or not allowed
                    or not allowed <= set(reconstructed_groups)
                    or not allowed <= reconstructed_usable_groups
                ):
                    issues.append("decision_context_invalid")
                else:
                    expected_members = set().union(
                        *(
                            reconstructed_groups[group_id]
                            for group_id in allowed
                        )
                    )
                    expected_scoped_group_id = _group_id(
                        "рыба:scoped-economic-choice",
                        expected_members,
                    )
                    selected = group_by_id.get(expected_scoped_group_id)
                    if (
                        selected is None
                        or self.selected_group_id
                        != expected_scoped_group_id
                        or set(selected.member_offer_ids)
                        != expected_members
                    ):
                        issues.append("selected_group_eligibility_invalid")
                    expected_selected_group_id = (
                        expected_scoped_group_id
                    )
                    expected_variant_status = (
                        VariantResolutionStatus.RESOLVED
                    )
                    expected_variant_reason_options = {
                        ("scoped_fish_economic_choice_authorized",)
                    }
            else:
                force_clarification = (
                    self.provider_decision.status
                    == VariantResolutionStatus.CLARIFICATION_REQUIRED
                    and not allowed
                )
                (
                    expected_variant_status,
                    expected_selected_group_id,
                    expected_reasons,
                ) = app_group_selection(
                    force_clarification=force_clarification
                )
                expected_variant_reason_options = {expected_reasons}
                if (
                    self.provider_decision.status
                    == VariantResolutionStatus.CLARIFICATION_REQUIRED
                    and proposal_absence_is_observationally_possible
                    and app_status_without_provider_override
                    == expected_variant_status
                    and app_selected_without_provider_override
                    == expected_selected_group_id
                ):
                    expected_variant_reason_options.add(
                        app_reasons_without_provider_override
                    )
        elif observed_family_code == "other":
            if (
                self.decision_context.choose_best
                or self.decision_context.requested_variant_code is not None
                or self.decision_context.milk_intent is not None
                or self.decision_context.szmzh_state_source
                != SzmzhStateSource.NOT_APPLICABLE
            ):
                issues.append("decision_context_invalid")
            allowed = set(self.decision_context.allowed_group_ids)
            if allowed and not allowed <= group_ids:
                issues.append("decision_context_invalid")
            usable_groups = [
                group
                for group in self.variant_groups
                if group.semantic_usable
                and (not allowed or group.group_id in allowed)
            ]
            if (
                self.provider_decision.status
                == VariantResolutionStatus.NO_SUITABLE_GROUP
            ):
                expected_variant_status = (
                    VariantResolutionStatus.NO_SUITABLE_GROUP
                )
                expected_variant_reason_options = {
                    ("provider_reported_no_suitable_group",),
                }
                if proposal_absence_is_observationally_possible:
                    expected_variant_reason_options.add(
                        ("variant_proposal_unavailable",)
                    )
            elif (
                self.provider_decision.status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
            ):
                expected_variant_status = (
                    VariantResolutionStatus.NO_SUITABLE_GROUP
                )
                expected_variant_reason_options = {
                    (
                        "unknown_family_clarification_is_not_supported",
                    )
                }
            elif not usable_groups:
                expected_variant_status = (
                    VariantResolutionStatus.NO_SUITABLE_GROUP
                )
                expected_variant_reason_options = {
                    ("no_suitable_semantic_group",)
                }
            elif allowed and len(usable_groups) == 1:
                expected_selected_group_id = usable_groups[0].group_id
                expected_variant_status = VariantResolutionStatus.RESOLVED
                expected_variant_reason_options = {
                    ("typed_user_variant_decision_applied",)
                }
            elif len(usable_groups) == 1:
                expected_selected_group_id = usable_groups[0].group_id
                expected_variant_status = VariantResolutionStatus.RESOLVED
                expected_variant_reason_options = {
                    ("single_suitable_group_selected",)
                }
            else:
                expected_variant_status = (
                    VariantResolutionStatus.CLARIFICATION_REQUIRED
                )
                expected_variant_reason_options = {
                    ("multiple_meanings_require_clarification",)
                }
        if (
            expected_variant_status is not None
            and (
                self.variant_status != expected_variant_status
                or self.selected_group_id != expected_selected_group_id
            )
        ):
            issues.append("variant_status_invalid")
        if (
            expected_variant_reason_options is not None
            and self.variant_reason_codes
            not in expected_variant_reason_options
        ):
            issues.append("variant_reason_outcome_invalid")
        expected_unresolved_reason = _derive_unresolved_reason(
            winner_offer_id=self.winner_offer_id,
            variant_status=self.variant_status,
            variant_reason_codes=self.variant_reason_codes,
        )
        if self.unresolved_reason != expected_unresolved_reason:
            issues.append("unresolved_reason_invalid")
        if self.variant_status == VariantResolutionStatus.RESOLVED:
            if self.selected_group_id not in group_ids:
                issues.append("variant_status_invalid")
            elif not group_by_id[self.selected_group_id].semantic_usable:
                issues.append("selected_group_eligibility_invalid")
        elif self.selected_group_id is not None:
            issues.append("variant_status_invalid")

        for values in (
            self.semantic_eligible_offer_ids,
            self.primary_eligible_offer_ids,
            self.substitution_eligible_offer_ids,
        ):
            if len(values) != len(set(values)):
                issues.append("eligibility_bijection_invalid")
        semantic = set(self.semantic_eligible_offer_ids)
        rejected_ids = [item.offer_id for item in self.rejected_candidates]
        if (
            semantic & set(rejected_ids)
            or semantic | set(rejected_ids) != catalog_set
            or len(rejected_ids) != len(set(rejected_ids))
        ):
            issues.append("eligibility_partition_invalid")
        primary = set(self.primary_eligible_offer_ids)
        substitutions = set(self.substitution_eligible_offer_ids)
        if (
            not primary <= semantic
            or not substitutions <= semantic
            or primary & substitutions
        ):
            issues.append("eligibility_partition_invalid")
        if any(
            effective_classification_by_id.get(offer_id)
            != CandidateClassification.ACCEPTABLE_SUBSTITUTE.value
            for offer_id in substitutions
        ):
            issues.append("substitution_policy_invalid")
        unusable_ids = {
            offer_id
            for group in self.variant_groups
            if not group.semantic_usable
            for offer_id in group.member_offer_ids
        }
        if unusable_ids & semantic:
            issues.append("selected_group_eligibility_invalid")
        selected_group_ids: set[str] = set()
        if self.selected_group_id in group_by_id:
            selected_group_ids = set(
                group_by_id[self.selected_group_id].member_offer_ids
            )
            if (
                not selected_group_ids <= semantic
                or not set(self.primary_eligible_offer_ids)
                <= selected_group_ids
            ):
                issues.append("selected_group_eligibility_invalid")
        if semantic != selected_group_ids | substitutions:
            issues.append("eligibility_partition_invalid")
        if (
            observed_family_code is not None
            and observed_family_code != "milk"
            and not substitutions <= selected_group_ids
        ):
            issues.append("substitution_policy_invalid")
        if self.variant_status in {
            VariantResolutionStatus.CLARIFICATION_REQUIRED,
            VariantResolutionStatus.NO_SUITABLE_GROUP,
        } and semantic:
            issues.append("selected_group_eligibility_invalid")
        reconstructed_quantity_context: TraceQuantityContext | None = None
        if (
            self.quantity_context.kind
            != QuantityAssumptionKind.EXPLICIT_REQUESTED_QUANTITY
        ):
            quantity_scope_ids = set(catalog_set)
            if (
                observed_family_code is not None
                and requires_resolved_critical_variant_meaning(
                    _TRACE_FAMILY_NAMES[observed_family_code]
                )
            ):
                quantity_scope_ids = set(selected_group_ids)
            reconstructed_quantity_context = (
                _reconstruct_derived_quantity_context(
                    candidates=self.candidates,
                    effective_classification_by_id=(
                        effective_classification_by_id
                    ),
                    scoped_offer_ids=quantity_scope_ids,
                )
            )
            if self.quantity_context != reconstructed_quantity_context:
                issues.append("quantity_context_replay_invalid")
        rejected_by_id = {
            item.offer_id: item for item in self.rejected_candidates
        }
        for offer_id, rejected_item in rejected_by_id.items():
            group = next(
                (
                    candidate_group
                    for candidate_group in self.variant_groups
                    if offer_id in candidate_group.member_offer_ids
                ),
                None,
            )
            if group is None:
                continue
            if group.rejection_codes:
                expected_reasons = group.rejection_codes
            elif (
                self.variant_status
                == VariantResolutionStatus.CLARIFICATION_REQUIRED
            ):
                expected_reasons = ("clarification_required",)
            else:
                expected_reasons = ("variant_group_not_selected",)
            if rejected_item.reason_codes != expected_reasons:
                issues.append("rejection_reason_invalid")
        unresolved_critical = {
            item.offer_id
            for item in self.meaning_observations
            if item.critical_meaning_status
            == CriticalMeaningStatus.UNRESOLVED_CRITICAL
        }
        ranking_ids = {
            entry.offer_id
            for pool in self.ranking_pools
            for entry in pool.entries
        }
        ranking_id_sequence = [
            entry.offer_id
            for pool in self.ranking_pools
            for entry in pool.entries
        ]
        if len(ranking_id_sequence) != len(set(ranking_id_sequence)):
            issues.append("ranking_offer_bijection_invalid")
        if (
            unresolved_critical & semantic
            or unresolved_critical & ranking_ids
            or self.winner_offer_id in unresolved_critical
        ):
            issues.append("critical_meaning_eligibility_invalid")
        if not ranking_ids <= semantic:
            issues.append("ranking_eligibility_invalid")
        definitely_rankable_ids: set[str] = set()
        definitely_primary_ids: set[str] = set()
        acceptable_fallback_is_proven = (
            bool(self.decision_context.allowed_group_ids)
            or self.decision_context.szmzh_state_source
            == SzmzhStateSource.USER_ACTION
            or (
                observed_family_code == "milk"
                and self.decision_context.milk_intent is not None
                and self.decision_context.milk_intent.to_policy_intent().is_generic
            )
        )

        def material_ranking_is_authorized(signals: Any) -> bool:
            material_signal = signals.milk_fat_substitute
            if material_signal not in {
                MilkFatSubstitute.CONTAINS,
                MilkFatSubstitute.SUSPECTED,
            }:
                return True
            state = self.decision_context.effective_szmzh_state
            if observed_family_code != "milk":
                return (
                    self.decision_context.allow_material_substitutions
                )
            if state is None:
                return False
            if state == SzmzhQueryState.REQUIRED:
                return material_signal == MilkFatSubstitute.CONTAINS
            return (
                self.decision_context.allow_material_substitutions
                and state
                not in {
                    SzmzhQueryState.FORBIDDEN,
                    SzmzhQueryState.CLARIFICATION_REQUIRED,
                }
            )

        definitely_fallback_rankable_ids: set[str] = set()
        for offer_id in selected_group_ids:
            candidate = candidate_by_id.get(offer_id)
            provider_match = provider_by_id.get(offer_id)
            effective_classification = (
                effective_classification_by_id.get(offer_id)
            )
            if (
                candidate is None
                or provider_match is None
                or not candidate.available
                or effective_classification
                not in {
                    CandidateClassification.EXACT_MATCH.value,
                    CandidateClassification.ACCEPTABLE_SUBSTITUTE.value,
                }
            ):
                continue
            signals = CandidateSignalExtractor().extract(candidate.name)
            if material_ranking_is_authorized(signals):
                if (
                    effective_classification
                    == CandidateClassification.EXACT_MATCH.value
                ):
                    definitely_rankable_ids.add(offer_id)
                    definitely_fallback_rankable_ids.add(offer_id)
                    if (
                        _candidate_exact_unit_price(candidate) is not None
                        and self.quantity_context.candidate_is_comparable(
                            candidate
                        )
                    ):
                        definitely_primary_ids.add(offer_id)
                elif acceptable_fallback_is_proven:
                    definitely_fallback_rankable_ids.add(offer_id)
        if (
            reconstructed_quantity_context is not None
            and definitely_primary_ids != primary
        ):
            issues.append("primary_eligibility_invalid")
        elif not definitely_primary_ids <= primary:
            issues.append("primary_eligibility_invalid")
        for offer_id in primary:
            provider_match = provider_by_id.get(offer_id)
            candidate = candidate_by_id.get(offer_id)
            if (
                provider_match is not None
                and effective_classification_by_id.get(offer_id)
                != CandidateClassification.EXACT_MATCH.value
            ):
                issues.append("primary_eligibility_invalid")
            if candidate is not None:
                signals = CandidateSignalExtractor().extract(candidate.name)
                if not material_ranking_is_authorized(signals):
                    issues.append("primary_eligibility_invalid")
        if self.winner_offer_id is not None:
            winner_candidate = candidate_by_id.get(self.winner_offer_id)
            if winner_candidate is not None:
                winner_signals = CandidateSignalExtractor().extract(
                    winner_candidate.name
                )
                if not material_ranking_is_authorized(winner_signals):
                    issues.append("primary_eligibility_invalid")
        ranking_stages = [pool.stage for pool in self.ranking_pools]
        if len(ranking_stages) != len(set(ranking_stages)):
            issues.append("ranking_stage_bijection_invalid")
        if any(not pool.entries for pool in self.ranking_pools):
            issues.append("ranking_winner_pool_invalid")

        for pool in self.ranking_pools:
            pool_ids = {entry.offer_id for entry in pool.entries}
            if pool.stage == RankingStage.SUBSTITUTION:
                if not pool_ids <= set(
                    self.substitution_eligible_offer_ids
                ):
                    issues.append("ranking_eligibility_invalid")
            else:
                if not pool_ids <= selected_group_ids:
                    issues.append("ranking_eligibility_invalid")
                if (
                    pool.stage == RankingStage.PRIMARY
                    and not pool_ids
                    <= set(self.primary_eligible_offer_ids)
                ):
                    issues.append("ranking_eligibility_invalid")
            for entry in pool.entries:
                candidate = candidate_by_id.get(entry.offer_id)
                provider_match = provider_by_id.get(entry.offer_id)
                if candidate is None or provider_match is None:
                    continue
                if effective_classification_by_id.get(entry.offer_id) not in {
                    CandidateClassification.EXACT_MATCH.value,
                    CandidateClassification.ACCEPTABLE_SUBSTITUTE.value,
                }:
                    issues.append("ranking_classification_invalid")
                if (
                    pool.stage == RankingStage.SUBSTITUTION
                    and effective_classification_by_id.get(entry.offer_id)
                    != CandidateClassification.ACCEPTABLE_SUBSTITUTE.value
                ):
                    issues.append("substitution_policy_invalid")
                if (
                    pool.stage == RankingStage.PRIMARY
                    and entry.comparable_rank != 0
                ):
                    issues.append("ranking_key_invalid")
                if (
                    entry.package_price_rub
                    != candidate.package_price_rub
                    or entry.unit_price_rub
                    != _candidate_exact_unit_price(candidate)
                    or entry.comparable_rank
                    != (
                        0
                        if self.quantity_context.candidate_is_comparable(
                            candidate
                        )
                        else 1
                    )
                    or entry.semantic_score
                    != provider_match.semantic_score
                    or not candidate.available
                ):
                    issues.append("ranking_key_source_mismatch")

        winner_pools = [
            pool
            for pool in self.ranking_pools
            if pool.stage != RankingStage.SUBSTITUTION and pool.entries
        ]
        substitution_pools = [
            pool
            for pool in self.ranking_pools
            if pool.stage == RankingStage.SUBSTITUTION
        ]
        if self.winner_offer_id is not None:
            winner_match = provider_by_id.get(self.winner_offer_id)
            winner_fallback_rankable_ids = set(
                definitely_fallback_rankable_ids
            )
            if (
                winner_match is not None
                and effective_classification_by_id.get(
                    self.winner_offer_id
                )
                == CandidateClassification.ACCEPTABLE_SUBSTITUTE.value
            ):
                for offer_id in selected_group_ids:
                    candidate = candidate_by_id.get(offer_id)
                    provider_match = provider_by_id.get(offer_id)
                    if (
                        candidate is None
                        or provider_match is None
                        or not candidate.available
                        or effective_classification_by_id.get(offer_id)
                        != CandidateClassification.ACCEPTABLE_SUBSTITUTE.value
                    ):
                        continue
                    signals = CandidateSignalExtractor().extract(
                        candidate.name
                    )
                    if material_ranking_is_authorized(signals):
                        winner_fallback_rankable_ids.add(offer_id)
            if (
                len(winner_pools) != 1
                or winner_pools[0].entries[0].offer_id
                != self.winner_offer_id
            ):
                issues.append("ranking_winner_pool_invalid")
            else:
                winner_pool = winner_pools[0]
                winner_entry = winner_pool.entries[0]
                expected_winner_stage = (
                    RankingStage.PRIMARY
                    if primary
                    else (
                        RankingStage.QUANTITY_FALLBACK
                        if winner_entry.unit_price_rub is None
                        else RankingStage.PACKAGE_FALLBACK
                    )
                )
                if winner_pool.stage != expected_winner_stage:
                    issues.append("ranking_stage_invalid")
                if (
                    winner_pool.stage == RankingStage.PRIMARY
                    and {
                        entry.offer_id for entry in winner_pool.entries
                    }
                    != primary
                ):
                    issues.append("ranking_pool_incomplete")
                if (
                    winner_pool.stage
                    in {
                        RankingStage.QUANTITY_FALLBACK,
                        RankingStage.PACKAGE_FALLBACK,
                    }
                    and not winner_fallback_rankable_ids
                    <= {
                        entry.offer_id
                        for entry in winner_pool.entries
                    }
                ):
                    issues.append("ranking_pool_incomplete")
                if (
                    winner_pool.stage != RankingStage.PRIMARY
                    and any(
                        entry.offer_id in definitely_rankable_ids
                        and entry.unit_price_rub is not None
                        and entry.comparable_rank == 0
                        for entry in winner_pool.entries
                    )
                ):
                    issues.append("primary_eligibility_invalid")
        elif self.ranking_pools:
            issues.append("ranking_winner_pool_invalid")
        if self.substitution_eligible_offer_ids:
            if (
                self.winner_offer_id is None
                or len(winner_pools) != 1
                or len(substitution_pools) != 1
                or {
                    entry.offer_id
                    for entry in substitution_pools[0].entries
                }
                != set(self.substitution_eligible_offer_ids)
            ):
                issues.append("ranking_winner_pool_invalid")
        elif substitution_pools:
            issues.append("ranking_winner_pool_invalid")

        if self.completion_stage == TraceCompletionStage.RANKED:
            if (
                self.winner_offer_id is None
                or self.variant_status != VariantResolutionStatus.RESOLVED
                or self.unresolved_reason is not None
            ):
                issues.append("completion_outcome_invalid")
        elif (
            self.completion_stage
            == TraceCompletionStage.AWAITING_CLARIFICATION
        ):
            if (
                self.winner_offer_id is not None
                or self.ranking_pools
                or self.variant_status
                != VariantResolutionStatus.CLARIFICATION_REQUIRED
                or self.unresolved_reason != "clarification_required"
            ):
                issues.append("completion_outcome_invalid")
        elif (
            self.winner_offer_id is not None
            or self.ranking_pools
            or self.primary_eligible_offer_ids
            or self.variant_status
            == VariantResolutionStatus.CLARIFICATION_REQUIRED
            or self.unresolved_reason == "clarification_required"
            or self.unresolved_reason is None
            or (
                self.variant_status == VariantResolutionStatus.RESOLVED
                and definitely_fallback_rankable_ids
            )
        ):
            issues.append("completion_outcome_invalid")
        if issues:
            raise TraceValidationError(tuple(dict.fromkeys(issues)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": SEMANTIC_TRACE_SCHEMA_VERSION,
            "traceId": self.trace_id,
            "fixtureId": self.fixture_id,
            "queryHash": self.query_hash,
            "lineId": self.line_id,
            "completionStage": self.completion_stage.value,
            "catalogFetchedAt": self.catalog_fetched_at,
            "candidates": [item.to_dict() for item in self.candidates],
            "quantityContext": self.quantity_context.to_dict(),
            "decisionContext": self.decision_context.to_dict(),
            "providerDecision": self.provider_decision.to_dict(),
            "meaningObservations": [
                item.to_dict() for item in self.meaning_observations
            ],
            "variantGroups": [item.to_dict() for item in self.variant_groups],
            "variantStatus": self.variant_status.value,
            "selectedGroupId": self.selected_group_id,
            "variantReasonCodes": list(self.variant_reason_codes),
            "semanticEligibleOfferIds": list(
                self.semantic_eligible_offer_ids
            ),
            "primaryEligibleOfferIds": list(
                self.primary_eligible_offer_ids
            ),
            "substitutionEligibleOfferIds": list(
                self.substitution_eligible_offer_ids
            ),
            "rejectedCandidates": [
                item.to_dict() for item in self.rejected_candidates
            ],
            "rankingPools": [item.to_dict() for item in self.ranking_pools],
            "winnerOfferId": self.winner_offer_id,
            "unresolvedReason": self.unresolved_reason,
            "policyVersions": self.policy_versions.to_dict(),
            "runtimeCounters": self.runtime_counters.to_dict(),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "SemanticDecisionTrace":
        value = _mapping(raw)
        _required_fields(
            value,
            {
                "schemaVersion",
                "traceId",
                "fixtureId",
                "queryHash",
                "lineId",
                "completionStage",
                "catalogFetchedAt",
                "candidates",
                "quantityContext",
                "decisionContext",
                "providerDecision",
                "meaningObservations",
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
                "policyVersions",
                "runtimeCounters",
            },
        )
        if value["schemaVersion"] != SEMANTIC_TRACE_SCHEMA_VERSION:
            _fail("schema_version_invalid")
        raw_winner = value["winnerOfferId"]
        parsed = cls(
            trace_id=_safe_identifier(value["traceId"]),
            fixture_id=_safe_identifier(value["fixtureId"]),
            query_hash=value["queryHash"],
            line_id=_safe_identifier(value["lineId"]),
            completion_stage=_enum(
                value["completionStage"],
                TraceCompletionStage,
                "completion_stage_invalid",
            ),
            catalog_fetched_at=_string(
                value["catalogFetchedAt"],
                issue="catalog_timestamp_invalid",
                maximum=64,
                allow_empty=False,
            ),
            candidates=tuple(
                TraceCatalogCandidate.from_dict(item)
                for item in _bounded_sequence(
                    value["candidates"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            ),
            quantity_context=TraceQuantityContext.from_dict(
                value["quantityContext"]
            ),
            decision_context=TraceDecisionContext.from_dict(
                value["decisionContext"]
            ),
            provider_decision=ProviderMachineDecision.from_dict(
                value["providerDecision"]
            ),
            meaning_observations=tuple(
                TraceMeaningObservation.from_dict(item)
                for item in _bounded_sequence(
                    value["meaningObservations"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            ),
            variant_groups=tuple(
                TraceVariantGroup.from_dict(item)
                for item in _bounded_sequence(
                    value["variantGroups"],
                    maximum=_MAX_TRACE_GROUPS,
                )
            ),
            variant_status=_enum(
                value["variantStatus"],
                VariantResolutionStatus,
                "variant_status_invalid",
            ),
            selected_group_id=(
                None
                if value["selectedGroupId"] is None
                else _safe_identifier(value["selectedGroupId"])
            ),
            variant_reason_codes=tuple(
                _safe_code(item)
                for item in _bounded_sequence(
                    value["variantReasonCodes"],
                    maximum=_MAX_TRACE_VARIANT_REASONS,
                )
            ),
            semantic_eligible_offer_ids=tuple(
                _safe_identifier(item)
                for item in _bounded_sequence(
                    value["semanticEligibleOfferIds"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            ),
            primary_eligible_offer_ids=tuple(
                _safe_identifier(item)
                for item in _bounded_sequence(
                    value["primaryEligibleOfferIds"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            ),
            substitution_eligible_offer_ids=tuple(
                _safe_identifier(item)
                for item in _bounded_sequence(
                    value["substitutionEligibleOfferIds"],
                    maximum=_MAX_TRACE_SUBSTITUTIONS,
                )
            ),
            rejected_candidates=tuple(
                RejectedCandidateTrace.from_dict(item)
                for item in _bounded_sequence(
                    value["rejectedCandidates"],
                    maximum=_MAX_TRACE_CANDIDATES,
                )
            ),
            ranking_pools=tuple(
                RankingPoolTrace.from_dict(item)
                for item in _bounded_sequence(
                    value["rankingPools"],
                    maximum=_MAX_TRACE_RANKING_POOLS,
                )
            ),
            winner_offer_id=(
                None
                if raw_winner is None
                else _safe_identifier(raw_winner)
            ),
            unresolved_reason=(
                None
                if value["unresolvedReason"] is None
                else _safe_code(value["unresolvedReason"])
            ),
            policy_versions=TracePolicyVersions.from_dict(
                value["policyVersions"]
            ),
            runtime_counters=TraceRuntimeCounters.from_dict(
                value["runtimeCounters"]
            ),
        )
        if parsed.winner_offer_id != raw_winner:
            _fail("ranking_winner_invalid")
        return parsed

    def to_canonical_json_bytes(self) -> bytes:
        return canonical_trace_bytes(self)

    def semantic_projection(self) -> dict[str, Any]:
        return {
            "schemaVersion": SEMANTIC_TRACE_SCHEMA_VERSION,
            "fixtureId": self.fixture_id,
            "queryHash": self.query_hash,
            "lineId": self.line_id,
            "candidates": [item.semantic_dict() for item in self.candidates],
            "decisionContext": self.decision_context.to_dict(),
            "providerDecision": self.provider_decision.semantic_dict(),
            "meaningObservations": [
                item.to_dict() for item in self.meaning_observations
            ],
            "variantGroups": [item.to_dict() for item in self.variant_groups],
            "variantStatus": self.variant_status.value,
            "selectedGroupId": self.selected_group_id,
            "variantReasonCodes": list(self.variant_reason_codes),
            "semanticEligibleOfferIds": list(
                self.semantic_eligible_offer_ids
            ),
            "primaryEligibleOfferIds": list(
                self.primary_eligible_offer_ids
            ),
            "substitutionEligibleOfferIds": list(
                self.substitution_eligible_offer_ids
            ),
            "rejectedCandidates": [
                item.to_dict() for item in self.rejected_candidates
            ],
            "policyVersions": self.policy_versions.to_dict(),
        }


def canonical_trace_bytes(
    value: SemanticDecisionTrace | Mapping[str, Any],
) -> bytes:
    trace = (
        value
        if isinstance(value, SemanticDecisionTrace)
        else SemanticDecisionTrace.from_dict(value)
    )
    return (
        json.dumps(
            trace.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def replay_semantic_decision_trace(
    value: SemanticDecisionTrace | Mapping[str, Any],
) -> SemanticReplayResult:
    trace = (
        value
        if isinstance(value, SemanticDecisionTrace)
        else SemanticDecisionTrace.from_dict(value)
    )
    winner_stage: RankingStage | None = None
    if trace.winner_offer_id is not None:
        for pool in trace.ranking_pools:
            if pool.entries and pool.entries[0].offer_id == trace.winner_offer_id:
                winner_stage = pool.stage
                break
        if winner_stage is None:
            _fail("ranking_winner_invalid")
    return SemanticReplayResult(
        variant_status=trace.variant_status,
        selected_group_id=trace.selected_group_id,
        semantic_eligible_offer_ids=trace.semantic_eligible_offer_ids,
        rejected_offer_ids=tuple(
            item.offer_id for item in trace.rejected_candidates
        ),
        winner_offer_id=trace.winner_offer_id,
        winner_ranking_stage=winner_stage,
        unresolved_reason=trace.unresolved_reason,
    )


def _ranking_entry(candidate: EvaluatedCandidate) -> RankingKeyTrace:
    unit_price = _evaluated_candidate_exact_unit_price(candidate)
    return RankingKeyTrace(
        offer_id=candidate.offer_id,
        comparable_rank=0 if candidate.comparable_for_primary else 1,
        unit_price_missing_rank=(
            0 if unit_price is not None else 1
        ),
        unit_price_rub=unit_price,
        package_price_rub=candidate.package_price_rub,
        semantic_score=candidate.semantic_score,
    )


def _evaluated_candidate_exact_unit_price(
    candidate: EvaluatedCandidate,
) -> Decimal | None:
    if (
        candidate.unit_price_exact_rub is None
        or candidate.package_quantity is None
    ):
        return None
    try:
        with localcontext() as context:
            context.prec = _TRACE_DECIMAL_PRECISION
            return (
                candidate.package_price_rub
                / candidate.package_quantity.quantity
            )
    except (DecimalException, ZeroDivisionError):
        _fail("ranking_key_invalid")


def _candidate_exact_unit_price(
    candidate: TraceCatalogCandidate,
) -> Decimal | None:
    if (
        candidate.quantity_status
        in {
            QuantityStatus.CONFLICT.value,
            QuantityStatus.UNKNOWN.value,
        }
        or candidate.normalized_quantity is None
        or candidate.normalized_unit is None
    ):
        return None
    try:
        with localcontext() as context:
            context.prec = _TRACE_DECIMAL_PRECISION
            return candidate.package_price_rub / candidate.normalized_quantity
    except (DecimalException, ZeroDivisionError):
        _fail("ranking_key_invalid")


def build_semantic_decision_trace(
    *,
    trace_id: str,
    fixture_id: str,
    line_id: str,
    normalized_products: Sequence[NormalizedCatalogOffer],
    matcher_run: MatcherRun,
    recommendation: ItemRecommendationResult,
    catalog_request_count: int,
    catalog_retries: int = 0,
    provider_retries: int = 0,
) -> SemanticDecisionTrace:
    """Project existing trusted models without affecting their decisions."""

    if any(
        item.meaning_evidence is not None
        for item in recommendation.evaluated_candidates
    ):
        _fail("provider_category_trace_required")

    policy = recommendation.policy
    if (
        policy.primary_classifications
        != (CandidateClassification.EXACT_MATCH,)
        or policy.substitution_classifications
        != (CandidateClassification.ACCEPTABLE_SUBSTITUTE,)
        or policy.comparable_quantity_tolerance_percent
        != Decimal("25")
        or policy.preferred_unit_basis is not None
        or policy.baseline_offer_id is not None
        or policy.maximum_alternatives != 5
        or policy.deterministic_tie_breaking is not True
    ):
        _fail("policy_configuration_unsupported")
    products = tuple(normalized_products)
    if not products:
        _fail("catalog_context_invalid")
    for item in products:
        try:
            _string(
                item.source,
                issue="catalog_context_invalid",
                maximum=160,
                allow_empty=False,
            )
            _string(
                item.store_id,
                issue="catalog_context_invalid",
                maximum=128,
                allow_empty=False,
            )
            _string(
                item.retailer_slug,
                issue="catalog_context_invalid",
                maximum=160,
                allow_empty=False,
            )
            _string(
                item.query,
                issue="catalog_context_invalid",
                maximum=1000,
                allow_empty=False,
            )
        except AttributeError:
            _fail("catalog_context_invalid")
    canonical_timestamps = tuple(
        _canonical_catalog_timestamp(
            item.fetched_at,
            require_canonical=False,
        )
        for item in products
    )
    catalog_contexts = {
        (
            item.source,
            item.store_id,
            item.retailer_slug,
            item.query,
            canonical_timestamp,
        )
        for item, canonical_timestamp in zip(
            products,
            canonical_timestamps,
            strict=True,
        )
    }
    if (
        len(catalog_contexts) != 1
        or products[0].query != recommendation.intent.original_query
        or matcher_run.shopping_intent.original_query
        != recommendation.intent.original_query
        or recommendation.optimization_scope.original_query
        != recommendation.intent.original_query
        or recommendation.optimization_scope.retailer_slug
        != products[0].retailer_slug
        or recommendation.optimization_scope.candidate_count
        != len(products)
    ):
        _fail("catalog_context_invalid")
    catalog_timestamp = canonical_timestamps[0]

    resolution = recommendation.variant_resolution
    if resolution is None:
        _fail("variant_resolution_missing")
    effective_context = recommendation.effective_decision_context
    query_milk_intent = parse_milk_variant_intent(recommendation.intent)
    if (
        resolution.product_family == "молоко"
        and (
            effective_context.milk_intent is None
            or not effective_context.milk_intent.is_milk_query
            or (
                effective_context.szmzh_state_source
                == SzmzhStateSource.QUERY
                and effective_context.milk_intent != query_milk_intent
            )
            or (
                effective_context.szmzh_state_source
                == SzmzhStateSource.USER_ACTION
                and (
                    effective_context.milk_intent.szmzh_query_state
                    not in {
                        SzmzhQueryState.FORBIDDEN,
                        SzmzhQueryState.PERMITTED,
                        SzmzhQueryState.REQUIRED,
                    }
                    or (
                        effective_context.milk_intent.processing_method,
                        effective_context.milk_intent.processing_explicit,
                        effective_context.milk_intent.baked,
                        effective_context.milk_intent.lactose_free,
                        effective_context.milk_intent.child_product,
                        effective_context.milk_intent.vitamin_enriched,
                        effective_context.milk_intent.requested_age_months,
                        effective_context.milk_intent.fat_percent,
                    )
                    != (
                        query_milk_intent.processing_method,
                        query_milk_intent.processing_explicit,
                        query_milk_intent.baked,
                        query_milk_intent.lactose_free,
                        query_milk_intent.child_product,
                        query_milk_intent.vitamin_enriched,
                        query_milk_intent.requested_age_months,
                        query_milk_intent.fat_percent,
                    )
                )
            )
        )
    ):
        _fail("decision_context_invalid")
    if (
        resolution.product_family != "молоко"
        and (
            effective_context.milk_intent is not None
            or effective_context.szmzh_state_source
            != SzmzhStateSource.NOT_APPLICABLE
        )
    ):
        _fail("decision_context_invalid")
    expected_requested_variant = requested_variant_code(
        recommendation.intent.product_type,
        recommendation.intent.original_query,
    )
    if effective_context.requested_variant_code != expected_requested_variant:
        _fail("decision_context_invalid")
    expected_variant_constraints = requested_variant_constraints(
        recommendation.intent.product_type,
        recommendation.intent.original_query,
        recommendation.intent.explicit_attributes,
    )
    observed_variant_constraints = (
        effective_context.variant_intent_constraints
        or requested_variant_constraints(
            recommendation.intent.product_type,
            "",
        )
    )
    if observed_variant_constraints != expected_variant_constraints:
        _fail("decision_context_invalid")
    if (
        expected_variant_constraints.status
        is not VariantIntentStatus.RESOLVED
        or expected_variant_constraints.excluded_variant_codes
        or expected_variant_constraints.ambiguous_variant_codes
    ):
        # Legacy trace v1.1 has no query-polarity fields. Fail closed instead
        # of serializing a decision that replay could reinterpret as bare.
        _fail("decision_context_unsupported")
    decision_context = TraceDecisionContext(
        milk_intent=(
            TraceMilkIntent.from_intent(effective_context.milk_intent)
            if effective_context.milk_intent is not None
            else None
        ),
        szmzh_state_source=effective_context.szmzh_state_source,
        requested_variant_code=effective_context.requested_variant_code,
        allowed_group_ids=effective_context.allowed_group_ids,
        choose_best=effective_context.choose_best,
        allow_material_substitutions=(
            recommendation.policy.allow_material_substitutions
        ),
    )
    catalog_ids = tuple(item.offer_id for item in products)
    catalog_set = set(catalog_ids)
    assignment_ids = tuple(
        item.offer_id for item in resolution.candidate_assignments
    )
    resolution_assignment_by_id = {
        item.offer_id: item
        for item in resolution.candidate_assignments
    }
    resolution_group_members = tuple(
        offer_id
        for group in resolution.groups
        for offer_id in group.member_offer_ids
    )
    matcher_ids = tuple(item.offer_id for item in matcher_run.matches)
    evaluated_ids = tuple(
        item.offer_id for item in recommendation.evaluated_candidates
    )
    if any(
        len(values) != len(set(values)) or set(values) != catalog_set
        for values in (
            catalog_ids,
            assignment_ids,
            resolution_group_members,
            matcher_ids,
            evaluated_ids,
        )
    ):
        _fail("offer_bijection_invalid")
    normalized_by_id = {
        item.offer_id: item for item in products
    }
    source_index_by_id = {
        item.offer_id: index for index, item in enumerate(products)
    }
    matcher_by_id = {
        item.offer_id: item for item in matcher_run.matches
    }
    for evaluated in recommendation.evaluated_candidates:
        source_offer = normalized_by_id[evaluated.offer_id]
        source_match = matcher_by_id[evaluated.offer_id]
        source_assignment = resolution_assignment_by_id[
            evaluated.offer_id
        ]
        expected_package_quantity = _package_quantity(source_offer)
        if expected_package_quantity is None:
            expected_exact_unit_price = None
        else:
            try:
                with localcontext() as context:
                    context.prec = _TRACE_DECIMAL_PRECISION
                    expected_exact_unit_price = (
                        source_offer.current_price_rub
                        / expected_package_quantity.quantity
                    )
            except (DecimalException, ZeroDivisionError):
                _fail("catalog_context_invalid")
        expected_normalized_unit_price = (
            money(expected_exact_unit_price)
            if expected_exact_unit_price is not None
            else None
        )
        expected_discount = max(
            source_offer.original_price_rub
            - source_offer.current_price_rub,
            Decimal("0"),
        )
        expected_discount_percent = (
            money(
                expected_discount
                / source_offer.original_price_rub
                * Decimal("100")
            )
            if source_offer.original_price_rub > 0
            else Decimal("0.00")
        )
        try:
            evaluated_timestamp = _canonical_catalog_timestamp(
                evaluated.catalog_fetched_at,
                require_canonical=False,
            )
        except TraceValidationError:
            _fail("catalog_context_invalid")
        if (
            evaluated.store_id != source_offer.store_id
            or evaluated.retailer_slug != source_offer.retailer_slug
            or evaluated.sku != source_offer.sku
            or evaluated.name != source_offer.name
            or evaluated.available != source_offer.available
            or evaluated_timestamp != catalog_timestamp
            or evaluated.volume_raw != source_offer.volume_raw
            or evaluated.volume_from_name_raw
            != source_offer.volume_from_name_raw
            or evaluated.quantity_status
            != source_offer.quantity_status
            or evaluated.quantity_conflict
            != source_offer.quantity_conflict
            or evaluated.quantity_candidates
            != source_offer.quantity_candidates
            or evaluated.normalization_warnings
            != source_offer.normalization_warnings
            or evaluated.package_price_rub
            != money(source_offer.current_price_rub)
            or evaluated.original_price_rub
            != money(source_offer.original_price_rub)
            or evaluated.discount_amount_rub
            != money(expected_discount)
            or evaluated.discount_percent
            != expected_discount_percent
            or evaluated.package_quantity
            != expected_package_quantity
            or evaluated.normalized_unit_price_rub
            != expected_normalized_unit_price
            or evaluated.unit_price_exact_rub
            != expected_exact_unit_price
            or evaluated.comparable_for_primary
            != _is_comparable(
                package_quantity=expected_package_quantity,
                assumption=recommendation.quantity_assumption,
            )
            or evaluated.source_index
            != source_index_by_id[evaluated.offer_id]
            or evaluated.candidate_web_url
            != source_offer.candidate_web_url
            or evaluated.first_image != source_offer.first_image
            or evaluated.classification
            != source_assignment.classification
            or evaluated.semantic_score
            != Decimal(str(source_match.semantic_score))
            or evaluated.confidence
            != Decimal(str(source_match.confidence))
            or evaluated.candidate_signals
            != source_assignment.candidate_signals
        ):
            _fail("catalog_context_invalid")
    winner_id = (
        recommendation.recommended.offer_id
        if recommendation.recommended is not None
        else None
    )
    if winner_id is not None and winner_id not in catalog_set:
        _fail("ranking_winner_invalid")
    substitution_model_ids = tuple(
        item.offer_id
        for item in (
            *recommendation.economically_useful_substitutions,
            *recommendation.other_acceptable_substitutions,
        )
    )
    if (
        len(substitution_model_ids) != len(set(substitution_model_ids))
        or not set(substitution_model_ids) <= catalog_set
    ):
        _fail("offer_bijection_invalid")
    candidate_models = tuple(
        TraceCatalogCandidate.from_offer(item) for item in products
    )
    provider_groups = (
        tuple(
            ProviderMachineGroup(group.member_offer_ids)
            for group in matcher_run.variant_proposal.groups
        )
        if matcher_run.variant_proposal is not None
        else tuple(
            ProviderMachineGroup((candidate.offer_id,))
            for candidate in candidate_models
        )
    )
    provider = ProviderMachineDecision(
        provider_name=matcher_run.provider_name,
        provider_version=matcher_run.provider_version,
        contract_version=CODEX_SEMANTIC_DECISION_VERSION,
        duration_ms=matcher_run.duration_ms,
        ai_call_count=matcher_run.ai_call_count,
        status=(
            matcher_run.variant_proposal.status
            if matcher_run.variant_proposal is not None
            else resolution.status
        ),
        confidence=Decimal(
            str(
                matcher_run.variant_proposal.confidence
                if matcher_run.variant_proposal is not None
                else resolution.confidence
            )
        ),
        matches=tuple(
            TraceProviderMatch(
                offer_id=item.offer_id,
                classification=item.classification.value,
                semantic_score=Decimal(str(item.semantic_score)),
                confidence=Decimal(str(item.confidence)),
            )
            for item in matcher_run.matches
        ),
        groups=provider_groups,
    )
    observations = tuple(
        TraceMeaningObservation.from_app_policy(
            family=resolution.product_family,
            offer_id=candidate.offer_id,
            name=candidate.name,
        )
        for candidate in candidate_models
    )
    observation_by_id = {
        item.offer_id: item for item in observations
    }
    assignment_by_id = {
        item.offer_id: item for item in resolution.candidate_assignments
    }
    groups: list[TraceVariantGroup] = []
    for group in resolution.groups:
        member_observations = [
            observation_by_id[item] for item in group.member_offer_ids
        ]
        variant_codes = {item.variant_code for item in member_observations}
        critical_status = (
            CriticalMeaningStatus.UNRESOLVED_CRITICAL
            if any(
                item.critical_meaning_status
                == CriticalMeaningStatus.UNRESOLVED_CRITICAL
                for item in member_observations
            )
            else (
                CriticalMeaningStatus.RESOLVED
                if any(
                    item.critical_meaning_status
                    == CriticalMeaningStatus.RESOLVED
                    for item in member_observations
                )
                else CriticalMeaningStatus.NOT_APPLICABLE
            )
        )
        usable_classification = any(
            assignment_by_id[item].classification
            in {
                CandidateClassification.EXACT_MATCH,
                CandidateClassification.ACCEPTABLE_SUBSTITUTE,
            }
            for item in group.member_offer_ids
        )
        rejection_codes: tuple[str, ...] = ()
        if critical_status == CriticalMeaningStatus.UNRESOLVED_CRITICAL:
            rejection_codes = (
                CRITICAL_VARIANT_MEANING_UNRESOLVED_REASON,
            )
        elif not usable_classification:
            rejection_codes = ("classification_not_usable",)
        groups.append(
            TraceVariantGroup(
                group_id=group.group_id,
                member_offer_ids=group.member_offer_ids,
                variant_code=(
                    next(iter(variant_codes))
                    if len(variant_codes) == 1
                    else "mixed"
                ),
                critical_meaning_status=critical_status,
                semantic_usable=not rejection_codes,
                rejection_codes=rejection_codes,
            )
        )

    evaluated_by_id = {
        item.offer_id: item for item in recommendation.evaluated_candidates
    }
    substitution_ids = tuple(sorted(substitution_model_ids))
    selected_group_ids = tuple(sorted(resolution.selected_offer_ids()))
    semantic_ids = tuple(
        sorted({*selected_group_ids, *substitution_ids})
    )
    primary_ids = tuple(
        sorted(
            offer_id
            for offer_id in selected_group_ids
            if evaluated_by_id[offer_id].primary_eligible
        )
    )
    rejected: list[RejectedCandidateTrace] = []
    semantic_set = set(semantic_ids)
    selected_group_set = set(selected_group_ids)
    group_by_offer = {
        offer_id: group
        for group in groups
        for offer_id in group.member_offer_ids
    }
    for offer_id in sorted(evaluated_by_id):
        if offer_id in semantic_set:
            continue
        group = group_by_offer[offer_id]
        if group.rejection_codes:
            reasons = group.rejection_codes
        elif resolution.status == VariantResolutionStatus.CLARIFICATION_REQUIRED:
            reasons = ("clarification_required",)
        else:
            reasons = ("variant_group_not_selected",)
        rejected.append(
            RejectedCandidateTrace(
                offer_id=offer_id,
                reason_codes=reasons,
            )
        )

    pools: list[RankingPoolTrace] = []
    if winner_id is not None:
        winner_candidate = evaluated_by_id[winner_id]
        primary_candidates = tuple(
            item
            for item in recommendation.evaluated_candidates
            if item.offer_id in selected_group_set
            and item.primary_eligible
            and item.unit_price_exact_rub is not None
        )
        if winner_id in {item.offer_id for item in primary_candidates}:
            ordered = tuple(sorted(primary_candidates, key=_primary_sort_key))
            pools.append(
                RankingPoolTrace(
                    stage=RankingStage.PRIMARY,
                    entries=tuple(_ranking_entry(item) for item in ordered),
                )
            )
        else:
            milk_intent = (
                effective_context.milk_intent
                if effective_context.milk_intent is not None
                else parse_milk_variant_intent(recommendation.intent)
            )
            typed_user_decision_applied = (
                bool(effective_context.allowed_group_ids)
                or effective_context.szmzh_state_source
                == SzmzhStateSource.USER_ACTION
            )
            allow_acceptable_fallback = (
                typed_user_decision_applied
                or milk_intent.is_generic
            )
            allow_material_fallback = (
                recommendation.policy.allow_material_substitutions
                or explicitly_requires_szmzh(milk_intent)
            )
            fallback_candidates = tuple(
                item
                for item in recommendation.evaluated_candidates
                if item.offer_id in selected_group_set
                and item.available
                and (
                    item.classification
                    in recommendation.policy.primary_classifications
                    or (
                        allow_acceptable_fallback
                        and item.classification
                        == CandidateClassification.ACCEPTABLE_SUBSTITUTE
                    )
                )
                and (
                    item.candidate_signals.milk_fat_substitute
                    not in {
                        MilkFatSubstitute.CONTAINS,
                        MilkFatSubstitute.SUSPECTED,
                    }
                    or allow_material_fallback
                )
            )
            ordered = tuple(
                sorted(
                    fallback_candidates,
                    key=lambda item: (
                        0 if item.unit_price_exact_rub is not None else 1,
                        (
                            item.unit_price_exact_rub
                            if item.unit_price_exact_rub is not None
                            else Decimal("Infinity")
                        ),
                        *_fallback_primary_sort_key(item),
                    ),
                )
            )
            pools.append(
                RankingPoolTrace(
                    stage=(
                        RankingStage.QUANTITY_FALLBACK
                        if evaluated_by_id[winner_id].unit_price_exact_rub
                        is None
                        else RankingStage.PACKAGE_FALLBACK
                    ),
                    entries=tuple(_ranking_entry(item) for item in ordered),
                )
            )
            if not ordered or ordered[0].offer_id != winner_id:
                _fail("ranking_winner_pool_invalid")
        if substitution_ids:
            ordered_substitutions = tuple(
                sorted(
                    (
                        evaluated_by_id[item]
                        for item in substitution_ids
                    ),
                    key=_substitution_sort_key,
                )
            )
            pools.append(
                RankingPoolTrace(
                    stage=RankingStage.SUBSTITUTION,
                    entries=tuple(
                        _ranking_entry(item)
                        for item in ordered_substitutions
                    ),
                )
            )

    unresolved_reason = _derive_unresolved_reason(
        winner_offer_id=winner_id,
        variant_status=resolution.status,
        variant_reason_codes=resolution.reason_codes,
    )
    stage = (
        TraceCompletionStage.RANKED
        if winner_id is not None
        else (
            TraceCompletionStage.AWAITING_CLARIFICATION
            if resolution.status
            == VariantResolutionStatus.CLARIFICATION_REQUIRED
            else TraceCompletionStage.TERMINAL_UNRESOLVED
        )
    )
    return SemanticDecisionTrace(
        trace_id=trace_id,
        fixture_id=fixture_id,
        query_hash=hashlib.sha256(
            recommendation.intent.original_query.encode("utf-8")
        ).hexdigest(),
        line_id=line_id,
        completion_stage=stage,
        catalog_fetched_at=catalog_timestamp,
        candidates=candidate_models,
        quantity_context=TraceQuantityContext.from_assumption(
            recommendation.quantity_assumption
        ),
        decision_context=decision_context,
        provider_decision=provider,
        meaning_observations=observations,
        variant_groups=tuple(groups),
        variant_status=resolution.status,
        selected_group_id=resolution.selected_group_id,
        variant_reason_codes=tuple(
            _safe_code(code) for code in resolution.reason_codes
        ),
        semantic_eligible_offer_ids=semantic_ids,
        primary_eligible_offer_ids=primary_ids,
        substitution_eligible_offer_ids=substitution_ids,
        rejected_candidates=tuple(rejected),
        ranking_pools=tuple(pools),
        winner_offer_id=winner_id,
        unresolved_reason=unresolved_reason,
        policy_versions=TracePolicyVersions(
            matcher_contract=CODEX_SEMANTIC_DECISION_VERSION,
            variant_policy=(
                recommendation.variant_policy_version
                or PRODUCT_VARIANT_RESOLVER_VERSION
            ),
            recommendation_calculation=(
                recommendation.calculation_version or CALCULATION_VERSION
            ),
        ),
        runtime_counters=TraceRuntimeCounters(
            catalog_request_count=catalog_request_count,
            catalog_retries=catalog_retries,
            provider_call_count=matcher_run.ai_call_count,
            provider_retries=provider_retries,
        ),
    )


def semantic_trace_schema() -> dict[str, Any]:
    """Return a strict documentation schema for the canonical trace."""

    def strict_object(
        properties: Mapping[str, Any],
        *,
        all_of: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        schema: dict[str, Any] = {
            "type": "object",
            "additionalProperties": False,
            "required": list(properties),
            "properties": dict(properties),
        }
        if all_of:
            schema["allOf"] = [dict(item) for item in all_of]
        return schema

    def anchored(pattern: str) -> str:
        return f"^(?:{pattern})$"

    def text_string(
        *,
        maximum: int,
        minimum: int = 0,
    ) -> dict[str, Any]:
        return {
            "type": "string",
            "minLength": minimum,
            "maxLength": maximum,
            "pattern": _SCHEMA_CONTROL_FREE_PATTERN,
        }

    def nullable(schema: Mapping[str, Any]) -> dict[str, Any]:
        return {"anyOf": [dict(schema), {"type": "null"}]}

    safe_string = text_string(maximum=300)
    required_safe_string = text_string(maximum=300, minimum=1)
    nullable_string = nullable(safe_string)
    provider_metadata_string = text_string(maximum=160, minimum=1)
    id_string = {
        "type": "string",
        "pattern": anchored(_SAFE_ID.pattern),
        "minLength": 1,
        "maxLength": 128,
    }
    code_string = {
        "type": "string",
        "pattern": anchored(_SAFE_CODE.pattern),
        "minLength": 1,
        "maxLength": 96,
    }
    variant_code_string = {
        "type": "string",
        "pattern": anchored(r"[a-z][a-z0-9_:]{0,95}"),
        "minLength": 1,
        "maxLength": 96,
    }

    def unique_array(
        item_schema: Mapping[str, Any],
        *,
        minimum: int = 0,
        maximum: int,
    ) -> dict[str, Any]:
        return {
            "type": "array",
            "items": dict(item_schema),
            "minItems": minimum,
            "maxItems": maximum,
            "uniqueItems": True,
        }

    id_array = unique_array(
        id_string,
        maximum=_MAX_TRACE_CANDIDATES,
    )
    substitution_id_array = unique_array(
        id_string,
        maximum=_MAX_TRACE_SUBSTITUTIONS,
    )
    nonempty_id_array = unique_array(
        id_string,
        minimum=1,
        maximum=_MAX_TRACE_CANDIDATES,
    )

    def enum_code_array(
        values: frozenset[str],
        *,
        minimum: int = 0,
        maximum: int,
    ) -> dict[str, Any]:
        return unique_array(
            {"type": "string", "enum": sorted(values)},
            minimum=minimum,
            maximum=maximum,
        )

    variant_reason_array = enum_code_array(
        _APP_VARIANT_REASON_CODES,
        maximum=_MAX_TRACE_VARIANT_REASONS,
    )
    rejection_reason_array = enum_code_array(
        _APP_REJECTION_REASON_CODES,
        maximum=_MAX_TRACE_REJECTION_REASONS,
    )
    nonempty_rejection_reason_array = enum_code_array(
        _APP_REJECTION_REASON_CODES,
        minimum=1,
        maximum=_MAX_TRACE_REJECTION_REASONS,
    )
    evidence_source_array = enum_code_array(
        _APP_EVIDENCE_SOURCES,
        maximum=_MAX_TRACE_EVIDENCE_SOURCES,
    )
    nonnegative_decimal_string = {
        "type": "string",
        "pattern": anchored(_CANONICAL_NONNEGATIVE_DECIMAL.pattern),
        "minLength": 1,
        "maxLength": _MAX_DECIMAL_TEXT_LENGTH,
    }
    positive_decimal_string = {
        "type": "string",
        "pattern": anchored(_CANONICAL_POSITIVE_DECIMAL.pattern),
        "minLength": 1,
        "maxLength": _MAX_DECIMAL_TEXT_LENGTH,
    }
    confidence_decimal_string = {
        "type": "string",
        "pattern": anchored(_CANONICAL_ZERO_TO_ONE.pattern),
        "minLength": 1,
        "maxLength": _MAX_DECIMAL_TEXT_LENGTH,
    }
    score_decimal_string = {
        "type": "string",
        "pattern": anchored(_CANONICAL_ZERO_TO_ONE_HUNDRED.pattern),
        "minLength": 1,
        "maxLength": _MAX_DECIMAL_TEXT_LENGTH,
    }
    nonnegative_decimal_or_null = nullable(
        nonnegative_decimal_string
    )
    positive_decimal_or_null = nullable(positive_decimal_string)
    candidate = strict_object(
        {
            "offerId": id_string,
            "sku": text_string(maximum=160),
            "name": required_safe_string,
            "brandCandidate": nullable_string,
            "volumeRaw": nullable_string,
            "normalizedQuantity": positive_decimal_or_null,
            "normalizedUnit": {
                "anyOf": [
                    {"enum": [item.value for item in NormalizedUnit]},
                    {"type": "null"},
                ]
            },
            "quantityStatus": {
                "enum": [item.value for item in QuantityStatus]
            },
            "available": {"type": "boolean"},
            "packagePriceRub": nonnegative_decimal_string,
            "computedUnitPriceRub": nonnegative_decimal_or_null,
            "computedUnitBasis": {
                "anyOf": [
                    {"enum": [item.value for item in NormalizedUnit]},
                    {"type": "null"},
                ]
            },
        }
    )
    quantity_context = strict_object(
        {
            "kind": {
                "enum": [item.value for item in QuantityAssumptionKind]
            },
            "referenceQuantity": positive_decimal_or_null,
            "referenceUnit": {
                "anyOf": [
                    {"enum": [item.value for item in NormalizedUnit]},
                    {"type": "null"},
                ]
            },
            "comparableMinimum": positive_decimal_or_null,
            "comparableMaximum": positive_decimal_or_null,
            "comparableUnit": {
                "anyOf": [
                    {"enum": [item.value for item in NormalizedUnit]},
                    {"type": "null"},
                ]
            },
        }
    )
    milk_intent = strict_object(
        {
            "processingMethod": {
                "enum": [item.value for item in MilkProcessingMethod]
            },
            "processingExplicit": {"type": "boolean"},
            "baked": {"type": "boolean"},
            "lactoseFree": {"type": "boolean"},
            "childProduct": {"type": "boolean"},
            "vitaminEnriched": {"type": "boolean"},
            "requestedAgeMonths": {
                "anyOf": [
                    {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 1200,
                    },
                    {"type": "null"},
                ]
            },
            "fatPercent": nullable(score_decimal_string),
            "szmzhQueryState": {
                "enum": [item.value for item in SzmzhQueryState]
            },
        }
    )
    requested_variant_code_schema = {
        "type": "string",
        "pattern": anchored(
            r"(?:[a-z][a-z0-9_]*|\*)"
            r"(?::(?:[a-z][a-z0-9_]*|\*))?"
        ),
        "minLength": 1,
        "maxLength": 96,
    }
    decision_context = strict_object(
        {
            "milkIntent": nullable(milk_intent),
            "szmzhStateSource": {
                "enum": [item.value for item in SzmzhStateSource]
            },
            "requestedVariantCode": nullable(
                requested_variant_code_schema
            ),
            "allowedGroupIds": id_array,
            "chooseBest": {"type": "boolean"},
            "allowMaterialSubstitutions": {"type": "boolean"},
        }
    )
    provider_match = strict_object(
        {
            "offerId": id_string,
            "classification": {
                "enum": [item.value for item in CandidateClassification]
            },
            "semanticScore": score_decimal_string,
            "confidence": confidence_decimal_string,
        }
    )
    provider_group = strict_object(
        {"memberOfferIds": nonempty_id_array}
    )
    provider_decision = strict_object(
        {
            "providerName": provider_metadata_string,
            "providerVersion": provider_metadata_string,
            "contractVersion": {
                "const": CODEX_SEMANTIC_DECISION_VERSION,
            },
            "durationMs": {
                "type": "integer",
                "minimum": 0,
                "maximum": _MAX_PROVIDER_DURATION_MS,
            },
            "aiCallCount": {
                "type": "integer",
                "minimum": 0,
                "maximum": _MAX_RUNTIME_COUNTER,
            },
            "status": {
                "enum": [item.value for item in VariantResolutionStatus]
            },
            "confidence": confidence_decimal_string,
            "matches": {
                "type": "array",
                "items": provider_match,
                "minItems": 1,
                "maxItems": _MAX_TRACE_CANDIDATES,
                "uniqueItems": True,
            },
            "groups": {
                "type": "array",
                "items": provider_group,
                "minItems": 1,
                "maxItems": _MAX_TRACE_GROUPS,
                "uniqueItems": True,
            },
        },
    )
    meaning = strict_object(
        {
            "offerId": id_string,
            "family": code_string,
            "variantCode": variant_code_string,
            "criticalMeaningStatus": {
                "enum": [item.value for item in CriticalMeaningStatus]
            },
            "evidenceSources": evidence_source_array,
        }
    )
    variant_group = strict_object(
        {
            "groupId": id_string,
            "memberOfferIds": nonempty_id_array,
            "variantCode": variant_code_string,
            "criticalMeaningStatus": {
                "enum": [item.value for item in CriticalMeaningStatus]
            },
            "semanticUsable": {"type": "boolean"},
            "rejectionCodes": rejection_reason_array,
        }
    )
    rejected = strict_object(
        {
            "offerId": id_string,
            "reasonCodes": nonempty_rejection_reason_array,
        }
    )
    ranking_key = strict_object(
        {
            "offerId": id_string,
            "comparableRank": {"type": "integer", "enum": [0, 1]},
            "unitPriceMissingRank": {
                "type": "integer",
                "enum": [0, 1],
            },
            "unitPriceRub": nonnegative_decimal_or_null,
            "packagePriceRub": nonnegative_decimal_string,
            "semanticScore": score_decimal_string,
        }
    )
    ranking_pool = strict_object(
        {
            "stage": {"enum": [item.value for item in RankingStage]},
            "entries": {
                "type": "array",
                "items": ranking_key,
                "minItems": 1,
                "maxItems": _MAX_TRACE_CANDIDATES,
                "uniqueItems": True,
            },
        },
        all_of=[
            {
                "if": {
                    "properties": {
                        "stage": {
                            "const": RankingStage.SUBSTITUTION.value,
                        }
                    }
                },
                "then": {
                    "properties": {
                        "entries": {
                            "maxItems": _MAX_TRACE_SUBSTITUTIONS,
                        }
                    }
                },
            }
        ],
    )
    policies = strict_object(
        {
            "matcherContract": {
                "enum": sorted(_SUPPORTED_MATCHER_CONTRACTS)
            },
            "variantPolicy": {
                "enum": sorted(_SUPPORTED_VARIANT_POLICIES)
            },
            "recommendationCalculation": {
                "enum": sorted(
                    _SUPPORTED_RECOMMENDATION_CALCULATIONS
                )
            },
        }
    )
    counter_schema = {
        "type": "integer",
        "minimum": 0,
        "maximum": _MAX_RUNTIME_COUNTER,
    }
    counters = strict_object(
        {
            "catalogRequestCount": counter_schema,
            "catalogRetries": counter_schema,
            "providerCallCount": counter_schema,
            "providerRetries": counter_schema,
        }
    )
    root = strict_object(
        {
            "schemaVersion": {"const": SEMANTIC_TRACE_SCHEMA_VERSION},
            "traceId": id_string,
            "fixtureId": id_string,
            "queryHash": {
                "type": "string",
                "pattern": anchored(_SHA256.pattern),
                "minLength": 64,
                "maxLength": 64,
            },
            "lineId": id_string,
            "completionStage": {
                "enum": [
                    TraceCompletionStage.RANKED.value,
                    TraceCompletionStage.AWAITING_CLARIFICATION.value,
                    TraceCompletionStage.TERMINAL_UNRESOLVED.value,
                ]
            },
            "catalogFetchedAt": {
                "type": "string",
                "pattern": anchored(
                    _CANONICAL_UTC_TIMESTAMP.pattern
                ),
                "minLength": 20,
                "maxLength": 64,
            },
            "candidates": {
                "type": "array",
                "items": candidate,
                "minItems": 1,
                "maxItems": _MAX_TRACE_CANDIDATES,
                "uniqueItems": True,
            },
            "quantityContext": quantity_context,
            "decisionContext": decision_context,
            "providerDecision": provider_decision,
            "meaningObservations": {
                "type": "array",
                "items": meaning,
                "minItems": 1,
                "maxItems": _MAX_TRACE_CANDIDATES,
                "uniqueItems": True,
            },
            "variantGroups": {
                "type": "array",
                "items": variant_group,
                "minItems": 1,
                "maxItems": _MAX_TRACE_GROUPS,
                "uniqueItems": True,
            },
            "variantStatus": {
                "enum": [item.value for item in VariantResolutionStatus]
            },
            "selectedGroupId": {
                "anyOf": [id_string, {"type": "null"}]
            },
            "variantReasonCodes": variant_reason_array,
            "semanticEligibleOfferIds": id_array,
            "primaryEligibleOfferIds": id_array,
            "substitutionEligibleOfferIds": substitution_id_array,
            "rejectedCandidates": {
                "type": "array",
                "items": rejected,
                "maxItems": _MAX_TRACE_CANDIDATES,
                "uniqueItems": True,
            },
            "rankingPools": {
                "type": "array",
                "items": ranking_pool,
                "maxItems": _MAX_TRACE_RANKING_POOLS,
                "uniqueItems": True,
            },
            "winnerOfferId": {
                "anyOf": [id_string, {"type": "null"}]
            },
            "unresolvedReason": {
                "anyOf": [
                    {
                        "type": "string",
                        "enum": sorted(_APP_UNRESOLVED_REASONS),
                    },
                    {"type": "null"},
                ]
            },
            "policyVersions": policies,
            "runtimeCounters": counters,
        }
    )
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SEMANTIC_TRACE_SCHEMA_VERSION,
        **root,
        "description": (
            "Strict app-owned offline semantic decision trace; runtime "
            "validation is authoritative for nested invariants."
        ),
    }


validate_semantic_decision_trace = SemanticDecisionTrace.from_dict


__all__ = [
    "CriticalMeaningStatus",
    "ProviderMachineDecision",
    "ProviderMachineGroup",
    "RankingKeyTrace",
    "RankingPoolTrace",
    "RankingStage",
    "RejectedCandidateTrace",
    "SEMANTIC_TRACE_SCHEMA_VERSION",
    "SemanticDecisionTrace",
    "SemanticReplayResult",
    "TraceCatalogCandidate",
    "TraceCompletionStage",
    "TraceDecisionContext",
    "TraceMeaningObservation",
    "TraceMilkIntent",
    "TracePolicyVersions",
    "TraceProviderMatch",
    "TraceQuantityContext",
    "TraceRuntimeCounters",
    "TraceValidationError",
    "TraceVariantGroup",
    "build_semantic_decision_trace",
    "canonical_trace_bytes",
    "replay_semantic_decision_trace",
    "semantic_trace_schema",
    "validate_semantic_decision_trace",
]
