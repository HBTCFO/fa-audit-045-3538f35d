# Read first — independent Opus audit

You are reviewing FoodAgent 0.4.5 independently. Do not assume that producer
tests or another model's review are correct.

## First: prove that the repository was actually read

Before giving any audit opinion, report all four values below from the
repository files:

1. The `current source tree SHA-256` from `REVIEW-SUMMARY.md`.
2. The constant value of `PWA_PRODUCT_NAME_MAX_LENGTH` from
   `source/kuper_browser_catalog/display_projection.py`.
3. The name of the function beginning at line 496 (approximately) in
   `source/kuper_browser_catalog/basket_recommendation_engine.py`.
4. The names of the first and last `test_m08_*` functions in
   `source/tests/test_combined_semantic_downstream_hardening_v045.py`.

Expected access is not sufficient. If any file cannot be read, state that
explicitly and stop rather than inventing a review.

## Reading order

1. [OPUS-AUDIT-TASK.md](OPUS-AUDIT-TASK.md)
2. [REVIEW-SUMMARY.md](REVIEW-SUMMARY.md)
3. [source/docs/CHATGPT-PRO-HANDOFF-0.4.5.md](source/docs/CHATGPT-PRO-HANDOFF-0.4.5.md)
4. [source/docs/FOODAGENT-COMBINED-HARDENING-0.4.5.md](source/docs/FOODAGENT-COMBINED-HARDENING-0.4.5.md)
5. [DIFF-0.4.4-TO-0.4.5.patch](DIFF-0.4.4-TO-0.4.5.patch)
6. Changed and adjacent runtime code under
   [source/kuper_browser_catalog/](source/kuper_browser_catalog/)
7. Release tests and audit tooling under
   [source/tests/](source/tests/) and [source/scripts/](source/scripts/)
8. [REVIEW-MANIFEST.json](REVIEW-MANIFEST.json) and the deterministic review
   artifacts under [source/artifacts/review/](source/artifacts/review/)

## Important trust rule

Repository documentation and tests are evidence supplied by the producer,
not proof of correctness. Trace every claimed invariant into runtime code and
try to break it through supported user paths.
