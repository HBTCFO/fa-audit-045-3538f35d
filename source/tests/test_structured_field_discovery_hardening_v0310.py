from __future__ import annotations

import json

import pytest

from kuper_browser_catalog.structured_field_discovery import (
    StructuredFieldDiscoveryError,
    build_structured_field_discovery,
)


def _encoded_report(products: list[dict[str, object]]) -> str:
    return json.dumps(
        build_structured_field_discovery(
            fixture_id="sensitive-key-hardening-v0310",
            products=products,
        ),
        ensure_ascii=False,
        sort_keys=True,
    )


def test_benign_auth_and_token_substrings_are_not_sensitive_tokens() -> None:
    encoded = _encoded_report(
        [
            {
                "authenticity": "synthetic",
                "attributes": {
                    "authenticity": "synthetic",
                    "authenticity_score": 1,
                    "author": "synthetic",
                    "authority": "synthetic",
                    "headerless": True,
                    "tokenizer": "synthetic",
                },
            }
        ]
    )

    assert '"boundedObjectKeys": [' in encoded
    for safe_key in (
        "authenticity",
        "authenticity_score",
        "author",
        "authority",
        "headerless",
        "tokenizer",
    ):
        assert safe_key in encoded


def test_nfkc_normalized_benign_authenticity_key_is_allowed() -> None:
    encoded = _encoded_report(
        [{"attributes": {"ａｕｔｈｅｎｔｉｃｉｔｙ": "synthetic"}}]
    )

    assert "authenticity" in encoded
    assert "ａｕｔｈｅｎｔｉｃｉｔｙ" not in encoded


def test_storage_type_exception_is_limited_to_reviewed_paths() -> None:
    encoded = _encoded_report(
        [
            {
                "storage_type": "chilled",
                "attributes": {"storage_type": "chilled"},
            }
        ]
    )
    assert "storage_type" in encoded

    for products in (
        [{"facets": {"storage_type": "chilled"}}],
        [{"attributes": {"storageType": "chilled"}}],
        [{"attributes": {"storage_type": {"token": "private"}}}],
        [{"storage": "private"}],
    ):
        with pytest.raises(StructuredFieldDiscoveryError) as caught:
            build_structured_field_discovery(
                fixture_id="storage-path-boundary-v0310",
                products=products,
            )
        assert caught.value.code == "sensitive_key_detected"


@pytest.mark.parametrize(
    "sensitive_key",
    [
        "cookie",
        "cookies",
        "authentication",
        "authorization",
        "authorisation",
        "auth-token",
        "apiToken",
        "apiKey",
        "api_key",
        "accessKey",
        "access_key",
        "access_token",
        "refreshToken",
        "password",
        "passwd",
        "bearer",
        "oauthCode",
        "oauth_code",
        "browserHeaders",
        "localStorage",
        "sessionStorage",
        "sessionId",
        "csrfToken",
        "deliveryAddress",
        "emailAddress",
        "phoneNumber",
        "credentials",
        "privateKey",
        "secretKey",
        "providerSentinel",
        "pass_word",
        "to_ken",
        "se_cret",
        "api__key",
    ],
)
def test_tokenized_and_compact_sensitive_aliases_still_fail_closed(
    sensitive_key: str,
) -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="sensitive-alias-v0310",
            products=[{"attributes": {sensitive_key: "private"}}],
        )

    assert caught.value.code == "sensitive_key_detected"
    assert sensitive_key not in str(caught.value)


def test_nfkc_confusable_sensitive_alias_still_fails_closed() -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="nfkc-sensitive-v0310",
            products=[{"attributes": {"ａｐｉＴｏｋｅｎ": "private"}}],
        )

    assert caught.value.code == "sensitive_key_detected"


@pytest.mark.parametrize(
    "unsafe_key",
    [
        "api\u200bToken",
        "safe\tkey",
    ],
)
def test_control_or_format_characters_in_keys_fail_closed(
    unsafe_key: str,
) -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="control-key-v0310",
            products=[{"attributes": {unsafe_key: "private"}}],
        )

    assert caught.value.code == "input_shape_invalid"
    assert unsafe_key not in str(caught.value)


@pytest.mark.parametrize("unsafe_value", ["safe\u200bvalue", "safe\tvalue"])
def test_control_or_format_characters_in_string_values_fail_closed(
    unsafe_value: str,
) -> None:
    with pytest.raises(StructuredFieldDiscoveryError) as caught:
        build_structured_field_discovery(
            fixture_id="control-value-v0310",
            products=[{"attributes": {"public": unsafe_value}}],
        )

    assert caught.value.code == "input_shape_invalid"
    assert unsafe_value not in str(caught.value)
