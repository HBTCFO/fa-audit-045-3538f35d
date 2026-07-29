# Kuper Acquisition Adapter 0.4.0

Статус: live acquisition passed, PWA end-to-end passed.

## Зачем нужен адаптер

Прежний `KuperBrowserCatalogClient` уже умел получить текущую поисковую
выдачу Купера: названия, цены, наличие и упаковки. Но карточка товара не
содержит надёжного структурированного признака `fresh`.

Наблюдение категории Купера доказало другой факт: два свежих огурца входят в
категорию `Овощи`. Версия 0.4.0 соединяет эти два источника в одном
provider-specific acquisition adapter, сохраняя их разные полномочия.

```text
пользовательский запрос
        |
        v
search /api/v3/entities
        |
        +--> актуальные offers, цены, наличие, упаковки
        |
        v
поддерживается semantic acquisition?
        |
        +-- нет --> catalog-only
        |
        +-- да, bare "огурцы"
                 |
                 v
category /api/v3/entities
category_permalink = .../ovoshchi
                 |
                 v
exact identity intersection
offerId + sku + normalized name
                 |
                 v
positive provider category evidence
                 |
                 v
ProductVariantResolver
                 |
                 v
ranking только внутри выбранной смысловой группы
```

## Первый поддержанный контракт

| Поле | Значение |
|---|---|
| Provider | `kuper` |
| Retailer | `magnit_express` |
| Store | `6659` |
| Query | нормализованное точное `огурцы` |
| Category path | `/magnit_express/c/ovoshchi-frukti-orekhi-3f70c12/ovoshchi` |
| Category permalink | `ovoshchi-frukti-orekhi-3f70c12/ovoshchi` |
| Semantic dimension | `preservationState` |
| Semantic value | `fresh` |
| App meaning | `fresh_vegetables` |

Это первая вертикальная реализация общего механизма, а не глобальная
константа для всех магазинов. Следующие магазины и семейства должны получать
собственные capabilities и acquisition rules.

## Provider requests

### Search request

Поисковый запрос остаётся источником:

- `offerId`;
- `sku`;
- названия;
- текущей и исходной цены;
- наличия;
- упаковки;
- permalink;
- первого изображения.

### Category request

Категорийный запрос:

- `POST /api/v3/entities`;
- `q = ""`;
- `filter = []`;
- `full_facets_list = true`;
- `category_permalink = ovoshchi-frukti-orekhi-3f70c12/ovoshchi`;
- `page = 1`;
- `per_page = 24`;
- `store_id = 6659`.

Из ответа за границу адаптера выходят только:

- `offerId`;
- `sku`;
- название, необходимое для identity binding;
- page/per-page/total metadata.

Raw request/response, cookies, headers, browser storage, `ads_identity`,
search/session UUID и другие служебные значения не сохраняются и не
экспортируются.

## Правило доверия

Category membership применяется к search offer только если одновременно:

1. provider, retailer, store и query соответствуют закрытому контракту;
2. `offerId` присутствует в обоих текущих ответах;
3. `sku` совпадает;
4. SHA-256 канонической identity
   `offerId + sku + normalized name` совпадает;
5. название не содержит app-owned конфликтующий признак обработки.

Не прошедший проверку товар просто не получает evidence.

```text
present + exact identity + no title conflict
    => confirmed positive membership

absent
    => unknown

identity drift
    => unknown

processed-title conflict
    => unknown
```

Ни один из трёх последних исходов не является доказательством `not fresh`.

## Связь с resolver

Evidence передаётся через `FoodAgentBasketPipeline` в
`SingleItemRecommendationEngine`, затем в `ProductVariantResolver`.

Bare-запрос `огурцы` по принятой продуктовой политике всё ещё может потребовать
короткое уточнение, если в выдаче одновременно есть несколько известных
типов: свежие, маринованные, солёные. Главное изменение 0.4.0 состоит в том,
что после выбора `Свежие` реальные карточки без слова «свежие» уже имеют
положительное доказательство и допускаются к сравнению цены.

Адаптер сам не выбирает смысл за пользователя и не передаёт цене право
определять смысл.

## Попытки и повторы

Production adapter не использует one-shot gate.

