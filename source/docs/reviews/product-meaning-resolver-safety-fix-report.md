# ProductMeaningResolver: отчёт о safety-fix 0.3.8

Дата проверки: 2026-07-26
Backend: `foodagent-local-backend-0.3.8`

## 1. Краткий результат

Подтверждён и закрыт опасный путь:

```text
critical variantCode=unknown
→ provider classification=exact_match
→ единственная usable-группа
→ resolution=resolved
→ offerId попадает в экономический ranking
→ самый дешёвый товар становится winner
```

Для критических flat-adapter семейств `огурцы` и `кофе` значение `unknown`
теперь не считается доказанной товарной разновидностью. Такой кандидат:

- не делает группу usable;
- не попадает в `selected_offer_ids`;
- не участвует в вычислении quantity assumption;
- не попадает ни в primary/fallback sorting, ни в substitutions;
- не может пройти дополнительную basket/PWA boundary при противоречивом
  внутреннем объекте.

На обязательном реалистичном fixture:

```text
query: огурцы
offerId: 1000143746
name: Огурцы короткоплодные пупырчатые
package: 500 г
package price: 53 ₽
unit price: 106 ₽/кг
classification: exact_match
```

результат 0.3.8: `no_suitable_group`,
`reason=critical_variant_meaning_unresolved`, `selectedOfferIds=[]`,
`winnerOfferId=null`. Метрика для этого набора:
`wrong_meaning_winner=0/1`.

## 2. Исходное состояние и изученный review package

### Репозиторий и защищённая основа

На момент начала safety-fix в каталогах backend отсутствовал `.git`. Поэтому
исходные `git status`, ветку и наличие незакоммиченных Git-изменений определить
было невозможно; начальная ветка обозначалась как
`not_applicable_no_git_repository`.

По принятой в FoodAgent схеме создан отдельный каталог 0.3.8 копированием
защищённого backend 0.3.7. До изменений оба канонических дерева совпадали:
150 файлов, SHA-256
`e6f6da423018f9af25dd61e17d7c62c14b4bda5a9b738218c78721da62954743`.
Защищённый 0.3.7 не изменялся.

После независимого review и отдельного согласия владельца версия 0.3.8
оформлена как первый локальный Git baseline на ветке `main` с тегом
`v0.3.8-semantic-safety`. Remote, push, merge и публикация не настраивались.
Подробный порядок дальнейшей работы:
`docs/reviews/REVIEW-WORKFLOW.md`.

### Файлы пакета

Исходный `FoodAgent_Semantic_Resolver_Review_Package.zip` не изменялся.
Он был распакован во временный каталог вне проекта. В пакете нет README;
прочитаны все три файла:

- `FoodAgent_0.3.7_Semantic_Resolver_Audit.md`;
- `FoodAgent_ProductMeaningResolver_Codex_Task.md`;
- `product-meaning-profile-v1.schema.json`.

SHA-256 файлов:

- audit: `fa3e278753bb3b2266c2e689dccef771932219d4831c8f6e6c0b17474030a618`;
- task: `b56ec2fd0595157e4993effcc911056ad6468592aacb934d8f50215242d90744`;
- schema: `b5f7b26d761bed62764a77dd2cae69b7ca48bb97767d8ab4a4e90c6970c3f670`.

Схема `product-meaning-profile-v1` использована только как ориентир
следующего этапа. Полная многомерная миграция в этом safety-патче не
выполнялась.

## 3. Подтверждённая root cause

Выводы аудита подтверждены на текущем коде, хотя номера строк отличаются:

1. `candidate_variant_code()` распознавал у огурцов только явные слова
   `свеж*`, `маринованн*`, `солён*/солен*`. Реалистичное название без этих
   слов получало `unknown`.
2. `_usable_group_ids()` считал группу usable, если в ней есть
   `exact_match` или `acceptable_substitute`; доказанность критического
   variant code не проверялась.
3. `choose_group()` автоматически выбирал единственную usable-группу, включая
   единственную `unknown`-группу.
