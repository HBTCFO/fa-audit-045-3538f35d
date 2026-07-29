# ChatGPT Pro handoff — backend 0.3.12

## Запрос на аудит

Провести независимый офлайн-аудит узкой интеграции подтверждённого Kuper
category membership evidence. Не выполнять live-запросов, не подключаться к
Chrome/CDP и не менять исходники.

Blocker/High/Medium следует ставить только за воспроизводимый дефект,
затрагивающий semantic correctness, trust boundary, privacy, price isolation
или возможность безопасного продолжения. Косметические и maintenance
замечания не должны создавать обязательную следующую версию.

## Защищённый baseline

```text
backend:
0.3.11

commit:
f29145013746437d093430344712cf6a43dc1604

tag:
v0.3.11-semantic-trace-replay-completeness

review ZIP SHA-256:
0b079cd733a652e33dcacdd4971484f0d3e230aa61235520dc4ccbf79b878aa2
```

Baseline не изменён.

## Входное наблюдение

```text
schema:
provider-category-membership-v1

artifact SHA-256:
c7d72a5d707d79765c80e0fe9cc0ebbf9e467373287102e49a912cdb18740843

confirmed offer IDs:
1000143746
1000227406

claim:
preservationState=fresh

negativeEvidenceAllowed:
false
```

Наблюдение было выполнено отдельным инструментом 0.5.0 до создания backend
0.3.12. Backend 0.3.12 не делал network/CDP/Chrome/AI calls.

## Реализованный scope

- strict bytes + out-of-band SHA-256 ingestion;
- duplicate-key rejection;
- closed provider/store/category/semantic/provenance contract;
- positive membership only;
- exact current catalog/store/query binding;
- `unknown → fresh` только для confirmed members;
- title conflict `pickled/salted` → fail closed;
- nonmembers остаются `unknown`;
- цена, наличие, количество, classification и score не читаются из evidence;
- экономический ranking запускается только после semantic pool;
- отдельный price-free replay trace
  `foodagent-provider-category-decision-trace-v1`;
- legacy semantic trace v1.1 оставлен без изменения и отказывается
  сериализовать evidence-backed решение без нового trace.

## Вне scope

- автоматический category request из live job;
- retry;
- CAPTCHA/challenge automation;
- permanent offer allowlist;
- negative category evidence;
- другие магазины или товарные семьи;
- изменение HTTP API, basket или PWA plan.

Иными словами, это offline integration boundary. Следующий production-шаг —
provider-specific acquisition adapter, который создаёт свежий typed evidence
в том же job/store/query context.

## Проверки перед упаковкой

```text
pytest:
1624 passed, 2 skipped

skipped:
2 legacy tests, проверяющие release metadata именно immutable 0.3.11;
для 0.3.12 есть отдельные review tooling tests

AST:
121 Python files PASS

compileall:
PASS

pip check:
PASS

local canonical tree:
191 files before добавления этого handoff; итоговый hash пересчитан упаковщиком

fresh extracted ZIP:
1619 passed, 7 skipped

additional 5 skips:
review-builder tests требуют sibling protected 0.3.11 ZIP,
который намеренно не вкладывается внутрь нового review ZIP
```

Актуальные итоговые числа, source tree hash, размер и SHA-256 review ZIP
следует брать из `REVIEW-SUMMARY.md`, `BASELINE.txt` и внешней передачи
архива: собственный ZIP не может надёжно содержать свой итоговый hash.

## Приоритеты аудита

1. Может ли forged/mismatched evidence повысить неизвестный товар до fresh?
2. Может ли nonmember стать отрицательным evidence или попасть в ranking?
3. Может ли evidence изменить цену, availability, quantity или matcher facts?
4. Полон ли отдельный semantic replay для заявленного узкого scope?
5. Не скрывает ли новый API параметр live/network behavior?
6. Воспроизводимы ли ZIP, manifest, baseline binding и fresh extraction?

## Решение, ожидаемое от review

Если воспроизводимых Blocker/High/Medium нет:

```text
0.3.12 ACCEPTED — OFFLINE CATEGORY EVIDENCE INTEGRATION
NEXT: DESIGN ONE PROVIDER-SPECIFIC ACQUISITION ADAPTER
```

Не следует требовать 0.3.13 только ради LOW/cosmetic замечаний.
