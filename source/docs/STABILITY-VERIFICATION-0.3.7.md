# Backend 0.3.7 verification

Дата проверки: 2026-07-26. Все проверки, кроме одного отдельно разрешённого
synthetic Codex provider smoke, выполнены полностью офлайн. Купер, catalog
API, CDP, Chrome, HTTP backend, live-job и PWA не использовались.

## Red-first

До реализации v2 восемь первоначальных регрессий дали ожидаемый результат:
шесть legacy-фактов прошли, а два теста нового контракта упали. Старый
validator отклонял `resolved` с `selectedOfferId=null`; production schema
также всё ещё требовала `shoppingIntent` и `variantProposal` вместо
`variantDecision`.

После реализации целевой файл содержит 43 проходящих теста.

## Source verification

- Python: `3.13.11`
- pytest: `9.0.3`
- полный suite: `1132 passed`
- focused provider/transport/trust/resolver suite: `734 passed`
- прямой/обратный порядок: `8 passed`
- artifact-focused suite: `19 passed`
- review tooling: `5 passed`
- fake production provider: `passed`
- `compileall`: passed
- AST parse: `96` Python-файлов, passed
- `pip check`: `No broken requirements found`
- старые и новые offline artifacts: byte-for-byte reproducible
- static sentinel/forbidden-data scan: passed

Команды:

```bash
python -m pytest -o addopts='' -q
python -m pytest -o addopts='' -q \
  tests/test_codex_minimal_contract_v037.py \
  tests/test_codex_minimal_contract_artifacts_v037.py \
  tests/test_codex_transport_schema_v036.py \
  tests/test_codex_provider_schema_smoke_runner_v036.py \
  tests/test_matcher_variant_contract.py \
  tests/test_product_variant_resolver.py \
  tests/test_pipeline_trust_boundary_v21.py \
  tests/test_provider_free_text_boundary_v22.py \
  tests/test_trust_safety_blockers_v033.py \
  tests/test_trust_safety_blockers_v034.py \
  tests/test_codex_cli_guard.py \
  tests/test_ranking_and_pipeline_v2.py
python scripts/codex_provider_schema_smoke.py \
  --backend-root . --mode fake-test
python -m compileall -q \
  foodagent_local_backend kuper_browser_catalog tests scripts \
  foodagent_local.py
python -m pip check
python -m foodagent_local_backend.variant_artifacts --check
python -m foodagent_local_backend.trust_safety_artifacts_v033 --check
python -m foodagent_local_backend.trust_safety_artifacts_v034 --check
python -m foodagent_local_backend.codex_transport_artifacts --check
python -m foodagent_local_backend.codex_minimal_contract_artifacts --check
```

## Single authorized provider smoke

Выполнен ровно один настоящий `CodexCliMatcherProvider.generate` через
production prompt/schema path `codex-semantic-decision-v2`:

- provider calls: `1`
- retries: `0`
- CLI: `codex-cli 0.146.0-alpha.3.1`
- default model: yes
- exit code: `0`
- elapsed: `10921 ms`
- timeout: no
- output file: created and non-empty
- JSON parse: passed
- transport schema: passed
- app-owned validation: passed
- `MatcherRun`: created
- results: `2`
- `synthetic-offer-1`: `exact_match`
- `synthetic-offer-2`: `distant_alternative`
- safe stage/reason: `completed` / `passed`
- raw output removed: yes
- temporary directory removed: yes
- remaining provider temporary directories: `0`
- catalog/Kuper/CDP/Chrome/live-job calls: `0`

Очищенный результат находится в
`artifacts/codex-provider-minimal-smoke-v1.json`. Prompt, schema payload,
raw JSON, stdout и stderr не сохранены.

## Fresh review extraction

Свежераспакованная allowlisted-копия прошла:

- полный pytest: `1132 passed`;
- пять групп artifact checks: passed;
- CRC, inventory SHA-256, безопасные пути, отсутствие symlink и побайтовое
  совпадение payload: passed.

После добавления этой подтверждённой записи архив был воспроизводимо
пересобран и повторно проверен теми же командами. Controlled live scenario A
не запускался и требует отдельного разрешения.
