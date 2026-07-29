# FoodAgent Local Backend 0.4.5

Локальный job-based backend для FoodAgent PWA 0.7.2. Сервер слушает только
`127.0.0.1`, обслуживает API и production build PWA с одного origin и не
добавляет CORS `*`.

## Происхождение

Доменный пакет `kuper_browser_catalog` перенесён из
`foodagent-kuper-api-probe-0.1.0`. В проект не переносились `.venv`, старые
artifacts, cookies, browser storage, screenshots, полные ответы каталога и
временные файлы.

Версия 0.4.5 создана отдельным исходным деревом из точного проверенного
snapshot 0.4.4. Она одним combined release закрывает M-01—M-08 широкого
аудита 0.4.4: композиционное отрицание, точные processing intents,
продолжение typed clarification, строгую роль товара, authoritative primary
и substitution authorization в basket, line-to-intent binding и отдельную
bounded display projection при полном внутреннем title identity.

Контракт выпуска:
[docs/FOODAGENT-COMBINED-HARDENING-0.4.5.md](docs/FOODAGENT-COMBINED-HARDENING-0.4.5.md).
Исторические evidence-файлы 0.4.4 не перегенерируются новой логикой; у 0.4.5
собственные deterministic regressions, boundary matrix и invariants.

Версия 0.4.4 создана отдельным исходным деревом из проверенного immutable
snapshot 0.4.3. Она одним combined hardening закрывает M-01—M-06 широкого
независимого аудита: раздельные base-product/processing dimensions,
polarity-aware intent, полный title identity, canonical basket binding и
semantic authorization substitutions.

Полный контракт:
[docs/KUPER-CUCUMBER-SEMANTIC-HARDENING-0.4.4.md](docs/KUPER-CUCUMBER-SEMANTIC-HARDENING-0.4.4.md).
Обновлённые карты:
[boundary map](docs/reviews/CUCUMBER-SEMANTIC-BOUNDARY-MAP-0.4.4.md) и
[coverage map](docs/reviews/CUCUMBER-SEMANTIC-COVERAGE-0.4.4.md).

Версия 0.4.3 была создана отдельным исходным деревом из проверенного immutable
snapshot 0.4.2. Она закрывает один MEDIUM cross-path дефект: family-role
policy теперь применяется не только при category membership, но и к
title-derived `fresh`, critical-meaning admission и basket defense. Значение
`fresh` из любого источника допустимо только при положительной роли
`standalone`.

Версия 0.4.2 заменила ограниченный blacklist положительной грамматикой
ролей, но первоначально применяла её только на category-evidence границе.
В 0.4.3 роли явно разделены на `standalone`, `composite`,
`ingredient_mention`, `processed` и `unknown`.

Версия 0.4.1 отделила полномочность категории от matcher-классификации:
категорийное evidence подтверждает только `preservationState=fresh` и не
повышает `irrelevant` до `exact_match`.

Версия 0.4.0 была создана отдельным исходным деревом из принятого immutable
snapshot 0.3.14. Код предыдущего milestone не переписывался и не изменялся:
новый provider-specific acquisition adapter добавлен поверх существующих
catalog client, resolver, ranking, basket, jobs и PWA-контракта.

## Cross-path family-role enforcement 0.4.3

Один нейтральный app-owned policy-модуль теперь обслуживает:

```text
provider category evidence
title-derived critical meaning
resolver admission
basket defense-in-depth
```

Head-продукт использует закрытые формы `огурец/огурцы`; произвольный
`огурц\w*` больше не допускается. Composite или unknown candidate со словом
`свежие` не получает resolved critical meaning и не может попасть в ranking,
basket или PWA. Положительный standalone-сценарий продолжает работать:

- `Огурцы свежие короткоплодные 500 г`;
- `Огурцы короткоплодные пупырчатые` с category evidence;
- `Огурцы короткоплодные тепличные 450 г` с category evidence.

Подробный контракт и regressions:
[docs/KUPER-CROSS-PATH-FAMILY-ROLE-0.4.3.md](docs/KUPER-CROSS-PATH-FAMILY-ROLE-0.4.3.md).
Широкая карта всей cucumber semantic boundary и покрытие 20 invariants:
[boundary map](docs/reviews/CUCUMBER-SEMANTIC-BOUNDARY-MAP-0.4.3.md) и
[coverage map](docs/reviews/CUCUMBER-SEMANTIC-COVERAGE-0.4.3.md).

## Kuper Acquisition Adapter 0.4.0

Live pipeline теперь использует `KuperAcquisitionAdapter`. Для обычных
запросов он выполняет прежний поисковый catalog request и возвращает
актуальные offers. Для первой поддержанной semantic-ветки — нормализованного
запроса `огурцы` — он дополнительно выполняет один read-only запрос первой
страницы категории `Овощи`.

