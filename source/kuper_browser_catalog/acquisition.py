"""Provider-specific acquisition for current Kuper offers and semantics.

The adapter deliberately separates two provider facts:

* the search response owns current price, availability and package data;
* the category response may add positive category membership.

Category absence is never converted into negative evidence.  No raw request,
raw response, cookie, header or browser-storage value is persisted.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Mapping

from .client import KuperBrowserCatalogClient, _utc_now
from .errors import InvalidJsonStructureError, InvalidStoreError
from .models import CatalogSearchResult
from .provider_category_evidence import (
    ProviderCategoryMembershipEvidence,
    build_live_provider_category_membership_evidence,
)
from .text_normalization import normalize_boundary_text


CUCUMBER_QUERY = "огурцы"
CUCUMBER_CATEGORY_PATH = (
    "/magnit_express/c/"
    "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
)
CUCUMBER_CATEGORY_PERMALINK = (
    "ovoshchi-frukti-orekhi-3f70c12/ovoshchi"
)
_OFFER_ID = re.compile(r"[0-9]{1,20}\Z")
_SKU = re.compile(r"[0-9A-Za-z._:-]{1,160}\Z")
_MAX_CATEGORY_PRODUCTS = 100
_MAX_CATEGORY_TOTAL = 100_000
_MAX_CATEGORY_PAGES = 10_000


@dataclass(frozen=True)
class KuperCategorySnapshot:
    """Value-minimized category projection returned by one provider call."""

    fetched_at: str
    members: tuple[tuple[str, str, str], ...]
    current_page: int
    per_page: int
    total_count: int
    total_pages: int
    request_count: int = 1
    retries: int = 0


@dataclass(frozen=True)
class KuperAcquisitionResult:
    """One catalog acquisition plus optional positive semantic evidence."""

    catalog: CatalogSearchResult
    provider_category_evidence: (
        ProviderCategoryMembershipEvidence | None
    )
    provider_request_count: int
    retries: int


def _metadata_int(
    value: object,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool):
        raise InvalidJsonStructureError(
            "Kuper category metadata contains a boolean integer."
        )
    if isinstance(value, int):
        result = value
    elif (
        isinstance(value, str)
        and value.isascii()
        and value.isdigit()
    ):
        result = int(value)
    else:
        raise InvalidJsonStructureError(
            "Kuper category metadata is invalid."
        )
    if not minimum <= result <= maximum:
        raise InvalidJsonStructureError(
            "Kuper category metadata is outside allowed bounds."
        )
    return result


def build_category_runtime_expression(
    *,
    store_id: str,
) -> str:
    """Build one fixed, read-only category request in the existing page."""

    body = {
        "store_id": store_id,
        "q": "",
        "full_facets_list": True,
        "filter": [],
        "category_permalink": CUCUMBER_CATEGORY_PERMALINK,
        "page": "1",
        "per_page": "24",
    }
    body_json = json.dumps(
        body,
        ensure_ascii=False,
        separators=(",", ":"),
    )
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
    if (
      !payload ||
      !Array.isArray(payload.entities) ||
      !payload.meta ||
      typeof payload.meta !== "object"
    ) {
      return Object.assign(
        {resultType: "invalid_json_structure"},
        baseResult
      );
    }

    const members = payload.entities
      .map(function (entity) {
        return entity && entity.product;
      })
      .filter(function (product) {
        return product && typeof product === "object";
      })
      .map(function (product) {
        return {
          id: product.id == null ? null : String(product.id),
          sku: product.sku == null ? null : String(product.sku),
          name: product.name == null ? null : product.name
        };
      });

    return Object.assign(
      {
        resultType: "json_success",
        members: members,
        meta: {
          current_page:
            payload.meta.current_page == null
              ? payload.meta.page
              : payload.meta.current_page,
          per_page: payload.meta.per_page,
          total_count: payload.meta.total_count,
          total_pages: payload.meta.total_pages
        }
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
        raise AssertionError(
            "Category expression must contain exactly one fetch."
        )
    return expression


class KuperAcquisitionAdapter:
    """Acquires Kuper offers and binds supported provider semantics."""

    def __init__(
        self,
        catalog_client: KuperBrowserCatalogClient,
    ) -> None:
        self.catalog_client = catalog_client

    @staticmethod
    def _supports_category_evidence(query: str) -> bool:
        return (
            normalize_boundary_text(
                query,
                casefold=True,
                maximum=300,
            )
            == CUCUMBER_QUERY
        )

    def _fetch_cucumber_category(
        self,
        *,
        store_id: str,
        retailer_slug: str,
    ) -> KuperCategorySnapshot:
        if store_id != "6659" or retailer_slug != "magnit_express":
            raise InvalidStoreError(
                "Dynamic category evidence is not configured for this store."
            )
        target = self.catalog_client._select_target(store_id)
        expression = build_category_runtime_expression(store_id=store_id)
        result = self.catalog_client.backend.evaluate(
            target,
            expression,
            timeout=self.catalog_client.timeout,
        )
        self.catalog_client._raise_for_result(result)

        raw_members = result.get("members")
        raw_meta = result.get("meta")
        if (
            not isinstance(raw_members, list)
            or not isinstance(raw_meta, Mapping)
            or not 1 <= len(raw_members) <= _MAX_CATEGORY_PRODUCTS
        ):
            raise InvalidJsonStructureError(
                "Kuper category response has an invalid projection."
            )

        members: list[tuple[str, str, str]] = []
        observed_ids: set[str] = set()
        for raw_member in raw_members:
            if not isinstance(raw_member, Mapping):
                raise InvalidJsonStructureError(
                    "Kuper category member is invalid."
                )
            offer_id = raw_member.get("id")
            sku = raw_member.get("sku")
            name = raw_member.get("name")
            if (
                not isinstance(offer_id, str)
                or _OFFER_ID.fullmatch(offer_id) is None
                or not isinstance(sku, str)
                or _SKU.fullmatch(sku) is None
                or not isinstance(name, str)
                or not 1 <= len(name) <= 1000
                or any(ord(character) < 32 for character in name)
                or offer_id in observed_ids
            ):
                raise InvalidJsonStructureError(
                    "Kuper category member identity is invalid."
                )
            observed_ids.add(offer_id)
            members.append((offer_id, sku, name))

        current_page = _metadata_int(
            raw_meta.get("current_page"),
            minimum=1,
            maximum=1000,
        )
        per_page = _metadata_int(
            raw_meta.get("per_page"),
            minimum=1,
            maximum=100,
        )
        total_count = _metadata_int(
            raw_meta.get("total_count"),
            minimum=0,
            maximum=_MAX_CATEGORY_TOTAL,
        )
        total_pages = _metadata_int(
            raw_meta.get("total_pages"),
            minimum=1,
            maximum=_MAX_CATEGORY_PAGES,
        )
        if (
            current_page != 1
            or per_page != 24
            or total_count < len(members)
            or total_pages < current_page
        ):
            raise InvalidJsonStructureError(
                "Kuper category pagination does not match the request."
            )
        return KuperCategorySnapshot(
            fetched_at=_utc_now(),
            members=tuple(members),
            current_page=current_page,
            per_page=per_page,
            total_count=total_count,
            total_pages=total_pages,
        )

    def acquire(
        self,
        *,
        store_id: str,
        query: str,
        page: int = 1,
        per_page: int = 24,
    ) -> KuperAcquisitionResult:
        catalog = self.catalog_client.search(
            store_id=store_id,
            query=query,
            page=page,
            per_page=per_page,
        )
        if not self._supports_category_evidence(catalog.query):
            return KuperAcquisitionResult(
                catalog=catalog,
                provider_category_evidence=None,
                provider_request_count=catalog.request_count,
                retries=catalog.retries,
            )

        snapshot = self._fetch_cucumber_category(
            store_id=catalog.store_id,
            retailer_slug=catalog.retailer_slug,
        )
        evidence = build_live_provider_category_membership_evidence(
            offers=catalog.offers,
            category_members=snapshot.members,
            category_fetched_at=snapshot.fetched_at,
            current_page=snapshot.current_page,
            per_page=snapshot.per_page,
            total_count=snapshot.total_count,
            total_pages=snapshot.total_pages,
        )
        return KuperAcquisitionResult(
            catalog=catalog,
            provider_category_evidence=evidence,
            provider_request_count=(
                catalog.request_count + snapshot.request_count
            ),
            retries=catalog.retries + snapshot.retries,
        )


__all__ = [
    "CUCUMBER_CATEGORY_PATH",
    "CUCUMBER_CATEGORY_PERMALINK",
    "KuperAcquisitionAdapter",
    "KuperAcquisitionResult",
    "KuperCategorySnapshot",
    "build_category_runtime_expression",
]