4. `VariantResolution.selected_offer_ids()` отдавал её offer IDs.
5. `SingleItemRecommendationEngine` использовал эти IDs в primary и fallback
   pools, после чего сортировал по unit price, package price, semantic score и
   offerId.
6. Basket и PWA экспортировали уже выбранный winner, не имея информации,
   позволяющей восстановить ошибку смыслового допуска.

Red-first offline-воспроизведение до production-изменений подтвердило:

```text
variantCode=unknown
classification=exact_match
resolution=resolved
selectedOfferIds=["1000143746"]
winnerOfferId="1000143746"
```

Поэтому свежий товар в старом Scenario B мог победить как самый дешёвый
участник `unknown`-группы. Это не было доказательством распознавания `fresh`.

Дополнительно во время path-аудита найден второй канал влияния: после
первичного исключения unknown из `selected_offer_ids` он всё ещё входил в
медиану типичного размера упаковки и мог изменить победителя среди уже
разрешённых fresh-кандидатов. Этот канал также закрыт для критических
семейств. Для молока, рыбы и остальных семейств прежняя формула quantity
assumption сохранена.

### Отличия от гипотез аудита

- Сам основной путь аудита подтверждён полностью.
- Полный состав кандидатов старого live-job и точные ключи ближайших
  конкурентов восстановить нельзя: `MatcherRun`, `VariantResolution` и
  evaluated candidates существовали только в памяти, а очищенный live-report
  их не сохранял.
- Текущий нормализованный каталог не сохраняет category path, facets,
  provider product type и другие структурированные evidence, достаточные для
  доказательства `fresh` у названия без слова «свежие».
- All-unresolved результат низкоуровневого basket pipeline содержит новый
  reason, но HTTP job-wrapper по прежнему безопасно завершает полностью
  неразрешимый список существующим job-level кодом `no_suitable_product`.
  Внешний контракт не расширялся новым job error.

## 4. Изменённый инвариант и реализация

Новый обязательный инвариант:

```text
UNKNOWN CRITICAL MEANING MUST NEVER PRODUCE A WINNER.
ECONOMIC RANKING STARTS ONLY AFTER SEMANTIC ELIGIBILITY.
```

Реализация:

- app-owned таблица отмечает `unknown` как неразрешённый критический code
  только для текущих flat adapters огурцов и кофе;
- classification остаётся необходимым, но больше не достаточным условием
  usable-группы;
- если после удаления unresolved critical groups ничего не осталось,
  resolver возвращает `no_suitable_group` с
  `critical_variant_meaning_unresolved`;
- unknown-группа не попадает в clarification options;
- `selected_offer_ids()` возвращает IDs только при
  `status=resolved`;
- quantity assumption для огурцов/кофе получает только IDs уже выбранной
  смысловой группы;
- explicit `baselineOfferId` для этих семейств также обязан принадлежать
  выбранной смысловой группе и не может ссылаться на unknown;
- item primary, quantity fallback, package/unit-price fallback и substitution
  sorting получают только семантически разрешённые IDs;
- basket повторно отклоняет primary с недоказанным критическим смыслом и
  фильтрует такой substitution даже при искусственно противоречивом
  `ItemRecommendationResult`;
- PWA exporter получает только уже проверенные basket lines.

Не добавлялись правила `короткоплодные=fresh`, `пупырчатые=fresh`, списки SKU
или цена в semantic resolution. Provider `selectedOfferId` не получил нового
влияния.

## 5. Версии, контракты и reason codes

| Контракт | Было | Стало |
|---|---:|---:|
| backend/package/FastAPI | `0.3.7` | `0.3.8` |
| product resolver | `product-variant-resolver-v1.5` | `product-variant-resolver-v1.6` |
| single item | `single-item-recommendation-v1.7` | `single-item-recommendation-v1.8` |
| basket | `basket-recommendation-v1.7` | `basket-recommendation-v1.8` |
| milk policy | `milk-variant-policy-v3` | без изменений |
| Codex semantic decision | `codex-semantic-decision-v2` | без изменений |
| Codex transport schema | `codex-transport-schema-v1` | без изменений |
| PWA plan | `foodagent-pwa-basket-plan-v1.1` | без изменений |

