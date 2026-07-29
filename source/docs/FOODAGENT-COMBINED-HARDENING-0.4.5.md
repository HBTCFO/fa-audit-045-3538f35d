# FoodAgent backend 0.4.5 — combined semantic and downstream hardening

## Outcome

Version 0.4.5 is a separate offline release over the exact independently
audited 0.4.4 review ZIP:

```text
171ef137fa4bdd32aa8d087a895b57808d8ee39cf5045ccb6f12210e204b3e04
```

The protected 0.4.4 directory and ZIP were not modified. The release closes
the complete M-01..M-08 package in one version; it does not split related
semantic and downstream fixes into micro-releases.

No Kuper, browser, CDP, network, AI, cart or checkout action is part of
development or verification.

## M-01 — compositional polarity

The app-owned cucumber intent layer now keeps exclusion scopes negative for
normal Russian request forms, including:

- `кроме A и B`;
- `не A и не B`;
- `ни A ни B`;
- `никаких A`;
- `не хочу / не нужно / не предлагать A`;
- `исключить все A`;
- postfix `A нельзя / A не предлагать`;
- `без соли / маринада / рассола`.

An excluded processing variant cannot become a positive requirement through
derived matcher attributes. If a scope cannot be interpreted safely, the
resolver fails closed.

## M-02 — exact processing intent

`CucumberProcessingState` distinguishes:

```text
fresh
pickled
salted
lightly_salted
fermented
canned
barrel
brined
other_processed
unknown
```

Positive requests for one state cannot be satisfied by a cheaper different
state. Purpose wording such as `огурцы для засола` is unresolved: it does not
prove that the user wants already salted cucumbers.

## M-03 — clarification continuation

When the original query contains incompatible positive alternatives, a typed
`UserVariantDecision` is applied before the unresolved original ambiguity can
block the pipeline again. Selecting one offered group therefore continues the
same job and resolves to that group.

## M-04 — independent base-product role

A processing word is not product-family proof. The title grammar no longer
treats every unknown intermediate token as a brand.

Examples such as:

```text
Огурцы редис маринованные
Огурцы кукуруза солёные
Огурцы яблоки маринованные
```

do not become standalone cucumber offers merely because a known processing
marker appears later. Known legitimate brand/modifier constructions remain
supported through a bounded positive grammar.

## M-05 — authoritative primary authorization

The recommendation engine now creates an internal frozen
`PrimarySelectionAuthorization` at the actual selection point. It binds:

- canonical intent digest;
- exact variant constraints;
- allowed groups and typed decision;
- selected group and offer;
- full candidate identity digest;
- classification, availability and quantity comparability;
- eligibility and exclusion reasons;
- the actual selection path.

Selection paths are explicit:

```text
direct_primary
quantity_fallback
typed_acceptable_fallback
generic_milk_fallback
```

Basket construction replays this authorization against trusted evaluated
candidates and the resolver state. Coordinated mutations of recommendation
and projection objects therefore cannot manufacture an unauthorized primary.
Existing quantity and typed fallback behavior remains available only through
its corresponding authorized path.

## M-06 — substitution availability

Substitutions must be semantically authorized, distinct from the selected
primary and available in the trusted candidate set. An unavailable candidate
is never exported merely because a mutable substitution projection names it.

## M-07 — basket line-to-intent binding

The canonicalized `BasketLineInput.original_text` must equal the canonical
intent query used to produce its `ItemRecommendationResult`. A result for
`свежие огурцы` cannot be attached to a line displayed as `маринованные
огурцы`, `не свежие огурцы` or another product.

## M-08 — full identity and bounded display

Internal identity, semantic parsing and authorization continue to use the full
accepted normalized title up to 1000 characters. PWA display uses a separate
deterministic projection:

- Unicode NFKC normalization;
- control characters replaced with spaces;
- whitespace collapsed;
- short safe names preserved;
- long names truncated to at most 320 characters with an ellipsis.

The display value never participates in identity hashing or semantic
authorization. Boundaries 320, 321, 500, 999 and 1000 are covered.

## Preserved invariants

- provider category membership remains positive-only;
- absence from a filtered result remains `not observed`, not negative proof;
- search/category identity intersection remains exact;
- category evidence does not own price, availability or classification;
- request budget and zero-retry behavior are unchanged;
- PWA contract remains `v1.1`;
- provider/store/family scope remains Kuper / `magnit_express` / `6659` /
  cucumber;
- no new runtime dependency was added.

## Evidence separation

The audited 0.4.4 evidence files remain byte-exact. They are checked by their
historical SHA-256 values and are not regenerated through 0.4.5 semantics.

Release 0.4.5 has separate deterministic evidence:

- `combined-hardening-regressions-v045.json`;
- `combined-hardening-boundary-matrix-v045.json`;
- `combined-hardening-invariants-v045.json`.

The dedicated suite contains 75 M-01..M-08 cases and exercises the engine,
basket, substitution and PWA boundaries.

## Stop policy

After a broad independent audit, do not create 0.4.6 for cosmetic,
maintenance-only or artificial mutation findings. A new corrective release is
justified only by a reproducible Blocker, High, or Medium reachable through a
normal user path.