- неподдержанный query: максимум 1 provider request;
- bare `огурцы`: максимум 2 provider request;
- automatic retries: 0;
- пользователь может создать новый job повторно;
- одинаковые строки внутри одного job могут быть дедуплицированы отдельной
  политикой pipeline/cache в следующем этапе;
- HTTP 403, CAPTCHA, challenge или неверная вкладка останавливают job;
- после CAPTCHA новый job допустим только после того, как пользователь
  вручную прошёл проверку и обычная страница Купера снова доступна.

Такой контракт устраняет искусственное «сгорание версии» после одной попытки,
но не превращается в автоматический обход защиты.

## Failure matrix

| Событие | Результат |
|---|---|
| Search 200 JSON | нормализация offers |
| Query не поддержан semantic adapter | catalog-only |
| Category 200 JSON, exact intersection | positive evidence |
| Category identity drift | конкретный offer остаётся unknown |
| Category member отсутствует в search | не используется, не negative |
| Conflict в названии | evidence не применяется |
| Пустое пересечение | catalog без semantic evidence |
| Duplicate category offerId | fail closed |
| Pagination не соответствует request | fail closed |
| HTTP 403/CAPTCHA/challenge | job требует действия пользователя |
| Неверный store/retailer/tab | fail closed |

## Offline acceptance

Новый focused suite проверяет:

- ровно один category fetch в expression;
- отсутствие cookie/storage/authorization/checkout access;
- два provider request для `огурцы`;
- один request для неподдержанных запросов;
- точное identity intersection;
- отсутствие negative evidence;
- отбрасывание обработанных огурцов;
- drift, duplicates, pagination и HTTP 403;
- передачу evidence из acquisition adapter в item engine;
- выбор дешёвого fresh offer только после смыслового выбора.

Команда:

```bash
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 \
pytest -o addopts='' -q tests/test_kuper_acquisition_adapter_v040.py
```

Полный suite:

```bash
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 \
pytest -o addopts='' -q
```

## Live acquisition result — 29 июля 2026

После полного offline suite выполнен один прямой запуск именно
`KuperAcquisitionAdapter` через подготовленную локальную Chrome/CDP-сессию.

Безопасная сводка:

```json
{
  "status": "acquired",
  "providerRequestCount": 2,
  "retries": 0,
  "offerCount": 22,
  "evidenceStatus": "confirmed_positive",
  "evidenceMemberOfferIds": [
    "1000143746",
    "1000227406"
  ],
  "negativeEvidenceAllowed": false
}
```

Во время проверки:

- CAPTCHA/403 не возникли;
- search и category responses прошли route/content/pagination validation;
- raw JSON не записывался;
- cookies, request headers и browser storage не читались и не сохранялись;
- Codex CLI, matcher и PWA не запускались;
- автоматических повторов не было.

Это подтверждает live acquisition и identity binding.

## PWA end-to-end acceptance

Live-проверка должна выполняться через обычный backend/PWA, а не отдельный
forensic observer.

1. Открыта ровно одна страница `web.kuper.ru` с `sid=6659`.
2. CAPTCHA/challenge отсутствует.
3. Backend 0.4.0 запущен с явным developer opt-in для matcher.
4. В FoodAgent введено `огурцы`.
5. Job выполняет search и category acquisition.
6. Пользователю при необходимости показывается app-owned уточнение.
7. После выбора `Свежие` рекомендуемым может стать только evidence-bound
   fresh offer.
8. Маринованный или солёный товар не может выиграть из-за низкой цены.
9. Фактическая цена и наличие должны происходить из search response.
10. При protection check никакого автоматического повторения нет.

Фактический PWA job 29 июля 2026 года завершился `succeeded`: выбран
identity-bound fresh offer `1000143746`, одна упаковка `500 г` за `53 ₽`,
расчётная цена `106 ₽/кг`, unresolved lines отсутствуют. Полная запись
приёмки и найденного integration gap:
[KUPER-ACQUISITION-LIVE-ACCEPTANCE-0.4.0.md](KUPER-ACQUISITION-LIVE-ACCEPTANCE-0.4.0.md).

Статус 0.4.0:
`LIVE ACQUISITION PASSED — PWA END-TO-END PASSED`.
