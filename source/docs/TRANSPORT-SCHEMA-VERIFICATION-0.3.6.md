# Backend 0.3.6 verification

## Confirmed offline checks

- Red-first collection failed because the transport-schema module did not yet
  exist.
- New transport-schema regressions: 19 passed.
- Full backend suite after implementation: 1084 passed.
- Focused provider/schema/trust suite: 96 passed.
- Python compileall: passed.
- AST parse: 92 Python files passed.
- `pip check`: passed with no broken requirements.
- Existing resolver/trust-safety artifacts: reproducible.
- `codex-transport-schema-validation-v1.json`: reproducible.
- Fake production smoke:
  - production input construction: passed;
  - recursive transport-schema validation: passed;
  - valid synthetic JSON created a `MatcherRun`;
  - an invented `offerId` was rejected by application validation;
  - temporary files were removed.

No catalog, Kuper, CDP, Chrome or live-job call was made by these checks.

## Single authorized provider smoke

- Real provider calls: 1.
- Retries: 0.
- CLI default model: used.
- Process started: yes.
- Exit code: 0.
- Timeout: no.
- Elapsed: 21292 ms.
- Output file: created and non-empty.
- JSON parse: passed.
- Transport schema validation: passed.
- Full application validation: failed.
- `MatcherRun`: not created.
- Safe stage: `application_validation`.
- Safe reason: `application_validation_failed`.
- Exception type: `MatcherValidationError`.
- Raw output and temporary working directory: removed.
- Remaining provider temporary directories: 0.

The previous CLI pre-generation failure is therefore resolved by the transport
schema split. A narrower application-validation finding cannot be recovered
from the cleaned result and was not patched or retried. Controlled scenario A
remains disabled.

## Unchanged contracts

- External plan: `foodagent-pwa-basket-plan-v1.1`.
- PWA 0.7.2: unchanged.
- Catalog/CDP behavior: unchanged.
- Selection, consent, eligibility, safety and retry policies: unchanged.
