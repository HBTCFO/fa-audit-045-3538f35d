# Offline verification — backend 0.3.4

Все проверки выполнены локально без сетевых запросов, Купера, CDP, Chrome,
live-job, Codex CLI и настоящего AI/provider. Использовано уже существующее
совместимое окружение Python 3.13 с закреплёнными зависимостями проекта;
пакеты не устанавливались.

## Red-first

Новый adversarial-набор был добавлен до product fix. На исходной логике
0.3.3 результат был: `357 failed, 55 passed`. После ограниченных app-owned
грамматик тот же файл и новые artifact-тесты проходят полностью.

## Подтверждённые команды и результаты

```text
python -m pytest -q
1056 passed; 1 Starlette/httpx deprecation warning from the existing pinned
test stack

python -m pytest --collect-only \
  tests/test_trust_safety_blockers_v034.py \
  tests/test_trust_safety_artifacts_v034.py
415 tests collected

python -m pytest -q \
  tests/test_trust_safety_blockers_v034.py \
  tests/test_trust_safety_artifacts_v034.py
415 passed

PYTHONPYCACHEPREFIX=<temporary directory> python -m compileall -q \
  foodagent_local_backend kuper_browser_catalog tests foodagent_local.py
PASS

AST parse of foodagent_local_backend, kuper_browser_catalog, tests and
foodagent_local.py
84 Python files parsed

python -m pip check
No broken requirements found.

python -m foodagent_local_backend.variant_artifacts --check
all resolver artifacts are reproducible

python -m foodagent_local_backend.trust_safety_artifacts_v033 --check
PASS

python -m foodagent_local_backend.trust_safety_artifacts_v034 --check
PASS
```

Все 30 JSON-файлов в `artifacts/` разобраны стандартным JSON parser.
Повторное построение в памяти и проверка committed bytes подтвердили
воспроизводимость прежних и четырёх новых артефактов.

## Проверенные свойства

- 128 перестановок шестнадцати классов врачебных ограничений останавливаются
  до fake catalog/provider с нулевыми `catalogCallCount`,
  `providerCallCount`, `apiCallCount` и `aiCallCount`;
- семь положительных и обычных контрольных запросов не блокируются;
- 208 Unicode/пунктуационных вариантов полярности СЗМЖ получают ожидаемые
  `forbidden`, `permitted`, `required` или `clarification_required`;
- `forbidden` полностью исключает unsafe offer, `permitted` сохраняет
  безопасный primary и раскрывает consent-substitution, `required` создаёт
  `consentRequiredLines`;
- восемь положительных каталожных классов получают `contains`, три
  отрицательных — `none`, семь похожих регулируемых маркеров — `suspected`;
- конфликт БЗМЖ с подтверждённой фразой растительного жира fail-closed:
  `contains` плюс app-owned warning;
- ГОСТ, EAC, МДЖ, брендовый текст и растительный витаминный комплекс не
  становятся подозрительными маркерами;
- full pipeline выбирает безопасное молоко за 70 ₽ перед unsafe-кандидатом
  за 50 ₽; unsafe-кандидат доступен только как раскрытая замена с material
  difference, warning и `consentRequired=true`;
- единственный unsafe-кандидат не экспортируется как обычный item;
- suspected marker не становится primary или substitution;
- прямой и обратный порядок кандидатов дают побайтово одинаковую
  проекцию PWA-плана;
- provider sentinel и provider `selectedOfferId` не влияют на результат и
  отсутствуют во внешнем плане и артефактах;
- внешний контракт остаётся `foodagent-pwa-basket-plan-v1.1`;
- прежние тесты terminal tombstone, `clientRequestId`, clarification
  lifecycle, closed reason-code boundary и app-owned consent входят в
  прошедший полный набор.

Статический поиск не обнаружил в артефактах provider sentinel, prompt,
сырой AI/provider response, cookies, storage, токены, CDP payload, browser
headers или абсолютные локальные пути.

