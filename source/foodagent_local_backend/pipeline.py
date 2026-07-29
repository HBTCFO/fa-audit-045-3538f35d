from __future__ import annotations

from dataclasses import dataclass
from threading import Event
from typing import Callable, Protocol
from urllib.parse import parse_qs, urlsplit

from kuper_browser_catalog.basket_pipeline import (
    FoodAgentBasketPipeline,
    PipelineCancelledError,
)
from kuper_browser_catalog.acquisition import KuperAcquisitionAdapter
from kuper_browser_catalog.clarification_models import (
    ClarificationCancelledError,
    ClarificationExpiredError,
    InternalClarificationRequest,
    UserVariantDecision,
)
from kuper_browser_catalog.basket_recommendation_engine import (
    BasketRecommendationEngine,
)
from kuper_browser_catalog.candidate_matcher import NeuralCandidateMatcher
from kuper_browser_catalog.cdp import CdpBackend, StdlibCdpBackend
from kuper_browser_catalog.client import KuperBrowserCatalogClient
from kuper_browser_catalog.errors import (
    CaptchaChallengeError,
    CdpUnavailableError,
    HttpForbiddenError,
    HttpResponseError,
    InvalidJsonStructureError,
    InvalidStoreError,
    NoMatchingTabError,
    UnexpectedContentTypeError,
)
from kuper_browser_catalog.matcher_errors import MatcherError
from kuper_browser_catalog.matcher_provider import CodexCliMatcherProvider
from kuper_browser_catalog.item_recommendation_engine import (
    SingleItemRecommendationEngine,
)
from kuper_browser_catalog.pipeline_models import (
    PipelineMode,
    ShoppingListLineRequest,
    ShoppingListRequest,
)
from kuper_browser_catalog.recommendation_models import OptimizationPolicy
from kuper_browser_catalog.pwa_exporter import PwaBasketPlanExporter
from kuper_browser_catalog.trusted_attributes import (
    requires_manual_safety_check,
)

from .config import BackendConfig
from .errors import PipelineCancelled, SafeBackendError
from .models import JobStage, ShoppingLineInput, utc_now


ProgressCallback = Callable[[JobStage, int], None]
ClarificationCallback = Callable[
    [InternalClarificationRequest],
    UserVariantDecision,
]


@dataclass(frozen=True)
class BrowserReadiness:
    window_found: bool
    matching_storefront_open: bool
    problem_code: str | None = None


class PipelineRunner(Protocol):
    def inspect_browser(self) -> BrowserReadiness: ...

    def run(
        self,
        lines: tuple[ShoppingLineInput, ...],
        *,
        progress: ProgressCallback,
        cancel_event: Event,
        clarification_callback: ClarificationCallback | None = None,
    ) -> dict: ...


def map_pipeline_error(exc: Exception) -> SafeBackendError:
    if isinstance(exc, CdpUnavailableError):
        return SafeBackendError("browser_not_running", needs_user_action=True)
    if isinstance(exc, NoMatchingTabError):
        return SafeBackendError("kuper_tab_not_ready", needs_user_action=True)
    if isinstance(exc, InvalidStoreError):
        return SafeBackendError("wrong_store", needs_user_action=True)
    if isinstance(exc, (CaptchaChallengeError, HttpForbiddenError)):
        return SafeBackendError("protection_check", needs_user_action=True)
    if isinstance(
        exc,
        (
            HttpResponseError,
            UnexpectedContentTypeError,
            InvalidJsonStructureError,
        ),
    ):
        return SafeBackendError("catalog_unavailable")
    if isinstance(exc, MatcherError):
        return SafeBackendError("ai_unavailable")
    return SafeBackendError("internal_error")


