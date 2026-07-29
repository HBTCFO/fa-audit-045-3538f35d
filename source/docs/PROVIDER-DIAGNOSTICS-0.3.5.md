# Provider diagnostics and fail-fast policy — backend 0.3.5

Backend 0.3.5 keeps the public failure code `ai_unavailable` and the external
plan contract `foodagent-pwa-basket-plan-v1.1`.

The Codex CLI adapter now classifies only process-wide infrastructure failures
as `MatcherProviderInfrastructureError`. Safe internal stages are:

- `binary_resolution`;
- `provider_configuration`;
- `version_check`;
- `temporary_io`;
- `subprocess_start`;
- `subprocess_timeout`;
- `subprocess_exit`;
- `output_file`.

These stages contain no exception message, prompt, model output, environment
dump, credentials, or browser data. A non-zero exit code may be retained as an
integer.

After the first such failure in a live job, the pipeline does not request a
catalog or start the provider for the remaining lines. The unresolved reason
continues to map to the existing public `ai_unavailable` code. There are no
automatic retries.

Output parsing and schema-validation errors remain line-local. They do not open
the global provider circuit breaker because a malformed response for one line
does not prove that the provider infrastructure is unavailable for every line.

`CodexCliMatcherProvider` remains developer-only and still requires the exact
local opt-in `FOODAGENT_ALLOW_CODEX_CLI=1`.
