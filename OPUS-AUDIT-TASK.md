# FoodAgent 0.4.5 — broad independent Opus audit

Perform one broad, multi-pass, fully offline review of the complete repository.
Do not stop after the first finding. Do not merely summarize documentation or
repeat the fixed 0.4.4 reproductions.

## Objective

Determine whether 0.4.5 closes all eight Medium findings from the 0.4.4 broad
audit without introducing a reachable Blocker, High or Medium regression:

1. compositional negation and exclusion scopes;
2. exact positive processing intents;
3. typed clarification continuation;
4. strict base-product role independent of processing markers;
5. authoritative primary-selection authorization at basket construction;
6. substitution availability authorization;
7. basket line-to-intent binding;
8. full internal identity with a bounded PWA display projection.

## Required passes

### Pass 1 — integrity and reproduction

- Validate the review manifest and every original payload digest.
- Validate the protected 0.4.4 baseline binding.
- Inspect and reason about both forward and reverse patches.
- Review producer test claims without treating them as proof.
- If your environment can execute code, run only the documented offline test
  commands from a fresh checkout.
- Independently classify the pre-publication observation that the current
  combined 0.4.5 checker passes while the legacy
  `cucumber_semantic_hardening_audit.py --check` reports two historical
  artifact mismatches. Determine whether this is expected immutable evidence,
  a reproducibility/documentation defect, or a reachable release defect.

### Pass 2 — query and role semantics

- Expand ordinary Russian negation, exclusion, punctuation and word order.
- Distinguish fresh, pickled, salted, lightly salted, fermented, canned,
  barrel and brined intents.
- Test multiple exclusions and purpose-only wording.
- Add ordinary unknown second products before processing markers.
- Preserve legitimate brand and modifier titles.
- Verify typed clarification selects exactly one authorized group.

### Pass 3 — primary and fallback authorization

- Mutate classification, availability, comparability and eligibility.
- Try coordinated mutations across resolution, recommendation and candidates.
- Verify direct primary, quantity fallback, typed acceptable fallback and
  generic milk fallback only pass through their declared paths.
- Trace candidate identity, intent constraints and group decisions through
  basket construction.

### Pass 4 — substitution, line and PWA boundaries

- Inject unavailable, cross-group and primary-equal substitutions.
- Attach a valid result to semantically different line text.
- Test display names at 320, 321, 500, 999 and 1000 characters.
- Test NFKC expansion, controls and whitespace.
- Prove display projection cannot alter identity or authorization.
- Validate the PWA v1.1 boundary.

### Passes 5 and 6 — additional adversarial review

After the last serious finding, perform at least two more passes over changed
and adjacent code. Prioritize normal supported user paths and coupled-object
mutations over artificial, unreachable in-memory states.

## Constraints

Do not:

- access Kuper or any external service from reviewed code;
- use Chrome or CDP;
- run live acquisition;
- invoke an AI provider from reviewed code;
- perform cart or checkout actions;
- modify the protected 0.4.4 baseline;
- broaden provider, store or product-family scope;
- treat successful review as authorization for new live activity.

Static web access used by your host to read this public repository is outside
the reviewed program and is permitted only for retrieving repository files.

## Findings

For every reproducible finding provide:

- severity;
- affected supported user path;
- exact files and lines;
- minimal reproduction;
- expected and actual behavior;
- trust-boundary impact;
- whether it crosses the release stop threshold.

Request a corrective 0.4.6 release only for a reproducible Blocker, High or
Medium reachable through a normal supported user path. List Low, cosmetic,
documentation, maintenance-only and unreachable artificial-state findings,
but do not use them alone to block product development.

## Required output

Return:

1. repository-access proof from `READ_FIRST_FOR_OPUS.md`;
2. integrity and coverage assessment;
3. severity-ranked findings;
4. exact reproductions;
5. residual risks and test gaps;
6. explicit classification of the legacy-checker observation;
7. final verdict.

If no stop-level defect is found, use:

```text
0.4.5 ACCEPTED — COMBINED SEMANTIC AND DOWNSTREAM HARDENING COMPLETE
NEXT: RESUME PRODUCT DEVELOPMENT; KEEP LIVE ACQUISITION POLICY UNCHANGED
```
