"""Bounded offline discovery of candidate structured catalog fields.

The registry in this module is deliberately a hypothesis registry.  Observing
the shape of a field does not approve it as semantic evidence.  Promotion into
the production trust registry requires a separate reviewed change.

The projection contains structural metadata only.  It never emits field
values, example values, or samples.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import math
import re
from types import MappingProxyType
import unicodedata
from typing import Any, Final


STRUCTURED_FIELD_DISCOVERY_SCHEMA_VERSION: Final = (
    "foodagent-structured-field-discovery-v1"
)

HYPOTHESIS_FIELDS: Final[tuple[str, ...]] = (
    "category",
    "categories",
    "category_id",
    "category_path",
    "facets",
    "attributes",
    "tags",
    "product_type",
    "packaging",
    "storage_type",
    "badges",
)
HYPOTHESIS_FIELD_REGISTRY: Final[frozenset[str]] = frozenset(
    HYPOTHESIS_FIELDS
)

# Stage 2A is observation only.  Nothing discovered here is approved evidence.
PRODUCTION_TRUSTED_SEMANTIC_ALLOWLIST: Final[frozenset[str]] = frozenset()

MAX_PRODUCTS: Final = 5
MAX_NESTING_DEPTH: Final = 6
MAX_STRING_LENGTH: Final = 512
MAX_ARRAY_ITEMS: Final = 64
MAX_OBJECT_KEYS: Final = 64
MAX_TOTAL_NODES: Final = 4096
MAX_REPORTED_OBJECT_KEYS: Final = 64

_FIXTURE_ID_PATTERN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_SCHEMA_KEY_PATTERN: Final = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_CAMEL_ACRONYM_BOUNDARY: Final = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_WORD_BOUNDARY: Final = re.compile(r"([a-z0-9])([A-Z])")
_KEY_TOKEN_SEPARATOR: Final = re.compile(r"[_.-]+")
_SENSITIVE_KEY_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "cookie",
        "cookies",
        "auth",
        "authentication",
        "authorization",
        "authorisation",
        "token",
        "tokens",
        "header",
        "headers",
        "storage",
        "session",
        "sessions",
        "csrf",
        "address",
        "addresses",
        "email",
        "emails",
        "phone",
        "phones",
        "credential",
        "credentials",
        "password",
        "passwd",
        "bearer",
        "private",
        "secret",
        "secrets",
        "sentinel",
        "sentinels",
    }
)
_SENSITIVE_COMPACT_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "authtoken",
        "apikey",
        "apitoken",
        "accesskey",
        "accesstoken",
        "refreshtoken",
        "localstorage",
        "sessionstorage",
        "browserheaders",
        "sessionid",
        "csrftoken",
        "deliveryaddress",
        "emailaddress",
        "phonenumber",
        "privatekey",
        "secretkey",
        "oauthcode",
        "providersentinel",
    }
)
_REVIEWED_SENSITIVE_PATH_EXCEPTIONS: Final[
    frozenset[tuple[str, ...]]
] = frozenset(
    {
        ("storage_type",),
        ("attributes", "storage_type"),
    }
)
_TYPE_ORDER: Final[dict[str, int]] = {
    "null": 0,
    "boolean": 1,
    "integer": 2,
    "number": 3,
    "string": 4,
    "object": 5,
    "array": 6,
}
_SAFE_ERROR_MESSAGES: Final[dict[str, str]] = {
    "invalid_fixture_id": "fixture identifier is invalid",
    "input_shape_invalid": "discovery input is not bounded JSON data",
    "product_limit_exceeded": "synthetic product limit exceeded",
    "sensitive_key_detected": "sensitive key detected",
    "depth_limit_exceeded": "nested value depth limit exceeded",
    "string_limit_exceeded": "string length limit exceeded",
    "array_limit_exceeded": "array item limit exceeded",
    "object_limit_exceeded": "object key limit exceeded",
    "node_limit_exceeded": "total node limit exceeded",
    "report_limit_exceeded": "structural report limit exceeded",
}


class StructuredFieldDiscoveryError(ValueError):
    """A safe, typed rejection that never includes input field names or values."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(
            _SAFE_ERROR_MESSAGES.get(code, "structured discovery rejected")
        )


