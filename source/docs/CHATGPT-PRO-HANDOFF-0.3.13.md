# ChatGPT Pro handoff — backend 0.3.13

## Запрос на аудит

Провести независимый офлайн-аудит узкого исправления MEDIUM-дефекта 0.3.12.
Не выполнять live-запросов, не подключаться к Chrome/CDP и не менять
исходники.

Blocker/High/Medium следует ставить только за воспроизводимый дефект,
затрагивающий semantic correctness, trust boundary, price isolation,
privacy или безопасное продолжение. LOW/cosmetic/maintenance замечания не
должны автоматически требовать 0.3.14.

## Защищённый baseline

```text
backend:
0.3.12

review ZIP SHA-256:
4a9f0a2f471364b0b57f985f7378b753205eba73fc54b8c8dfbf56b24496f940
```

Baseline 0.3.12 не изменён.

## Воспроизведённый дефект

На неизменённой 0.3.12 synthetic current candidate:

```text
offerId = 1000143746
name = Огурцы малосольные 500 г
price = 1
```

получал membership evidence `fresh`, становился primary eligible и
побеждал ranking. Это воспроизведение выполнено офлайн.

## Исправленный scope

- conflict-only markers обработки огурцов расширены без назначения
  положительного смысла;
- member evidence связано с SHA-256 от `offerId + sku + normalized name`;
- membership и identity artifacts принимаются только с закреплёнными
  digest, а не с произвольным caller-supplied recomputed digest;
- conflict и identity mismatch останавливают обработку до resolver/ranking;
- provider-category replay обновлён до v1.1 и повторно проверяет identity;
- добавлены regression, mutation, replay-tampering и packaging tests.

## Артефакты

```text
membership:
artifacts/provider-category-membership-v1.json
SHA-256 c7d72a5d707d79765c80e0fe9cc0ebbf9e467373287102e49a912cdb18740843

identity:
artifacts/provider-category-member-identities-v1.json
SHA-256 d2beb796eb8ec2755a370f04cfed19ec1ce54c07a2f2615f18086ad406d34afa

catalog capture provenance:
SHA-256 e72ed5bf2e6ad9829729b148d98df255db2912fb1c617c00cc7f4c5766caf6ba

trace:
artifacts/provider-category-decision-trace-v1.1.json
```

Raw catalog capture не включён в source tree или review ZIP.

## Обязательные вопросы аудита

1. Может ли member с изменённым SKU или названием всё ещё получить `fresh`?
2. Останавливаются ли `малосольные`, `слабосолёные`, рассол, квашение,
   консервирование, бочковая обработка и засол до ranking?
3. Можно ли подменить membership/identity bytes, передав их пересчитанный
   digest?
4. Воспроизводит ли trace v1.1 те же identity и conflict invariants?
5. Остались ли цена, availability и ranking вне evidence?
6. Воспроизводимы ли ZIP, manifest, baseline binding и fresh extraction?

## Вне scope

- live acquisition adapter;
- новый запрос к Куперу;
- CAPTCHA/challenge handling;
- negative category evidence;
- другие магазины или product families;
- изменение HTTP API, basket или PWA;
- общий NLP-классификатор всех способов обработки.

## Проверки перед упаковкой

```text
source pytest:
1645 passed, 2 skipped

fresh extracted review ZIP:
1639 passed, 8 skipped

additional fresh-extraction skips:
6 review-builder tests требуют sibling protected 0.3.12 ZIP,
который намеренно не вложен в новый архив

AST:
121 Python files PASS

compileall:
PASS

pip check:
No broken requirements found

ZIP:
CRC, manifest coverage, member paths and payload SHA-256 PASS

two independent ZIP builds:
byte-identical

live/network/CDP/Chrome/AI calls:
0
```

Финальные размер, SHA-256 архива и source-tree hash нужно брать из внешней
передачи, `REVIEW-SUMMARY.md` и `BASELINE.txt`: архив не может надёжно
содержать собственный итоговый digest.

Если воспроизводимых Blocker/High/Medium нет, ожидаемое решение:

```text
0.3.13 ACCEPTED — PROVIDER CATEGORY IDENTITY HARDENING
NEXT: DESIGN PROVIDER-SPECIFIC ACQUISITION ADAPTER
NO 0.3.14 FOR LOW/COSMETIC FINDINGS
```
