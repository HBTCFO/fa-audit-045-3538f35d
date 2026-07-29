# FoodAgent 0.4.5 — broad combined release audit handoff

Please perform a broad, multi-pass, fully offline audit of the complete 0.4.5
review package. Do not stop after the first finding and do not re-report the
already fixed 0.4.4 reproductions without testing the new paths.

## Protected baseline

```text
version: 0.4.4
review ZIP SHA-256:
171ef137fa4bdd32aa8d087a895b57808d8ee39cf5045ccb6f12210e204b3e04
```

Version 0.4.5 was created from the exact source contained in that ZIP. The
baseline directory and ZIP were not modified.

## Producer verification

```text
source collection:
1973 tests

source suite:
1971 passed, 2 platform-specific skipped

dedicated M-01..M-08 suite:
75 passed

additional adversarial pass 1:
83 generated polarity/exclusion cases + focused M-01..M-04 PASS

additional adversarial pass 2:
144 generated role/processing titles
11 display boundaries
focused M-05..M-08 PASS

compileall:
PASS with external PYTHONPYCACHEPREFIX

pip check:
PASS

development and verification external activity:
network=0, kuper=0, chrome=0, cdp=0, ai=0, cart=0, checkout=0
```

Review ZIP integrity, double-build identity and fresh-extraction counts are
reported by the deterministic package builder and should be independently
reproduced rather than trusted from this handoff.

## Release scope

One combined version closes the eight Medium findings from the 0.4.4 broad
audit:

1. compositional negation and exclusion scopes;
2. exact positive processing intents;
3. typed clarification continuation;
4. strict base-product role independent from processing markers;
5. authoritative primary-selection authorization in basket;
6. substitution availability authorization;
7. basket line-to-intent binding;
8. full internal title identity plus bounded PWA display projection.

Implementation details are in
`docs/FOODAGENT-COMBINED-HARDENING-0.4.5.md`.

## Required audit passes

Please cover all of the following before reaching a verdict:

### Pass 1 — integrity and reproduction

- verify ZIP CRC, manifest coverage and every payload digest;
- verify the baseline ZIP binding;
- apply forward and reverse patches and compare every byte;
- reproduce the complete producer verification from fresh extraction;
- verify deterministic combined artifacts and double-build identity.

### Pass 2 — query and role semantics

- expand normal Russian negation/exclusion forms;
- test multiple exclusions, punctuation and word order;
- distinguish fresh, pickled, salted, lightly salted, fermented, canned,
  barrel and brined intents;
- verify purpose-only wording fails closed;
- add ordinary unknown second products before processing words;
- preserve known legitimate brand/modifier titles;
- verify typed clarification chooses exactly the selected group.

### Pass 3 — primary and fallback authorization

- mutate classification, availability, quantity comparability and eligibility;
- try coordinated mutations of resolution, recommendation and candidates;
- verify direct primary, quantity fallback, typed acceptable fallback and
  generic milk fallback only pass through their declared paths;
- verify full candidate identity, intent constraints and group decision are
  replayed at basket construction.

### Pass 4 — substitution, line and PWA boundaries

- inject unavailable, cross-group and primary-equal substitutions;
- attach an item result to semantically different line text;
- test names at 320, 321, 500, 999 and 1000 characters;
- test NFKC expansion, controls and whitespace;
- prove display truncation cannot change identity or authorization;
- validate every exported plan against PWA v1.1.

### Pass 5 and 6 — additional adversarial review

After the last serious finding, perform at least two additional passes over
changed and adjacent code. Focus on normal user paths and coupled-object
mutations, not only synthetic dataclass states that supported code cannot
produce.

## Constraints

The audit must not:

- access Kuper or any external network;
- use Chrome or CDP;
- run a live acquisition job;
- invoke an AI provider from reviewed code;
- perform cart or checkout actions;
- modify the protected 0.4.4 baseline;
- expand provider, store or product-family scope;
- treat acceptance as authorization for new live activity.

## Evidence supplied

- exact M-01..M-08 permanent regressions;
- deterministic combined regression artifact;
- combined boundary matrix and invariant artifact;
- full source and complete historical suite;
- exact 0.4.4 historical artifact digests;
- forward/reverse patches with byte roundtrip verification;
- deterministic review manifest.

## Severity and stop policy

Report all reproducible findings, but request a corrective release only for:

```text
Blocker
High
Medium reachable through a normal supported user path
```

Do not request 0.4.6 only for Low, cosmetic, documentation or
maintenance-only findings, or for artificial in-memory states unreachable
through supported code.

Expected acceptance verdict when the stop criterion is satisfied:

```text
0.4.5 ACCEPTED — COMBINED SEMANTIC AND DOWNSTREAM HARDENING COMPLETE
NEXT: RESUME PRODUCT DEVELOPMENT; KEEP LIVE ACQUISITION POLICY UNCHANGED
```