Новый allowlisted internal/plan reason:
`critical_variant_meaning_unresolved`.

Это добавочное значение `unresolvedLines[].reason` внутри совместимого плана
v1.1, а не новый job-level API error. Версия resolver включена в hash
`groupId`, поэтому переход v1.5 → v1.6 закономерно изменил непрозрачные
group IDs в детерминированных артефактах; это не изменение смысла молока,
рыбы или иных ранее поддержанных вариантов.

## 6. Изменённые файлы

### Production code

- `kuper_browser_catalog/variant_family_policy.py`;
- `kuper_browser_catalog/variant_models.py`;
- `kuper_browser_catalog/product_variant_resolver.py` — версия resolver;
- `kuper_browser_catalog/item_recommendation_engine.py`;
- `kuper_browser_catalog/basket_models.py`;
- `kuper_browser_catalog/basket_recommendation_engine.py`;
- `foodagent_local_backend/app.py`;
- `foodagent_local_backend/product_meaning_safety_artifacts.py`;
- `pyproject.toml`.

### Tests

- `tests/test_product_meaning_safety_v038.py`;
- `tests/test_product_meaning_safety_artifacts.py`;
- `tests/test_milk_variant_policy.py` — обновлены только ожидаемые внутренние
  версии.

### Документация

- `README.md`;
- `PRODUCT-VARIANT-RESOLVER.md`;
- `MILK-VARIANT-POLICY.md`;
- `TRUST-BOUNDARY.md`;
- `docs/API.md`;
- `docs/reviews/product-meaning-resolver-safety-fix-report.md`;
- `.codex/orchestrator/current_requirements.md`;
- `.codex/orchestrator/todo.md`;
- `.codex/orchestrator/status.md`;
- `.codex/orchestrator/decisions.md`.

### Артефакты

Новый:

- `artifacts/semantic-regression/bare-cucumber-live-title-red.json`.

После последовательного version bump детерминированно перестроены:

- `artifacts/clarification-boundary-v1.json`;
- `artifacts/clarification-label-uniqueness-v1.json`;
- `artifacts/coffee-variant-resolver-v1.json`;
- `artifacts/cucumber-variant-resolver-v1.json`;
- `artifacts/fish-variant-resolver-v1.json`;
- `artifacts/fresh-frozen-fish-v1.json`;
- `artifacts/group-selection-boundary-v1.json`;
- `artifacts/milk-variant-resolver-v1.json`;
- `artifacts/pipeline-milk-integration-v1.json`;
- `artifacts/pipeline-variant-families-v1.json`;
- `artifacts/same-job-clarification-v1.json`;
- `artifacts/supported-family-regressions-v1.json`;
- `artifacts/variant-resolver-source-order-diff.json`.

Новый safety artifact воспроизводит fixed result из кода 0.3.8.
`redFirstBaseline` внутри него — безопасная историческая проекция отдельно
наблюдавшегося red-run, а не попытка повторно запускать старый дефект.

## 7. Добавленные regression tests

Новые файлы содержат 26 collected test cases:

- realistic title unknown never wins;
- цена 1 ₽ не исправляет смысл;
- доказанный fresh побеждает более дешёвый unknown;
- unknown не меняет quantity assumption и победителя safe-группы;
- unknown нельзя использовать как экономический baseline;
- unknown ID не достигает primary/fallback/substitution sort keys;
- explicit fresh/pickled/salted сохраняют корректное поведение;
- direct/reverse order invariance;
- irrelevant cheap candidate invariance;
- unknown coffee fail-closed;
- single unknown group не auto-resolve;
- unknown не показывается в known clarification;
- explicit fresh query + only unknown evidence остаётся unresolved;
- stale clarification decision не разрешает unknown;
- non-resolved `VariantResolution` не отдаёт IDs;
- basket/PWA сохраняют строку unresolved;
- basket отклоняет инъекцию inconsistent primary;
- basket повторно проверяет критический смысл даже при искусственно
  подменённом `resolved`;
