from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_CLARIFICATION = "awaiting_clarification"
    NEEDS_USER_ACTION = "needs_user_action"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobStage(str, Enum):
    CHECKING_BROWSER = "checking_browser"
    FETCHING_CATALOG = "fetching_catalog"
    MATCHING_PRODUCTS = "matching_products"
    WAITING_FOR_CLARIFICATION = "waiting_for_clarification"
    BUILDING_RECOMMENDATIONS = "building_recommendations"
    EXPORTING_PLAN = "exporting_plan"
    COMPLETED = "completed"


SAFE_ERROR_CODES = frozenset(
    {
        "browser_not_running",
        "kuper_tab_not_ready",
        "wrong_store",
        "protection_check",
        "catalog_unavailable",
        "ai_unavailable",
        "ai_provider_not_enabled",
        "no_suitable_product",
        "safety_constraint_requires_manual_check",
        "job_in_progress",
        "request_conflict",
        "clarification_conflict",
        "clarification_expired",
        "internal_error",
    }
)


class ShoppingLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    line_id: str = Field(alias="lineId", min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=300)
    requested_packages: int = Field(
        alias="requestedPackages", ge=1, le=20, strict=True
    )

    @field_validator("line_id")
    @classmethod
    def validate_line_id(cls, value: str) -> str:
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("lineId is invalid")
        return value

    @field_validator("text")
    @classmethod
    def preserve_clean_text(cls, value: str) -> str:
        if not value.strip() or any(ord(char) < 32 and char not in "\t" for char in value):
            raise ValueError("text is invalid")
        return value


class PlanJobCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    client_request_id: str = Field(
        alias="clientRequestId",
        min_length=20,
        max_length=120,
        pattern=r"^[A-Za-z0-9_-]+$",
        strict=True,
    )
    lines: list[ShoppingLineInput] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def unique_line_ids(self) -> "PlanJobCreateRequest":
        ids = [line.line_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("lineId values must be unique")
        return self


class UserActionOptionView(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    option_id: str = Field(
        alias="optionId",
        min_length=1,
        max_length=120,
        pattern=r"^option-[a-f0-9]{24}$",
        strict=True,
    )
    label: str = Field(min_length=1, max_length=160, strict=True)

    @field_validator("label")
    @classmethod
    def validate_label(cls, value: str) -> str:
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("label is invalid")
        return value


class UserActionView(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    action_id: str = Field(
        alias="actionId",
        min_length=1,
        max_length=120,
        pattern=r"^action-[a-f0-9]{24}$",
        strict=True,
    )
    type: Literal["choose_product_variant"] = "choose_product_variant"
    line_id: str = Field(alias="lineId", min_length=1, max_length=120, strict=True)
    question: str = Field(min_length=1, max_length=300, strict=True)
    options: list[UserActionOptionView] = Field(min_length=2, max_length=20)
    expires_at: str = Field(alias="expiresAt", min_length=1, max_length=40, strict=True)

    @field_validator("line_id", "question")
    @classmethod
    def validate_public_text(cls, value: str) -> str:
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("public user action text is invalid")
        return value

    @field_validator("expires_at")
    @classmethod
    def validate_expires_at(cls, value: str) -> str:
        if not value.endswith("Z"):
            raise ValueError("expiresAt must be UTC")
        try:
            datetime.fromisoformat(value[:-1] + "+00:00")
        except ValueError as exc:
            raise ValueError("expiresAt is invalid") from exc
        return value

    @model_validator(mode="after")
    def unique_options(self) -> "UserActionView":
        option_ids = [option.option_id for option in self.options]
        if len(option_ids) != len(set(option_ids)):
            raise ValueError("optionId values must be unique")
        normalized_labels = [
            "".join(option.label.casefold().split())
            for option in self.options
        ]
        if len(normalized_labels) != len(set(normalized_labels)):
            raise ValueError("option labels must be unique")
        return self


class UserActionAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    option_id: str = Field(
        alias="optionId",
        min_length=1,
        max_length=120,
        strict=True,
    )


class JobView(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    job_id: str = Field(alias="jobId")
    status: JobStatus
    stage: JobStage
    processed_lines: int = Field(alias="processedLines", ge=0)
    total_lines: int = Field(alias="totalLines", ge=1)
    state_code: str = Field(alias="stateCode")
    plan_id: str | None = Field(default=None, alias="planId")
    error_code: str | None = Field(default=None, alias="errorCode")
    created_at: str = Field(alias="createdAt")
    started_at: str | None = Field(default=None, alias="startedAt")
    completed_at: str | None = Field(default=None, alias="completedAt")
    user_action: UserActionView | None = Field(default=None, alias="userAction")
    server_time: str = Field(default_factory=utc_now, alias="serverTime")

    @field_validator("server_time")
    @classmethod
    def validate_server_time(cls, value: str) -> str:
        if not value.endswith("Z"):
            raise ValueError("serverTime must be UTC")
        try:
            datetime.fromisoformat(value[:-1] + "+00:00")
        except ValueError as exc:
            raise ValueError("serverTime is invalid") from exc
        return value

    @model_validator(mode="after")
    def clarification_state_is_consistent(self) -> "JobView":
        waiting = self.status == JobStatus.AWAITING_CLARIFICATION
        if waiting != (
            self.stage == JobStage.WAITING_FOR_CLARIFICATION
        ):
            raise ValueError("clarification status and stage must match")
        if waiting != (self.user_action is not None):
            raise ValueError("clarification status and userAction must match")
        return self


class JobAccepted(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    job_id: str = Field(alias="jobId")
    status: Literal["queued"] = "queued"


class BackendStatusView(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    backend_working: Literal[True] = Field(default=True, alias="backendWorking")
    kuper_window_found: bool = Field(alias="kuperWindowFound")
    matching_storefront_open: bool = Field(alias="matchingStorefrontOpen")
    calculation_in_progress: bool = Field(alias="calculationInProgress")


class ApiErrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    code: str
    message: str