class LocalBrowserReadinessProbe:
    """Reads only the local target list; never requests cookies or storage."""

    def __init__(
        self,
        config: BackendConfig,
        *,
        cdp_backend: CdpBackend | None = None,
    ) -> None:
        self.config = config
        self.cdp_backend = cdp_backend or StdlibCdpBackend()

    def inspect(self) -> BrowserReadiness:
        pages = self.cdp_backend.list_pages(self.config.cdp_endpoint)
        kuper_pages = []
        matching = []
        for page in pages:
            try:
                parsed = urlsplit(page.url)
            except ValueError:
                continue
            if parsed.scheme != "https" or parsed.hostname != "web.kuper.ru":
                continue
            kuper_pages.append(page)
            sid = parse_qs(parsed.query).get("sid", [])
            parts = [part for part in parsed.path.split("/") if part]
            if (
                sid == [self.config.store_id]
                and parts
                and parts[0] == self.config.retailer_slug
            ):
                matching.append(page)
        return BrowserReadiness(
            window_found=bool(kuper_pages),
            matching_storefront_open=len(matching) == 1,
            problem_code=(
                None
                if len(matching) == 1
                else (
                    "browser_not_running"
                    if not pages
                    else (
                        "kuper_tab_not_ready"
                        if not kuper_pages
                        else "wrong_store"
                    )
                )
            ),
        )


class LivePipelineRunner:
    """Future live adapter. It is constructed only by the real entrypoint."""

    def __init__(
        self,
        *,
        config: BackendConfig,
        pipeline: FoodAgentBasketPipeline,
        browser_probe: LocalBrowserReadinessProbe,
    ) -> None:
        self.config = config
        self.pipeline = pipeline
        self.browser_probe = browser_probe

    def inspect_browser(self) -> BrowserReadiness:
        try:
            return self.browser_probe.inspect()
        except CdpUnavailableError:
            return BrowserReadiness(False, False)

    def run(
        self,
        lines: tuple[ShoppingLineInput, ...],
        *,
        progress: ProgressCallback,
        cancel_event: Event,
        clarification_callback: ClarificationCallback | None = None,
    ) -> dict:
        if cancel_event.is_set():
            raise PipelineCancelled()
        request = ShoppingListRequest(
            store_id=self.config.store_id,
            retailer_slug=self.config.retailer_slug,
            lines=tuple(
                ShoppingListLineRequest(
                    line_id=line.line_id,
                    original_text=line.text,
                    requested_packages=line.requested_packages,
                )
                for line in lines
            ),
            policy=OptimizationPolicy(),
            created_at=utc_now(),
        )
        all_lines_are_guarded = all(
            requires_manual_safety_check(line.text) for line in lines
        )
        if not all_lines_are_guarded:
            readiness = self.browser_probe.inspect()
            if readiness.problem_code == "browser_not_running":
                raise SafeBackendError(
                    "browser_not_running", needs_user_action=True
                )
            if not readiness.matching_storefront_open:
                raise SafeBackendError(
                    readiness.problem_code or "kuper_tab_not_ready",
                    needs_user_action=True,
                )
        try:
            run_options = {
                "mode": PipelineMode.LIVE,
                "progress_callback": (
                    lambda stage, processed, _total: progress(
                        JobStage(stage), processed
                    )
                ),
                "cancel_check": cancel_event.is_set,
                "deduplicate_queries": False,
            }
            if clarification_callback is not None:
                run_options["clarification_callback"] = (
                    clarification_callback
                )
            result = self.pipeline.run(request, **run_options)
        except (
            PipelineCancelled,
            PipelineCancelledError,
            ClarificationCancelledError,
        ):
            raise PipelineCancelled()
        except ClarificationExpiredError:
            raise
        except Exception as exc:
            raise map_pipeline_error(exc) from None
        plan = result.pwa_plan
        if not plan.get("items") and plan.get("unresolvedLines"):
            reasons = {
                str(line.get("reason", ""))
                for line in plan.get("unresolvedLines", [])
                if isinstance(line, dict)
            }
            if reasons == {"safety_constraint_requires_manual_check"}:
                # This is a deliberate, user-visible unresolved result, not
                # an infrastructure failure. No catalog/provider call was
                # attempted for the guarded line.
                return plan
            code_map = {
                "cdp_unavailable": ("browser_not_running", True),
                "no_matching_web_kuper_tab": (
                    "kuper_tab_not_ready",
                    True,
                ),
                "invalid_sid_or_store": ("wrong_store", True),
                "http_403": ("protection_check", True),
                "captcha_or_challenge": ("protection_check", True),
                "unexpected_content_type": (
                    "catalog_unavailable",
                    False,
                ),
                "invalid_json_structure": (
                    "catalog_unavailable",
                    False,
                ),
                "http_response_error": (
                    "catalog_unavailable",
                    False,
                ),
                "matcher_error": ("ai_unavailable", False),
                "matcher_provider_error": ("ai_unavailable", False),
                "matcher_provider_timeout": ("ai_unavailable", False),
                "matcher_output_validation_error": (
                    "ai_unavailable",
                    False,
                ),
            }
            for reason in reasons:
                if reason in code_map:
                    safe_code, needs_action = code_map[reason]
                    raise SafeBackendError(
                        safe_code,
                        needs_user_action=needs_action,
                    )
            raise SafeBackendError("no_suitable_product")
        return plan


