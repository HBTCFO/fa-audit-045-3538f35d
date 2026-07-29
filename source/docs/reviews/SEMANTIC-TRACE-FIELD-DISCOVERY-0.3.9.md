# Semantic trace and field discovery — backend 0.3.9

## Status and scope

Backend 0.3.9 is a behavior-neutral Stage 2A branch from the accepted
`v0.3.8-semantic-safety` baseline. It adds offline observability and safe
schema discovery. It does not change ProductVariantResolver decisions,
eligibility, ranking, consent, basket construction, the job API, or
`foodagent-pwa-basket-plan-v1.1`.

The following are deliberately outside this increment:

- household default `огурцы → свежие`;
- `DesiredProductSpec` and multidimensional `ProductMeaningProfile`;
- production mapping of unobserved Kuper fields;
- controlled field inventory against Kuper;
- changes to catalog, CDP, browser automation, provider prompt, PWA, or price
  ranking;
- live Scenario B.

The known case `огурцы` with only a known pickled group remains a documented
gap. Stage 2A must expose that decision, not silently change it.

## SemanticDecisionTrace boundary

The trace is a strict, immutable, app-owned projection of already completed
offline decisions. It is not an input to recommendation and cannot promote an
offer, select a group, change consent, or alter a PWA plan.

The trace records:

- a fixture identifier and SHA-256 of the query instead of the query text;
- the bounded candidate projection needed for replay;
- the validated machine-only matcher projection;
- the current app-owned flat variant code and whether critical meaning is
  resolved;
- complete group membership, eligibility and typed rejection codes;
- exact numeric ranking keys and the selected winner, if one exists;
- policy versions and bounded call/retry counters.

It does not record:

- prompt or raw AI output;
- provider prose, labels, reasons, questions or `selectedOfferId`;
- cookies, browser storage, tokens, headers or CDP data;
- product URLs, images, source indexes or a full catalog response;
- arbitrary exception messages or absolute paths.

Canonical serialization sorts candidates, matches, groups, identifiers and
ranking entries. Decimal values are encoded as canonical strings; missing
unit price is represented explicitly instead of JSON infinity.

Offline replay validates all candidate/match/group/eligibility bijections,
recomputes app-owned critical meaning from the candidate name, checks ranking
keys against the normalized catalog projection, and rejects contradictory
completion stages or more than one winner pool before reconstructing status,
selected group, ranking stage and winner. It does not import or call catalog,
network, CDP, Chrome, subprocess, or AI components.

`queryHash` is an unkeyed SHA-256 correlation digest. It must not be treated
as anonymization for a short or guessable household query. Consequently,
backend 0.3.9 does not persist production traces in job, plan, runtime or
diagnostic storage. The committed trace is generated only from an explicitly
synthetic query.

## Structured-field discovery boundary

The discovery registry contains only hypotheses:

`category`, `categories`, `category_id`, `category_path`, `facets`,
`attributes`, `tags`, `product_type`, `packaging`, `storage_type`, and
`badges`.

The production trusted-semantic allowlist is empty in 0.3.9.

The offline discovery function accepts at most five local JSON products and
emits only structural metadata:

- field path;
- observed JSON types and counts;
- bounded direct object keys;
- array item types;
- approval status `unreviewed`.

Values and samples are never emitted for unapproved hypotheses. Unknown
top-level keys are omitted and only counted. Sensitive keys, unsupported
types, excessive depth, long strings, wide objects and large arrays are
rejected with typed app-owned codes.

Inputs are materialized once into immutable `MappingProxyType`/tuple snapshots
before projection. Product, object and array limits are enforced against the
items actually iterated, so a custom container cannot bypass limits by lying
through `len()`. Reported schema keys use a strict ASCII boundary; localized,
mixed-script and value-shaped dynamic keys fail closed instead of becoming
output field names. The supported contract is decoded JSON data. Arbitrary
hostile Python objects with side-effecting iterator methods remain outside
that contract.

Observing a field does not approve it. Promotion to production evidence
requires a separate reviewed mapping after an explicitly authorized
controlled inventory.

## Offline artifacts

The committed artifacts are rebuilt only from synthetic fixtures:

- `artifacts/semantic-decision-trace-v1.json`;
- `artifacts/semantic-decision-trace-v1.schema.json`;
- `artifacts/structured-field-discovery-v1.json`.

They are reproducible byte-for-byte and contain no live catalog or provider
payload.

## Verification

Baseline 0.3.8 before Stage 2A:

- canonical tree: 159 files;
- SHA-256:
  `2a1671957dd42ef883ca03a8901d5cc317c0ffdf3778f03f046ec1485f6ed06d`;
- offline tests: 1180 passed;
- one pre-existing Starlette deprecation warning.

Red-first evidence:

- the first Stage 2A tests failed because the trace, replay, discovery and
  artifact modules did not yet exist;
- the adversarial hardening pass produced `8 failed, 23 passed` before replay
  consistency, ranking-key provenance, duplicate-pool and projection fixes;
- the independent package audit found a self-matching forbidden-path fixture;
  splitting the fixture plus an actual-root content-scan regression closed
  that packaging blocker.

Final local verification before release packaging:

- full offline suite: `1265 passed`, one pre-existing Starlette deprecation
  warning;
- provider/transport/trust/resolver focused suite: `865 passed`, one
  pre-existing warning;
- Stage 2A trace/discovery/package focused suite: `107 passed`;
- trace/replay focused suite: `32 passed`;
- review-tooling focused suite: `34 passed`;
- `compileall`: PASS;
- AST parse: PASS for `108` Python files;
- `pip check`: no broken requirements;
- deterministic artifacts: `37` generated payloads match committed bytes;
- JSON parse: PASS for all `39` committed JSON artifacts;
- protected 0.3.8 tree remains `159` files with SHA-256
  `2a1671957dd42ef883ca03a8901d5cc317c0ffdf3778f03f046ec1485f6ed06d`;
- Kuper, network, CDP, Chrome, live-job and real AI/provider calls: `0`.

The review ZIP is built only from a clean tagged commit. Its builder requires
the exact release branch and tag, no Git remote and a clean worktree, then
verifies CRC, safe paths, regular-file types, manifest coverage, archive
comments/extra metadata and every extracted byte. The complete suite is run
again from a fresh extraction before handoff.

## Stop conditions

Work stops before any change that would require:

- a Kuper, browser, CDP, network or real AI call;
- saving prompt, raw provider output, session state or a full catalog;
- changing the external job/PWA contract;
- making trace data influence selection;
- guessing a provider field schema or treating a hypothesis as evidence;
- implementing a household default or the future ProductMeaningResolver.

The next proposed step is a separately authorized, one-request,
read-only structured-field inventory followed by review of an explicit
allowlist. No such request was made in 0.3.9.
