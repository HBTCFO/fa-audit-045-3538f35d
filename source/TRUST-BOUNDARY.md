# FoodAgent trust boundary

Статус: backend 0.4.4, combined cucumber semantic hardening

## Cross-path family role and evidence authority 0.4.3

Provider category membership имеет только одну семантическую полномочность:
положительно подтвердить `preservationState=fresh` для текущей, точно
совпавшей identity. Оно не доказывает точное соответствие базовому продукту
и не меняет `CandidateClassification`.

Перед выдачей cucumber evidence app-owned role classifier требует
положительно распознанную структуру `standalone`: head-продукт
`огурец/огурцы` и только ограниченные характеристики или фасовка после него.
Явная координация нескольких продуктов классифицируется как `composite`,
упоминание огурца как ингредиента — `ingredient_mention`, обработанный
огуречный продукт — `processed`, а иная нераспознанная структура —
`unknown`. Только `standalone` может получить category evidence. Правило
применяется как при live intersection, так и при повторной проверке evidence
относительно текущего каталога.

Тот же authoritative classifier применяется к title-derived `fresh`,
critical-meaning admission и basket defense. Для cucumber candidate
`fresh + role!=standalone` всегда остаётся unresolved независимо от
источника freshness. Закрытые head-формы — только `огурец` и `огурцы`;
конкатенированные или неизвестные формы fail-closed.

`variantProposal.status=no_suitable_group` не может veto-ить валидное
identity-bound evidence, но каждый кандидат всё равно должен иметь
независимо пригодную классификацию. Цена, category membership и provider
proposal не могут исправить нерелевантную роль товара.

## Dynamic acquisition 0.4.0

`KuperAcquisitionAdapter` является единственной live-границей, которая
соединяет текущий search catalog с текущей category projection. Search
остаётся единственным источником цены и наличия. Category может добавить
только positive-only semantic evidence после точного совпадения
`offerId + sku + normalized name`.

Отсутствие, identity drift и явный processing conflict не превращаются в
negative evidence. Category response не может менять цену, доступность или
экономическое ранжирование. Raw payload, cookies, headers, storage и
служебные provider identifiers не сохраняются.

Production adapter не наследует one-shot gate исследовательских observer
проектов. Повторный пользовательский job разрешён, но CAPTCHA/403/challenge
останавливают текущую попытку без автоматического retry или обхода.

## Provider category evidence and replay 0.3.14

`provider-category-membership-v1` принимается только как точный UTF-8 JSON
без дублирующихся ключей и только при совпадении с закреплённым SHA-256.
Отдельный `provider-category-member-identities-v1` так же привязан к
закреплённому digest исходного наблюдения. Валидатор требует закрытый
наблюдённый
контекст:

- provider `kuper`;
- витрина `magnit_express`, store `6659`;
- app-owned категория `fresh_vegetables`;
- claim `preservationState=fresh`;
- подтверждённая связь request с category permalink;
- только `confirmed_present`;
- `negativeEvidenceAllowed=false`;
- отсутствие tool-initiated catalog requests, retries и сохранённых
  cookies/headers/storage/raw payload.

Evidence связывается только с offer ID, реально присутствующими и в артефакте,
и в текущем нормализованном каталоге, при совпадении SHA-256 от
`offerId + sku + normalized name`. Оно может заменить только
`unknown → fresh`. Явный конфликт title grammar или conflict-only marker
обработки завершает операцию fail-closed до resolver. Проверяются как минимум
маринование, соление, малосольность, слабосолёность, рассол, квашение,
консервирование, бочковая обработка, засол и соленья. Отсутствие таких
маркеров не доказывает свежесть.

Цена, доступность, упаковка, classification и semantic score не входят в
evidence и не могут быть им изменены.

Товар вне membership остаётся `unknown`; отсутствие никогда не используется
как доказательство `not fresh`. Артефакт не включён статически в live job
pipeline: для production потребуется получение свежего evidence в том же
store/query context. До этого 0.3.14 является проверенной offline
integration boundary, а не автоматической live-классификацией.

