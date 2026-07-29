from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
import json
from pathlib import Path
from typing import Any

import pytest

from kuper_browser_catalog.structured_field_discovery import (
    HYPOTHESIS_FIELD_REGISTRY,
    MAX_ARRAY_ITEMS,
    MAX_NESTING_DEPTH,
    MAX_OBJECT_KEYS,
    MAX_PRODUCTS,
    MAX_STRING_LENGTH,
    PRODUCTION_TRUSTED_SEMANTIC_ALLOWLIST,
    STRUCTURED_FIELD_DISCOVERY_SCHEMA_VERSION,
    StructuredFieldDiscoveryError,
    build_structured_field_discovery,
    build_structured_field_discovery_bytes,
)


EXPECTED_HYPOTHESIS_FIELDS = {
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
}


def _field(report: dict[str, object], name: str) -> dict[str, object]:
    fields = report["fields"]
    assert isinstance(fields, list)
    return next(
        item
        for item in fields
        if isinstance(item, dict) and item.get("field") == name
    )


def test_two_registries_are_explicit_and_production_allowlist_is_empty() -> None:
    assert set(HYPOTHESIS_FIELD_REGISTRY) == EXPECTED_HYPOTHESIS_FIELDS
    assert PRODUCTION_TRUSTED_SEMANTIC_ALLOWLIST == frozenset()
    assert not (
        frozenset(HYPOTHESIS_FIELD_REGISTRY)
        & PRODUCTION_TRUSTED_SEMANTIC_ALLOWLIST
    )


def test_report_is_order_invariant_and_byte_deterministic() -> None:
    products = [
        {
            "offerId": "synthetic-2",
            "category": "fresh produce",
            "attributes": {"country": "RU", "grade": "short"},
            "tags": ["vegetable", "fresh"],
        },
        {
            "offerId": "synthetic-1",
            "category": None,
            "attributes": {"grade": "medium", "origin": "test"},
            "tags": [{"kind": "fixture"}, None],
            "storage_type": "chilled",
        },
    ]

    direct = build_structured_field_discovery_bytes(
        fixture_id="order-invariance-v1",
        products=products,
    )
    reverse = build_structured_field_discovery_bytes(
        fixture_id="order-invariance-v1",
        products=list(reversed(products)),
    )

    assert direct == reverse
    decoded = json.loads(direct)
    assert decoded["schemaVersion"] == STRUCTURED_FIELD_DISCOVERY_SCHEMA_VERSION
    assert decoded["fixtureId"] == "order-invariance-v1"
    assert decoded["productCount"] == 2
    assert _field(decoded, "category") == {
        "approvalStatus": "unreviewed",
        "arrayItemTypes": [],
        "boundedObjectKeys": [],
        "field": "category",
        "nonNullCount": 1,
        "observedTypes": ["null", "string"],
        "path": "$.category",
        "presentCount": 2,
    }
    assert _field(decoded, "attributes")["boundedObjectKeys"] == [
        "country",
        "grade",
        "origin",
    ]
    assert _field(decoded, "tags")["arrayItemTypes"] == [
        "null",
        "string",
        "object",
    ]


def test_unknown_top_level_keys_are_omitted_and_only_counted() -> None:
    sentinel_key = "providerOpaqueField"
    sentinel_value = "PRIVATE_VALUE_MUST_NOT_BE_EXPORTED"
    report = build_structured_field_discovery(
        fixture_id="unknown-field-v1",
        products=[
            {
                "offerId": "synthetic-1",
                sentinel_key: sentinel_value,
                "category_path": ["food", "vegetables"],
            },
            {
                "offerId": "synthetic-2",
                sentinel_key: "another-private-value",
                "category_path": ["food"],
            },
        ],
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert report["unknownFieldCount"] == 4
    assert sentinel_key not in encoded
    assert sentinel_value not in encoded
    assert "synthetic-1" not in encoded
    assert [item["field"] for item in report["fields"]] == ["category_path"]


@pytest.mark.parametrize(
    "dynamic_key",
    [
        "alice@example.com",
        "+7-999-123-45-67",
        "ул. Ленина, 1",
        "tоken",  # Cyrillic 'о' must not bypass the ASCII schema boundary.
    ],
)
def test_dynamic_or_mixed_script_object_keys_fail_closed(
    dynamic_key: str,
) -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="dynamic-key-v1",
            products=[
                {
                    "attributes": {
                        dynamic_key: "PRIVATE_VALUE_MUST_NOT_BE_EXPORTED"
                    }
                }
            ],
        )

    assert caught.value.code == "input_shape_invalid"
    assert dynamic_key not in str(caught.value)


class _LyingProductSequence(Sequence[Mapping[str, Any]]):
    def __len__(self) -> int:
        return 1

    def __getitem__(self, index: int) -> Mapping[str, Any]:
        if 0 <= index <= MAX_PRODUCTS:
            return {"category": "synthetic"}
        raise IndexError


def test_actual_product_iteration_count_is_bounded_not_reported_len() -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="lying-sequence-v1",
            products=_LyingProductSequence(),
        )

    assert caught.value.code == "product_limit_exceeded"


class _SplitViewProduct(Mapping[str, Any]):
    def __len__(self) -> int:
        return 1

    def __iter__(self):
        return iter(("attributes",))

    def __getitem__(self, key: str) -> Any:
        if key != "attributes":
            raise KeyError(key)
        return {"email": "PRIVATE_VALUE_MUST_NOT_BE_EXPORTED"}

    def items(self):
        return (("attributes", {"safe_shape": None}),)


