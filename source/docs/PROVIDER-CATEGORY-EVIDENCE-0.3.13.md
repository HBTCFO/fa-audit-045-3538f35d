# Provider category evidence hardening 0.3.13

## Причина релиза

В принятой версии 0.3.12 положительное membership evidence было связано с
`offerId`, текущим provider/store/query и простым title-conflict check.
Офлайн-аудит воспроизвёл контрпример:

```text
offerId:
1000143746

current title:
Огурцы малосольные 500 г

0.3.12 result:
unknown + category membership → fresh → eligible → winner
```

Причина: `малосольные` не входило в прежнюю положительную title grammar, а
сам `offerId` считался достаточной связью с наблюдением.

## Исправление

### Conflict-only detector

Перед применением claim `preservationState=fresh` backend отклоняет явные
признаки обработки. В текущий закрытый набор входят:

- `маринованн*`;
- `солен*` и `солён*`;
- `малосол*`;
- `слабосол*`;
- `рассол*`;
- `квашен*`;
- `консерв*`;
- `бочков*`;
- `засол*`;
- `солень*` и `солени*`.

Это только отрицательная проверка конфликта. Отсутствие маркера не назначает
товару `fresh`, `salted` или `pickled`.

### Offer identity binding

Новый артефакт
`artifacts/provider-category-member-identities-v1.json` связывает каждый
подтверждённый member с SHA-256 канонической проекции:

```json
{
  "name": "<NFKC + whitespace normalization + casefold>",
  "offerId": "<offer id>",
  "sku": "<provider sku>"
}
```

Артефакт имеет закреплённый SHA-256:

```text
d2beb796eb8ec2755a370f04cfed19ec1ce54c07a2f2615f18086ad406d34afa
```

Он также содержит:

```text
membership artifact SHA-256:
c7d72a5d707d79765c80e0fe9cc0ebbf9e467373287102e49a912cdb18740843

catalog capture SHA-256:
e72ed5bf2e6ad9829729b148d98df255db2912fb1c617c00cc7f4c5766caf6ba
```

Raw capture, цены и значения посторонних полей в проект не включены.

Текущий candidate получает evidence только при одновременном совпадении:

```text
offerId + provider + retailer + store + query
+ sku + normalized name
```

Явный processing marker даёт
`provider_category_evidence_conflict`. Любое другое identity-расхождение
даёт `provider_category_identity_mismatch`. Обе ошибки возникают до resolver
и экономического ranking.

## Replay

Price-free trace обновлён до
`foodagent-provider-category-decision-trace-v1.1`. Он содержит:

- digests membership, identity и исходного catalog capture;
- закрытый identity schema version;
- member identity fingerprints;
- SKU и identity fingerprint каждого candidate;
- повторную conflict-only и identity-проверку при replay.

Legacy `foodagent-semantic-decision-trace-v1.1` и внешний PWA plan не менялись.

## Что не изменилось

- nonmember не становится отрицательным evidence;
- цена, наличие, quantity, classification и semantic score не читаются из
  evidence;
- backend не делает дополнительных catalog/CDP/Chrome/AI вызовов;
- evidence ещё не подключён автоматически к live job;
- нет CAPTCHA automation, retry или permanent offer allowlist;
- другие товарные семьи и магазины не добавлены.

## Следующий этап

После независимого review следующий продуктовый шаг — спроектировать
provider-specific acquisition adapter, который получает свежие typed
membership и identity в одном store/query context. Новый hardening-релиз
нужен только при воспроизводимом Blocker/High/Medium, а не ради LOW или
косметических замечаний.
