# Kuper Acquisition Live Acceptance 0.4.0

Дата: 29 июля 2026 года.

## Решение

```text
KUPER ACQUISITION ADAPTER: PASS
PWA END-TO-END: PASS
```

## Предварительные условия

- исходное дерево 0.4.0 создано из принятого 0.3.14;
- полный offline suite: `1669 passed, 2 skipped`;
- всего собрано: `1671` тест;
- focused adapter suite: `22 passed`;
- локальный Chrome/CDP readiness:
  - `windowFound = true`;
  - `matchingStorefrontOpen = true`;
  - `problemCode = null`;
- магазин: `6659`;
- retailer: `magnit_express`;
- query: `огурцы`;
- page/per-page: `1/24`.

## Фактический результат

```json
{
  "evidenceMemberOfferIds": [
    "1000143746",
    "1000227406"
  ],
  "evidenceStatus": "confirmed_positive",
  "negativeEvidenceAllowed": false,
  "offerCount": 22,
  "providerRequestCount": 2,
  "retries": 0,
  "status": "acquired"
}
```

## Что доказано

1. Существующая same-origin search acquisition продолжает работать.
2. Новый category request принимается текущим Купером.
3. Category response возвращает достаточно identity для динамического
   связывания.
4. Оба известных свежих cucumber offer наблюдены одновременно в текущем
   search и current category response.
5. Для них совпали `offerId + sku + normalized name`.
6. Positive-only evidence построено динамически, а не загружено из старого
   pinned artifact.
7. Ни цена, ни наличие не брались из category response.
8. Полный job через PWA завершился `succeeded`.
9. В очищенный план вошёл только identity-bound fresh offer
   `1000143746`.
10. Маринованные и солёные кандидаты не прошли в итоговую корзину.
11. Цена упаковки `53 ₽`, количество `500 г` и расчёт `106 ₽/кг`
    согласованы между текущим search response, backend-планом и PWA.

## Чего запуск не доказывает

- checkout/cart не затрагивались;
- неподдержанные product families live не проверялись;
- корзины из нескольких строк live не проверялись;
- альтернативный clarification flow live не потребовался и не проверялся;
- protection-check в успешном job не возникал;
- negative category evidence по-прежнему запрещено.

## Privacy и внешняя активность

- provider requests: 2;
- retries: 0;
- raw response persisted: false;
- cookies exported: false;
- headers exported: false;
- storage read/exported: false;
- browser navigation: 0;
- cart mutations: 0;
- checkout actions: 0;
- AI calls в прямом acquisition probe: 0;
- AI calls в PWA job: 1;
- PWA job retries: 0.

## PWA end-to-end result

После прямой acquisition-проверки backend 0.4.0 был запущен с явным
developer opt-in для matcher. Пользователь вручную ввёл `огурцы` в PWA
0.7.2 и запустил подбор.

Безопасный результат сохранён в локальном job/plan store:

```json
{
  "jobId": "job-c7e5db92bfa835655e890c6c",
  "status": "succeeded",
  "stateCode": "completed",
  "planId": "plan-6cb5d41729d16c5d7e152cb3",
  "itemCount": 1,
  "unresolvedLineCount": 0,
  "productSubtotalRub": "53",
  "selected": {
    "offerId": "1000143746",
    "sku": "15177219",
    "name": "Огурцы короткоплодные пупырчатые",
    "displayQuantity": "500 г",
    "packagePriceRub": "53",
    "computedUnitPriceRub": "106"
  }
}
```

PWA визуально показала тот же товар, изображение, `500 г`, `53 ₽`,
`106 ₽/кг`, одну упаковку и итог `53 ₽`.

## Найденный и закрытый integration gap

Два первых PWA job дошли до актуального search/category acquisition, но
завершились публичным `no_suitable_product`. Причиной оказался не кеш PWA и
не Купер.

Item engine уже принимал identity-bound category evidence и выбирал fresh
offer, однако старый дополнительный контроль `BasketRecommendationEngine`
повторно проверял критический смысл только title grammar. Название
`Огурцы короткоплодные пупырчатые` оставалось для старой грамматики
`unknown`, поэтому корректная рекомендация отбрасывалась перед экспортом.

Исправление не удаляет safety gate. Basket engine теперь принимает:

1. прежнее app-owned доказательство из явного названия; либо
2. проверенное provider-category evidence с повторным совпадением
   `offerId + sku + normalized name`.

Подмена offer identity, отсутствие evidence и старые unknown-сценарии
по-прежнему завершаются fail-closed. Новый end-to-end regression test
проводит identity-bound evidence через item engine и basket engine до
выбранной строки.

Итоговый статус 0.4.0:
`LIVE ACQUISITION PASSED — PWA END-TO-END PASSED`.
