# Kuper cross-path family-role enforcement 0.4.3

## Цель

Версия 0.4.3 закрывает один MEDIUM-дефект backend 0.4.2. В 0.4.2
`standalone/composite/unknown` проверялось при выдаче provider category
evidence, но старый title-derived путь независимо считал слово `свежие`
достаточным critical meaning.

Из-за этого кандидат с точным matcher и низкой ценой мог пройти:

```text
composite/unknown role
+ title contains «свежие»
→ variantCode=fresh
→ primary ranking
→ basket
→ PWA
```

## Один authoritative policy

Family-role classifier вынесен в нейтральный
`kuper_browser_catalog.family_role_policy`. Он не импортирует acquisition,
resolver, basket или provider evidence и поэтому может безопасно
использоваться во всех слоях:

```text
provider category evidence
title-derived variant meaning
critical-meaning admission
basket defense-in-depth
```

Главный invariant текущего cucumber scope:

```text
fresh из любого источника
+ familyRole != standalone
→ unresolved
→ primary admission запрещён
→ basket/PWA запрещены
```

## Закрытая head grammar

Допустимы только явные формы head-продукта:

```text
огурец
огурцы
```

Произвольный regex `огурц\w*` удалён. Поэтому
`ОгурцыПомидоры свежие 500 г` получает `unknown`, а не `standalone`.

После head по-прежнему допускаются только ограниченные app-owned
характеристики и фасовка. Явная композиция возвращает `composite`,
упоминание огурца как ингредиента — `ingredient_mention`, обработанный
продукт — `processed`, остальные нераспознанные структуры — `unknown`.

## Источники freshness

### Title-derived

`candidate_variant_code("огурцы", name)` возвращает `fresh` только когда:

```text
title contains fresh marker
AND
familyRole == standalone
```

Иначе возвращается `unknown`.

### Provider category

Category evidence создаётся только для `standalone`. Дополнительная
defense-in-depth проверка считает provider fresh claim конфликтным, если
роль не `standalone`.

### Basket

Basket не принимает ни title-derived fresh, ни identity-bound evidence для
cucumber candidate с любой ролью, кроме `standalone`. При этом корректные
маринованные и солёные title-derived варианты не блокируются этим
fresh-only правилом.

## End-to-end regressions

При `matcher=irrelevant/exact_match`, цене `1 ₽` и прямом/обратном порядке:

```text
Огурцы и помидоры свежие 500 г
Огурцы томаты свежие 500 г
Набор свежих овощей с огурцами 500 г
ОгурцыПомидоры свежие 500 г
```

Для каждого подтверждается:

- category membership отсутствует;
- title-derived critical meaning unresolved;
- primary eligibility отсутствует;
- кандидат не становится winner;
- basket line не выбирает кандидата;
- PWA item не содержит кандидата.

Контрольные положительные сценарии:

```text
Огурцы свежие короткоплодные 500 г
Огурцы короткоплодные пупырчатые + valid category evidence
Огурцы короткоплодные тепличные 450 г + valid category evidence
```

## Неизменённые границы

- category evidence не меняет matcher classification;
- search владеет ценой, availability, упаковкой, URL и изображением;
- category absence не является negative evidence;
- точный `offerId + sku + normalized name` binding сохраняется;
- processed-title conflicts fail-closed;
- один request для unsupported query;
- максимум два provider request для bare `огурцы`;
- retries `0`;
- 403/CAPTCHA/challenge останавливают попытку;
- basket identity recheck сохраняется;
- PWA contract остаётся `foodagent-pwa-basket-plan-v1.1`;
- live/network/Chrome/CDP/AI вызовы не выполнялись;
- другие stores и product families не добавлялись.
