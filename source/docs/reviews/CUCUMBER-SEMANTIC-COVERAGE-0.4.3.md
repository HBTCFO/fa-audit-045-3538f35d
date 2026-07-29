# Cucumber semantic coverage — 0.4.3

The committed matrix executes 360 full synthetic combinations through the
actual resolver, quantity policy, ranking, basket and PWA, plus 80 generated
coordination names. Direct and reverse order are paired. All inputs are
offline and deterministic.

| Invariant | Production owner | Targeted tests | Matrix/property coverage | Downstream coverage | Status |
|---|---|---|---|---|---|
| INV-01/02 | `classify_provider_family_role`, `effective_candidate_variant_code` | `test_title_fresh_cannot_resolve_non_standalone_family` | five roles × six sources | winner/basket/PWA | PASS |
| INV-03 | `ProviderCategoryMembershipEvidence` | acquisition evidence authority tests | category/both/no-evidence cases | recommendation projection | PASS |
| INV-04 | `candidate_variant_code` | title-fresh regression tests | 80 generated coordination names | winner/basket/PWA | PASS |
| INV-05 | matcher validator and recommendation engine | `test_category_evidence_does_not_upgrade_irrelevant_member` | all roles × irrelevant | primary/substitution/winner | PASS |
| INV-06 | resolver before ranking | one-ruble composite regressions | 180 one-ruble/order cases | winner/basket/PWA | PASS |
| INV-07 | `choose_group`, item engine, basket | composite E2E tests | selected/quantity/primary/fallback/substitution observations | basket/PWA | PASS |
| INV-08 | evidence intersection | absent-search/nonmember tests | missing evidence rows | no negative decision | PASS |
| INV-09 | evidence context validation | conflict/identity/digest tests | 60 coordinated identity-drift rows | no winner/basket/PWA | PASS |
| INV-10 | sorted app groups/ranking keys | reversal regressions | 180 direct/reverse pairs | winner/basket/PWA | PASS |
| INV-11 | semantic gate before price | cheap irrelevant/composite tests | cheap non-standalone cases | winner stability | PASS |
| INV-12/13 | acquisition + evidence model | search/category authority tests | price 1/normal retained from search | result/basket/PWA price | PASS |
| INV-14 | basket critical-meaning check | basket evidence tests | every completed matrix case | basket selected/unresolved | PASS |
| INV-15 | PWA exporter | PWA contract tests | every completed matrix case | PWA item IDs | PASS |
| INV-16 | acquisition support gate | unsupported-query tests | linked targeted suite | request count | PASS |
| INV-17 | acquisition adapter | bare-query acquisition tests | linked targeted suite | two requests, zero retry | PASS |
| INV-18 | client/acquisition errors | 403/challenge/invalid JSON tests | linked targeted suite | no partial basket | PASS |
| INV-19 | evidence identity intersection | nonmember/identity-drift tests | conflict rows | no positive evidence | PASS |
| INV-20 | evidence factory | two observed identity controls | standalone category rows | winner/basket/PWA | PASS |

## Additional passes

1. Changed-code pass: exact 0.4.2 title-derived bypass regression.
2. Cross-path pass: title, category, both, provider proposal, no evidence
   and coordinated identity conflict.
3. Downstream/mutation pass: matcher classes, 1 ₽ price, order reversal,
   selection, quantity input, primary/fallback/substitution, basket and PWA.
4. Additional adversarial pass A: explicit standalone/composite/ingredient/
   processed/unknown corpus.
5. Additional adversarial pass B: deterministic 80-name connector and
   Unicode-separator generator.

The bounded passes found no remaining reproducible Blocker/High/Medium after
the fixes documented in the handoff. This is not a claim that defects cannot
exist outside the bounded matrix.

