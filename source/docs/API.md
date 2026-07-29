# FoodAgent Local API v1 — backend 0.3.14

Все маршруты обслуживаются с того же loopback-origin, что и production build
PWA. API не включает wildcard CORS и отвечает с `Cache-Control: no-store`.

Hardened `SemanticDecisionTrace` использует отдельный offline-контракт
`foodagent-semantic-decision-trace-v1.1` и является только локальным
review-форматом. Он не добавлен в `JobView`, HTTP API v1, plan API или внешний
PWA-контракт `foodagent-pwa-basket-plan-v1.1`.

Внутренний `provider-category-membership-v1` не является новым HTTP-полем
API v1. Backend 0.3.14 проверяет этот тип вместе с отдельной offer-identity
привязкой как офлайн-вход движка; live job
pipeline пока не получает его автоматически и не делает дополнительных
category requests.

## Статус

`GET /api/v1/status`

Возвращает только четыре безопасных признака:

```json
{
  "backendWorking": true,
  "kuperWindowFound": false,
  "matchingStorefrontOpen": false,
  "calculationInProgress": false
}
```

Проверка не читает cookies, storage, токены или заголовки вкладки.

## Создание расчёта

`POST /api/v1/plan-jobs`

```json
{
  "clientRequestId": "request-0123456789abcdef0123456789abcdef",
  "lines": [
    {
      "lineId": "line-1",
      "text": "молоко 2,5%",
      "requestedPackages": 1
    }
  ]
}
```

- 1–50 строк;
- `clientRequestId` обязателен, содержит 20–120 символов из
  `A–Z`, `a–z`, `0–9`, `_` и `-` и создаётся клиентом случайно до отправки;
- исходный текст сохраняется без семантического изменения;
- длина текста 1–300 символов;
- число упаковок 1–20;
- одинаковые тексты остаются отдельными строками;
- одновременно разрешён один активный расчёт.

Успех: `202` и `{ "jobId": "...", "status": "queued" }`.

Повтор с тем же `clientRequestId` и канонически теми же строками возвращает
исходный `jobId` без второго executor task и без повторных catalog/provider
вызовов, в том числе после перезапуска backend. Проверка выполняется до
глобального `job_in_progress`. Тот же идентификатор с изменёнными строками
получает безопасный `409 request_conflict`.

## Состояние расчёта

`GET /api/v1/plan-jobs/{jobId}`

Статусы:

- `queued`;
- `running`;
- `awaiting_clarification`;
- `needs_user_action`;
- `succeeded`;
- `failed`;
- `cancelled`.

Этапы:

- `checking_browser`;
- `fetching_catalog`;
- `matching_products`;
- `waiting_for_clarification`;
- `building_recommendations`;
- `exporting_plan`;
- `completed`.

Ответ содержит число обработанных строк и общее число строк, но не выдуманный
процент. После успеха появляется `planId`. Поле `serverTime` содержит текущее
время backend в UTC; клиент использует его вместе с `expiresAt` только для
оценки оставшегося времени и сверяет истечение новым `GET`.

При `awaiting_clarification` ответ содержит безопасный `userAction`:

```json
{
  "actionId": "action-0123456789abcdef01234567",
  "type": "choose_product_variant",
  "lineId": "line-1",
  "question": "Какой вариант вам нужен?",
  "options": [
    {
      "optionId": "option-0123456789abcdef01234567",
      "label": "Первый вариант"
    },
    {
      "optionId": "option-fedcba9876543210fedcba98",
      "label": "Второй вариант"
    }
  ],
  "expiresAt": "2026-07-25T07:00:00.000Z"
}
```

Во всех остальных состояниях `userAction` равен `null`.

## Отмена

`POST /api/v1/plan-jobs/{jobId}/cancel`

Отмена кооперативная. После неё задача не перезапускается и запрос каталога не
повторяется автоматически.

## План

`GET /api/v1/plans/{planId}`

Возвращается только прошедший строгую runtime-валидацию
`foodagent-pwa-basket-plan-v1.1`. Полные каталоги, ответы и prompts модели,
provider metadata, cookies, storage, токены, CDP-данные и browser headers в
контракт не входят.

`unresolvedLines[].reason=critical_variant_meaning_unresolved` — добавочное
allowlisted-значение действующего плана v1.1. Оно означает, что критическая
разновидность кандидата не подтверждена app-owned evidence, поэтому строка не
передана экономическому ранжированию. Это не job-level API error и не меняет
версию внешней схемы.

## Безопасные ошибки

API использует только коды:

- `browser_not_running`;
- `kuper_tab_not_ready`;
- `wrong_store`;
- `protection_check`;
- `catalog_unavailable`;
- `ai_unavailable`;
- `ai_provider_not_enabled`;
- `no_suitable_product`;
- `job_in_progress`;
- `request_conflict`;
- `clarification_conflict`;
- `clarification_expired`;
- `internal_error`;
- `safety_constraint_requires_manual_check`.

Внешний ответ не содержит traceback, исходное исключение или локальный путь.

`ai_provider_not_enabled` означает, что developer-only
`CodexCliMatcherProvider` не был явно включён локальным флагом
`FOODAGENT_ALLOW_CODEX_CLI=1`. Fake providers и офлайн-тесты от этого флага
не зависят.

`safety_constraint_requires_manual_check` означает, что в строке явно
сформулировано медицинское ограничение. Автоматический catalog/provider-вызов
для такой строки не выполняется; FoodAgent не заявляет поддержку медицинского
подбора.

## Уточнение разновидности

Если для строки требуется выбор разновидности, тот же job переходит в
`awaiting_clarification` и остаётся единственным активным расчётом. Ответ
отправляется строго так:

`POST /api/v1/plan-jobs/{jobId}/user-actions/{actionId}`

```json
{
  "optionId": "option-0123456789abcdef01234567"
}
```

Успех: `200` и полный актуальный `JobView`. Повтор того же ответа
идемпотентен в пределах работающего процесса. Другой ответ на уже обработанное
действие, неизвестные action/option и просроченный ответ возвращают безопасный
`409`.

Ожидание длится 15 минут. После тайм-аута job завершается с
`clarification_expired`. Если backend был перезапущен во время ожидания,
сохранённый job также безопасно завершается с этим кодом: приватное соответствие
варианта внутреннему решению намеренно хранится только в памяти. В job-файле
остаются лишь `actionId`, тип, `lineId`, вопрос, видимые label вариантов,
непрозрачные `optionId` и `expiresAt`.

После принятого ответа pipeline продолжает тот же расчёт. Для следующей
неоднозначной строки он может опубликовать новое последовательное действие без
повторного создания job.

## Локальная диагностика

Backend 0.3.4 поддерживает выключенный по умолчанию режим
`FOODAGENT_DIAGNOSTICS=1`. Он не меняет API-ответы и записывает только
ограниченное событие ошибки создания job: время, этап, тип исключения,
безопасный внутренний код, project-relative source location, `errno` для
`OSError` и случайный correlation ID. Payload, пользовательский текст,
traceback, абсолютные пути и данные внешних систем не записываются.

Свободные строки provider — включая labels, reasons, warnings,
`matchedAttributes` и clarification prose — не записываются в job, plan или
diagnostics и не возвращаются через API. Внешний план остаётся
`foodagent-pwa-basket-plan-v1.1`.
