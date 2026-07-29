# Cucumber semantic boundary map — 0.4.3

## Scope and decision ownership

This map covers the current bounded integration:

```text
Kuper → magnit_express → store 6659 → query family «огурцы»
```

Search owns catalog and economic facts. App-owned deterministic code owns
family role, critical variant meaning, semantic admission, arithmetic and
downstream export. Provider output may classify candidates and propose a
grouping, but cannot assign a trusted cucumber role or freshness.

| Stage | File and function | Input → output | Decision owner | Fields the stage may change | Downstream consumers | Main tests |
|---|---|---|---|---|---|---|
| User query | `basket_pipeline.FoodAgentBasketPipeline.run` | shopping line → bounded query | user/app | query only | acquisition, matcher | `test_pipeline_*`, `test_job_*` |
| Query normalization | `acquisition.KuperAcquisitionAdapter._supports_category_evidence` | query → supported boolean | app | normalized family gate | request budget | `test_query_matching_*`, `test_unsupported_queries_*` |
| Search retrieval | `client.KuperBrowserCatalogClient.search` | store/query/page → search response | provider transport; app validation | catalog facts only | normalizer, matcher | catalog/client suites |
| Candidate normalization | `normalizer.normalize_product` | search product → `NormalizedCatalogOffer` | app | quantity, URL, economic projection | matcher, recommendation | normalizer and trust-boundary suites |
| Matcher classification | `matcher_validation.MatcherOutputValidator` | intent/candidates/provider JSON → validated matches | provider proposes; app validates | classification and bounded scores; never role/fresh/economics | resolver, ranking | matcher/provider-free-text suites |
| Authoritative family role | `family_role_policy.classify_provider_family_role` | family/title → standalone/composite/ingredient/processed/unknown | app | product role only | title meaning, category evidence, basket | `test_cucumber_semantic_audit_v043.py` |
| Title-derived meaning | `variant_family_policy.candidate_variant_code` | family/title + role → variant code | app | preservation state; `fresh` only for standalone | grouping, admission, trace | broad matrix and variant-policy suites |
| Provider proposal | `matcher_validation.sanitize_variant_proposal` and `product_variant_resolver._application_groups` | provider grouping → closed machine projection | provider proposes; app rebuilds supported families | cannot assign cucumber role/fresh; cannot own selected offer | resolver | provider-boundary and broad matrix suites |
| Category membership evidence | `provider_category_evidence.build_live_provider_category_membership_evidence` | current search identities + category identities → positive evidence | app over provider facts | `preservationState=fresh` only | resolver, trace, basket | acquisition adapter and broad matrix suites |
| Evidence context/conflict | `ProviderCategoryMembershipEvidence.validate_catalog_context`, `variant_family_policy.provider_category_claim_conflicts` | evidence + current offers → accept/fail closed | app | no upgrade; can only reject | resolver | identity, digest, conflict, mutation suites |
| Effective meaning | `variant_family_policy.effective_candidate_variant_code` | title code + evidence → effective variant | app | preservation state only | grouping | broad matrix and resolver suites |
| Variant groups | `variant_family_policy.group_members_by_app_policy`, `product_variant_resolver._application_groups` | candidates → deterministic groups | app | group membership by effective variant | selection | resolver and order-invariance suites |
| Semantic eligibility | `variant_family_policy.choose_group` | groups/classification/query/typed choice → selected group or unresolved | app/user typed choice | eligibility and selected offer IDs; no economics | quantity, ranking | resolver, clarification, broad matrix |
| Quantity assumption | `recommendation_policy.derive_quantity_assumption` | selected exact candidates → reference quantity | app | quantity context only | comparability/ranking | quantity, trace, broad matrix |
| Primary ranking | `item_recommendation_engine._primary_sort_key` | eligible candidates → primary winner | app | winner by deterministic economic key | basket | recommendation and one-ruble tests |
| Fallback ranking | `item_recommendation_engine._fallback_primary_sort_key` | selected semantic pool without primary candidate → bounded fallback | app | fallback winner only within selected IDs | basket | quantity fallback and broad matrix |
| Substitutions | `item_recommendation_engine._substitution_sort_key` | allowed selected/difference pool → substitutions | app | substitution offer IDs only | basket | substitution and broad matrix |
| Basket defense | `basket_recommendation_engine._has_trusted_critical_variant_meaning`, `BasketRecommendationEngine.build` | item result → selected/unresolved basket lines | app | may reject winner/substitution; cannot create new offer | PWA | basket trust-boundary and broad matrix |
| PWA export | `pwa_exporter.PwaBasketPlanExporter.export` | validated basket → `foodagent-pwa-basket-plan-v1.1` | app | presentation projection only | local PWA | PWA and broad matrix |

## All current `fresh` assignment/admission paths

1. Title: `candidate_variant_code`.
2. Provider category evidence: `meaning_evidence_for`.
3. Merge: `effective_candidate_variant_code`.
4. Trace-only reconstruction: `TraceMeaningObservation.from_app_policy` and
   provider-category trace validation. Traces do not feed recommendation.

Provider proposal, typed clarification and controlled default do not assign
freshness for this supported family. Clarification may select only an
already app-built group. There is no cucumber controlled-default path.

## All current classification mutation paths

- Provider machine classification enters through
  `MatcherOutputValidator`.
- Deterministic milk-only demotion is unrelated to cucumber.
- Category evidence, role policy, resolver, basket and PWA never upgrade
  classification.

## All current offer admission and economic paths

- Usable group: `_usable_group_ids` and `choose_group`.
- Selected IDs: `VariantResolution.selected_offer_ids`.
- Quantity input: filtered selected IDs plus exact-match check in
  `derive_quantity_assumption`.
- Primary pool: `candidate.primary_eligible` plus selected IDs.
- Fallback: selected IDs plus availability/classification policy.
- Substitutions: `substitution_allowed_ids` plus substitution policy.
- Basket: selected ID, current evaluated candidate, identity and critical
  meaning are rechecked.
- PWA: only `BasketRecommendationResult.selected_lines` are exported.

No category field can set price, availability, quantity, URL or image.