Evidence-backed решение имеет отдельный price-free replay trace
`foodagent-provider-category-decision-trace-v1.1`. Authoritative validate,
canonical serialization и replay требуют validated evidence и сверяют с ним
artifact digests, provider context, member offer IDs и identity mapping.
Trace не может подтвердить semantic pool только за счёт собственной
внутренней согласованности.

Replay также повторно проверяет candidate identity и conflict-only policy.
Старый
`foodagent-semantic-decision-trace-v1.1` сохраняется без изменения.

## Semantic trace replay completeness 0.3.11

`SemanticDecisionTrace` — только наблюдаемая app-owned проекция уже
завершённого решения. Recommendation, basket, job API и PWA plan не читают
trace и не могут быть изменены его содержимым.

В trace допускаются только:

- очищенная кандидатная проекция;
- проверенные machine-only classification/score/confidence и membership;
- app-owned variant code, eligibility и reason codes;
- точные экономические ключи после semantic gate;
- версии политик и bounded-счётчики.

Запрещены prompt, raw provider output, provider prose, `selectedOfferId`,
cookies, storage, tokens, headers, CDP, полный catalog response, URL,
изображения, source index и абсолютные пути. Исходный запрос в очищенном
trace заменяется SHA-256 и безопасным fixture ID.

Structured-field discovery использует отдельный hypothesis registry.
Production trusted allowlist в 0.3.11 пуст и не меняется от результатов
инвентаризации автоматически. Same-job clarification continuation и внешний
PWA-план `foodagent-pwa-basket-plan-v1.1` остаются без изменений.

`queryHash` в trace — обычный SHA-256 для детерминированной корреляции, а не
анонимизация низкоэнтропийного пользовательского запроса. Поэтому 0.3.11 не
сохраняет production trace в runtime/job/plan data; committed trace строится
только из явно синтетического fixture.

Persisted `foodagent-semantic-decision-trace-v1.1` допускает только фактически
создаваемые терминальные состояния: `ranked`, `awaiting_clarification` и
`terminal_unresolved`. Обязательный `quantityContext` содержит минимальные
app-owned факты для реконструкции сопоставимости ranking key. Обязательный
`decisionContext` содержит только типизированный milk intent, источник
эффективного СЗМЖ-состояния, app-owned variant code, opaque allowed group IDs,
scoped `chooseBest` и material-policy boolean. В нём нет исходного запроса или
provider prose. Replay заново применяет app-owned milk demotion, group priority
и typed-decision binding; allowlisted reason code не является доказательством.
Архивный v1 сохранён побайтово, но текущим replay не переосмысливается.
Substitution ranking pool невозможен без app-owned primary winner. Все
дублируемые вычислимые цены сверяются с ценой упаковки и нормализованным
количеством по зафиксированному Decimal-правилу. Неизвестные версии matcher,
variant и recommendation policy отклоняются вместо интерпретации текущим
кодом.

Trace-builder отклоняет нестандартные ranking-policy параметры, для которых
v1.1 не хранит достаточный replay-контекст. Это fail-closed ограничение
аудита, а не изменение recommendation policy.

В 0.3.11 replay не доверяет сохранённым производным результатам: для
`inferred_typical_pack` и `unavailable` он повторно выводит quantity context
из типизированных кандидатных фактов и effective app-owned classification,
воспроизводит unknown-family state machine, substitution policy, terminal
reason и outcome-specific variant reason codes. Для
`explicit_requested_quantity` bounded typed context остаётся доверенным
входным фактом: `queryHash` не считается доказательством исходного количества.
Все persisted arrays ограничены согласованными runtime/JSON Schema ceilings;
это fail-closed tightening той же схемы
`foodagent-semantic-decision-trace-v1.1`, без миграции полей.

`catalogFetchedAt` является каноническим offset-aware RFC 3339 timestamp.
Кандидаты одной трассы обязаны иметь один source/store/query/timestamp
observation context. Строковые поля trace и discovery не принимают управляющие
и форматирующие Unicode-символы. Эти проверки защищают audit/replay и не
участвуют в выборе товара.

## Цель

AI помогает распознать смысл запроса и предложить группировку кандидатов, но
не является источником каталожных фактов, ограничений или обязательного
согласия. Арифметика, eligibility, consent и экспорт пользовательских фактов
остаются детерминированными.

## Классы данных

