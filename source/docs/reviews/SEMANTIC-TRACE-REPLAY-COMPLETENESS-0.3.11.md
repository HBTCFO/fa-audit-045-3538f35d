# Semantic trace replay completeness 0.3.11

## Release identity

- Release branch: `fix/semantic-trace-replay-completeness`
- Release tag: `v0.3.11-semantic-trace-replay-completeness`
- Protected baseline: backend 0.3.10, commit
  `fa77da332f473f70f0f8340859a63df2460a2f92`, annotated tag
  `v0.3.10-semantic-trace-hardening`
- Protected baseline tracked tree: 175 regular files, SHA-256
  `9c77e4a2695403b1be8c01bb9a9351aba4787e9d29813e6c78e5119f4a8337d7`
- Persisted trace contract:
  `foodagent-semantic-decision-trace-v1.1`
- External PWA plan remains:
  `foodagent-pwa-basket-plan-v1.1`

This is a behavior-neutral audit/replay release. `SemanticDecisionTrace`
remains a post-decision projection. Resolver, recommendation, economic
ranking, substitutions, basket, job API and PWA do not consume it.

## Baseline and red-first evidence

The untouched 0.3.10 baseline completed:

```text
1524 passed, 1 warning in 39.59s
```

Before production changes, seven focused 0.3.11 tests reproduced the audit
gaps and failed:

1. a coordinated inferred-quantity mutation changed the winner from
   `fresh-1` to `fresh-2`;
2. two usable unknown-family groups were silently changed from clarification
   to a resolved winner;
3. an effective exact match was relabelled as a substitution;
4. a critical terminal reason was relabelled as ordinary no-suitable;
5. a contradictory but globally allowlisted milk reason was accepted;
6. persisted collections had no JSON Schema `maxItems`;
7. an oversized collection reached later bijection checks instead of failing
   at the collection boundary.

The initial focused result was `7 failed`. These failures were recorded before
the corresponding runtime or schema implementation was changed.

An independent post-patch replay review then added four further red-first
regressions. Two showed valid production traces rejected because replay
checked critical meaning before classification usability or treated an absent
proposal as a provider clarification. Two showed non-singleton provider groups
accepting a reason tuple reserved for the observationally ambiguous synthetic
absent-proposal projection. The four tests failed before the narrow correction
and passed afterwards.

## Closed replay invariants

### F-01 — derived quantity context

For `inferred_typical_pack` and `unavailable`, replay now reconstructs the
fixed production policy from persisted typed candidate facts:

- effective app-owned classification;
- selected semantic scope for critical families;
- exact, positive, non-conflicting normalized quantities;
- unit priority `liter`, `kilogram`, `item`;
- current median rule;
- tolerance exactly 25 percent.

The reconstructed context must equal the persisted context. Candidate
comparability, primary eligibility and ranking-pool completeness are then
checked against that reconstructed result. A coordinated quantity-context and
winner mutation therefore fails closed.

For `explicit_requested_quantity`, the bounded typed quantity context remains
a trusted input fact. The unkeyed `queryHash` is deliberately not treated as
proof of the original quantity and the raw query is not persisted.

### F-02 — unknown-family state

Replay now reproduces the current unknown-family application state machine:

- provider `no_suitable_group` stays terminal;
- provider `clarification_required` becomes the existing unknown-family
  fail-closed result;
- provider `resolved` with zero, one or multiple usable groups produces,
  respectively, no-suitable, resolved or clarification;
- typed `allowedGroupIds` applies the same filtering and one-group resolution
  as production;
- non-resolved outcomes cannot carry a selected group, eligibility or winner.

Opaque unknown-family group IDs remain opaque. Status and selection
reconstruction does not require persisting a raw family name.

### F-03 — substitutions

Every substitution ID and every substitution ranking entry must have effective
classification exactly `acceptable_substitute`. App-owned milk demotion is
reapplied before this check, so replay does not trust raw provider
classification. Exact matches cannot be re-labelled as substitutions.

The substitution set remains disjoint from primary IDs, must equal the
substitution ranking pool exactly and is bounded by the supported
`maximumAlternatives=5`.

### F-04 — terminal unresolved reason

One shared app-owned derivation is used by both trace construction and replay:

- winner present -> `null`;
- critical reason present -> `critical_variant_meaning_unresolved`;
- clarification -> `clarification_required`;
- other terminal outcome -> `no_suitable_product`.

An allowlisted but contradictory terminal reason is rejected.

### F-05 — outcome-specific variant reasons

Replay no longer treats the global reason allowlist as proof. It reconstructs
the closed outcome-specific tuple for:

- milk deterministic selection and selected processing;
- explicit variant selected/not found;
- typed user decision;
- single suitable group;
- multiple-meaning clarification;
- provider terminal/clarification override;
- unresolved critical meaning;
- scoped fish choice;
- unknown-family clarification fail-closed.