class LazyLivePipelineRunner:
    """Creates the developer-only Codex pipeline after an explicit job starts."""

    def __init__(self, config: BackendConfig) -> None:
        self.config = config
        self.browser_probe = LocalBrowserReadinessProbe(config)

    def inspect_browser(self) -> BrowserReadiness:
        try:
            return self.browser_probe.inspect()
        except CdpUnavailableError:
            return BrowserReadiness(False, False)

    def run(
        self,
        lines: tuple[ShoppingLineInput, ...],
        *,
        progress: ProgressCallback,
        cancel_event: Event,
        clarification_callback: ClarificationCallback | None = None,
    ) -> dict:
        if cancel_event.is_set():
            raise PipelineCancelled()
        if all(
            requires_manual_safety_check(line.text) for line in lines
        ):
            guarded_pipeline = FoodAgentBasketPipeline(
                catalog_client=None,
                candidate_matcher=None,
                item_engine=SingleItemRecommendationEngine(),
                basket_engine=BasketRecommendationEngine(),
                exporter=PwaBasketPlanExporter(),
            )
            guarded_runner = LivePipelineRunner(
                config=self.config,
                pipeline=guarded_pipeline,
                browser_probe=self.browser_probe,
            )
            return guarded_runner.run(
                lines,
                progress=progress,
                cancel_event=cancel_event,
                clarification_callback=clarification_callback,
            )
        if not self.config.allow_codex_cli:
            raise SafeBackendError("ai_provider_not_enabled")
        try:
            catalog = KuperBrowserCatalogClient(
                cdp_endpoint=self.config.cdp_endpoint
            )
            provider = CodexCliMatcherProvider()
            matcher = NeuralCandidateMatcher(provider)
            pipeline = FoodAgentBasketPipeline(
                catalog_client=catalog,
                acquisition_adapter=KuperAcquisitionAdapter(catalog),
                candidate_matcher=matcher,
                item_engine=SingleItemRecommendationEngine(),
                basket_engine=BasketRecommendationEngine(),
                exporter=PwaBasketPlanExporter(),
            )
            live = LivePipelineRunner(
                config=self.config,
                pipeline=pipeline,
                browser_probe=self.browser_probe,
            )
            return live.run(
                lines,
                progress=progress,
                cancel_event=cancel_event,
                clarification_callback=clarification_callback,
            )
        except (
            PipelineCancelled,
            ClarificationExpiredError,
            SafeBackendError,
        ):
            raise
        except ClarificationCancelledError:
            raise PipelineCancelled() from None
        except Exception as exc:
            raise map_pipeline_error(exc) from None
