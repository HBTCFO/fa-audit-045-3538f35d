# ChatGPT Pro handoff — FoodAgent backend 0.4.3

## Required independent review

Провести широкий multi-pass offline audit всей cucumber/Kuper semantic
boundary. Не останавливаться после первого Blocker/High/Medium. Продолжить
cross-path, downstream и mutation passes и вернуть единый полный список
воспроизводимых findings.

Reviewer не ограничен:

- diff 0.4.2 → 0.4.3;
- известным title-derived regression;
- provider-category adapter;
- новыми или изменёнными файлами;
- первым серьёзным finding.

Разрешено вызывать внутренние Python-компоненты на synthetic/fake data,
создавать дополнительные offline fixtures, выполнять mutation и
coordinated-forgery tests, менять имена/SKU/offer ID/classification/evidence/
цены/порядок и проверять путь до basket/PWA.

Запрещены Kuper/live/network calls, Chrome/CDP, настоящий AI/provider,
изменение переданного source, cart/checkout и любые внешние действия.

## Baseline and repository state

```text
baseline version: 0.4.2
baseline review ZIP SHA-256:
ddf0db780176016caec71aff6adcdc76580823e8ca8dfc1b393e821dc0abe651

baseline commit/tag: NOT AVAILABLE
current branch/commit: NOT AVAILABLE
future annotated tag: NOT CREATED
reason: release directories are source snapshots, not Git worktrees
remote/push performed: no
```

Baseline folder, ZIP, manifest and historical releases were not modified.
The review builder binds the exact protected 0.4.2 ZIP, extracts its source,
computes both tree hashes and produces a complete filesystem diff. Final
tree hashes, ZIP SHA-256 and exact test counts are recorded in
`BASELINE.txt`, `REVIEW-SUMMARY.md` and the final transfer message.

## Global invariant implemented

For a cucumber candidate, any `preservationState=fresh` is admissible only
when the authoritative app-owned role is `standalone`.

```text
fresh + composite/ingredient_mention/processed/unknown
→ semantic admission forbidden
→ no quantity/ranking/fallback/substitution
→ no basket/PWA
```

The neutral policy is
`kuper_browser_catalog/family_role_policy.py`. It is consumed by title
meaning, category evidence/conflict validation and basket defense-in-depth.
Provider proposal, typed clarification and controlled default cannot create
cucumber freshness: clarification selects only an already app-built group;
there is no cucumber default source.

## Findings discovered during 0.4.3 development

### Original MEDIUM from 0.4.2

`composite/unknown + title contains свежие` could take the legacy
title-derived path to `fresh`, ranking, basket and PWA. Red-first E2E cases
included a 1 ₽ price and both candidate orders.

### Transient cross-path regression found before packaging

The first basket hardening attempt rejected every non-standalone cucumber,
including valid explicit pickled/salted products. Existing full-suite tests
turned red. The check was narrowed to the intended claim only:
non-standalone **fresh**. Pickled/salted behavior was restored.

### Safe-recall regression found before packaging

The bounded positive grammar rejected synthetic standalone trace names with
the safe suffix `партия <number>`. This broke a trace collection maximum
test. A bounded `парти*` modifier was added; composite precision remained
covered by generated cases.

All three findings were fixed in 0.4.3 before review packaging. Audit passes
continued after each finding rather than stopping at the first.

## Broad audit material

- Boundary map:
  `docs/reviews/CUCUMBER-SEMANTIC-BOUNDARY-MAP-0.4.3.md`
- Coverage map:
  `docs/reviews/CUCUMBER-SEMANTIC-COVERAGE-0.4.3.md`
- Machine invariants:
  `artifacts/review/cucumber-semantic-invariants-v1.json`
- Deterministic matrix:
  `artifacts/review/cucumber-semantic-matrix-v1.json`
- Generator and actual in-process harness:
  `scripts/cucumber_semantic_audit.py`
- Tests:
  `tests/test_cucumber_semantic_audit_v043.py` and the complete legacy suite

The matrix contains 360 actual engine cases:

```text
5 roles
× 3 matcher classifications
× 6 semantic sources/states
× 2 prices
× 2 candidate orders
```

Every completed case observes effective role/variant, classification,
selected semantic IDs, quantity inputs, primary/fallback/substitution pools,
winner, basket and PWA. Sixty coordinated identity-conflict cases fail
closed. A separate deterministic generator adds 80 connector, punctuation,
concatenation and Unicode-separator cases.

Clarification/default are marked `NOT_APPLICABLE` as meaning sources and are
tested as selection-only paths. Additional category/economic states are
covered by the linked legacy tests: nonmember, missing, identity mismatch,
title conflict, context/digest mismatch, missing unit price, package fallback
and differing quantities.

## Codex verification before packaging

```text
full collection: 1796
full source-tree suite: 1794 passed, 2 skipped
focused broad audit: 44 passed
two additional consecutive adversarial passes: 44/44 PASS each
matrix cases: 360/360 PASS
generated name cases: 80/80 PASS
coordinated identity-conflict fail-closed cases: 60
matrix canonical result SHA-256:
caa530ccd0863916d4e56d190b54f4d160d9bf6fe3a3c16a12e744156c8af560
AST: 126 Python files PASS
JSON parse: 48 files PASS
compileall: PASS with external pycache
pip check: PASS
privacy actual-path/secret scan: PASS
baseline review ZIP binding: PASS
```

The final review builder additionally performs forward and reverse patch
application, manifest coverage, CRC and deterministic ZIP checks. A complete
suite is then rerun from a fresh extraction; its result is reported in the
transfer message because the final source-tree hash is generated outside the
source tree to avoid self-referential metadata.

## Required reviewer checks

1. All sources of fresh obey one standalone-role gate.
2. Composite/ingredient/processed/unknown cannot reach semantic admission
   through a fresh claim.
3. Category evidence cannot change family, role, classification or economics.
4. Title freshness cannot bypass the role gate.
5. Price 1 ₽ cannot restore eligibility.
6. Excluded candidates cannot return through quantity, fallback,
   substitution, basket or PWA.
7. Identity binding and positive-only membership remain intact.
8. Conflicts fail closed.
9. Direct/reverse order is invariant.
10. The two observed real cucumber identities still work.
11. Request/retry/challenge boundaries are unchanged.
12. Scope is still Kuper/magnit_express/store 6659/cucumber only.

Add new synthetic cases not listed by Codex. In particular, attempt
coordinated mutations across current identity, role, title meaning, category
evidence, matcher classification and price.

## External activity counters

During 0.4.3 development, matrix generation, tests and packaging:

```text
catalog calls: 0
network calls: 0
CDP calls: 0
Chrome calls: 0
AI/provider calls: 0
live calls: 0
cart/checkout calls: 0
```

Only existing sanitized evidence and synthetic/fake data were used.

## Acceptance language

Do not claim that no defects exist. The accurate Codex statement is:

> В выполненной bounded offline матрице и дополнительных adversarial passes
> новых воспроизводимых Blocker/High/Medium не обнаружено.

If independent review also finds none:

```text
0.4.3 ACCEPTED — CROSS-PATH CUCUMBER FAMILY ROLE ENFORCED
NEXT: GENERALIZE PROVIDER SEMANTIC ACQUISITION
NO 0.4.4 FOR LOW/COSMETIC/MAINTENANCE FINDINGS
```

If review fails, return the complete set of reproducible findings from all
passes in one report rather than only the first issue.

Successful audit does not authorize live/external actions or promote other
product families.
