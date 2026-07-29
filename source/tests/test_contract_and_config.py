from __future__ import annotations

import copy
from pathlib import Path

import pytest

from foodagent_local_backend.config import (
    BackendConfig,
    ConfigurationError,
)
from foodagent_local_backend.plan_contract import (
    PlanContractError,
    validate_pwa_plan_v11,
)


def test_config_restricts_loopback_store_and_local_cdp(tmp_path: Path):
    base = dict(
        data_dir=tmp_path / "data",
        pwa_dist=tmp_path / "dist",
        cdp_endpoint="http://127.0.0.1:9223",
    )
    assert BackendConfig(**base).validate().host == "127.0.0.1"
    with pytest.raises(ConfigurationError):
        BackendConfig(**base, host="0.0.0.0").validate()
    with pytest.raises(ConfigurationError):
        BackendConfig(**base, store_id="9999").validate()
    with pytest.raises(ConfigurationError):
        BackendConfig(
            **{**base, "cdp_endpoint": "http://example.com:9223"}
        ).validate()


def test_diagnostics_requires_explicit_binary_environment_value(
    monkeypatch,
    tmp_path: Path,
):
    monkeypatch.delenv("FOODAGENT_DIAGNOSTICS", raising=False)
    assert (
        BackendConfig.from_environment(tmp_path).diagnostics_enabled
        is False
    )
    monkeypatch.setenv("FOODAGENT_DIAGNOSTICS", "1")
    assert (
        BackendConfig.from_environment(tmp_path).diagnostics_enabled
        is True
    )
    monkeypatch.setenv("FOODAGENT_DIAGNOSTICS", "yes")
    with pytest.raises(ConfigurationError):
        BackendConfig.from_environment(tmp_path)


def test_pipeline_contract_accepts_fifty_lines_and_rejects_twenty_one_packages():
    from kuper_browser_catalog.matcher_models import SubstitutionPolicy
    from kuper_browser_catalog.pipeline_models import (
        ShoppingListLineRequest,
        ShoppingListRequest,
    )
    from kuper_browser_catalog.recommendation_models import OptimizationPolicy

    request = ShoppingListRequest(
        store_id="6659",
        retailer_slug="magnit_express",
        lines=tuple(
            ShoppingListLineRequest(
                line_id=f"line-{index}",
                original_text=f"товар {index}",
                requested_packages=1,
                substitution_policy=SubstitutionPolicy.UNSPECIFIED,
            )
            for index in range(50)
        ),
        policy=OptimizationPolicy(),
        created_at="2026-07-24T00:00:00Z",
    )
    request.validate()
    invalid = ShoppingListRequest(
        store_id=request.store_id,
        retailer_slug=request.retailer_slug,
        lines=(
            ShoppingListLineRequest(
                line_id="line-1",
                original_text="молоко",
                requested_packages=21,
            ),
        ),
        policy=request.policy,
        created_at=request.created_at,
    )
    with pytest.raises(Exception):
        invalid.validate()


def test_browser_readiness_distinguishes_missing_tab_and_wrong_store(
    tmp_path: Path,
):
    from kuper_browser_catalog.cdp import PageTarget
    from foodagent_local_backend.pipeline import LocalBrowserReadinessProbe

    class Pages:
        def __init__(self, urls):
            self.urls = urls

        def list_pages(self, _endpoint):
            return tuple(
                PageTarget(str(index), url, "ws://127.0.0.1:9223/devtools/page/x")
                for index, url in enumerate(self.urls)
            )

    config = BackendConfig(
        data_dir=tmp_path / "data",
        pwa_dist=tmp_path / "dist",
        cdp_endpoint="http://127.0.0.1:9223",
    ).validate()
    missing = LocalBrowserReadinessProbe(
        config,
        cdp_backend=Pages(["about:blank"]),
    ).inspect()
    assert missing.window_found is False
    assert missing.problem_code == "kuper_tab_not_ready"
    wrong = LocalBrowserReadinessProbe(
        config,
        cdp_backend=Pages([
            "https://web.kuper.ru/magnit_express/search?sid=9999&q=test"
        ]),
    ).inspect()
    assert wrong.problem_code == "wrong_store"
    ready = LocalBrowserReadinessProbe(
        config,
        cdp_backend=Pages([
            "https://web.kuper.ru/magnit_express/search?sid=6659&q=test"
        ]),
    ).inspect()
    assert ready.matching_storefront_open is True
    assert ready.problem_code is None


def test_plan_rejects_wrong_store_and_swapped_urls(plan_fixture):
    wrong_store = copy.deepcopy(plan_fixture)
    wrong_store["store"]["storeId"] = "9999"
    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(wrong_store)
    swapped = copy.deepcopy(plan_fixture)
    swapped["store"]["storefrontUrl"], swapped["store"]["cartUrl"] = (
        swapped["store"]["cartUrl"],
        swapped["store"]["storefrontUrl"],
    )
    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(swapped)


@pytest.mark.parametrize(
    "url",
    [
        "http://web.kuper.ru/product/test?sid=6659",
        "https://evil.example/product/test?sid=6659",
        "https://web.kuper.ru/checkout?sid=6659",
        "https://web.kuper.ru/product/test?sid=6659&x=1",
        "https://web.kuper.ru/product/test?sid=6659#fragment",
    ],
)
def test_plan_rejects_unsafe_product_urls(plan_fixture, url):
    changed = copy.deepcopy(plan_fixture)
    changed["items"][0]["productUrl"] = url
    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(changed)


def test_plan_rejects_internal_fields(plan_fixture):
    changed = copy.deepcopy(plan_fixture)
    changed["providerMetadata"] = {"name": "hidden"}
    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(changed)


def test_plan_rejects_unknown_fields_and_inconsistent_money(plan_fixture):
    unknown = copy.deepcopy(plan_fixture)
    unknown["items"][0]["debugValue"] = "hidden"
    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(unknown)
    inconsistent = copy.deepcopy(plan_fixture)
    inconsistent["items"][0]["lineTotalRub"] = 1
    with pytest.raises(PlanContractError):
        validate_pwa_plan_v11(inconsistent)
