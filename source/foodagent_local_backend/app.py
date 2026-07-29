from __future__ import annotations

import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import BackendConfig
from .diagnostics import CreateJobDiagnostics
from .errors import (
    ClarificationConflictError,
    JobInProgressError,
    RequestConflictError,
    SAFE_MESSAGES,
    SafeBackendError,
)
from .jobs import JobManager
from .models import (
    BackendStatusView,
    JobAccepted,
    PlanJobCreateRequest,
    UserActionAnswerRequest,
)
from .pipeline import LazyLivePipelineRunner, PipelineRunner
from .storage import LocalFileStore


JOB_ID = re.compile(r"^job-[a-f0-9]{24}$")
PLAN_ID = re.compile(r"^plan-[a-f0-9]{24}$")
ACTION_ID = re.compile(r"^action-[a-f0-9]{24}$")


def _error(code: str, status_code: int) -> JSONResponse:
    safe_code = code if code in SAFE_MESSAGES else "internal_error"
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": safe_code,
                "message": SAFE_MESSAGES[safe_code],
            }
        },
        headers={"Cache-Control": "no-store"},
    )


def create_app(
    config: BackendConfig,
    *,
    runner: PipelineRunner | None = None,
    store: LocalFileStore | None = None,
) -> FastAPI:
    checked = config.validate()
    local_store = store or LocalFileStore(checked.data_dir)
    diagnostics = CreateJobDiagnostics(
        enabled=checked.diagnostics_enabled,
        data_dir=checked.data_dir,
        project_root=Path(__file__).resolve().parents[1],
    )
    manager = JobManager(
        store=local_store,
        runner=runner or LazyLivePipelineRunner(checked),
        diagnostics=diagnostics,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        manager.shutdown()

    app = FastAPI(
        title="FoodAgent Local Backend",
        version="0.4.5",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        debug=False,
        lifespan=lifespan,
    )
    app.state.job_manager = manager
    app.state.config = checked
    app.state.create_job_diagnostics = diagnostics

    @app.middleware("http")
    async def api_no_store(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        if (
            request.method == "POST"
            and request.url.path == "/api/v1/plan-jobs"
        ):
            diagnostics.record_exception(
                stage="request_validation",
                exception=exc,
                correlation_id=diagnostics.new_correlation_id(),
                fallback_file="foodagent_local_backend/app.py",
                fallback_function="invalid_request_handler",
                fallback_line=84,
            )
        return _error("internal_error", 422)

    @app.exception_handler(JobInProgressError)
    async def job_conflict_handler(
        _request: Request,
        _exc: JobInProgressError,
    ) -> JSONResponse:
        return _error("job_in_progress", 409)

    @app.exception_handler(RequestConflictError)
    async def request_conflict_handler(
        _request: Request,
        _exc: RequestConflictError,
    ) -> JSONResponse:
        return _error("request_conflict", 409)

    @app.exception_handler(ClarificationConflictError)
    async def clarification_conflict_handler(
        _request: Request,
        exc: ClarificationConflictError,
    ) -> JSONResponse:
        return _error(exc.code, 409)

    @app.exception_handler(SafeBackendError)
    async def safe_error_handler(
        _request: Request,
        exc: SafeBackendError,
    ) -> JSONResponse:
        return _error(exc.code, 400)

    @app.exception_handler(Exception)
    async def internal_error_handler(
        _request: Request,
        _exc: Exception,
    ) -> JSONResponse:
        return _error("internal_error", 500)

    @app.get("/api/v1/status")
    def get_status() -> dict:
        readiness = manager.inspect_browser()
        return BackendStatusView(
            backendWorking=True,
            kuperWindowFound=readiness.window_found,
            matchingStorefrontOpen=readiness.matching_storefront_open,
            calculationInProgress=manager.is_active(),
        ).model_dump(by_alias=True)

    @app.post("/api/v1/plan-jobs", status_code=202)
    def create_plan_job(payload: PlanJobCreateRequest) -> dict:
        correlation_id = diagnostics.new_correlation_id()
        view = manager.create(
            payload,
            correlation_id=correlation_id,
        )
        try:
            return JobAccepted(jobId=view.job_id).model_dump(by_alias=True)
        except Exception as exc:
            diagnostics.record_exception(
                stage="serialize_response",
                exception=exc,
                correlation_id=correlation_id,
                fallback_file="foodagent_local_backend/app.py",
                fallback_function="create_plan_job",
                fallback_line=139,
            )
            raise

    @app.get("/api/v1/plan-jobs/{job_id}")
    def get_plan_job(job_id: str):
        if JOB_ID.fullmatch(job_id) is None:
            return _error("internal_error", 404)
        view = manager.get(job_id)
        if view is None:
            return _error("internal_error", 404)
        return view.model_dump(by_alias=True)

    @app.post("/api/v1/plan-jobs/{job_id}/cancel", status_code=202)
    def cancel_plan_job(job_id: str):
        if JOB_ID.fullmatch(job_id) is None:
            return _error("internal_error", 404)
        view = manager.cancel(job_id)
        if view is None:
            return _error("internal_error", 404)
        return view.model_dump(by_alias=True)

    @app.post(
        "/api/v1/plan-jobs/{job_id}/user-actions/{action_id}",
        status_code=200,
    )
    def submit_user_action(
        job_id: str,
        action_id: str,
        payload: UserActionAnswerRequest,
    ):
        if JOB_ID.fullmatch(job_id) is None:
            return _error("internal_error", 404)
        if ACTION_ID.fullmatch(action_id) is None:
            return _error("clarification_conflict", 409)
        view = manager.submit_user_action(
            job_id,
            action_id,
            payload.option_id,
        )
        if view is None:
            return _error("clarification_conflict", 409)
        return view.model_dump(by_alias=True)

    @app.get("/api/v1/plans/{plan_id}")
    def get_plan(plan_id: str):
        if PLAN_ID.fullmatch(plan_id) is None:
            return _error("internal_error", 404)
        plan = manager.load_plan(plan_id)
        if plan is None:
            return _error("internal_error", 404)
        return plan

    if checked.pwa_dist.is_dir():
        app.mount(
            "/",
            StaticFiles(directory=checked.pwa_dist, html=True),
            name="pwa",
        )
    else:
        @app.get("/")
        def pwa_missing():
            return JSONResponse(
                status_code=503,
                content={
                    "message": (
                        "PWA ещё не собрана. Выполните npm run build в "
                        "foodagent-assisted-pwa-0.7.2."
                    )
                },
            )
    return app
