# ChatGPT Pro handoff — backend 0.4.2

## Назначение

Передаётся отдельная версия backend 0.4.2 для независимого офлайн-аудита
единственного MEDIUM-дефекта, найденного в 0.4.1:

```text
название начинается с «огурцы»
+ нет шести старых blacklist-маркеров
→ ошибочно считается standalone
→ category membership
→ ranking
→ basket
→ PWA
```

Защищённый baseline 0.4.1 не изменялся:

```text
foodagent-local-backend-0.4.1-review.zip
SHA-256:
4857b1e66d127cae01eb111b10d60585846b5c599a6b0ce7358cb39cde3277ef
```

## Узкий scope исправления

1. Добавлена app-owned role classification:
   `standalone/composite/unknown`.
2. `standalone` теперь является результатом positive grammar, а не
   отсутствия нескольких blacklist-слов.
3. Явная координация и composite-синтаксис возвращают `composite`.
4. Любая другая нераспознанная структура возвращает `unknown`.
5. Только `standalone` может получить category evidence.
6. Category evidence по-прежнему доказывает только
   `preservationState=fresh` и не меняет matcher classification.

## Обязательные adversarial scenarios

Проверить как минимум:

```text
Огурцы и помидоры 500 г
Огурцы с помидорами 500 г
Огурцы + томаты 500 г
Огурцы микс 500 г
Огурцы дуэт с томатами 500 г
Огурцы томаты 500 г
```

Для каждого, при `matcher=irrelevant/exact_match`, цене `1 ₽` и обоих
порядках candidates:

- family role не равна `standalone`;
- offer не входит в category membership;
- offer не входит в primary eligible pool;
- offer не становится победителем;
- offer не попадает в basket;
- offer не попадает в PWA.

Проверить сохранение двух реальных identity:

```text
1000143746 / 15177219
Огурцы короткоплодные пупырчатые

1000227406 / 15169413
Огурцы короткоплодные тепличные 450 г
```

## Неизменённые trust boundaries

- search владеет ценой, availability, упаковкой и URL;
- category response не перезаписывает экономические поля;
- absence/nonmember не является negative evidence;
- точный `offerId + sku + normalized name` binding обязателен;
- processed-title conflicts завершаются fail-closed;
- provider proposal не veto-ит независимо пригодный кандидат;
- unsupported query использует один request;
- bare `огурцы` использует максимум два requests;
- retries `0`;
- 403/CAPTCHA/challenge останавливают попытку;
- basket identity recheck и PWA v1.1 сохраняются.

## Проверки Codex

```text
focused adapter + 0.4.2 review tooling:
80 passed

full offline source suite:
1721 passed
2 skipped
0 failed

fresh extracted review ZIP:
1715 passed
8 skipped
0 failed
(6 additional skips: protected sibling 0.4.1 ZIP is workspace-only)

compileall:
PASS, external pycache only

AST:
123 Python files PASS

JSON parse:
46 files PASS

pip check:
PASS

Kuper/network/Chrome/CDP/AI calls:
0
```

## Запреты аудита

Проверка только офлайн:

- не обращаться к Куперу или иной сети;
- не подключаться к Chrome/CDP;
- не запускать AI/provider;
- не выполнять live acceptance;
- не изменять исходники.

## Вопросы аудита

1. Является ли `standalone` положительно доказанной ролью, а не
   остатком blacklist?
2. Fail-closed ли `unknown` на всём пути до PWA?
3. Исключаются ли все coordination/mix scenarios при `exact_match` и цене
   `1 ₽`?
4. Сохраняются ли две реальные cucumber identity?
5. Не ослаблены ли classification authority, identity, conflict, retry,
   basket и PWA boundaries?
6. Не расширен ли scope за пределы cucumber/Kuper/store 6659?

## Стоп-критерий

Blocker/High/Medium требовать только за воспроизводимый дефект в указанном
scope. LOW/cosmetic/maintenance перечислить, но не требовать из-за них
0.4.3.

При отсутствии Blocker/High/Medium:

```text
0.4.2 ACCEPTED — POSITIVE STANDALONE-FAMILY ROLE COMPLETE
NEXT: GENERALIZE PROVIDER SEMANTIC ACQUISITION
NO 0.4.3 FOR LOW/COSMETIC/MAINTENANCE FINDINGS
```

Успешный аудит сам по себе не разрешает новые live/external действия и не
продвигает другие product families в production allowlist.
