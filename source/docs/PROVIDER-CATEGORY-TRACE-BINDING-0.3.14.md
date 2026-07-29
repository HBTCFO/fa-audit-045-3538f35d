# Provider-category trace artifact binding 0.3.14

## Причина релиза

Runtime-исправление 0.3.13 работало правильно, но price-free trace v1.1
проверял только собственную внутреннюю согласованность.

Можно было согласованно изменить:

- candidate name, SKU и identity hash;
- `evidenceMemberOfferIds`;
- `evidenceMemberIdentities`;
- groups и selected offer IDs;

оставив исходные корневые membership/identity digests. Старый replay принимал
такой документ и подтверждал semantic pool, отсутствовавший в закреплённых
artifacts.

Trace не потребляется resolver, ranking, basket или PWA, поэтому дефект не
менял реальную рекомендацию. Он нарушал только заявленную replay
completeness.

## Исправление

Следующие операции теперь требуют keyword-only validated evidence:

```python
validate_provider_category_decision_trace(trace, evidence=evidence)
replay_provider_category_decision_trace(trace, evidence=evidence)
canonical_provider_category_trace_bytes(trace, evidence=evidence)
provider_category_trace_sha256(trace, evidence=evidence)
```

`evidence` должен быть `ProviderCategoryMembershipEvidence`, созданным
существующей strict ingestion boundary. До разбора candidates trace
сверяется с evidence по:

- membership artifact SHA-256;
- identity artifact SHA-256;
- catalog capture SHA-256;
- provider, retailer, store, family и observation context;
- semantic claim и category descriptor;
- точному упорядоченному набору member offer IDs;
- точному mapping `offerId → identitySha256`.

Несовпадение даёт:

```text
provider_category_trace_artifact_binding_invalid
```

После binding-проверки сохраняются прежние проверки candidate identity,
conflict-only policy, classification usability, semantic groups и outcome.

## Regressions

Добавлены два точных adversarial-сценария:

1. Согласованная замена названия candidate, candidate identity hash и
   `evidenceMemberIdentities` при неизменном корневом digest.
2. Согласованная замена всего membership на произвольные offer IDs вместе с
   candidates, identities, groups и selected outcome.

Оба сценария отклоняются до replay outcome. Оригинальный committed trace
продолжает replay, остаётся price-free и детерминированно воспроизводится.

## Scope

Не изменены:

- resolver и runtime category evidence;
- recommendation и ranking;
- basket, jobs и HTTP API;
- PWA и внешний plan v1.1;
- membership/identity artifacts и их digests;
- category claim;
- network/CDP/Chrome/AI behavior.

Два LOW-наблюдения аудита 0.3.13 намеренно не превращены в scope этого релиза:

- direct in-process construction typed evidence требует доверенного Python
  caller и не доступно через HTTP/job API;
- TTL относится к будущему live acquisition adapter.

Перед реализацией adapter эти пункты должны войти в его trust model, но они
не требуют отдельного 0.3.15.

## Следующий этап

После независимого принятия 0.3.14 hardening-цикл завершается. Следующий
этап — проектирование provider-specific acquisition adapter. Новый backend
hardening release нужен только при воспроизводимом Blocker/High/Medium,
затрагивающем заявленный текущий scope.