Два ответа имеют разные полномочия:

- search response задаёт цену, наличие, упаковку, URL и изображение;
- category response может доказать только положительное членство в категории;
- category response никогда не перезаписывает цену или наличие;
- отсутствие товара в категории не считается отрицательным evidence;
- evidence создаётся только при точном совпадении `offerId + sku +
  normalized name` между текущими ответами;
- явные маркеры `маринованные`, `солёные`, `малосольные`, `консервы` и другие
  конфликтующие признаки блокируют `fresh`-claim до resolver и ranking.

Для неподдержанных запросов category request не выполняется. Для `огурцы`
система делает максимум два provider request и ноль автоматических retries.
Это уже не one-shot исследовательский инструмент: новый пользовательский job
можно запустить повторно. Но CAPTCHA, challenge, HTTP 403 и неверная вкладка
останавливают текущий job и требуют видимого действия пользователя; обход или
скрытый повтор не выполняются.

Подробный контракт, границы отказов и программа live-приёмки:
[docs/KUPER-ACQUISITION-ADAPTER-0.4.0.md](docs/KUPER-ACQUISITION-ADAPTER-0.4.0.md).

Первый прямой live acquisition 29 июля 2026 года прошёл успешно: `22` offers,
`2` provider request, `0` retries и два identity-bound fresh members.
Следующий полный PWA job также прошёл: выбран offer `1000143746`, `500 г`
за `53 ₽` (`106 ₽/кг`), unresolved lines — `0`. Безопасный receipt:
[docs/KUPER-ACQUISITION-LIVE-ACCEPTANCE-0.4.0.md](docs/KUPER-ACQUISITION-LIVE-ACCEPTANCE-0.4.0.md).

## Исторический milestone 0.3.14

Версия 0.3.14 была создана отдельным исходным деревом из принятого immutable
snapshot 0.3.13. Она закрывает один воспроизводимый дефект исключительно в
офлайн-аудите: внутренне согласованный provider-category trace больше не
может приписать закреплённым membership/identity artifacts другие товары.

Authoritative validation, canonical serialization и replay
`foodagent-provider-category-decision-trace-v1.1` теперь требуют уже
проверенный `ProviderCategoryMembershipEvidence` и сверяют с ним digests,
provider context, member offer IDs и identity mapping. Согласованная замена
названия, identity hash или всего membership завершается
`provider_category_trace_artifact_binding_invalid`.

Runtime-исправление 0.3.13 сохраняется: положительное evidence связано с
`offerId + sku + normalized name`, а явные признаки обработки огурцов
останавливают `fresh`-claim до resolver и ranking. Resolver, recommendation,
экономическое ранжирование, basket, jobs, PWA и live/network behavior в
0.3.14 не менялись. Полный контракт описан в
[docs/PROVIDER-CATEGORY-TRACE-BINDING-0.3.14.md](docs/PROVIDER-CATEGORY-TRACE-BINDING-0.3.14.md).

Версия 0.3.11 была отдельной веткой от принятого и помеченного тегом
hardening-релиза 0.3.10. Она закрыла completeness-gap строгого
`SemanticDecisionTrace`: offline replay теперь заново выводит inferred
quantity context, unknown-family state, substitution eligibility, terminal
unresolved reason и точный закрытый набор app-owned variant reason codes.
Runtime и JSON Schema используют одинаковые верхние границы коллекций.

Это контрактный hardening, а не новый resolver. Recommendation, semantic
eligibility, экономическое ранжирование, basket, job API, PWA 0.7.2 и внешний
`foodagent-pwa-basket-plan-v1.1` не меняются. Production allowlist новых
семантических полей остаётся пуст: наблюдение формы поля не делает его
доверенным evidence.

Граница 0.3.8 сохраняется без ослабления: `unknown` для критического смысла
огурцов и кофе не является товарной разновидностью, не делает группу
пригодной и не допускает `offerId` в экономическое ранжирование. Цена больше
не может превратить такой unresolved-кандидат в рекомендацию.

Версия 0.3.14 не добавляет безусловный бытовой default `огурцы → свежие`, не
исправляет случай единственной известной, но неподходящей маринованной группы
и не внедряет полный многомерный `ProductMeaningResolver`. Эти решения требуют
отдельно подтверждённого field inventory и следующего этапа модели смысла.