- basket фильтрует инъекцию unknown substitution;
- basket отклоняет подмену product family;
- provider infrastructure failure не включает cheapest fallback;
- production-like v2 fake pipeline не выбирает realistic unknown;
- новый artifact дважды строится побайтово одинаково и содержит только
  очищенную проекцию.

## 8. Тесты до изменений

Официальная команда:

```bash
../foodagent-local-backend-0.1.1/.venv/bin/python \
  -m pytest -o addopts='' -q
```

Использован существующий offline Python 3.13.2 environment; новые зависимости
не устанавливались. `pip check` до изменений: PASS.

Baseline на чистой копии 0.3.7:

```text
1132 passed, 1 warning in 9.27s
```

Предупреждение уже существовало: Starlette/httpx deprecation в переиспользуемом
старом `.venv`.

Red-first:

```text
initial realistic test: 1 failed
expanded boundary set: 7 failed, 4 passed
```

Падения подтверждали именно `resolved`/winner для unknown, вход в ranking и
экспорт. Production code был изменён только после этого.

## 9. Финальные проверки

Targeted safety/resolver/milk/ranking:

```text
97 passed in 0.24s
```

Последний полный suite:

```text
1158 passed, 1 warning in 5.39s
```

Новых падений нет. Во время разработки один полный прогон дал
`1155 passed, 1 failed`: отличался
`artifacts/pipeline-milk-integration-v1.json` после окончательного сужения
quantity filter. Артефакт был штатно перестроен из synthetic fixture;
следующий полный suite прошёл. Один ошибочно указанный targeted filename
`tests/test_basket_recommendation.py` не существовал и дал `no tests ran`;
после этого были запущены реальные basket/pipeline suites и полный suite.

Дополнительные проверки:

```text
compileall: PASS
AST parse: 99 Python files, PASS
pip check: No broken requirements found
resolver artifacts --check: PASS
trust/safety artifacts --check: PASS
Codex transport/minimal artifacts --check: PASS
critical product-meaning artifact --check: PASS
```

Артефакты строились только из synthetic fixtures. Настоящий provider,
subprocess Codex CLI, сеть, каталог, CDP и браузер не использовались.

## 10. Новое поведение сценариев

### `огурцы` + доказанный fresh evidence

Если кандидат имеет app-owned доказанный code `fresh`, а более дешёвый
кандидат остаётся `unknown`, выбирается только fresh-группа. Unknown не влияет
на quantity assumption и не экспортируется как substitution.

Если одновременно существуют несколько доказанных существенно разных групп,
сохраняется app-owned clarification. Полная новая политика household default
для bare `огурцы` на этом этапе не реализована.

### `огурцы` + только unknown evidence

`no_suitable_group`,
`critical_variant_meaning_unresolved`, winner отсутствует,
economic selected IDs пусты. Пользователь не получает ложное сообщение о
найденном лучшем товаре.

### `огурцы свежие`

Явно fresh-кандидат продолжает разрешаться. Кандидат без доказательства fresh
не становится fresh только из-за текста запроса и остаётся unresolved.

### `огурцы маринованные` и `огурцы солёные`

Явно маркированные варианты продолжают попадать в соответствующие app-owned
группы и разрешаются.

### Semantic provider failure

Pipeline возвращает безопасный unresolved reason
`matcher_provider_error`; самый дешёвый catalog offer не выбирается.

### Scenario B

Старый live Scenario B не переоформляется в PASS. Его свежий победитель был
выбран через `unknown`, поэтому семантическая правильность старого результата
не доказана. После 0.3.8 тот же кандидат без дополнительного trusted evidence
не станет winner. Новый live Scenario B не запускался.

## 11. Проверенные пути

- normal primary sorting;
- quantity assumption;
- quantity fallback;
- package-price fallback;
- unit-price fallback;
- direct `selected_offer_ids`;
- explicit baseline comparison;
- substitution sorting;
- stale clarification continuation;
- provider infrastructure failure;
- basket boundary;
- PWA export boundary;
- source-order и irrelevant-candidate invariance.

Silent fallback вида `if no eligible candidates: choose cheapest candidate`
для критического unknown не найден. Item engine получает пустой eligible set
и возвращает `recommended=None`.

