# Cucumber semantic boundary map — 0.4.4

| Boundary | Trusted input | Decision | Fail-closed result |
|---|---|---|---|
| Query | Original user query and app-owned structured attributes | Required, excluded or ambiguous variant constraints | Clarification or no suitable group |
| Search title | Full accepted normalized title | Base-product role and title-derived processing | Unknown is not eligible for critical cucumber meaning |
| Category evidence | Verified current positive membership plus exact identity | May add only `fresh` processing | Nonmember remains unknown |
| Matcher | Validated classification and bounded semantic scores | Classification remains advisory within app-owned policy | Matcher cannot invent base role |
| Resolver | Typed query constraints, base role, processing and evidence | Selected semantic group and IDs | No cheapest fallback across unresolved groups |
| Quantity/ranking | Only semantic-selected evaluated candidates | Quantity and economic order | Price cannot restore excluded candidates |
| Substitutions | Trusted evaluated candidate and selected group | Authorized optional substitution | Cross-group or mutated projection is dropped |
| Basket | Trusted evaluated candidate bound to recommended projection | Selected basket line | Any selected projection mismatch is rejected |
| PWA | Validated basket plan | Display-only projection | No independent semantic or economic authority |
| Legacy trace v1.1 | Decisions representable without polarity | Offline replay | Polarity-bearing decisions are not serialized |

## Complete identity path

```text
raw accepted title
→ NFKC and boundary normalization
→ normalized length check (maximum 1000)
→ full-title identity hash
→ full-title base-role/processing parser
→ exact current search/category identity intersection
```

There is no semantic or identity truncation. UI display truncation, if any, is
outside this path.

## External activity

```text
network=0
kuper=0
chrome=0
cdp=0
ai=0
```

