# FoodAgent 0.4.4 — broad independent semantic audit handoff

Please perform a broad, multi-pass, fully offline audit of the complete 0.4.4
review package. Do not stop after the first finding.

## Protected baseline

```text
version: 0.4.3
review ZIP SHA-256:
0ce66113bf98ef93de22382d781497b2886c702ff016c03352374a1ede515a05
```

The 0.4.3 baseline and ZIP were not modified. Version 0.4.4 is a separate
source snapshot.

## Producer verification

```text
source suite:
1891 passed, 2 platform-specific skipped

fresh extracted review source:
1885 passed, 8 skipped
(the additional skips are workspace-only protected-baseline packaging tests)

collected tests:
1893

compileall:
PASS with external PYTHONPYCACHEPREFIX

pip check:
PASS

hardening artifacts:
3/3 deterministic generator check PASS

review ZIP:
CRC PASS
manifest coverage 231/231 payloads
232 total members including manifest
forward patch roundtrip PASS
reverse patch roundtrip PASS
two builds byte-identical
runtime/private/raw members 0

development/build external activity:
network=0, kuper=0, chrome=0, cdp=0, ai=0
```

## Required review scope

- verify all exact M-01..M-06 reproductions are closed;
- add new synthetic and generated titles;
- mutate normal and inconsistent in-process objects;
- inspect query polarity, category evidence and title interaction;
- inspect quantity, fallback, substitutions, basket and PWA;
- verify full-title identity limits and Unicode normalization;
- verify legacy trace separation;
- verify the acquisition/request-budget and challenge invariants remain;
- inspect changed code beyond the supplied regressions;
- continue for at least two additional adversarial passes after the last
  serious issue.

## Constraints

The review must not:

- access Kuper or any external network;
- use Chrome or CDP;
- run a live job;
- call an AI provider from the reviewed code;
- modify the protected 0.4.3 baseline;
- treat a successful audit as live authorization;
- expand the provider, store or family allowlist.

## Expected output

Return one consolidated result containing:

- severity-ranked findings with exact reproductions;
- review passes performed;
- tests and commands actually run;
- package integrity checks;
- limitations and Low maintenance notes;
- a machine-readable summary/reproduction artifact;
- one final verdict.

Stop criterion:

```text
if no reproducible Blocker/High/Medium:
0.4.4 ACCEPTED — CUCUMBER SEMANTIC SOURCES AND DOWNSTREAM BINDINGS HARDENED
NEXT: GENERALIZE PROVIDER SEMANTIC ACQUISITION
```

Do not request 0.4.5 only for Low, cosmetic or maintenance work.
