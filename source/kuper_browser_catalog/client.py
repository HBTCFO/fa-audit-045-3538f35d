from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Mapping
from urllib.parse import urlsplit

from .cdp import CdpBackend, PageTarget, StdlibCdpBackend, validate_cdp_endpoint
from .errors import (
    CaptchaChallengeError,
    HttpForbiddenError,
    HttpResponseError,
    InvalidInputError,
    InvalidJsonStructureError,
    InvalidStoreError,
    NoMatchingTabError,
    UnexpectedContentTypeError,
)
from .models import CatalogSearchResult
from .normalization import normalize_products


ALLOWED_PAGE_HOSTNAME = "web.kuper.ru"
ALLOWED_API_PATH = "/api/v3/entities"
STORE_ID_PATTERN = re.compile(r"^[1-9]\d{0,9}$")
RETAILER_SLUG_PATTERN = re.compile(r"^[a-z0-9_]+$")
CHALLENGE_PATH_MARKERS = ("captcha", "challenge", "xpvnsulc")


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _validated_store_id(value: str | int) -> str:
    if isinstance(value, bool):
        raise InvalidInputError("store_id must be a positive integer.")
    store_id = str(value).strip()
    if not STORE_ID_PATTERN.fullmatch(store_id):
        raise InvalidInputError("store_id must be a positive integer.")
    return store_id


def _validated_query(value: str) -> str:
    if not isinstance(value, str):
        raise InvalidInputError("query must be a string.")
    query = value.strip()
    if not query or len(query) > 300:
        raise InvalidInputError("query must contain 1 to 300 characters.")
    if any(ord(character) < 32 for character in query):
        raise InvalidInputError("query contains control characters.")
    return query