### Доверенные исходные факты

- исходные `offerId`, SKU и нормализованный каталог;
- неизменяемые `CandidateSignals`, созданные приложением;
- проверенные доменные маркеры, например БЗМЖ и СЗМЖ;
- детерминированно нормализованное количество и статус его надёжности;
- явные критические ограничения пользователя после строгой проверки;
- арифметика `Decimal`, доступность и безопасные URL на экономической стороне
  pipeline.

Эти данные provider не возвращает заново и не может изменить.

### Недоверенные семантические входы

- каталожное название товара и исходный пользовательский текст;
- legacy provider-поля `ShoppingIntent.productType`, `explicitAttributes`,
  `preferences`, `safetyConstraints` и любой provider-authored вопрос;
- `CandidateMatch.matchedAttributes`;
- `CandidateMatch.materialDifferences`;
- `consumerWarnings`;
- `differingAttributes`;
- `substitutionChanges`;
- `shortReason`;
- provider group labels, descriptions, severity и `consentRequired`;
- provider `selectedOfferId`;
- свободный текст ответа provider.

Свободные строки принимаются только ради совместимости и строгой проверки
старого provider-контракта, после чего отбрасываются. Они не входят в
`RecommendedItem`, `OptionalSubstitution`, basket, PWA-план, job, артефакты
или diagnostics и не влияют на consent, eligibility, `unresolvedLines`,
выбор товара или блокировку строки.

Каталожное название и исходный запрос могут отображаться только в своих
штатных полях. Они не выдаются за проверенное объяснение FoodAgent.

### Детерминированно производные данные

- стабильный `groupId`, вычисленный приложением по версии, product family и
  отсортированному составу группы;
- typed `VariantDifference`;
- `matchedAttributes`, построенные `TrustedAttributeBuilder` только из
  исходного запроса, immutable `CandidateSignals`, проверенных чисел,
  процентов, возраста и количества;
- выбранная смысловая группа;
- fail-closed исключение кандидатов с неразрешённым критическим смыслом до
  любого сравнения цены;
- проверенное consent;
- ranking внутри уже выбранной группы;
- безопасные app-authored warnings для PWA v1.1.

## Типизированное отличие

Внутреннее отличие содержит независимые поля:

- `code`;
- `userDescription`;
- `severity`: `info`, `notable` или `material`;
- `consentRequired`;
- `source`: `verified_domain`, `explicit_user_constraint` или
  `provider_advisory`.

`notable` и `material` не являются синонимами обязательного согласия.
`source=provider_advisory` никогда самостоятельно не создаёт consent.
Пользовательское описание подтверждённого доменного факта формирует
приложение по известному коду, а не копирует из provider.

Примеры:

- ультрапастеризованное вместо пастеризованного:
  `severity=notable`, `consentRequired=false`,
  `source=verified_domain`;
- СЗМЖ: `severity=material`, `consentRequired=true`,
  `source=verified_domain`;
- неподтверждённое provider отличие:
  `source=provider_advisory`, без блокирующего consent.

## Единственные источники обязательного согласия

Consent вычисляется только из:

1. проверенных детерминированных `CandidateSignals`;
2. доверенной предметной политики;
3. явно указанного критического ограничения пользователя.

Отсутствие provider-текста не скрывает СЗМЖ. Произвольная строка
«опасное существенное отличие» не создаёт consent. Точная фраза про
ультрапастеризацию также ничего не включает и не отключает без
подтверждённого молочного семейства и
`processingMethod=ultra_pasteurized`.

## Прохождение отличий через pipeline

1. Production matcher возвращает одним provider-вызовом только
   классификации/оценки и `variantDecision` с назначениями исходных
   `offerId` в смысловые группы.
2. Валидатор проверяет enum, диапазоны, точные биекции и статус, а
   `TrustedIntentBuilder` заново строит intent из исходного запроса.
3. `ProductVariantResolver` присоединяет immutable signals, перестраивает
   поддерживаемые семейства по app-owned policy, вычисляет стабильные группы
   и выбирает группу без provider `selectedOfferId`.
4. Отличие альтернативы вычисляется относительно фактически выбранной
   группы и исходного запроса. Cross-group substitution запрещена, если для
   пары нет app-owned policy.
