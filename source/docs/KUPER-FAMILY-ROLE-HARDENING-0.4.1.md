# Kuper family-role and evidence-authority hardening 0.4.1

## Цель

Версия 0.4.1 закрывает один MEDIUM-дефект backend 0.4.0. Ранее точное
совпадение identity между search и широкой категорией `Овощи` вместе с
любым упоминанием слова `огурцы` могло:

```text
irrelevant
→ exact_match
→ fresh
→ primary ranking
→ basket
→ PWA
```

Так составной товар вроде `Набор овощной для салата с огурцами 500 г`
мог победить по цене как обычные свежие огурцы.

## Разделение доказательств

После hardening разные факты имеют разные источники:

```text
current search/category identity intersection
→ положительное членство в категории

category membership
→ preservationState=fresh

app-owned standalone-family gate
→ товар представляет сами огурцы

validated matcher classification
→ экономическая пригодность кандидата
```

Ни один из этих источников не получает полномочности остальных.

Category evidence:

- не меняет цену, наличие, упаковку, URL или изображение;
- не превращает `irrelevant` в `exact_match`;
- не считает отсутствие товара отрицательным evidence;
- не допускает composite product только из-за слова `огурцы`;
- продолжает требовать `offerId + sku + normalized name`.

## Текущий standalone-role gate

Первый provider-specific cucumber scope намеренно узкий. Название должно
начинаться с формы базового продукта `огурец/огурцы` и не содержать
композитных маркеров:

```text
набор
салат
смесь
соус
закуска
ассорти
```

Это не универсальная товарная онтология и не бытовой default. Gate
ограничивает только текущий cucumber acquisition path. Отсутствие
композитного маркера не доказывает свежесть: её по-прежнему подтверждает
только положительное category membership.

## Постоянные regressions

Отклоняются при exact current identity, category membership и цене `1 ₽`:

```text
Набор овощной для салата с огурцами 500 г
Салат овощной с огурцами 500 г
Смесь овощная с огурцами 500 г
Соус с огурцом
Закуска с огурцами
Огурцы и помидоры, овощной набор 500 г
```

Проверяются обе входные classification:

```text
irrelevant
exact_match
```

Проверяется прямой и обратный порядок candidates. Composite offer не может
попасть в category membership, primary pool, basket или PWA.

Продолжают приниматься:

```text
Огурцы короткоплодные пупырчатые
Огурцы короткоплодные тепличные 450 г
```

Отдельный regression подтверждает, что identity-bound fresh evidence не
повышает самостоятельно классификацию `irrelevant`; в этом случае выбирается
другой независимо пригодный кандидат.

## Неизменённые границы

- максимум два provider request для bare `огурцы`;
- один request для неподдержанных запросов;
- retries `0`;
- CAPTCHA/403/challenge завершают текущую попытку;
- search остаётся единственным владельцем цены и наличия;
- nonmember остаётся `unknown`;
- processed-title conflict detector сохраняется;
- basket повторно проверяет identity-bound evidence;
- PWA contract остаётся `foodagent-pwa-basket-plan-v1.1`;
- новые product families и stores не добавляются;
- live-запросы для разработки 0.4.1 не выполняются.