def _validated_positive_int(
    value: int,
    *,
    field: str,
    maximum: int,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidInputError(f"{field} must be an integer.")
    if value < 1 or value > maximum:
        raise InvalidInputError(f"{field} must be between 1 and {maximum}.")
    return value


def _page_store_id(target: PageTarget) -> str | None:
    try:
        parsed = urlsplit(target.url)
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.hostname != ALLOWED_PAGE_HOSTNAME:
        return None
    from urllib.parse import parse_qs

    values = parse_qs(parsed.query).get("sid", [])
    return values[0] if len(values) == 1 else None


def _page_hostname(target: PageTarget) -> str | None:
    try:
        return urlsplit(target.url).hostname
    except ValueError:
        return None


def _retailer_slug(target: PageTarget) -> str:
    parsed = urlsplit(target.url)
    path_parts = [part for part in parsed.path.split("/") if part]
    if not path_parts or not RETAILER_SLUG_PATTERN.fullmatch(path_parts[0]):
        raise NoMatchingTabError(
            "The matching Kuper tab has no valid retailer slug."
        )
    return path_parts[0]


def build_runtime_expression(
    *,
    store_id: str,
    query: str,
    page: int,
    per_page: int,
) -> str:
    body = {
        "store_id": store_id,
        "q": query,
        "full_facets_list": True,
        "filter": [],
        "page": str(page),
        "per_page": str(per_page),
    }
    body_json = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    store_json = json.dumps(store_id)
    template = r"""
(async function () {
  const pageUrl = new URL(location.href);
  if (
    pageUrl.protocol !== "https:" ||
    pageUrl.hostname !== "web.kuper.ru" ||
    pageUrl.searchParams.get("sid") !== __STORE_ID__
  ) {
    return {
      resultType: "tab_validation_failed",
      status: null,
      contentType: null
    };
  }

  const requestBody = __REQUEST_BODY__;
  try {
    const response = await fetch("/api/v3/entities", {
      method: "POST",
      credentials: "include",
      redirect: "manual",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json"
      },
      body: JSON.stringify(requestBody)
    });

    const contentType = response.headers.get("content-type") || "";
    const responseUrl = new URL(response.url);
    const baseResult = {
      status: response.status,
      contentType: contentType,
      redirected: response.redirected,
      responseHostname: responseUrl.hostname,
      responsePathname: responseUrl.pathname
    };

    if (
      response.status !== 200 ||
      !contentType.toLowerCase().includes("application/json")
    ) {
      return Object.assign({resultType: "non_json_response"}, baseResult);
    }

    const payload = await response.json();
    if (!payload || !Array.isArray(payload.entities)) {
      return Object.assign({resultType: "invalid_json_structure"}, baseResult);
    }

    const products = payload.entities
      .map(function (entity) {
        return entity && entity.product;
      })
      .filter(function (product) {
        return product && typeof product === "object";
      })
      .map(function (product) {
        const images = Array.isArray(product.image_urls)
          ? product.image_urls
          : [];
        const item = {
          id: product.id == null ? null : product.id,
          sku: product.sku == null ? null : product.sku,
          name: product.name == null ? null : product.name,
          price: product.price == null ? null : product.price,
          originalPrice:
            product.original_price == null ? null : product.original_price,
          discount: product.discount == null ? null : product.discount,
          volume:
            product.human_volume == null
              ? product.volume == null
                ? null
                : product.volume
              : product.human_volume,
          available: product.available == null ? null : product.available,
          permalink:
            product.canonical_url == null ? null : product.canonical_url,
          firstImage: images.length ? images[0] : null
        };
        if (Object.prototype.hasOwnProperty.call(product, "brand")) {
          item.brand =
            typeof product.brand === "string"
              ? product.brand
              : product.brand &&
                  typeof product.brand.name === "string"
                ? product.brand.name
                : null;
        }
        if (Object.prototype.hasOwnProperty.call(product, "unit_price")) {
          item.unit_price = product.unit_price;
        }
        return item;
      });

    return Object.assign(
      {
        resultType: "json_success",
        products: products
      },
      baseResult
    );
  } catch (error) {
    return {
      resultType: "fetch_error",
      status: null,
      contentType: null
    };
  }
})()
"""
    expression = (
        template.replace("__STORE_ID__", store_json)
        .replace("__REQUEST_BODY__", body_json)
        .strip()
    )
    if expression.count('fetch("/api/v3/entities"') != 1:
        raise AssertionError("Runtime expression must contain exactly one fetch.")
    return expression


class KuperBrowserCatalogClient:
    """Read-only catalog client using one existing same-origin Chrome page."""

    def __init__(
        self,
        *,
        cdp_endpoint: str,
        backend: CdpBackend | None = None,
        timeout: float = 20.0,
        allow_mass_volume_approximation: bool = False,
    ) -> None:
        self.cdp_endpoint = validate_cdp_endpoint(cdp_endpoint)
        self.backend = backend or StdlibCdpBackend()
        if timeout <= 0 or timeout > 120:
            raise InvalidInputError("timeout must be between 0 and 120 seconds.")
        self.timeout = float(timeout)
        self.allow_mass_volume_approximation = (
            allow_mass_volume_approximation
        )

    def _select_target(self, store_id: str) -> PageTarget:
        pages = self.backend.list_pages(self.cdp_endpoint)
        web_pages = [
            page
            for page in pages
            if _page_hostname(page) == ALLOWED_PAGE_HOSTNAME
        ]
        if not web_pages:
            raise NoMatchingTabError(
                "No existing web.kuper.ru page was found."
            )

        matching = [
            page for page in web_pages if _page_store_id(page) == store_id
        ]
        if not matching:
            raise InvalidStoreError(
                "No web.kuper.ru page matches the requested store.",
                details={"storeId": store_id},
            )
        if len(matching) != 1:
            raise NoMatchingTabError(
                "More than one matching web.kuper.ru page was found.",
                details={"matchingTabCount": len(matching)},
            )
        return matching[0]

    @staticmethod
    def _raise_for_result(result: Mapping[str, Any]) -> None:
        result_type = result.get("resultType")
        status = result.get("status")
        content_type = str(result.get("contentType") or "")
        response_hostname = str(result.get("responseHostname") or "")
        response_pathname = str(result.get("responsePathname") or "")

        if result_type == "tab_validation_failed":
            raise InvalidStoreError(
                "The selected page no longer matches the requested store."
            )
        if result_type == "fetch_error":
            raise HttpResponseError(
                "The same-origin catalog fetch failed.",
                details={"status": None, "contentType": None},
            )
        if status == 403:
            raise HttpForbiddenError(
                "Kuper returned HTTP 403.",
                details={"status": 403, "contentType": content_type or None},
            )

        challenge_hint = any(
            marker in response_pathname.casefold()
            for marker in CHALLENGE_PATH_MARKERS
        )
        if challenge_hint or (
            content_type.casefold().startswith("text/html")
            and response_hostname == ALLOWED_PAGE_HOSTNAME
        ):
            raise CaptchaChallengeError(
                "Kuper returned a CAPTCHA or browser challenge.",
                details={
                    "status": status,
                    "contentType": content_type or None,
                },
            )
        if (
            response_hostname != ALLOWED_PAGE_HOSTNAME
            or response_pathname != ALLOWED_API_PATH
        ):
            raise HttpResponseError(
                "Kuper returned a response from an unexpected route.",
                details={
                    "status": status,
                    "contentType": content_type or None,
                    "responseHostname": response_hostname or None,
                    "responsePathname": response_pathname or None,
                },
            )
        if status != 200:
            raise HttpResponseError(
                "Kuper returned an unsuccessful HTTP status.",
                details={"status": status, "contentType": content_type or None},
            )
        if "application/json" not in content_type.casefold():
            raise UnexpectedContentTypeError(
                "Kuper returned an unexpected Content-Type.",
                details={"status": status, "contentType": content_type or None},
            )
        if result_type == "invalid_json_structure":
            raise InvalidJsonStructureError(
                "Kuper JSON does not contain an entities array."
            )
        if result_type != "json_success":
            raise InvalidJsonStructureError(
                "Kuper returned an unknown result structure."
            )

    def search(
        self,
        *,
        store_id: str | int,
        query: str,
        page: int = 1,
        per_page: int = 24,
    ) -> CatalogSearchResult:
        validated_store_id = _validated_store_id(store_id)
        validated_query = _validated_query(query)
        validated_page = _validated_positive_int(
            page,
            field="page",
            maximum=1000,
        )
        validated_per_page = _validated_positive_int(
            per_page,
            field="per_page",
            maximum=24,
        )

        target = self._select_target(validated_store_id)
        retailer_slug = _retailer_slug(target)
        expression = build_runtime_expression(
            store_id=validated_store_id,
            query=validated_query,
            page=validated_page,
            per_page=validated_per_page,
        )
        result = self.backend.evaluate(
            target,
            expression,
            timeout=self.timeout,
        )
        self._raise_for_result(result)

        products = result.get("products")
        if not isinstance(products, list) or not all(
            isinstance(product, Mapping) for product in products
        ):
            raise InvalidJsonStructureError(
                "Kuper JSON contains an invalid product list."
            )

        fetched_at = _utc_now()
        offers = normalize_products(
            products,
            store_id=validated_store_id,
            retailer_slug=retailer_slug,
            query=validated_query,
            fetched_at=fetched_at,
            allow_mass_volume_approximation=(
                self.allow_mass_volume_approximation
            ),
        )
        return CatalogSearchResult(
            source="kuper",
            store_id=validated_store_id,
            retailer_slug=retailer_slug,
            query=validated_query,
            fetched_at=fetched_at,
            http_status=int(result["status"]),
            content_type=str(result["contentType"]),
            offers=offers,
            request_count=1,
            retries=0,
        )
