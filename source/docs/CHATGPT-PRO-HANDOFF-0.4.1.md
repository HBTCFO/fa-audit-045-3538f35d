# ChatGPT Pro handoff — backend 0.4.1

## Назначение

Передаётся отдельная версия backend 0.4.1 для независимого офлайн-аудита
единственного MEDIUM-дефекта, найденного в 0.4.0:

```text
composite product containing cucumber
+ current search/category identity
+ broad vegetable category
→ must not become exact fresh cucumbers
```

Защищённый baseline 0.4.0 не изменялся. Версия 0.4.1 создана как отдельное
исходное дерево от проверенного review ZIP:

```text
foodagent-local-backend-0.4.0-review.zip
SHA-256:
851283cde4ab2ab2326744592d73db67e664d354bef2c7071455e421827733b1
```

## Что изменено

1. Category membership сохраняет только полномочность
   `preservationState=fresh`.
2. `SingleItemRecommendationEngine` больше не переписывает evidence members
   из `irrelevant` в `exact_match`.
3. Первый cucumber scope получил deterministic app-owned standalone-role
   gate.
4. Название должно представлять сами огурцы, а не набор, салат, смесь, соус,
   закуску или ассорти с огурцами.
5. Точный `offerId + sku + normalized name` binding, positive-only
   membership, processed-title conflicts и basket identity recheck
   сохранены.

## Red-first и regressions

До исправления новые tests воспроизвели:

- пять обязательных composite-названий принимались как cucumber family;
- точная composite identity попадала в category membership;
- варианты `matcher=irrelevant` и `matcher=exact_match` могли продолжить путь
  к semantic ranking;
- прямой и обратный порядок candidates не устранял дефект.

Постоянный набор проверяет:

```text
Набор овощной для салата с огурцами 500 г
Салат овощной с огурцами 500 г
Смесь овощная с огурцами 500 г
Соус с огурцом
Закуска с огурцами
Огурцы и помидоры, овощной набор 500 г
```

Composite с ценой `1 ₽` не может попасть в membership, primary pool, basket
или PWA. Отдельно проверено, что валидное fresh evidence не повышает
классификацию `irrelevant`.

Реальные текущие identities продолжают работать:

```text
1000143746 / 15177219
Огурцы короткоплодные пупырчатые

1000227406 / 15169413
Огурцы короткоплодные тепличные 450 г
```

## Неизменённые границы

- search является единственным владельцем цены и availability;
- category response не поставляет экономические поля;
- absence/nonmember не является negative evidence;
- provider `no_suitable_group` не veto-ит независимо пригодных кандидатов;
- unsupported query использует один request;
- bare `огурцы` использует не более двух requests;
- retries `0`;
- CAPTCHA/403/challenge завершают текущую попытку;
- PWA contract остаётся v1.1;
- новые families/stores и checkout не добавлялись.

## Проверки Codex

```text
red-first focused:
9 expected failures before runtime fix

focused adapter + review tooling:
41 passed

full offline suite:
1682 passed
2 skipped
0 failed

fresh extracted review ZIP:
1676 passed
8 skipped
0 failed
(6 additional skips: protected sibling 0.4.0 ZIP is workspace-only)

compileall:
PASS, external pycache only

AST:
123 Python files PASS

JSON parse:
46 files PASS

pip check:
PASS

project runtime/cache files:
0

Kuper/network/Chrome/CDP/AI calls:
0
```

## Запреты аудита

Провести проверку полностью офлайн:

- не обращаться к Куперу или иной сети;
- не подключаться к Chrome/CDP;
- не запускать AI/provider;
- не выполнять новый live acceptance;
- не менять исходники.

## Основные вопросы

1. Действительно ли category evidence больше не меняет classification?
2. Исключается ли composite как при `irrelevant`, так и при `exact_match`?
3. Может ли цена `1 ₽` восстановить исключённый role?
4. Сохраняются ли реальные два cucumber offer?
5. Сохраняются ли identity, conflict, retry и PWA boundaries?
6. Не расширился ли scope за пределы текущего cucumber/Kuper/store 6659?

## Критерий остановки

При отсутствии воспроизводимых Blocker/High/Medium:

```text
0.4.1 ACCEPTED — CUCUMBER FAMILY ROLE AND CATEGORY EVIDENCE AUTHORITY HARDENED
NEXT: GENERALIZE PROVIDER SEMANTIC ACQUISITION
NO 0.4.2 FOR LOW/COSMETIC/MAINTENANCE FINDINGS
```

Успешный аудит не разрешает новые live/external действия и не продвигает
другие product families в production allowlist.
