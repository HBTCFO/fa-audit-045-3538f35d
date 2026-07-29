from __future__ import annotations

from typing import Any, Mapping


class KuperCatalogError(RuntimeError):
    """Base error carrying a stable machine-readable code and safe details."""

    code = "kuper_catalog_error"

    def __init__(
        self,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


class InvalidInputError(KuperCatalogError):
    code = "invalid_input"


class CdpUnavailableError(KuperCatalogError):
    code = "cdp_unavailable"


class NoMatchingTabError(KuperCatalogError):
    code = "no_matching_web_kuper_tab"


class InvalidStoreError(KuperCatalogError):
    code = "invalid_sid_or_store"


class HttpForbiddenError(KuperCatalogError):
    code = "http_403"


class CaptchaChallengeError(KuperCatalogError):
    code = "captcha_or_challenge"


class UnexpectedContentTypeError(KuperCatalogError):
    code = "unexpected_content_type"


class InvalidJsonStructureError(KuperCatalogError):
    code = "invalid_json_structure"


class InvalidPermalinkError(KuperCatalogError):
    code = "invalid_source_permalink"


class HttpResponseError(KuperCatalogError):
    code = "http_response_error"
