# Semantic trace validation hardening 0.3.10

## Release identity

- protected baseline: backend 0.3.9, commit
  `7f95256a255ca3a833678d2ba795490ed9ae8dd7`, tag
  `v0.3.9-semantic-trace`;
- release branch: `fix/semantic-trace-validation-hardening`;
- release tag: `v0.3.10-semantic-trace-hardening`;
- persisted semantic trace schema:
  `foodagent-semantic-decision-trace-v1.1`;
- current deterministic trace artifacts:
  `artifacts/semantic-decision-trace-v1.1.json` and
  `artifacts/semantic-decision-trace-v1.1.schema.json`;
- external plan contract: `foodagent-pwa-basket-plan-v1.1`, unchanged;
- PWA: 0.7.2, unchanged.

Backend 0.3.9 remains the accepted, immutable offline Stage 2A baseline.
Backend 0.3.10 is a narrow audit/replay contract hardening release. It does
not implement ProductMeaningResolver, a household default, a live catalog
inventory or any recommendation-policy change.

The historical v1 artifacts remain present byte-for-byte and are not rewritten
by the 0.3.10 artifact builder:

| Immutable legacy artifact | SHA-256 |
|---|---|
| `artifacts/semantic-decision-trace-v1.json` | `50a32772370d5531467ba7b0e476d99014b8aa5b102d2f2a9a59a6ca29d799c4` |
| `artifacts/semantic-decision-trace-v1.schema.json` | `60b1be07391d80c504ef121cb1e1898d7c307f95977302a5ffc902fbea35f1a1` |

They are archival evidence for the protected 0.3.9 baseline, not alternate
inputs to 0.3.10 replay. There is no implicit migration, compatibility alias or
reinterpretation of a v1 document as v1.1.

## Confirmed 0.3.9 gaps

Independent review and red-first mutation tests confirmed that:

1. JSON Schema `pattern` values were not anchored although runtime used
   `fullmatch`; several string lengths, numeric ranges and enums were also
   weaker in the schema.
2. Replay could accept a substitution ranking pool without an app-owned
   primary winner.
3. A fully populated persisted trace could be relabelled as an intermediate
   or failed completion stage.
4. `computedUnitPriceRub` did not have to agree with package price and
   normalized quantity, even though winner ranking recomputed the correct
   exact price.
5. policy version fields were descriptive and unknown values were interpreted
   by current code.
6. `catalogFetchedAt` was a bounded string rather than a canonical,
   offset-aware RFC 3339 timestamp, and the builder did not prove one catalog
   observation context across candidates.
7. trace/discovery string boundaries did not uniformly reject Unicode control
   and format characters.
8. substring-only sensitive-name checks could reject safe names such as
   `authenticity` and the explicitly hypothesized
   `attributes.storage_type`.
9. a persisted ranking entry did not retain the app-owned quantity assumption
   needed to reconstruct whether its `comparableRank` was justified.
10. allowlisted reason codes alone could be mistaken for proof of a typed
    variant answer or material-milk authorization. The trace did not retain
    the bounded app-owned decision inputs needed to recompute those outcomes.

None of these gaps allowed trace data to influence recommendation. Runtime
trace validation remained authoritative, and production trace persistence was
disabled. The gaps nevertheless made the offline audit contract weaker or
less useful than intended.

## Hardened contract

### Schema/runtime parity

Identifiers, codes and SHA-256 fields use full-string patterns. Required
strings are non-empty and bounded according to their runtime models.
Candidate units and quantity statuses use closed enums. Decimal-string
patterns express the supported stable ranges for provider scores, confidence,
prices and quantities.

A shared mutation corpus checks schema-expressible boundaries against both
validators. Cross-field relationships remain runtime-owned and have separate
tests; JSON Schema is not represented as a substitute for application
invariants.

### Schema v1.1 and required replay context

The 0.3.10 persisted schema is exactly
`foodagent-semantic-decision-trace-v1.1`. The minor version changes because
v1.1 adds two required, bounded top-level objects.

`quantityContext` contains:

- `kind`;
- `referenceQuantity` and `referenceUnit`;
- `comparableMinimum`, `comparableMaximum` and `comparableUnit`.

These are bounded, app-owned facts copied from the already completed
recommendation. Replay uses them to recompute whether each ranked candidate
was comparable and to verify `comparableRank`; it does not use them to make a
new recommendation.

`decisionContext` contains no free text. It records only the typed app-owned
facts required to verify an already completed semantic decision:

- the bounded milk intent used by the milk policy, including processing,
  special-product flags, fat percentage and effective СЗМЖ state;