Schema v1.1 intentionally does not persist whether a proposal was absent.
Only an exact synthetic projection with one singleton group per catalog
candidate is observationally indistinguishable from an absent proposal. The
corresponding app-owned terminal or clarification tuple is accepted only in
that narrow case. Non-singleton provider groups prove that a proposal existed
and require the provider-override tuple; every other outcome uses an exact
tuple.

Replay also mirrors production ordering: classification usability is
established before unresolved critical meaning is derived. A group that is
already unusable by classification therefore retains the ordinary
`no_suitable_semantic_group` outcome rather than being relabelled as a
critical-meaning failure.

### F-06 — bounded collections

Runtime deserialization rejects oversized sequences before nested object
construction. JSON Schema declares matching `maxItems`:

- catalog-dependent collections and generic ranking entries: 24;
- variant/provider groups: 24;
- substitutions and substitution ranking entries: 5;
- ranking pools: 2;
- evidence sources: 1;
- rejection reasons: 4;
- variant reasons: 8.

Both direct typed construction and persisted JSON parsing enforce the runtime
ceilings.

## Schema decision

The schema remains `foodagent-semantic-decision-trace-v1.1`. No required field
was added and no valid scalar representation changed. This release is a
fail-closed invariant and collection-bound tightening. The current generated
artifacts are:

- `semantic-decision-trace-v1.1.json`:
  `2524f45895814c2f76dd688a0d6d437f6f13bb4a1cea7c1a0177675d1693ba3c`
- `semantic-decision-trace-v1.1.schema.json`:
  `7f9e72eb533d3c08df96c378f864f26984b4ed8196e53f7096d93d834c269633`

Historical v1 evidence remains byte-for-byte locked:

- `semantic-decision-trace-v1.json`:
  `50a32772370d5531467ba7b0e476d99014b8aa5b102d2f2a9a59a6ca29d799c4`
- `semantic-decision-trace-v1.schema.json`:
  `60b1be07391d80c504ef121cb1e1898d7c307f95977302a5ffc902fbea35f1a1`

## Files changed

- `kuper_browser_catalog/semantic_trace.py`
- `artifacts/semantic-decision-trace-v1.1.schema.json`
- version markers in `pyproject.toml` and
  `foodagent_local_backend/app.py`
- `README.md`, `TRUST-BOUNDARY.md`, `docs/API.md`
- `docs/reviews/REVIEW-WORKFLOW.md`
- `scripts/build_semantic_safety_review.py`
- semantic replay, collection-bound and release-tooling tests
- this report

No resolver, recommendation engine, basket, PWA exporter, job API or PWA
source file was changed.

## Verification

Source-level release gates completed on the final candidate:

```text
full pytest: 1596 passed in 47.23s
focused replay/hardening/discovery matrix: 303 passed in 0.59s
focused review-tooling suite: 93 passed in 46.19s
compileall: PASS
AST parse: PASS, 113 Python files
pip check: PASS, no broken requirements
artifact --check commands: PASS, 7 modules
all committed JSON parse: PASS, 43 files
protected 0.3.10 tree: PASS, 175 files and locked SHA-256
git diff --check: PASS
```

The tracked report is frozen before the annotated release tag and therefore
does not self-assert a post-tag package result. Release handoff is accepted
only after the immutable tagged source has additionally passed:

- reverse/forward baseline patch application;
- two independent deterministic ZIP builds with byte equality;
- fresh-extraction full pytest and artifact checks;
- CRC, canonical ZIP metadata and member order;
- safe relative paths, regular-file types and absence of symlinks;
- manifest coverage and the size/SHA-256 of every other payload.

The ZIP verifier also rebuilds a canonical archive and requires byte equality.
`GIT-STATE.txt` permits only the exact project-scoped identity
`FoodAgent Local`; commit subjects containing email, URLs or credential-like
content are rejected before packaging.

## Trust boundary and external activity

Production trace persistence remains disabled. The trace contains no raw
query, prompt, raw provider output, provider prose, browser/session data or
catalog response. The review package excludes runtime prompts and runtime
AI/provider responses; source-controlled prompt templates remain included as
ordinary auditable source.

In other words, runtime prompts and runtime AI/provider responses are
forbidden package data, while source-controlled prompt templates remain
included for code review.

Observed external activity during this release:

```text
network requests: 0
Kuper requests: 0
CDP calls: 0
Chrome calls: 0
live jobs: 0
real AI/provider calls: 0
```

## Remaining limitations and next boundary

- `explicit_requested_quantity` is a trusted bounded typed input fact; the
  trace does not prove it from the raw query.
- Schema v1.1 cannot distinguish an absent proposal from an explicit provider
  terminal status when their persisted machine projection is identical.
- Unknown-family group IDs remain opaque; replay validates their partition and
  state transition, not an unavailable raw family label.
- The trace is not signed, append-only or persisted in production.
- Structured-field discovery does not promote fields into the empty
  production trust allowlist.

Live inventory, household defaults and Stage 2B `ProductMeaningResolver`
remain out of scope and require separate owner approval and independent review
of 0.3.11.
