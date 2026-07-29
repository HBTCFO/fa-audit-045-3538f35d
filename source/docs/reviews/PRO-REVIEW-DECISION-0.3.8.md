# Decision record after independent Pro review

## Accepted conclusions

Backend 0.3.8 is accepted as a safety baseline, not as the final semantic
resolver.

The closed invariant is:

```text
unknown critical meaning
→ no semantic eligibility
→ no economic comparison
→ no winner
```

The independent review agrees that the old Scenario B result did not prove a
fresh-cucumber decision. It proved only that the selected product happened to
win inside an unknown group.

## Accepted workflow changes

1. Freeze 0.3.8 in a local Git repository on `main`.
2. Tag the safety baseline as `v0.3.8-semantic-safety`.
3. Keep historical version directories as immutable references.
4. Begin the next authorized stage in a dedicated feature branch.
5. Produce a self-contained review ZIP after every completed stage.
6. Include both the full cleaned source and a baseline diff in each package.

## Scenario policy

The old `scenario_b_cucumber_clarification` is retired as a success criterion.
It must not be made green by forcing a generic clarification.

Future controlled scenarios should be split into:

- B1: bare cucumber query with positive trusted fresh evidence;
- B2: only unresolved critical evidence;
- B3: only known pickled candidates for a household fresh-default request;
- B4: explicit pickled-cucumber query;
- B5: a cheaper incompatible variant cannot override meaning.

No new live scenario is authorized by this decision record.

## Next engineering stage

The next stage is intentionally split:

### Stage 2A — trace and field discovery

- define a safe `SemanticDecisionTrace`;
- identify a strict allowlist of structured catalog meaning fields;
- add only offline instrumentation first;
- show schema, changed-file list, red tests and stop criteria;
- request separate permission before one read-only live diagnostic.

### Stage 2B — minimal structured meaning resolver

- `DesiredProductSpec`;
- `OfferMeaningProfile`;
- `CandidateCompatibility`;
- controlled household defaults;
- positive evidence provenance;
- hard conflict and unresolved-critical dimensions;
- economic eligibility only after compatibility.

The permanent model must express critical dimensions per request rather than
hard-coding “critical families”. Unknown brand may remain soft while unknown
preservation state, coffee form or another requested critical dimension must
fail closed.

## Explicit deferrals

This review follow-up does not:

- inspect Kuper responses;
- start a live job;
- connect to CDP or Chrome;
- change PWA;
- implement the multidimensional resolver;
- add cucumber-title heuristics;
- create the future feature branch before that stage is authorized.

## Frozen-baseline verification

The final 0.3.8 Git/review-package baseline was checked offline:

- full suite: `1180 passed`, one pre-existing Starlette deprecation warning;
- review-package boundary: `22 passed`;
- Python compile and AST parse: passed;
- `pip check`: no broken requirements;
- network, Kuper, CDP, Chrome, live-job and real-provider calls: `0`.

The review ZIP is built only after these checks and is then tested again from
a fresh extraction.
