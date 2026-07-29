# Kuper standalone-family role completeness 0.4.2

## Цель

Версия 0.4.2 закрывает один MEDIUM-дефект backend 0.4.1. В 0.4.1 название,
начинавшееся с `огурец/огурцы`, считалось самостоятельным товаром, если в нём
не было шести известных composite-маркеров. Поэтому обычные комбинации могли
получить положительное category evidence:

```text
Огурцы и помидоры 500 г
Огурцы с помидорами 500 г
Огурцы + томаты 500 г
Огурцы микс 500 г
Огурцы дуэт с томатами 500 г
```

При `matcher=exact_match` и низкой цене такой товар мог дойти до ranking,
basket и PWA.

## Positive grammar вместо blacklist

Текущий provider-specific cucumber scope классифицирует роль названия:

```text
standalone
composite
unknown
```

Только `standalone` может получить category membership evidence.

### standalone

Название должно:

1. начинаться с head-продукта `огурец/огурцы`;
2. после head содержать только ограниченные app-owned токены:
   характеристики огурцов, число, единицу массы или тип фасовки;
3. не содержать явной координации или composite-синтаксиса.

Грамматика намеренно ограничена. Незнакомое описание не считается
самостоятельным товаром по умолчанию.

### composite

Явные признаки комбинации:

```text
и
с / со
+
&
/
набор
салат
смесь
соус
закуска
ассорти
микс
дуэт
трио
коктейль
```

### unknown

Если название не соответствует positive grammar и не содержит явного
composite-синтаксиса, оно остаётся `unknown`. Например:

```text
Огурцы томаты 500 г
```

`unknown` завершается fail-closed и не получает category evidence.

## Evidence authority

Разделение полномочий 0.4.1 сохранено:

```text
search response
→ цена, наличие, упаковка и offer identity

category identity intersection
→ positive membership

app-owned family-role classifier
→ standalone/composite/unknown

category evidence
→ только preservationState=fresh

matcher
→ classification
```

Category evidence не меняет `irrelevant` на `exact_match`. Цена, membership
или provider proposal не могут восстановить исключённую family role.

## End-to-end regressions

Следующие кандидаты проверяются с ценой `1 ₽`, обеими classification
`irrelevant/exact_match` и прямым/обратным порядком:

```text
Набор овощной для салата с огурцами 500 г
Огурцы и помидоры 500 г
Огурцы с помидорами 500 г
Огурцы + томаты 500 г
Огурцы микс 500 г
Огурцы дуэт с томатами 500 г
Огурцы томаты 500 г
```

Для каждого подтверждается отсутствие в:

- category evidence membership;
- primary eligible pool;
- победителе ranking;
- basket;
- PWA plan.

Продолжают приниматься две наблюдавшиеся Kuper identity:

```text
1000143746 / 15177219
Огурцы короткоплодные пупырчатые

1000227406 / 15169413
Огурцы короткоплодные тепличные 450 г
```

Пунктуация между head и допустимым модификатором нормализуется, поэтому
`Огурцы, короткоплодные тепличные 450 г` не создаёт прежний безопасный false
negative.

## Неизменённые границы

- максимум два provider request для bare `огурцы`;
- один request для неподдержанного запроса;
- retries `0`;
- CAPTCHA, challenge и 403 останавливают попытку;
- search остаётся единственным владельцем цены и availability;
- category absence не является negative evidence;
- точный `offerId + sku + normalized name` binding сохраняется;
- processed-title conflict gate сохраняется;
- basket повторно проверяет identity-bound evidence;
- PWA contract остаётся `foodagent-pwa-basket-plan-v1.1`;
- live/network/CDP/AI вызовы для разработки 0.4.2 не выполняются;
- другие families и stores не продвигаются в production allowlist.