Версия также сохраняет
транзакционное создание job, clarification flow и закрытую границу provider
free text. Production Codex boundary теперь использует минимальный машинный
контракт `codex-semantic-decision-v2`: классификации, оценки, статус и
разбиение `offerId` по группам. Намерение, пользовательские формулировки,
различия, предупреждения, consent и выбор товара остаются app-owned.
Подробный разбор:
[docs/CODEX-MINIMAL-PROVIDER-CONTRACT.md](docs/CODEX-MINIMAL-PROVIDER-CONTRACT.md).

Provider infrastructure staging and the per-job fail-fast policy added in
0.3.5 are documented in
[docs/PROVIDER-DIAGNOSTICS-0.3.5.md](docs/PROVIDER-DIAGNOSTICS-0.3.5.md).

Стабилизация 0.3.1 дополнительно закрывает произвольные причины ошибок
отдельных строк, строго связывает строки обязательного согласия с исходным
запросом, делает создание job транзакционным и идемпотентным по случайному
`clientRequestId`, а также добавляет авторитетное время backend в состояние
job. Потеря HTTP-ответа создания больше не создаёт второй расчёт: повтор того
же канонического запроса возвращает исходный `jobId`.

Подробности: [MILK-VARIANT-POLICY.md](MILK-VARIANT-POLICY.md).
Архитектура resolver:
[PRODUCT-VARIANT-RESOLVER.md](PRODUCT-VARIANT-RESOLVER.md).
Граница доверия и правила согласия:
[TRUST-BOUNDARY.md](TRUST-BOUNDARY.md).

## Запуск

1. Собрать соседнюю PWA:

   ```bash
   cd ../foodagent-assisted-pwa-0.7.2
   npm ci --offline
   npm run build
   ```

2. Запустить локальное приложение:

   ```bash
   cd ../foodagent-local-backend-0.4.5
   FOODAGENT_ALLOW_CODEX_CLI=1 python foodagent_local.py
   ```

По умолчанию используется `http://127.0.0.1:8765`. CDP endpoint задаётся через
`FOODAGENT_CDP_ENDPOINT` и обязан быть локальным HTTP-адресом с явным портом.
Сервер не запускает Chrome и не открывает Купер.

## Codex CLI: только для локальной разработки

`CodexCliMatcherProvider` считается developer-only. Live backend не создаёт
его без явного локального флага `FOODAGENT_ALLOW_CODEX_CLI=1`; job завершается
без traceback с безопасным кодом `ai_provider_not_enabled`. Fake providers,
offline fixtures и тестовый pipeline флага не требуют.

Read-only sandbox Codex CLI ограничивает изменения, но сам по себе не запрещает
чтение локальных файлов, доступных процессу и не обеспечивает
confidentiality isolation. Codex CLI нельзя считать production-provider:
его допустимо использовать только в контролируемой локальной среде без
доступных процессу секретов. Production должен использовать изолированный
официальный API provider. Даже при opt-in provider prose не сохраняется и не
экспортируется в PWA.

Codex CLI получает только проверенную transport schema для
`codex-semantic-decision-v2`. Она не содержит `selectedOfferId`,
пользовательских пояснений, предупреждений и иных свободных provider-строк.
Полная условная, диапазонная и trust-boundary validation выполняется
приложением после JSON parse. Несовместимая transport schema отклоняется до
запуска subprocess и не увеличивает provider call count.

## Диагностика создания job

Диагностика выключена по умолчанию. Для одного локального контрольного запуска
её можно включить:

```bash
FOODAGENT_DIAGNOSTICS=1 python foodagent_local.py
```

Журнал `data/diagnostics/create-job.jsonl` создаётся только при ошибке
`POST /api/v1/plan-jobs`. Он содержит этап, тип исключения, безопасный код,
project-relative source location и случайный correlation ID. Тело запроса,
названия товаров, traceback, абсолютные пути, cookies, storage, токены,
заголовки, CDP payload и данные модели в него не записываются.

## API

- `GET /api/v1/status`
- `POST /api/v1/plan-jobs`
- `GET /api/v1/plan-jobs/{jobId}`
- `POST /api/v1/plan-jobs/{jobId}/user-actions/{actionId}`
- `POST /api/v1/plan-jobs/{jobId}/cancel`
- `GET /api/v1/plans/{planId}`

Все API-ответы используют `Cache-Control: no-store`. На диске сохраняются
только исходный список, безопасный job-status, очищенный PWA-план и безопасные
коды ошибок. Traceback, prompts, AI-ответы, cookies, storage, токены, полные
каталоги и CDP-данные не сохраняются.

Подробный контракт и схема состояний: [docs/API.md](docs/API.md).

## Выполнение задач

- один worker;
- не более одного активного расчёта;
- повтор создания с тем же `clientRequestId` и теми же строками возвращает
  существующий job до проверки глобальной занятости;
