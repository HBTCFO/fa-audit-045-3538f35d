# Provider category evidence integration 0.3.12

## Результат

Контролируемое наблюдение Купера подтвердило, что category request для
`magnit_express`, store `6659`, категории
`ovoshchi-frukti-orekhi-3f70c12/ovoshchi` возвращает оба ранее неизвестных
по названию товара:

- `1000143746`;
- `1000227406`.

Очищенный артефакт:

```text
schema:
provider-category-membership-v1

SHA-256:
c7d72a5d707d79765c80e0fe9cc0ebbf9e467373287102e49a912cdb18740843

claim:
preservationState=fresh

negative evidence:
forbidden
```

## Что реализовано

`load_provider_category_membership_evidence()`:

1. проверяет точные bytes и внешний SHA-256;
2. запрещает duplicate JSON keys, extra fields и нестандартные значения;
3. проверяет provider/store/category/claim/request linkage;
4. проверяет positive-only membership и provenance;
5. создаёт внутренний typed value без цен и наличия.

`SingleItemRecommendationEngine.recommend()` получил необязательный внутренний
параметр `provider_category_evidence`. Перед resolver проверяется, что:

- все member offer ID присутствуют в текущем каталоге;
- provider, retailer и store совпадают;
- product family — `огурцы`;
- title grammar не противоречит claim.

Resolver использует effective variant code:

```text
явный title code
→ остаётся app-owned title evidence

unknown title + confirmed category membership
→ fresh

pickled/salted title + fresh membership
→ fail closed

нечлен
→ остаётся unknown
```

Только после этой операции выбранный semantic pool попадает в существующий
экономический ranking. Evidence не содержит и не изменяет цену, availability,
quantity, matcher classification или semantic score.

## Replay

Legacy `foodagent-semantic-decision-trace-v1.1` оставлен неизменным. Его
builder явно отклоняет recommendation с category evidence.

Новый `foodagent-provider-category-decision-trace-v1` содержит:

- SHA-256 исходного evidence;
- закрытый provider/category context;
- title variant code;
- признак применения positive membership;
- effective variant code;
- classification;
- восстановимые группы и semantic outcome.

Trace не содержит цен и не переигрывает экономический ranking. Его задача —
доказать только новый переход `unknown → fresh` и состав разрешённого
semantic pool.

## Что намеренно не сделано

- Evidence не пришит к offer ID навечно.
- Отсутствие в первой или даже полной category выдаче не считается
  отрицательным доказательством.
- Артефакт наблюдения не подключён статически к production job.
- Backend не делает category request, CDP call или retry.
- Не добавлены правила для кофе, рыбы, сыра или других магазинов.
- Не менялись HTTP API v1, PWA plan v1.1, basket и старый semantic trace.

## Следующий этап

Следующий минимальный production-шаг — provider-specific acquisition adapter:

1. обычный search получает текущие candidates;
2. adapter при необходимости делает один разрешённый category request в том
   же store/query context;
3. response проецируется сразу в typed positive membership;
4. raw request/response не сохраняются;
5. validated evidence передаётся в уже готовую границу 0.3.12;
6. при challenge, 401, 403, 429 или конфликте evidence не используется,
   без retry.

До этого шага версия 0.3.12 доказывает корректность integration semantics
полностью офлайн.
