# FoodAgent backend 0.4.4 — cucumber semantic hardening

## Outcome

Version 0.4.4 is one combined offline hardening release over the immutable
0.4.3 review ZIP:

```text
0ce66113bf98ef93de22382d781497b2886c702ff016c03352374a1ede515a05
```

It addresses the complete M-01..M-06 set from the broad independent 0.4.3
audit. No live Kuper, browser, CDP, network or AI action is part of this
release.

## Typed cucumber meaning

The application now keeps two independent dimensions:

```text
CucumberBaseProductRole
  standalone_cucumber
  composite
  ingredient_mention
  unrelated
  unknown

CucumberProcessingState
  fresh
  pickled
  salted
  other_processed
  unknown
```

A processing word does not prove that the offer is a cucumber product.
`Соус с маринованными огурцами` therefore remains an ingredient mention, and
`Помидоры маринованные` remains unrelated. Conversely, `Огурцы маринованные`
is a standalone cucumber with a pickled processing state.

Provider category membership may only add the positive processing fact
`preservationState=fresh` after the app-owned base-product role and exact
full-title identity checks succeed. It cannot assign the product family,
matcher classification, availability, price or ranking eligibility.

## Query polarity

Variant intent is represented by `VariantIntentConstraints`:

```text
required_variant_codes
excluded_variant_codes
ambiguous_variant_codes
status
```

Negated variants are removed from semantic eligibility. Multiple incompatible
positive alternatives require clarification. Raw keyword presence is not
positive permission. The old v1.1 semantic trace has no polarity fields, so
0.4.4 fails closed instead of serializing a polarity-bearing decision that
legacy replay could reinterpret as a bare query.

## Full-title identity

Semantic parsing and provider identity hashing use the complete accepted
normalized title. Display truncation is not an identity operation.

The shared accepted-title limit is 1000 normalized characters. Titles at 999
and 1000 characters are accepted; 1001 and NFKC expansions above the limit are
rejected rather than silently truncated.

## Downstream binding

Before basket construction, every downstream-selected `RecommendedItem` field
is compared to its trusted `EvaluatedCandidate`. Coordinated mutations of
price, discounts, SKU, classification, availability, quantity, normalized
unit price, URL, image, store or retailer are rejected.

Every optional substitution is rebuilt conceptually from:

- its trusted evaluated candidate;
- the trusted selected candidate;
- the trusted quantity assumption;
- the selected app-owned semantic group.

Cross-group substitutions and mutated economic/display/consent projections
are dropped. Price cannot authorize a semantic conflict.

## Preserved acquisition invariants

- category membership is positive-only;
- nonmember does not mean negative evidence;
- current search/category identity intersection is exact;
- search owns price, availability, quantity, URL and image;
- category responses do not own economics;
- evidence does not change matcher classification;
- 403/challenge has no retry;
- unsupported queries use one search request;
- cucumber acquisition uses at most two requests;
- PWA plan remains v1.1;
- scope remains Kuper / magnit_express / store 6659 / cucumber.

## Verification

Permanent regressions are in
`tests/test_combined_cucumber_hardening_v044.py`. The review package also
contains:

- exact M-01..M-06 regression artifact;
- expanded matrix and machine invariants;
- full source and test suite;
- forward and reverse patches;
- protected baseline binding;
- deterministic manifest;
- fresh-extraction results and double-build evidence in the handoff.

