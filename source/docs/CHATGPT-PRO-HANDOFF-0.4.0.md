# ChatGPT Pro handoff — backend 0.4.0

## Запрос

Провести независимый офлайн-аудит provider-specific acquisition adapter
Купера и полного PWA end-to-end пути версии 0.4.0.

Не выполнять live-запросов, не подключаться к Chrome/CDP, не обращаться к
Куперу, не запускать Codex CLI и не менять исходники. Live-приёмка уже
выполнена пользователем и Codex; в пакет входит только value-minimized
receipt без raw response, cookies, headers, browser storage или runtime
state.

Blocker/High/Medium следует ставить только за воспроизводимый дефект,
затрагивающий корректность выбора товара, identity binding, trust boundary,
отсутствие скрытых retries либо сохранённые safety-инварианты. LOW,
cosmetic и maintenance замечания перечислить, но не требовать из-за них
0.4.1.

## Защищённый baseline

```text
backend:
0.3.14

review ZIP SHA-256:
d692bb95be3ce76b8427f71dbde0013c9c55e27a05f1fb564f3343e3093fa117
```

Исходное дерево и review ZIP 0.3.14 не изменены.

## Реализованный scope

- `KuperAcquisitionAdapter` встроен в обычный live pipeline;
- search response остаётся единственным источником цены, наличия,
  упаковки, URL и изображения;
- для bare query `огурцы` выполняется один дополнительный read-only category
  request;
- максимум: два provider request, ноль автоматических retries;
- category membership является только положительным evidence;
- отсутствие в категории не превращается в negative evidence;
- binding требует совпадения `offerId + sku + normalized name` между
  текущими search/category responses;
- app-owned family marker исключает товары другой семьи из fresh evidence;
- явные processed/conflict markers сохраняют fail-closed поведение;
- identity-bound evidence проходит item engine, resolver, ranking, basket,
  job API и PWA;
- matcher не может статусом `no_suitable_group` отменить проверенное
  identity-bound evidence;
- basket повторно сверяет identity evidence перед экспортом выбранной строки.

## Live acceptance

Прямой acquisition probe:

```text
offers=22
provider requests=2
retries=0
fresh evidence members=1000143746,1000227406
```

Полный пользовательский PWA job:

```text
status=succeeded
unresolved lines=0
selected offerId=1000143746
sku=15177219
name=Огурцы короткоплодные пупырчатые
quantity=500 г
package price=53 ₽
computed unit price=106 ₽/кг
```

PWA визуально показала тот же товар и итог `53 ₽`.

## Найденный во время E2E integration gap

Первые два PWA job завершились `no_suitable_product`, хотя acquisition и
item engine уже выбирали fresh offer. Причиной был старый дополнительный
контроль basket engine, который повторно проверял критический смысл только
title grammar и не видел нового provider-category evidence.

Исправление не удаляет защитную проверку. Basket engine принимает либо
старое app-owned title evidence, либо `VariantMeaningEvidence`, для которого
повторно совпадают `offerId`, `sku`, нормализованное имя, store и retailer.
Отсутствующее или подменённое evidence остаётся fail-closed.

## Offline verification

```text
full suite:
1669 passed, 2 skipped

collected:
1671 tests

focused adapter suite:
22 passed

compile/import validation:
PASS

live/network/CDP/Chrome/AI calls during packaging:
0 / 0 / 0 / 0 / 0
```

## Особый review scope

Просим отдельно проверить:

1. Что category response нигде не может изменить цену или наличие.
2. Что membership не принимается без current identity intersection.
3. Что другой свежий овощ не становится огурцом только из-за категории.
4. Что processed cucumbers не получают `fresh`.
5. Что provider proposal не может veto trusted evidence.
6. Что basket-level evidence check не допускает forged/mismatched identity.
7. Что неподдержанные queries сохраняют прежний одно-request путь.
8. Что CAPTCHA/403/challenge завершают job без скрытого retry.
9. Что PWA receipt не преувеличивает доказанное live-наблюдением.

## Не изменено и не заявлено

- direct cart и checkout;
- автоматическое прохождение CAPTCHA;
- negative category evidence;
- поддержка всех товарных семейств;
- multi-store optimizer;
- production partner/API authorization;
- сохранение raw catalog responses.

## Критерий остановки

Если воспроизводимых Blocker/High/Medium в указанном scope нет:

```text
0.4.0 ACCEPTED — KUPER ACQUISITION + PWA E2E COMPLETE
NEXT: GENERALIZE PROVIDER SEMANTIC ACQUISITION
NO 0.4.1 FOR LOW/COSMETIC/MAINTENANCE FINDINGS
```

Успешный аудит не разрешает новые live/external действия и не продвигает
другие product families в production allowlist.
