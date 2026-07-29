# Минимальный контракт Codex provider

Backend 0.3.7 использует для production `CodexCliMatcherProvider` узкую
границу `codex-semantic-decision-v2`. Она отделяет машинную семантическую
классификацию от решений, которым приложение может доверять.

Внешний контракт результата не изменён:
`foodagent-pwa-basket-plan-v1.1`. PWA 0.7.2 не требует изменений.

## Что возвращает provider

Ответ содержит только два объекта:

```json
{
  "matches": [
    {
      "offerId": "synthetic-id",
      "classification": "exact_match",
      "semanticScore": 98,
      "confidence": 0.97
    }
  ],
  "variantDecision": {
    "groups": [
      {
        "memberOfferIds": ["synthetic-id"]
      }
    ],
    "status": "resolved",
    "confidence": 0.96
  }
}
```

Каждый объект закрыт через `additionalProperties: false`. Каждый входной
`offerId` обязан встретиться ровно один раз в `matches` и ровно один раз во
всех группах. Transport schema ограничивает форму ответа, enum-значения и
известные идентификаторы. Диапазоны, биекции и условные правила повторно и
полностью проверяются приложением после разбора JSON.

Production-ответ не содержит:

- `shoppingIntent`, `productFamily` и `selectedOfferId`;
- названий групп, причин, различий и предупреждений;
- вопроса уточнения, подписей и вариантов ответа;
- `matchedAttributes`, `shortReason` и другого свободного текста provider.

Legacy-контракт и его валидаторы остаются только для offline replay, старых
fixtures, артефактов и compatibility-тестов. Они не являются production
границей Codex CLI.

## App-owned validation

`SemanticDecisionV2Validator` выполняет детерминированную проверку:

- точного количества и биекции `offerId`;
- enum классификации;
- `semanticScore` в диапазоне 0..100;
- `confidence` в диапазоне 0..1;
- непустых, непересекающихся групп с полным покрытием кандидатов;
- `resolved`, `clarification_required` и `no_suitable_group`;
- наличия минимум двух групп для `clarification_required`.

Ошибка имеет безопасные `stage`, `issueCodes` и `issueCount`. Читаемые
внутренние сообщения остаются только для локальных тестов. Диагностический
контракт не включает запрос, названия товаров, `offerId`, значения полей,
provider text, JSON-фрагменты или пути.

После успешной проверки `TrustedIntentBuilder` заново строит
`ShoppingIntent` из исходного запроса. Вопрос уточнения всегда
`APP_CLARIFICATION_QUESTION`, а подписи вариантов создаются app-owned
семейной политикой из проверенных групп.

## Compatibility adapter

Старый внутренний recommendation-validator исторически требует
`selectedOfferId` при `resolved`. V2-provider это поле не принимает и не
возвращает. Адаптер после полной проверки создаёт стабильное внутреннее
compatibility-значение из первого элемента первой канонически
отсортированной группы.

Это значение:

- создано приложением, а не provider;
- не выбирает смысловую группу или товар;
- не влияет на eligibility, consent, unresolved или порядок рекомендаций;
- не экспортируется в PWA;
- нужно только для повторной проверки legacy-внутреннего payload.

Реальный выбор выполняет `ProductVariantResolver`: сначала app-owned
семейная политика и подходящая смысловая группа, затем экономическое
сравнение внутри разрешённой группы.

## Что остаётся полностью app-owned

Provider не определяет пользовательский текст, safety, medical guard,
CandidateSignals, `matchedAttributes`, предупреждения, различия,
eligibility или consent. СЗМЖ, БЗМЖ, подозрительные маркеры и остальные
предметные правила обрабатываются проверенными сигналами и политиками
приложения.

Для `clarification_required` приложение строит вопрос и варианты само.
Для `no_suitable_group` сохраняется fail-closed поведение: отсутствие
подходящей группы не открывает unrestricted selection.

Таким образом, уменьшение ответа provider сужает trust boundary: AI сообщает
только классификацию, числовую уверенность и разбиение известных
идентификаторов; все решения с пользовательскими последствиями остаются в
backend.