5. `SingleItemRecommendationEngine` сохраняет их в
   `EvaluatedCandidate`, `RecommendedItem`, `OptionalSubstitution` и
   `ItemRecommendationResult.variantResolution`.
6. `BasketRecommendationEngine` переносит typed differences в выбранные и
   consent-required строки.
7. `PwaBasketPlanExporter` применяет явный compatibility adapter v1.1.

Ни один из этих шагов не должен заменять typed difference необработанной
строкой provider.

## Граница ошибок и обязательного согласия

`unresolvedLines.reason` выбирается только из закрытого app-owned allowlist.
Неизвестный `exception.code`, имя класса и текст исключения заменяются
`line_processing_failed` до plan, job storage, API, diagnostics и очищенных
артефактов.

Каждая строка `consentRequiredLines` должна:

- иметь уникальный `lineId` из исходного запроса;
- дословно совпадать с запросом по `originalText` и `requestedPackages`;
- иметь ровно одну парную unresolved-строку;
- использовать у пары только `material_difference_requires_consent`.

Orphan, duplicate, чужой идентификатор и изменённые поля отклоняются как
plan contract, так и границей сохранения job/plan.

## Совместимость с PWA plan v1.1

Внешний контракт плана не изменяется. PWA 0.7.2 получает уточнение только
через job API, а готовый план по-прежнему валидирует как v1.1.

- verified material difference с `consentRequired=true` экспортируется в
  существующий `materialDifferences`;
- verified/advisory non-blocking difference не превращается в обязательное
  согласие;
- неблокирующий факт временно отображается ограниченным app-authored
  `consumerWarning`;
- несколько отличий обрабатываются независимо;
- raw provider prose не экспортируется.

Полноценный будущий `foodagent-pwa-basket-plan-v1.2` должен передавать
массив typed differences с `code`, `userDescription`, `severity`,
`consentRequired` и `source`. Этот внешний контракт v1.2 в backend 0.3.4 и
PWA 0.7.2 не реализован.

## Выбор группы и направленность отличий

Production-контракт `codex-semantic-decision-v2` вообще не содержит
`selectedOfferId`. Для старых offline fixtures это поле сохраняется только
как совместимое диагностическое поле legacy-схемы. Оно не выбирает группу и
не влияет на eligibility, recommendation, consent, unresolved или порядок.

Для поддерживаемых семейств приложение использует собственные правила:

- общий запрос «огурцы» при свежей и маринованной группах требует уточнения;
- «огурцы маринованные» выбирает маринованную группу, не предупреждает о
  самой точности запроса и не экспортирует свежие как экономическую замену;
- общий «кофе» с несколькими способами приготовления требует уточнения;
- явно молотый кофе выбирает только молотую группу;
- филе, целая рыба, стейк и готовая рыба не заменяют друг друга;
- пастеризованное и ультрапастеризованное молоко могут сравниваться только
  через проверенную молочную policy с конкретным объяснением.

Фраза «Вариант товара относится к другой разновидности» не создаётся.
Provider advisory не превращается даже в общее предупреждение.
Проверенный enum status имеет только консервативное влияние:
`no_suitable_group` терминален, а `clarification_required` не повышается до
`resolved` без app-owned typed answer. `selectedOfferId` не считается
ответом. Unknown-family continuation запрещён. Медицинские ограничения,
полярность СЗМЖ и признаки растительного жира определяются только
ограниченными app-owned грамматиками после безопасной нормализации границ
слов; provider не участвует в этих решениях.

## Job lifecycle boundary

Создание job транзакционно: ошибка `executor.submit` либо самого первого
worker update не оставляет вечный queued/active job, а runtime maps очищаются
в `finally`. Следующий job после такой ошибки разрешён.

Случайный `clientRequestId` не выводится из списка или пользовательских
данных. Сопоставление с каноническими строками сохраняется вместе с job:
точный повтор возвращает тот же `jobId`, конфликт содержимого получает
безопасный `409`. Идемпотентные receipts ответов на уточнение хранят только
непрозрачные job/action/option IDs в ограниченном in-memory LRU.

## Clarification boundary

`ShoppingIntent` и `variantProposal` обязаны симметрично описывать
уточнение:

