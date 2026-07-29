from __future__ import annotations


MATCHER_VALIDATION_STAGES = frozenset(
    {
        "legacy_validation",
        "root_shape",
        "matches_validation",
        "variant_groups_validation",
        "variant_status_validation",
        "trusted_adapter",
        "completed",
    }
)
MATCHER_VALIDATION_ISSUE_CODES = frozenset(
    {
        "root_fields_invalid",
        "match_fields_invalid",
        "match_count_invalid",
        "match_offer_bijection_invalid",
        "match_classification_invalid",
        "match_score_out_of_range",
        "match_confidence_out_of_range",
        "variant_decision_fields_invalid",
        "variant_group_fields_invalid",
        "variant_groups_empty",
        "variant_group_offer_bijection_invalid",
        "variant_group_overlap",
        "variant_status_invalid",
        "variant_confidence_out_of_range",
        "clarification_requires_multiple_groups",
        "trusted_adapter_failed",
    }
)


class MatcherError(RuntimeError):
    code = "matcher_error"


class MatcherProviderError(MatcherError):
    code = "matcher_provider_error"


PROVIDER_INFRASTRUCTURE_STAGES = frozenset(
    {
        "binary_resolution",
        "provider_configuration",
        "version_check",
        "temporary_io",
        "subprocess_start",
        "subprocess_timeout",
        "subprocess_exit",
        "output_file",
    }
)


class MatcherProviderInfrastructureError(MatcherProviderError):
    """Global provider failure that is safe to fail-fast within one job."""

    def __init__(
        self,
        stage: str,
        *,
        exit_code: int | None = None,
    ) -> None:
        self.stage = (
            stage
            if stage in PROVIDER_INFRASTRUCTURE_STAGES
            else "provider_configuration"
        )
        self.exit_code = (
            exit_code
            if isinstance(exit_code, int) and not isinstance(exit_code, bool)
            else None
        )
        super().__init__("Provider infrastructure is unavailable.")


class MatcherProviderTimeoutError(MatcherProviderInfrastructureError):
    code = "matcher_provider_timeout"

    def __init__(self) -> None:
        super().__init__("subprocess_timeout")


class CodexTransportSchemaError(MatcherProviderInfrastructureError):
    """Safe pre-subprocess failure for an incompatible transport schema."""

    code = "matcher_transport_schema_invalid"

    def __init__(self, keyword: str) -> None:
        self.keyword = (
            keyword
            if isinstance(keyword, str)
            and keyword
            and len(keyword) <= 80
            else "schema_keyword"
        )
        super().__init__("provider_configuration")


class MatcherValidationError(MatcherError):
    code = "matcher_output_validation_error"

    def __init__(
        self,
        errors: list[str] | tuple[str, ...],
        *,
        stage: str = "legacy_validation",
        issue_codes: list[str] | tuple[str, ...] = (),
        issue_count: int | None = None,
    ) -> None:
        self.errors = tuple(errors)
        self.stage = (
            stage
            if stage in MATCHER_VALIDATION_STAGES
            else "trusted_adapter"
        )
        safe_codes = tuple(
            dict.fromkeys(
                code
                if code in MATCHER_VALIDATION_ISSUE_CODES
                else "trusted_adapter_failed"
                for code in issue_codes
            )
        )
        self.issue_codes = safe_codes
        if (
            isinstance(issue_count, int)
            and not isinstance(issue_count, bool)
            and issue_count >= len(safe_codes)
        ):
            self.issue_count = issue_count
        elif safe_codes:
            self.issue_count = max(len(self.errors), len(safe_codes))
        else:
            self.issue_count = 0
        message = "; ".join(self.errors) or "Matcher output is invalid."
        super().__init__(message)
