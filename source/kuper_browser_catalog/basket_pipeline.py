from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol, Sequence

from .basket_models import (
    BasketLineInput,
    LINE_PROCESSING_FAILED_REASON,
    PUBLIC_UNRESOLVED_REASONS,
)
from .basket_recommendation_engine import BasketRecommendationEngine
from .clarification_models import (
    ClarificationFlowError,
    InternalClarificationOption,
    InternalClarificationRequest,
    InvalidClarificationDecisionError,
    SzmzhQueryState,
    UserVariantDecision,
)
from .errors import (
    CaptchaChallengeError,
    CdpUnavailableError,
    HttpForbiddenError,
    InvalidStoreError,
    NoMatchingTabError,
)
from .item_recommendation_engine import SingleItemRecommendationEngine
from .matcher_models import MatcherCandidate, MatcherRun
from .matcher_errors import MatcherProviderInfrastructureError
from .milk_variant_policy import parse_milk_variant_intent
from .models import NormalizedCatalogOffer
from .pipeline_models import (
    FoodAgentBasketPipelineResult,
    PipelineMode,
    ShoppingListRequest,
    normalized_query_key,
)
from .pwa_exporter import PwaBasketPlanExporter
from .provider_category_evidence import (
    ProviderCategoryMembershipEvidence,
)
from .replay_repository import ReplayArtifactRepository
from .trusted_attributes import (
    SAFETY_STOP_CODE,
    requires_manual_safety_check,
)
from .variant_family_policy import candidate_variant_code
from .variant_models import VariantResolutionStatus


class CatalogClient(Protocol):
    def search(
        self,
        *,
        store_id: str,
        query: str,
        page: int,
        per_page: int,
    ) -> Any: ...


class ProviderAcquisitionAdapter(Protocol):
    def acquire(
        self,
        *,
        store_id: str,
        query: str,
        page: int,
        per_page: int,
    ) -> Any: ...


class PipelineCandidateMatcher(Protocol):
    def analyze(
        self,
        *,
        original_query: str,
        candidates: tuple[MatcherCandidate, ...],
    ) -> MatcherRun: ...


SYSTEM_BROWSER_ERRORS = (
    CdpUnavailableError,
    NoMatchingTabError,
    InvalidStoreError,
    HttpForbiddenError,
    CaptchaChallengeError,
)
ClarificationCallback = Callable[
    [InternalClarificationRequest],
    UserVariantDecision,
]


@dataclass(frozen=True)
class LiveCatalogAcquisition:
    catalog: Any
    provider_category_evidence: (
        ProviderCategoryMembershipEvidence | None
    )
    provider_request_count: int
    retries: int

_FAMILY_QUESTIONS = {
    "огурцы": "Какие огурцы вам нужны?",
    "кофе": "Какой кофе вам нужен?",
    "молоко": "Какое молоко вам нужно?",
}
_FISH_FORM_LABELS = {
    "fillet": "Филе",
    "steak": "Стейк",
    "whole": "Целая рыба",
    "prepared": "Готовая рыба",
    "unspecified_form": "Форма не указана",
}
_FISH_FORM_ORDER = tuple(_FISH_FORM_LABELS)
_FISH_STATE_LABELS = {
    "chilled": "Охлаждённая",
    "frozen": "Замороженная",
    "smoked": "Копчёная",
    "salted": "Солёная",
    "unknown_state": "Способ хранения не указан",
}
_FISH_STATE_ORDER = tuple(_FISH_STATE_LABELS)


class PipelineCancelledError(RuntimeError):
    code = "pipeline_cancelled"


class SafetyConstraintRequiresManualCheckError(RuntimeError):
    code = SAFETY_STOP_CODE


class BrowserSessionCircuitBreakerOpenError(RuntimeError):
    code = "browser_session_circuit_breaker_open"