def test_projection_uses_single_validated_immutable_mapping_snapshot() -> None:
    report = build_structured_field_discovery(
        fixture_id="split-view-mapping-v1",
        products=[_SplitViewProduct()],
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert _field(report, "attributes")["boundedObjectKeys"] == [
        "safe_shape"
    ]
    assert "email" not in encoded
    assert "PRIVATE_VALUE_MUST_NOT_BE_EXPORTED" not in encoded


def test_unapproved_hypothesis_paths_never_export_values_or_samples() -> None:
    sentinel = "UNAPPROVED_PROVIDER_VALUE_SENTINEL"
    report = build_structured_field_discovery(
        fixture_id="no-samples-v1",
        products=[
            {
                "category": sentinel,
                "attributes": {"provider_label": sentinel},
                "badges": [sentinel],
            }
        ],
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert sentinel not in encoded
    assert all(
        item["approvalStatus"] == "unreviewed" for item in report["fields"]
    )
    assert not ({"values", "value", "samples", "sample"} & set(encoded.split('"')))


@pytest.mark.parametrize(
    "sensitive_key",
    [
        "cookie",
        "Authorization",
        "apiToken",
        "browser_headers",
        "localStorage",
        "session_id",
        "csrf-token",
        "deliveryAddress",
        "email",
        "phoneNumber",
        "providerPrivateSentinel",
        "secretValue",
        "credential_id",
    ],
)
def test_sensitive_keys_fail_closed_at_any_depth(sensitive_key: str) -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="nested-sensitive-v1",
            products=[
                {
                    "attributes": {
                        "public": {
                            sensitive_key: "PRIVATE_VALUE_MUST_NOT_BE_EXPORTED"
                        }
                    }
                }
            ],
        )

    assert caught.value.code == "sensitive_key_detected"
    assert sensitive_key not in str(caught.value)


def test_storage_type_is_a_hypothesis_field_not_a_secret_escape_hatch() -> None:
    report = build_structured_field_discovery(
        fixture_id="storage-type-v1",
        products=[{"storage_type": "chilled"}],
    )

    assert _field(report, "storage_type")["observedTypes"] == ["string"]
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="nested-storage-secret-v1",
            products=[{"attributes": {"storage": "PRIVATE"}}],
        )
    assert caught.value.code == "sensitive_key_detected"


def test_json_types_are_app_owned_and_stable() -> None:
    report = build_structured_field_discovery(
        fixture_id="types-v1",
        products=[
            {
                "category": None,
                "category_id": 7,
                "category_path": ["food", None, {"level": 2}],
                "facets": {"organic": True},
                "attributes": {"weight": 0.5},
                "tags": [],
                "product_type": "vegetable",
                "packaging": False,
                "storage_type": "chilled",
                "badges": [1, 1.5, False],
            }
        ],
    )

    assert _field(report, "category")["observedTypes"] == ["null"]
    assert _field(report, "category_id")["observedTypes"] == ["integer"]
    assert _field(report, "attributes")["observedTypes"] == ["object"]
    assert _field(report, "packaging")["observedTypes"] == ["boolean"]
    assert _field(report, "category_path")["arrayItemTypes"] == [
        "null",
        "string",
        "object",
    ]
    assert _field(report, "badges")["arrayItemTypes"] == [
        "boolean",
        "integer",
        "number",
    ]


def test_product_count_is_bounded() -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="too-many-products-v1",
            products=[{} for _ in range(MAX_PRODUCTS + 1)],
        )
    assert caught.value.code == "product_limit_exceeded"


def test_string_length_is_bounded_even_for_omitted_unknown_fields() -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="long-string-v1",
            products=[{"unknown": "x" * (MAX_STRING_LENGTH + 1)}],
        )
    assert caught.value.code == "string_limit_exceeded"


def test_array_length_is_bounded() -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="long-array-v1",
            products=[{"tags": [None] * (MAX_ARRAY_ITEMS + 1)}],
        )
    assert caught.value.code == "array_limit_exceeded"


def test_object_key_count_is_bounded() -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="wide-object-v1",
            products=[
                {
                    "attributes": {
                        f"public_key_{index}": None
                        for index in range(MAX_OBJECT_KEYS + 1)
                    }
                }
            ],
        )
    assert caught.value.code == "object_limit_exceeded"


def test_nesting_depth_is_bounded() -> None:
    value: object = "leaf"
    for index in range(MAX_NESTING_DEPTH + 2):
        value = {f"public_{index}": value}

    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="deep-object-v1",
            products=[{"attributes": value}],
        )
    assert caught.value.code == "depth_limit_exceeded"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "null"),
        (True, "boolean"),
        (1, "integer"),
        (1.5, "number"),
        ("text", "string"),
        ({}, "object"),
        ([], "array"),
    ],
)
def test_supported_json_value_types(value: object, expected: str) -> None:
    report = build_structured_field_discovery(
        fixture_id=f"type-{expected}-v1",
        products=[{"category": value}],
    )
    assert _field(report, "category")["observedTypes"] == [expected]


@pytest.mark.parametrize("value", [b"bytes", object(), {1: "non-string-key"}])
def test_non_json_value_types_are_rejected(value: object) -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="non-json-v1",
            products=[{"attributes": value}],
        )
    assert caught.value.code == "input_shape_invalid"


def test_module_has_no_external_activity_imports() -> None:
    module_path = (
        Path(__file__).resolve().parents[1]
        / "kuper_browser_catalog"
        / "structured_field_discovery.py"
    )
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".", 1)[0])

    assert imported_roots <= {
        "__future__",
        "collections",
        "json",
        "math",
        "re",
        "types",
        "typing",
        "unicodedata",
    }
    source = module_path.read_text(encoding="utf-8").lower()
    for forbidden in (
        "subprocess",
        "socket",
        "urllib",
        "requests",
        "httpx",
        "playwright",
        "selenium",
        "cdp",
        "codex",
        "openai",
        "client",
    ):
        assert forbidden not in source