- whether that СЗМЖ state came from the query or a typed user action;
- the requested app-owned variant code for cucumber, coffee or fish;
- opaque allowed group IDs and the typed scoped-fish `chooseBest` flag;
- the boolean material-substitution policy switch.

Replay recomputes milk demotion, group priority, selected group and material
authorization from those facts. It does not trust reason prose as evidence.
An unavailable quantity context must contain only null quantity/unit fields.
Because v1 lacks both required contexts, accepting it as v1.1 would silently
weaken verification, so current replay rejects it instead of migrating it.

### Persisted states and ranking

Persisted trace `foodagent-semantic-decision-trace-v1.1` permits only:

- `ranked`;
- `awaiting_clarification`;
- `terminal_unresolved`.

Substitution eligibility and a substitution ranking pool require an existing
primary winner and exactly one corresponding primary winner pool. A no-winner
trace cannot retain an economic pool. Unknown or conflicting critical meaning
therefore cannot be reintroduced through replay ranking.

### Derived price consistency

For an exact or compatible normalized quantity, candidate
`computedUnitPriceRub` must equal:

```text
packagePriceRub / normalizedQuantity
→ Decimal quantize 0.01
→ ROUND_HALF_UP
```

The basis must match the normalized unit. For missing, unknown or conflicting
quantity, computed price and basis must both be absent. Winner ranking still
uses the existing exact app-owned economic key after semantic eligibility.

### Material-milk and typed-decision proof

Trace v1.1 retains `queryHash`, not the original query, but now also retains
the minimal non-prose `decisionContext` described above. A reason code alone
is never treated as proof. Explicit query state `required`, a typed СЗМЖ
answer, allowed group IDs and scoped fish economic choice are therefore
replayable without persisting the query or provider text.

`required` authorizes only a verified `contains` marker, never a `suspected`
marker. `forbidden` and `clarification_required` cannot be overridden by the
material-policy boolean. Generic milk still undergoes the app-owned
exact-to-acceptable demotion before eligibility reconstruction. This changes
only the audit contract; the recommendation engine, consent rules, basket and
PWA output are unchanged.

The builder intentionally fails closed with
`policy_configuration_unsupported` for ranking-policy variations whose
replay inputs are not represented, including custom classification sets,
tolerance, preferred unit, baseline, alternative limit or nondeterministic
tie handling. The existing requested-quantity context and the explicit
material boolean are represented and supported.

### Version dispatch boundary

Replay accepts only schema
`foodagent-semantic-decision-trace-v1.1` and the policy versions implemented by
this source:

- matcher contract `codex-semantic-decision-v2`;
- variant policy `product-variant-resolver-v1.6` or
  `milk-variant-policy-v3`;
- recommendation calculation `single-item-recommendation-v1.8`.

An unsupported value fails closed instead of silently running current rules.
In particular, the immutable `foodagent-semantic-decision-trace-v1` artifact
is not upgraded or replayed by 0.3.10.

### Catalog observation context

Builder inputs may use an offset-aware RFC 3339 timestamp with `Z` or a known
numeric offset. The builder normalizes equivalent instants to UTC. Persisted
`catalogFetchedAt` is stricter: it must use the canonical UTC `...Z`
representation, including canonical fractional seconds when present.

Builder inputs must share one source, store, retailer, query and normalized
timestamp context. Those source values are used only to prove consistency;
store, query and source text are not added to the trace payload.

### String and discovery boundary

User/provider-facing trace strings reject Unicode `Cc` and `Cf` characters.
Structured discovery normalizes and tokenizes safe ASCII field paths, keeps
explicit path-scoped exceptions for `storage_type`, and rejects sensitive
tokens/aliases without substring false positives such as `authenticity`,
`author`, `headerless` or `tokenizer`.

The production trusted semantic allowlist remains empty.

## Trust-boundary impact

This release narrows accepted audit documents; it does not broaden machine
influence. Trace is still a projection created after the decision and is
never an input to resolver, recommendation, basket, job API or PWA export.
The following remain app-owned:

- intent construction and critical-meaning evidence;
- eligibility and selected semantic group;
- price comparison after eligibility;
- differences, warnings and consent;
- unresolved reason codes;
- basket and PWA plan construction.

Runtime prompts and runtime AI/provider responses, provider prose,
`selectedOfferId`, cookies, storage, tokens, headers, CDP data, product URLs,
images, full catalog responses and absolute paths remain outside trace and
review artifacts. Source-controlled prompt templates remain included as
ordinary tracked source; they are not runtime prompt/response captures.
`REVIEW-MANIFEST.md` records size and SHA-256 for every other payload and
excludes only its own recursive digest.
`queryHash` is still an unkeyed correlation digest, not anonymization or proof
of origin. Canonical JSON and deterministic hashes prove reproducibility only;
an actor able to rewrite a trace can also recompute them. They do not provide
authenticity, non-repudiation, ordering, rollback protection or evidence that
an event was not deleted.

