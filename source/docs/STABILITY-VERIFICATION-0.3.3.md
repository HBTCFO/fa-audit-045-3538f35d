# Offline verification — backend 0.3.3

Все проверки выполнены локально без сетевых запросов, Купера, CDP, Chrome,
live-job, Codex CLI и настоящего AI/provider. Использовано уже существующее
совместимое окружение Python 3.13 с закреплёнными зависимостями проекта;
пакеты не устанавливались.

## Подтверждённые команды и результаты

```text
python -m pytest -q
641 passed; 1 Starlette/httpx deprecation warning from the existing pinned
test stack

python -m pytest --collect-only tests/test_trust_safety_blockers_v033.py
191 tests collected

python -m pytest --collect-only tests/test_trust_safety_artifacts_v033.py
3 tests collected

PYTHONPYCACHEPREFIX=<temporary directory> python -m compileall -q \
  foodagent_local_backend kuper_browser_catalog foodagent_local.py tests scripts
PASS

AST parse of foodagent_local_backend, kuper_browser_catalog, tests, scripts,
and foodagent_local.py
83 Python files parsed

python -m pip check
No broken requirements found.

python -m foodagent_local_backend.variant_artifacts --check
all resolver artifacts are reproducible

python -m foodagent_local_backend.trust_safety_artifacts_v033 --check
PASS
```

Повторное построение в памяти дало побайтово одинаковые 22 resolver-артефакта
и три новых trust/safety-артефакта. Все 26 JSON-файлов в `artifacts/`
успешно разобраны стандартным JSON parser.

## Проверенные свойства

- 72 перестановки Unicode-разделителей для двенадцати врачебных ограничений
  останавливаются до каталога/provider с нулевыми счётчиками;
- семь контрольных обычных и позитивных фраз не блокируются;
- 64 варианта отрицаний СЗМЖ дают `forbidden`;
- проверенные положительные и отрицательные каталожные фразы получают
  `contains` и `none`;
- шесть регулируемых сокращений получают отдельное `suspected`, обычные
  аббревиатуры не блокируются;
- full pipeline выбирает безопасное молоко за 70 ₽ перед товаром за 50 ₽ с
  заменой молочного жира, раскрывает material difference и сохраняет
  `consentRequired=true`;
- явное требование СЗМЖ доходит до `consentRequiredLines`;
- подозрительный маркер не становится primary и не экспортируется как
  безопасная замена;
- прямой и обратный порядок кандидатов дают побайтово одинаковый PWA-план;
- provider free-text sentinel и provider `selectedOfferId` не влияют на
  результат и отсутствуют в плане и новых артефактах;
- внешний контракт остаётся `foodagent-pwa-basket-plan-v1.1`;
- существующие тесты terminal tombstone, activation/submit failure,
  идемпотентного `clientRequestId` и clarification lifecycle проходят в общем
  наборе.

Статический поиск не обнаружил в новых артефактах provider sentinel, prompt,
сырой AI/provider response, cookies, storage, токены, CDP payload,
browser headers или абсолютные локальные пути.

Controlled live-test не запускался.