## Защищённые исходные проекты

Канонические SHA-256 до и после совпали:

| Проект | Файлов | SHA-256 |
|---|---:|---|
| foodagent-assisted-pwa-0.3.0 | 38 | `2abb62bfb256bac99d815d0d6052f1e87a5dfd8a7bbe6bc0eb50753c58f39cfb` |
| foodagent-assisted-pwa-0.4.0 | 68 | `8ba3453704ab1830ea716e727401a8cb23ad6bcd5bed6f593db3045d4a93f88f` |
| foodagent-assisted-pwa-0.5.0 | 48 | `0a54c00cb37646390d9c60ef6cd50991bfa96f1536c3f71008eb91151aa703f4` |
| foodagent-assisted-pwa-0.5.1 | 51 | `7702b080b0104319fe7997ce40876f2a356ceee53ecbbf724b833a058db4f6c9` |
| foodagent-assisted-pwa-0.6.0 | 61 | `94b75d40265fffe64e544cd8631379912e2ab974c6e54cb555383da3510477f7` |
| foodagent-assisted-pwa-0.6.1 | 61 | `f15fb6853c4cd76ef869527a7b28e93eb34a8432bb36d6091575083038e11ac8` |
| foodagent-assisted-pwa-0.7.0 | 65 | `a541fd1270aed4b242f5b1b6ab3175161ca753e764e532b6fe8922c183172838` |
| foodagent-assisted-pwa-0.7.1 | 71 | `e4acbd4eaeae3afa67f8ea4b182304c62fe7bf38e1ceaa8fcee3b3ddebc09c8b` |
| foodagent-assisted-pwa-0.7.2 | 74 | `8db40c6b06a1f865526ccef57f9cf2327d5ef16292fae83e6fb5b29f1d3919a9` |
| foodagent-kuper-api-probe-0.1.0 | 72 | `99a69a96824a73d8c1d6f4d7baafe107e06805798012a319236eb805f614bc8a` |
| foodagent-local-backend-0.1.0 | 48 | `7ac8dd4b19bc2668c9979fa1346ca8bf01188517f3456d1a677067ef5da7c415` |
| foodagent-local-backend-0.1.1 | 50 | `479347274f1ba97f23fd1633b0d0524b60c35d84932c66a6ad80b6acac1ab0d9` |
| foodagent-local-backend-0.1.2 | 60 | `96a1d1c591779acad624cf7b25d94562830a0224c05aa100a665237dbda95c17` |
| foodagent-local-backend-0.2.0 | 73 | `ba1a406e8cc7517a51653c75ac468e2c4be9ac8acc2bf74647fc4f1a267dcd9d` |
| foodagent-local-backend-0.2.1 | 81 | `d5c4c18eff2c0da2afbc95e8bc280f7852427baba93b8662ecf2f609ba02049b` |
| foodagent-local-backend-0.2.2 | 88 | `5a90c77f81712788fddab643f1f298bac7ff21bb1998459295046a784aea8864` |
| foodagent-local-backend-0.2.3 | 94 | `1e974936004aa58db2561a419cd192683ef6374cd57a263c1a6bbe7fb1696538` |
| foodagent-local-backend-0.3.0 | 102 | `69a75379351f7c48856459f96b7f3318d4a2fad51aa8ce0ba0af67d175ab65bd` |
| foodagent-local-backend-0.3.1 | 108 | `9776c3ab264522d83d30db87cf4004ec514640bf3d0c139811e357496d377bb7` |
| foodagent-local-backend-0.3.2 | 114 | `241f91879dfd3ec8b50cfdc48c8d92b60dc4c733b80b6a19ce7c312e24147100` |
| foodagent-local-backend-0.3.3 | 121 | `51e366c6181c65999491a2e24a99643bbd278dbdd47615679a451e74ff1558fb` |

Controlled live-test не запускался.
