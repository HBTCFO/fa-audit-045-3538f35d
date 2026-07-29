# ChatGPT Pro handoff — backend 0.3.14

## Запрос

Провести независимый офлайн-аудит только исправления MEDIUM-дефекта
provider-category replay artifact binding из аудита 0.3.13.

Не выполнять live-запросов, не подключаться к Chrome/CDP, не обращаться к
Куперу и не менять исходники.

Blocker/High/Medium следует ставить только за воспроизводимый дефект,
затрагивающий новый binding-контракт или сохранённые invariants.
LOW/cosmetic/maintenance замечания перечислить, но не требовать из-за них
0.3.15.

## Baseline

```text
backend:
0.3.13

review ZIP SHA-256:
291431b382829b9701a685afbc372c69ad05a2a2ddc58732f959599d4c2d19ca

canonical source tree:
files=195
SHA-256=466b591f32aa39bf55ff8df66d2a0cdcdd29300757ffcd1a6625d14ef996ce0b
```

Baseline 0.3.13 не изменён.

## Исправленный scope

- authoritative validate/replay/canonical/hash требуют validated evidence;
- trace digests сравниваются с evidence;
- provider/category context сравнивается с evidence;
- member offer IDs и identity mapping сравниваются с evidence;
- coordinated rename + recomputed identity отклоняется;
- coordinated arbitrary membership rewrite отклоняется;
- committed original trace продолжает replay;
- trace остаётся price-free;
- legacy semantic trace refusal сохраняется.

Код ошибки binding:

```text
provider_category_trace_artifact_binding_invalid
```

## Не изменено

- ProductMeaningResolver;
- recommendation и economic ranking;
- runtime category evidence;
- basket, jobs и HTTP API;
- PWA и plan v1.1;
- category claim и текущие member identities;
- network/CDP/Chrome/AI behavior.

## LOW из прошлого аудита

Direct in-process construction typed evidence и TTL будущего adapter
оставлены вне scope. Первый не доступен через stock pipeline/HTTP/job API,
второй ещё не существует без live adapter. Их нужно учесть в trust model
adapter, но не использовать как основание для 0.3.15.

## Критерий остановки

Если воспроизводимых Blocker/High/Medium в узком scope нет:

```text
0.3.14 ACCEPTED — PROVIDER CATEGORY TRACE ARTIFACT BINDING COMPLETE
NEXT: DESIGN PROVIDER-SPECIFIC ACQUISITION ADAPTER
NO 0.3.15 FOR LOW/COSMETIC FINDINGS
```

Успешный аудит не разрешает live/external действия.

## Offline verification перед упаковкой

```text
full source suite:
1647 passed, 2 skipped

compileall:
PASS

AST:
121 Python files PASS

pip check:
No broken requirements found

Kuper / Chrome / CDP / network / AI live calls:
0 / 0 / 0 / 0 / 0
```

Обе новые adversarial-регрессии входят в полный suite:

- coordinated candidate rename с пересчитанными candidate/member identity;
- arbitrary coordinated membership rewrite с новыми offer IDs, SKU, именами,
  identity hashes, группами и выбранным исходом.

Обе мутации отклоняются кодом
`provider_category_trace_artifact_binding_invalid`, а исходный committed trace
по-прежнему успешно воспроизводится только вместе с исходным evidence.