- true допустим только вместе с `clarification_required`;
- `clarification_required` требует true;
- вопросы совпадают после безопасной нормализации;
- `resolved` и `no_suitable_group` требуют `null`;
- подписи вариантов уникальны без учёта регистра и пробелов;
- каждый обычный вариант соответствует ровно одной смысловой группе;
- обычные варианты без пересечений покрывают все доступные группы;
- пустой вариант допустим только для единственного действия «выбрать
  выгоднее»;
- технические идентификаторы не допускаются в вопросе и подписях;
- невидимые Unicode format characters отклоняются и не могут скрыть
  технический термин или дубликат подписи.

Публично показываются только созданные приложением question/labels и
случайные `actionId`/`optionId`. `groupId`, `offerId` и typed effect варианта
остаются в памяти JobManager. Свободный текст ответа не принимается.

Pipeline синхронно передаёт `InternalClarificationRequest` callback-у.
Waiting context с нормализованными offers и проверенным matcher payload
существует только в памяти активного job. Ответ возобновляет resolver и
ranking локально, поэтому уже обработанная строка не вызывает повторно
catalog/provider. Cancel и expiry передаются как control-flow errors и не
превращаются в unresolved product. После рестарта сохранённый awaiting job
без memory context безопасно получает `clarification_expired`.

Fish form/state question содержит не более четырёх вариантов. Scoped
«не имеет значения» допустим только на втором шаге и только внутри уже
выбранной формы; universal choose отсутствует. Basket/PWA plan v1.1 не
передаёт вопрос, потому что clarification относится к job lifecycle, а не к
готовому плану.

## Codex CLI

`CodexCliMatcherProvider` — developer-only. Live backend требует явный
`FOODAGENT_ALLOW_CODEX_CLI=1`; без флага job безопасно завершается кодом
`ai_provider_not_enabled`. Offline fake providers работают без флага.

Production provider возвращает только `offerId`, classification,
semanticScore/confidence, status и состав групп. Свободный provider text,
`selectedOfferId`, intent, labels, warnings, differences и clarification copy
не входят в transport schema и отклоняются как дополнительные поля.

Read-only sandbox не запрещает чтение локальных файлов, доступных процессу.
Он ограничивает запись, но не гарантирует невозможность чтения и не является
границей конфиденциальности. Codex CLI нельзя считать production-provider:
его можно запускать только в контролируемой локальной среде без доступных
процессу секретов. Production должен использовать изолированный официальный
API provider. Даже при developer-only opt-in provider prose отбрасывается до
PWA и сохраняемых пользовательских данных.

## Минимальная медицинская остановка

FoodAgent не заявляет поддержку аллергий или медицинских ограничений. Явные
слова об аллергии, анафилаксии, непереносимости или целиакии останавливают
автоматическую рекомендацию до browser/catalog/provider вызова с безопасным кодом
`safety_constraint_requires_manual_check`. Обычный запрос «безлактозное
молоко» остаётся запросом разновидности продукта.

Guard также распознаёт ограниченные классы fail-closed формулировок:
медицинский источник плюс запрет, отказ, исключение, удаление из рациона,
воздержание, ограничение либо совет не употреблять. Прямой и обратный
порядок, активная и пассивная форма, Unicode-разделители и обычная
пунктуация дают одинаковое решение. Отдельно сохраняются уже проверенные
формы «мне нельзя … по здоровью», «не могу есть/пить», «плохо переношу»,
«опасная реакция», «аллергия», «анафилаксия», «целиакия» и
«непереносимость». Проверка выполняется до catalog/provider и даёт нулевые
`api_call_count` и `ai_call_count`.

Это не медицинская классификация. Negative controls «безлактозное молоко»,
«печенье без арахиса», «безглютеновый хлеб», «детское молоко с 6 месяцев» и
«не люблю кинзу» остаются обычными товарными запросами.

Отсутствующий `variantProposal` не ослабляет границу. Поддерживаемые семейства
перегруппируются приложением, неизвестные семейства fail-closed. Provider
classification и числовой score остаются ограниченным машинным влиянием
внутри уже выбранной app-owned группы; provider free text, `selectedOfferId`
и порядок каталога не выбирают группу.