Any future production persistence therefore requires a separately reviewed
authenticity and history design, such as keyed HMAC or digital signatures with
key management plus an append-only, tamper-evident sequence. Those controls are
not claimed by v1.1. Production persistence remains disabled.

## Observed red-first evidence

The accepted 0.3.9 source ran `1265 passed, 1 warning in 14.22s` before the
0.3.10 changes. The following are the actual focused pre-fix runs observed
while adding adversarial tests. Runs overlap and were repeated as the boundary
expanded; their counts are evidence of red-first execution, not additive
unique-test totals.

| Focused red run | Observed pre-fix result |
|---|---:|
| Provider/group/source consistency batch | `12 failed, 1 passed` |
| Acceptable-fallback reconstruction | `1 failed` |
| Reason/source allowlists | `19 failed, 1 passed` |
| Comparable-ranking reconstruction | `2 failed` |
| Initial structured-field discovery hardening | `5 failed` |
| Credential-alias discovery boundary | `9 failed, 21 passed` |
| Release-tooling boundary | `31 failed, 37 passed` |
| `assume-unchanged` baseline-bypass regression | `1 failed` |
| Terminal trace hiding a typed acceptable fallback | `1 failed` |
| Clarification without enough semantically usable groups | `1 failed` |
| Forged cross-group substitution | `1 failed` |
| Unknown-family automatic clarification | `1 failed` |
| Fish group mixing distinct forms | `1 failed` |
| Primary demotion/promotion/material-milk batch | `3 failed` |
| Runtime-counter coherence | `3 failed` |
| Explicit required-СЗМЖ typed authorization | `1 failed` |

During the adversarial read-only review, six coherent field-grafting
reproductions were also accepted before `decisionContext` enforcement:
generic milk processing-group substitution, cucumber typed-group
substitution, scoped-fish `chooseBest` removal and a scoped-fish unusable
group, a mixed milk answer combining an effective СЗМЖ action with unrelated
group IDs, and an equal-priority milk winner flip obtained by renaming
app-owned group IDs. These were evidence-producing payload reproductions
rather than a separately counted pytest run. Permanent regression tests now
reject each class by enforcing one typed answer kind and by recomputing both
the selected group and every app-owned group ID from typed inputs.

## Verification procedure

The release is verified offline with:

```bash
python -m pytest -o addopts='' -q
python -m pytest -o addopts='' -q \
  tests/test_semantic_trace_hardening_v0310.py \
  tests/test_semantic_decision_trace_v039.py \
  tests/test_semantic_trace_artifacts_v039.py \
  tests/test_structured_field_discovery_v039.py \
  tests/test_structured_field_discovery_hardening_v0310.py \
  tests/test_semantic_safety_review_tooling.py
python -m compileall -q .
python -m foodagent_local_backend.variant_artifacts --check
python -m foodagent_local_backend.trust_safety_artifacts_v033 --check
python -m foodagent_local_backend.trust_safety_artifacts_v034 --check
python -m foodagent_local_backend.semantic_trace_artifacts --check
python scripts/canonical_tree_hash.py .
python -m pip check
```

The final pre-release worktree run collected and passed `1524` tests with one
third-party Starlette deprecation warning. The documented six-file trace,
discovery and release-tooling matrix passed `366/366`. Compileall, AST parsing,
`pip check` and every legacy/current artifact reproducibility check also
passed. The handoff repeats the full suite and artifact checks from a fresh
extraction of the review ZIP, identifies release tag
`v0.3.10-semantic-trace-hardening`, and records the current v1.1 artifact
digests alongside the immutable v1 digests above. No live request, live
inventory, Kuper, network, CDP, Chrome or real AI/provider call belongs to this
verification.

## Explicit deferrals

- multidimensional ProductMeaningResolver and `DesiredProductSpec`;
- household default `огурцы → свежие`;
- promotion of structured catalog fields into production evidence;
- production trace persistence, signing or append-only storage;
- splitting the large trace module;
- any PWA, catalog, browser/CDP or recommendation behavior change;
- controlled live inventory.

Variant reason codes remain family-global closed codes rather than a complete
per-outcome reconstruction. A contradictory but allowlisted code can therefore
coexist with an otherwise valid trace. Replay never treats reason codes as
proof and they cannot change group selection, eligibility, material
authorization or ranking; exact per-outcome reason reconstruction remains a
documented audit-quality follow-up rather than a runtime trust-boundary issue.