## 12. Оставшиеся ограничения и следующий этап

Этот патч намеренно не является полным ProductMeaningResolver:

1. Нет трёхсоставного типизированного состояния
   `RESOLVED / UNRESOLVED_CRITICAL / NOT_APPLICABLE`; эквивалентный safety
   gate пока реализован ограниченной app-owned таблицей и boolean-проверкой.
2. Нет отдельного именованного объекта `SemanticEligibilityGate`; граница
   обеспечивается resolver selection, защищённым `selected_offer_ids`,
   scoped quantity filter и basket defense-in-depth.
3. Bare-запрос `огурцы` ещё не имеет полноценной политики household
   default=fresh. Например, единственный явно маринованный catalog candidate
   для общего запроса пока может быть разрешён. Это нельзя исправлять
   отрицанием «не маринованный»; нужна положительная fresh evidence policy.
4. Структурированные category path/attributes/tags/provider product type
   сейчас теряются при нормализации. Поэтому название
   «Огурцы короткоплодные пупырчатые» без дополнительного evidence остаётся
   unresolved — безопасно, но с меньшим recall.
5. Fish partial dimensions намеренно не переведены на этот boolean gate:
   у рыбы уже существует последовательная domain-specific clarification
   policy.
6. Full product ontology, vector database, ML retraining и универсальные
   списки SKU не добавлялись.
7. Для полностью unresolved single-line job HTTP wrapper продолжает
   возвращать существующий `no_suitable_product`; отдельный UI-flow для
   `critical_variant_meaning_unresolved` потребует отдельного продуктового
   решения.
8. Basket defense-in-depth сверяет результат с app-owned
   `evaluated_candidates`, но внутренние dataclass-объекты не имеют
   криптографической аттестации. Прямой нестандартный caller, который
   согласованно подменит и recommendation, и evaluated catalog facts, находится
   вне публичного stock pipeline contract. Усиление provenance следует
   рассматривать вместе с `SemanticDecisionTrace`, а не имитировать ещё одной
   проверкой названия.

Рекомендуемый следующий отдельный этап:

- сохраняемый очищенный `SemanticDecisionTrace`;
- исследование доступных структурированных полей каталога без live-запроса в
  рамках этого патча;
- многомерный `ProductMeaningResolver` по
  `product-meaning-profile-v1`;
- evidence provenance и конфликтные critical dimensions;
- cache semantic profiles по product identity + resolver/model/schema
  versions;
- отдельная app-owned household-default policy с доказанным fresh evidence.

## 13. Точные команды проверок

```bash
../foodagent-local-backend-0.1.1/.venv/bin/python \
  -m pytest -o addopts='' -q

../foodagent-local-backend-0.1.1/.venv/bin/python \
  -m pytest -o addopts='' -q \
  tests/test_product_meaning_safety_v038.py \
  tests/test_product_meaning_safety_artifacts.py \
  tests/test_milk_variant_policy.py \
  tests/test_product_variant_resolver.py \
  tests/test_ranking_and_pipeline_v2.py

../foodagent-local-backend-0.1.1/.venv/bin/python \
  -m compileall -q foodagent_local_backend kuper_browser_catalog tests

../foodagent-local-backend-0.1.1/.venv/bin/python -m pip check

../foodagent-local-backend-0.1.1/.venv/bin/python \
  -m foodagent_local_backend.variant_artifacts --check

../foodagent-local-backend-0.1.1/.venv/bin/python \
  -m foodagent_local_backend.product_meaning_safety_artifacts --check
```

AST-проверка рекурсивно вызвала `ast.parse()` для каждого из 99 Python-файлов
вне `.venv` и `__pycache__`.

## 14. Offline и cart confirmation

- live requests к Куперу: `0`;
- catalog API calls: `0`;
- настоящие provider/AI calls: `0`;
- Codex CLI calls: `0`;
- CDP calls: `0`;
- Chrome calls: `0`;
- live jobs: `0`;
- cart opened by this work: `false`;
- cart mutation attempted: `false`;
- checkout opened: `false`.

Существующие процессы и вкладки не читались, не переключались, не
перезагружались и не закрывались.