def _raise(code: str) -> None:
    raise StructuredFieldDiscoveryError(code)


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        if not math.isfinite(value):
            _raise("input_shape_invalid")
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray)
    ):
        return "array"
    _raise("input_shape_invalid")


def _contains_control_or_format(value: str) -> bool:
    return any(
        unicodedata.category(character) in {"Cc", "Cf"}
        for character in value
    )


def _key_tokens(key: str) -> tuple[str, ...]:
    with_acronym_boundaries = _CAMEL_ACRONYM_BOUNDARY.sub(r"\1_\2", key)
    with_word_boundaries = _CAMEL_WORD_BOUNDARY.sub(
        r"\1_\2",
        with_acronym_boundaries,
    )
    return tuple(
        token.casefold()
        for token in _KEY_TOKEN_SEPARATOR.split(with_word_boundaries)
        if token
    )


def _is_sensitive_key(key: str) -> bool:
    tokens = _key_tokens(key)
    if any(token in _SENSITIVE_KEY_TOKENS for token in tokens):
        return True
    compact = "".join(tokens)
    return (
        compact in _SENSITIVE_KEY_TOKENS
        or compact in _SENSITIVE_COMPACT_ALIASES
    )


def _validate_key(
    key: Any,
    *,
    parent_path: tuple[str, ...],
) -> str:
    if not isinstance(key, str):
        _raise("input_shape_invalid")
    if len(key) > MAX_STRING_LENGTH:
        _raise("string_limit_exceeded")
    if _contains_control_or_format(key):
        _raise("input_shape_invalid")
    normalized = unicodedata.normalize("NFKC", key)
    if len(normalized) > MAX_STRING_LENGTH:
        _raise("string_limit_exceeded")
    if _contains_control_or_format(normalized):
        _raise("input_shape_invalid")
    if not _SCHEMA_KEY_PATTERN.fullmatch(normalized):
        # The report may expose direct object keys as schema metadata.
        # Reject dynamic, localized, mixed-script, or value-shaped keys
        # instead of risking that user/provider data becomes a key name.
        _raise("input_shape_invalid")

    path = (*parent_path, normalized)
    if path in _REVIEWED_SENSITIVE_PATH_EXCEPTIONS:
        return normalized

    if _is_sensitive_key(normalized):
        _raise("sensitive_key_detected")
    return normalized


def _materialize_json_node(
    value: Any,
    *,
    depth: int,
    node_budget: list[int],
    path: tuple[str, ...],
) -> Any:
    if depth > MAX_NESTING_DEPTH:
        _raise("depth_limit_exceeded")

    node_budget[0] += 1
    if node_budget[0] > MAX_TOTAL_NODES:
        _raise("node_limit_exceeded")

    value_type = _json_type(value)
    if value_type == "string":
        if len(value) > MAX_STRING_LENGTH:
            _raise("string_limit_exceeded")
        normalized = unicodedata.normalize("NFKC", value)
        if len(normalized) > MAX_STRING_LENGTH:
            _raise("string_limit_exceeded")
        if _contains_control_or_format(value) or _contains_control_or_format(
            normalized
        ):
            _raise("input_shape_invalid")
        return value
    if value_type == "object":
        snapshot: dict[str, Any] = {}
        for index, item in enumerate(value.items()):
            if index >= MAX_OBJECT_KEYS:
                _raise("object_limit_exceeded")
            if (
                not isinstance(item, Sequence)
                or isinstance(item, (str, bytes, bytearray))
                or len(item) != 2
            ):
                _raise("input_shape_invalid")
            key, nested = item
            checked_key = _validate_key(
                key,
                parent_path=path,
            )
            if checked_key in snapshot:
                _raise("input_shape_invalid")
            snapshot[checked_key] = _materialize_json_node(
                nested,
                depth=depth + 1,
                node_budget=node_budget,
                path=(*path, checked_key),
            )
        return MappingProxyType(snapshot)
    if value_type == "array":
        snapshot_items: list[Any] = []
        for index, nested in enumerate(value):
            if index >= MAX_ARRAY_ITEMS:
                _raise("array_limit_exceeded")
            snapshot_items.append(
                _materialize_json_node(
                    nested,
                    depth=depth + 1,
                    node_budget=node_budget,
                    path=(*path, "[]"),
                )
            )
        return tuple(snapshot_items)
    return value