def _matcher_run_payload(run: MatcherRun) -> dict[str, Any]:
    payload = {
        "shoppingIntent": run.shopping_intent.to_dict(),
        "matches": [match.to_dict() for match in run.matches],
    }
    if run.variant_proposal is not None:
        payload["variantProposal"] = run.variant_proposal.to_dict()
    return payload


def _safe_error_code(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code in PUBLIC_UNRESOLVED_REASONS:
        return code
    return LINE_PROCESSING_FAILED_REASON


def _fish_clarification_options(
    result: Any,
) -> tuple[str, tuple[InternalClarificationOption, ...]] | None:
    resolution = result.variant_resolution
    allowed_ids = {
        group_id
        for option in (
            resolution.clarification.options
            if resolution.clarification is not None
            else ()
        )
        if not option.choose_best_value
        for group_id in option.group_ids
    }
    if not allowed_ids:
        return None
    name_by_offer_id = {
        candidate.offer_id: candidate.name
        for candidate in result.evaluated_candidates
    }
    code_by_group: dict[str, tuple[str, str]] = {}
    for group in resolution.groups:
        if group.group_id not in allowed_ids or not group.member_offer_ids:
            continue
        representative = name_by_offer_id.get(group.member_offer_ids[0])
        if representative is None:
            continue
        code = candidate_variant_code("рыба", representative)
        form, state = code.split(":", 1)
        code_by_group[group.group_id] = (form, state)

    def options_for(
        *,
        index: int,
        labels: Mapping[str, str],
        order: Sequence[str],
        omit_if_five: str,
    ) -> tuple[InternalClarificationOption, ...]:
        buckets: dict[str, list[str]] = {}
        for group_id, code in code_by_group.items():
            buckets.setdefault(code[index], []).append(group_id)
        if len(buckets) > 4:
            buckets.pop(omit_if_five, None)
        return tuple(
            InternalClarificationOption(
                label=labels[value],
                decision=UserVariantDecision(
                    allowed_group_ids=tuple(sorted(buckets[value])),
                ),
            )
            for value in order
            if value in buckets
        )

    form_options = options_for(
        index=0,
        labels=_FISH_FORM_LABELS,
        order=_FISH_FORM_ORDER,
        omit_if_five="unspecified_form",
    )
    if len(form_options) >= 2:
        return "В каком виде нужна рыба?", form_options

    state_options = options_for(
        index=1,
        labels=_FISH_STATE_LABELS,
        order=_FISH_STATE_ORDER,
        omit_if_five="unknown_state",
    )
    if len(state_options) >= 2:
        if len(state_options) <= 3:
            scoped_ids = tuple(sorted(code_by_group))
            state_options = (
                *state_options,
                InternalClarificationOption(
                    label="Не имеет значения — выберите выгоднее",
                    decision=UserVariantDecision(
                        allowed_group_ids=scoped_ids,
                        choose_best=True,
                    ),
                ),
            )
        return "Какой способ хранения или приготовления нужен?", state_options
    return None


def _internal_clarification_request(
    *,
    line_id: str,
    result: Any,
) -> InternalClarificationRequest | None:
    resolution = result.variant_resolution
    if (
        resolution.status
        != VariantResolutionStatus.CLARIFICATION_REQUIRED
    ):
        return None
    family = resolution.product_family
    if family not in {"огурцы", "кофе", "рыба", "молоко"}:
        # Unknown-family continuation is intentionally outside the contract.
        return None

    milk_intent = parse_milk_variant_intent(result.intent)
    if (
        family == "молоко"
        and milk_intent.szmzh_query_state
        == SzmzhQueryState.CLARIFICATION_REQUIRED
    ):
        return InternalClarificationRequest(
            line_id=line_id,
            question="Можно ли подбирать молоко с СЗМЖ?",
            options=(
                InternalClarificationOption(
                    label="Да, можно",
                    decision=UserVariantDecision(
                        szmzh_state=SzmzhQueryState.PERMITTED,
                    ),
                ),
                InternalClarificationOption(
                    label="Нет, только без СЗМЖ",
                    decision=UserVariantDecision(
                        szmzh_state=SzmzhQueryState.FORBIDDEN,
                    ),
                ),
            ),
        )

    if family == "рыба":
        fish = _fish_clarification_options(result)
        if fish is None:
            return None
        question, options = fish
        return InternalClarificationRequest(
            line_id=line_id,
            question=question,
            options=options,
        )

    if resolution.clarification is None:
        return None
    options = tuple(
        InternalClarificationOption(
            label=option.label,
            decision=UserVariantDecision(
                allowed_group_ids=option.group_ids,
            ),
        )
        for option in resolution.clarification.options
        if not option.choose_best_value and option.group_ids
    )
    if len(options) < 2:
        return None
    return InternalClarificationRequest(
        line_id=line_id,
        question=_FAMILY_QUESTIONS[family],
        options=options,
    )


class FoodAgentBasketPipeline:
    """DI-only orchestrator; dependencies own all external effects."""

    def __init__(
        self,
        *,
        catalog_client: CatalogClient | None,
        candidate_matcher: PipelineCandidateMatcher | None,
        item_engine: SingleItemRecommendationEngine,
        basket_engine: BasketRecommendationEngine,
        exporter: PwaBasketPlanExporter,
        replay_repository: ReplayArtifactRepository | None = None,
        acquisition_adapter: ProviderAcquisitionAdapter | None = None,
    ) -> None:
        self.catalog_client = catalog_client
        self.acquisition_adapter = acquisition_adapter
        self.candidate_matcher = candidate_matcher
        self.item_engine = item_engine
        self.basket_engine = basket_engine
        self.exporter = exporter
        self.replay_repository = replay_repository

    def _recommend_with_clarifications(
        self,
        *,
        line_id: str,
        normalized_products: Sequence[NormalizedCatalogOffer],
        matcher_payload: Mapping[str, Any],
        retailer_name: str,
        retailer_slug: str,
        policy: Any,
        provider_category_evidence: (
            ProviderCategoryMembershipEvidence | None
        ),
        clarification_callback: ClarificationCallback | None,
        cancel_check: Callable[[], bool] | None,
    ):
        decision: UserVariantDecision | None = None
        for _ in range(4):
            result = self.item_engine.recommend(
                normalized_products=normalized_products,
                matcher_payload=matcher_payload,
                retailer_name=retailer_name,
                retailer_slug=retailer_slug,
                policy=policy,
                user_decision=decision,
                provider_category_evidence=provider_category_evidence,
            )
            request = _internal_clarification_request(
                line_id=line_id,
                result=result,
            )
            if request is None or clarification_callback is None:
                return result
            if cancel_check and cancel_check():
                raise PipelineCancelledError()
            returned = clarification_callback(request)
            valid_decisions = tuple(
                option.decision for option in request.options
            )
            if (
                not isinstance(returned, UserVariantDecision)
                or returned not in valid_decisions
            ):
                raise InvalidClarificationDecisionError(
                    "Clarification answer is not one of the offered options."
                )
            decision = returned
            if cancel_check and cancel_check():
                raise PipelineCancelledError()
        raise InvalidClarificationDecisionError(
            "Clarification did not converge within the bounded policy."
        )

    def _process_replay_line(
        self,
        request: ShoppingListRequest,
        line_id: str,
        query: str,
        *,
        clarification_callback: ClarificationCallback | None,
        cancel_check: Callable[[], bool] | None,
    ):
        if self.replay_repository is None:
            raise RuntimeError("replay_repository_not_configured")
        snapshot = self.replay_repository.load(
            store_id=request.store_id,
            retailer_slug=request.retailer_slug,
            query=query,
        )
        return self._recommend_with_clarifications(
            line_id=line_id,
            normalized_products=snapshot.normalized_products,
            matcher_payload=snapshot.matcher_payload,
            retailer_name=snapshot.retailer_name,
            retailer_slug=request.retailer_slug,
            policy=request.policy,
            provider_category_evidence=None,
            clarification_callback=clarification_callback,
            cancel_check=cancel_check,
        )

    def _fetch_live_catalog(
        self,
        request: ShoppingListRequest,
        query: str,
    ):
        if self.acquisition_adapter is not None:
            acquired = self.acquisition_adapter.acquire(
                store_id=request.store_id,
                query=query,
                page=1,
                per_page=24,
            )
            context = LiveCatalogAcquisition(
                catalog=acquired.catalog,
                provider_category_evidence=(
                    acquired.provider_category_evidence
                ),
                provider_request_count=acquired.provider_request_count,
                retries=acquired.retries,
            )
        else:
            if self.catalog_client is None:
                raise RuntimeError("catalog_client_not_configured")
            catalog = self.catalog_client.search(
                store_id=request.store_id,
                query=query,
                page=1,
                per_page=24,
            )
            context = LiveCatalogAcquisition(
                catalog=catalog,
                provider_category_evidence=None,
                provider_request_count=catalog.request_count,
                retries=catalog.retries,
            )
        catalog = context.catalog
        if catalog.retailer_slug != request.retailer_slug:
            raise InvalidStoreError(
                "Catalog retailer does not match ShoppingListRequest."
            )
        return context

    def _process_live_catalog(
        self,
        request: ShoppingListRequest,
        line_id: str,
        query: str,
        acquisition: LiveCatalogAcquisition,
        *,
        clarification_callback: ClarificationCallback | None,
        cancel_check: Callable[[], bool] | None,
    ):
        if self.candidate_matcher is None:
            raise RuntimeError("candidate_matcher_not_configured")
        catalog = acquisition.catalog
        candidates = tuple(
            MatcherCandidate.from_offer(offer)
            for offer in catalog.offers
        )
        run = self.candidate_matcher.analyze(
            original_query=query,
            candidates=candidates,
        )
        matcher_payload = _matcher_run_payload(run)
        return self._recommend_with_clarifications(
            line_id=line_id,
            normalized_products=catalog.offers,
            matcher_payload=matcher_payload,
            retailer_name=request.retailer_slug,
            retailer_slug=request.retailer_slug,
            policy=request.policy,
            provider_category_evidence=(
                acquisition.provider_category_evidence
            ),
            clarification_callback=clarification_callback,
            cancel_check=cancel_check,
        )

    def run(
        self,
        request: ShoppingListRequest,
        *,
        mode: PipelineMode,
        progress_callback: Callable[[str, int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        deduplicate_queries: bool = False,
        clarification_callback: ClarificationCallback | None = None,
    ) -> FoodAgentBasketPipelineResult:
        request.validate()
        mode = PipelineMode(mode)
        cache: dict[str, object] = {}
        basket_lines: list[BasketLineInput] = []
        cache_hits = 0
        api_calls = 0
        ai_calls = 0
        browser_breaker_open = False
        provider_breaker_error: (
            MatcherProviderInfrastructureError | None
        ) = None

        total_lines = len(request.lines)
        for index, line in enumerate(request.lines):
            if cancel_check and cancel_check():
                raise PipelineCancelledError()
            key = normalized_query_key(line.original_text)
            cache_key = key if deduplicate_queries else f"{index}:{key}"
            if requires_manual_safety_check(line.original_text):
                error = SafetyConstraintRequiresManualCheckError()
                cache[cache_key] = error
                basket_lines.append(
                    BasketLineInput(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        item_result=None,
                        unresolved_reason=SAFETY_STOP_CODE,
                        processing_key=key,
                    )
                )
                continue
            if cache_key in cache:
                cache_hits += 1
                cached = cache[cache_key]
                if isinstance(cached, Exception):
                    basket_lines.append(
                        BasketLineInput(
                            line_id=line.line_id,
                            original_text=line.original_text,
                            requested_packages=line.requested_packages,
                            item_result=None,
                            unresolved_reason=_safe_error_code(cached),
                            processing_key=key,
                        )
                    )
                else:
                    basket_lines.append(
                        BasketLineInput(
                            line_id=line.line_id,
                            original_text=line.original_text,
                            requested_packages=line.requested_packages,
                            item_result=cached,
                            processing_key=key,
                        )
                    )
                continue
            if mode == PipelineMode.LIVE and provider_breaker_error is not None:
                cache[cache_key] = provider_breaker_error
                basket_lines.append(
                    BasketLineInput(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        item_result=None,
                        unresolved_reason=_safe_error_code(
                            provider_breaker_error
                        ),
                        processing_key=key,
                    )
                )
                continue
            if mode == PipelineMode.LIVE and browser_breaker_open:
                error = BrowserSessionCircuitBreakerOpenError()
                cache[cache_key] = error
                basket_lines.append(
                    BasketLineInput(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        item_result=None,
                        unresolved_reason=_safe_error_code(error),
                        processing_key=key,
                    )
                )
                continue
            try:
                if mode == PipelineMode.REPLAY:
                    if progress_callback:
                        progress_callback(
                            "fetching_catalog", index, total_lines
                        )
                    result = self._process_replay_line(
                        request,
                        line.line_id,
                        line.original_text,
                        clarification_callback=clarification_callback,
                        cancel_check=cancel_check,
                    )
                else:
                    if progress_callback:
                        progress_callback(
                            "fetching_catalog", index, total_lines
                        )
                    acquisition = self._fetch_live_catalog(
                        request, line.original_text
                    )
                    api_calls += acquisition.provider_request_count
                    if cancel_check and cancel_check():
                        raise PipelineCancelledError()
                    if progress_callback:
                        progress_callback(
                            "matching_products", index, total_lines
                        )
                    ai_calls += 1
                    result = self._process_live_catalog(
                        request,
                        line.line_id,
                        line.original_text,
                        acquisition,
                        clarification_callback=clarification_callback,
                        cancel_check=cancel_check,
                    )
            except (PipelineCancelledError, ClarificationFlowError):
                raise
            except Exception as exc:
                cache[cache_key] = exc
                if mode == PipelineMode.LIVE and isinstance(
                    exc, SYSTEM_BROWSER_ERRORS
                ):
                    browser_breaker_open = True
                if mode == PipelineMode.LIVE and isinstance(
                    exc, MatcherProviderInfrastructureError
                ):
                    provider_breaker_error = exc
                basket_lines.append(
                    BasketLineInput(
                        line_id=line.line_id,
                        original_text=line.original_text,
                        requested_packages=line.requested_packages,
                        item_result=None,
                        unresolved_reason=(
                            _safe_error_code(exc)
                        ),
                        processing_key=key,
                    )
                )
                continue

            cache[cache_key] = result
            basket_lines.append(
                BasketLineInput(
                    line_id=line.line_id,
                    original_text=line.original_text,
                    requested_packages=line.requested_packages,
                    item_result=result,
                    processing_key=key,
                )
            )
            if progress_callback:
                progress_callback(
                    "matching_products", index + 1, total_lines
                )

        if cancel_check and cancel_check():
            raise PipelineCancelledError()
        if progress_callback:
            progress_callback(
                "building_recommendations", total_lines, total_lines
            )
        basket = self.basket_engine.build(
            store_id=request.store_id,
            retailer_slug=request.retailer_slug,
            created_at=request.created_at,
            lines=basket_lines,
        )
        if progress_callback:
            progress_callback(
                "exporting_plan", total_lines, total_lines
            )
        plan = self.exporter.export(basket)
        return FoodAgentBasketPipelineResult(
            mode=mode,
            basket=basket,
            pwa_plan=plan,
            unique_processed_query_count=len(cache),
            cache_hit_count=cache_hits,
            api_call_count=api_calls,
            ai_call_count=ai_calls,
            circuit_breaker_open=(
                browser_breaker_open
                or provider_breaker_error is not None
            ),
        )