- тот же `clientRequestId` с другим содержанием возвращает безопасный
  `request_conflict`;
- один поисковый запрос каталога на строку;
- один дополнительный category request только для поддержанного запроса
  `огурцы`;
- один matcher-вызов на строку;
- автоматических повторов нет;
- отменённая или прерванная задача не запускается повторно;
- каждое изменение job и plan записывается атомарно через временный файл,
  `fsync` и `os.replace`.

При перезапуске готовые планы сохраняются. Найденная незавершённая задача
получает безопасный терминальный статус без автоматического возобновления.
Ожидавшее уточнение завершается `failed/clarification_expired`, потому что
приватное соответствие видимого варианта внутреннему решению намеренно
существует только в памяти процесса.

## Offline-проверка

```bash
python -m pytest -q
```

Тесты используют только fakes, явно синтетические regression fixtures и
очищенный fixture PWA-плана. Они не создают CDP-соединение, не вызывают Купер
и не запускают Codex CLI.

Воспроизводимые resolver-артефакты строятся только из synthetic fixtures:

```bash
python -m foodagent_local_backend.variant_artifacts --check
python -m foodagent_local_backend.trust_safety_artifacts_v033 --check
python -m foodagent_local_backend.trust_safety_artifacts_v034 --check
python -m foodagent_local_backend.semantic_trace_artifacts --check
```

Очищенный trace можно проверить и переиграть без сети, браузера, каталога и
AI:

```bash
python -m foodagent_local_backend.semantic_replay \
  artifacts/semantic-decision-trace-v1.1.json

python scripts/build_provider_category_artifacts.py
```

Текущий offline replay принимает только контракт
`foodagent-semantic-decision-trace-v1.1`; его схема находится в
`artifacts/semantic-decision-trace-v1.1.schema.json`. Обязательный
`quantityContext` хранит только app-owned факты, необходимые для повторной
проверки сопоставимости упаковок. Обязательный `decisionContext` не содержит
свободного текста и сохраняет только типизированные app-owned входы,
необходимые для проверки milk policy, выбранной variant-группы, typed
clarification и разрешения material-substitution. Reason codes сами по себе
не считаются доказательством решения. Непредставимые нестандартные настройки
ranking policy отклоняются trace-builder с
`policy_configuration_unsupported`. Исторические
`semantic-decision-trace-v1.json` и
`semantic-decision-trace-v1.schema.json` сохранены побайтово как архивное
свидетельство принятого baseline 0.3.9. Текущий replay их не мигрирует и не
интерпретирует по правилам v1.1.

`clarification_required` строго валидируется. Job переходит в
`awaiting_clarification`, публикует только app-owned вопрос с непрозрачными
`actionId`/`optionId`, принимает один вариант без свободного текста и
продолжает тот же `jobId`. Для уже обработанной строки каталог и matcher не
вызываются повторно. Повтор того же ответа идемпотентен, другой ответ получает
безопасный `409`, а ожидание можно отменить. Ограниченный in-memory LRU
сохраняет идемпотентность принятого ответа до перезапуска процесса, даже после
создания следующего job. PWA 0.7.2 восстанавливает вопрос
после reload и продолжает polling после ответа.

Явные медицинские формулировки об аллергии, аллергенах, анафилаксии,
непереносимости и врачебном ограничении останавливают подбор до
browser/catalog/provider-вызова с кодом
`safety_constraint_requires_manual_check`. Это fail-safe, а не медицинская
поддержка. Медицинская грамматика требует подтверждённый источник или иной
явный медицинский контекст и отрицательное действие; порядок слов,
пунктуация и Unicode-разделители не меняют результат. Положительная
рекомендация врача и обычные запросы «безлактозное молоко», «печенье без
арахиса», «безглютеновый хлеб» и «детское молоко с 6 месяцев» не блокируются.

Канонический hash исходного дерева независимо воспроизводится командой:

```bash
python scripts/canonical_tree_hash.py .
```

Отчёт о границе критического смысла находится в
`docs/reviews/product-meaning-resolver-safety-fix-report.md`. Историческая
сводка provider-контракта 0.3.7 сохранена в
`docs/STABILITY-VERIFICATION-0.3.7.md`. Исторический backend 0.3.14 сам не выполнял
live-запросов и не подключался к Куперу, CDP, Chrome или AI. Он использует
только очищенный evidence-артефакт контролируемого пользовательского
наблюдения 0.5.0. В 0.4.0 этот принятый контракт переведён в динамический
provider-specific acquisition path.

Git baseline, ветвление следующего этапа и обязательный состав независимого
review ZIP описаны в `docs/reviews/REVIEW-WORKFLOW.md`.