def _materialize_products(
    products: Sequence[Mapping[str, Any]],
) -> tuple[Mapping[str, Any], ...]:
    if isinstance(products, (str, bytes, bytearray)) or not isinstance(
        products, Sequence
    ):
        _raise("input_shape_invalid")
    snapshot: list[Mapping[str, Any]] = []
    node_budget = [0]
    for index, product in enumerate(products):
        if index >= MAX_PRODUCTS:
            _raise("product_limit_exceeded")
        if not isinstance(product, Mapping):
            _raise("input_shape_invalid")
        frozen = _materialize_json_node(
            product,
            depth=0,
            node_budget=node_budget,
            path=(),
        )
        if not isinstance(frozen, Mapping):
            _raise("input_shape_invalid")
        snapshot.append(frozen)
    return tuple(snapshot)


def _sorted_types(types: set[str]) -> list[str]:
    return sorted(types, key=_TYPE_ORDER.__getitem__)


def build_structured_field_discovery(
    *,
    fixture_id: str,
    products: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Return a deterministic structural projection of synthetic products.

    Unknown top-level keys are validated but omitted.  Only their occurrence
    count is exported.  Hypothesis values are never exported.
    """

    if not isinstance(fixture_id, str) or not _FIXTURE_ID_PATTERN.fullmatch(
        fixture_id
    ):
        _raise("invalid_fixture_id")

    validated_products = _materialize_products(products)
    unknown_field_count = sum(
        1
        for product in validated_products
        for key in product
        if key not in HYPOTHESIS_FIELD_REGISTRY
    )

    fields: list[dict[str, Any]] = []
    for field in HYPOTHESIS_FIELDS:
        present_values = [
            product[field]
            for product in validated_products
            if field in product
        ]
        if not present_values:
            continue

        observed_types = {_json_type(value) for value in present_values}
        object_keys = {
            key
            for value in present_values
            if isinstance(value, Mapping)
            for key in value
        }
        if len(object_keys) > MAX_REPORTED_OBJECT_KEYS:
            _raise("report_limit_exceeded")

        array_item_types = {
            _json_type(item)
            for value in present_values
            if isinstance(value, Sequence)
            and not isinstance(value, (str, bytes, bytearray))
            for item in value
        }
        fields.append(
            {
                "field": field,
                "path": f"$.{field}",
                "observedTypes": _sorted_types(observed_types),
                "presentCount": len(present_values),
                "nonNullCount": sum(
                    value is not None for value in present_values
                ),
                "boundedObjectKeys": sorted(object_keys),
                "arrayItemTypes": _sorted_types(array_item_types),
                "approvalStatus": "unreviewed",
            }
        )

    return {
        "schemaVersion": STRUCTURED_FIELD_DISCOVERY_SCHEMA_VERSION,
        "fixtureId": fixture_id,
        "productCount": len(validated_products),
        "fields": fields,
        "unknownFieldCount": unknown_field_count,
    }


def build_structured_field_discovery_bytes(
    *,
    fixture_id: str,
    products: Sequence[Mapping[str, Any]],
) -> bytes:
    """Build canonical UTF-8 JSON bytes suitable for byte-level comparison."""

    report = build_structured_field_discovery(
        fixture_id=fixture_id,
        products=products,
    )
    return (
        json.dumps(
            report,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


# Explicit aliases keep the small offline API discoverable without adding a
# second implementation path.
discover_structured_fields = build_structured_field_discovery
canonical_structured_field_discovery_bytes = (
    build_structured_field_discovery_bytes
)


__all__ = [
    "HYPOTHESIS_FIELDS",
    "HYPOTHESIS_FIELD_REGISTRY",
    "MAX_ARRAY_ITEMS",
    "MAX_NESTING_DEPTH",
    "MAX_OBJECT_KEYS",
    "MAX_PRODUCTS",
    "MAX_REPORTED_OBJECT_KEYS",
    "MAX_STRING_LENGTH",
    "PRODUCTION_TRUSTED_SEMANTIC_ALLOWLIST",
    "STRUCTURED_FIELD_DISCOVERY_SCHEMA_VERSION",
    "StructuredFieldDiscoveryError",
    "build_structured_field_discovery",
    "build_structured_field_discovery_bytes",
    "canonical_structured_field_discovery_bytes",
    "discover_structured_fields",
]
