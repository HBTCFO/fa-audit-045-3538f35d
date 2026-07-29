# Cucumber semantic coverage — 0.4.4

## Exact broad-audit regressions

| Finding | Permanent coverage |
|---|---|
| M-01 processing not bound to cucumber | Unrelated, ingredient and composite processed titles; valid pickled/salted cucumber controls |
| M-02 compound-token smuggling | Exact eight reproductions, generated second-product corpus, punctuation and Unicode boundaries, provider category conflict |
| M-03 polarity and alternatives | Negation, exclusion, `без соли`, conjunction/disjunction and typed structured attributes |
| M-04 title truncation | Full-title mismatch, 999/1000/1001 boundaries and NFKC expansion |
| M-05 basket selected projection | Economic, identity, classification, availability, quantity, URL and image mutations |
| M-06 substitution authorization | Cross-group injection and derived substitution projection mutations |

## Orthogonal dimensions represented

```text
baseProductRole
processingState
queryConstraintPolarity
matcherClassification
semanticSource
evidenceState
identityLengthState
priceState
candidateOrdering
basketProjectionState
substitutionAuthorizationState
```

The matrix artifact records the dimension vocabulary and deterministic cases.
It does not claim a full Cartesian product. Full Cartesian expansion would add
many redundant combinations without improving the bounded audit.

## Multi-pass verification

1. Exact M-01..M-06 reproductions.
2. Changed-code tests for title grammar, typed intent and full identity.
3. Cross-source title/category/query tests.
4. Downstream quantity, fallback, substitution, basket and PWA tests.
5. Coordinated mutation tests.
6. Generated compound, punctuation, control and second-product tests.
7. Full historical suite.
8. Fresh-extraction full suite.
9. Two byte-identical review ZIP builds.

Low or cosmetic maintenance findings are documented but do not alone trigger
another release. Acceptance requires no reproducible Blocker, High or Medium
finding in the bounded broad independent audit.

