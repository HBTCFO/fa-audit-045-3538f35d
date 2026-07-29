# Codex transport schema and application validation

Этот документ фиксирует историческую transport-границу backend 0.3.6.
В production backend 0.3.7 её заменил ещё более узкий
`codex-semantic-decision-v2`; актуальное описание находится в
[CODEX-MINIMAL-PROVIDER-CONTRACT.md](CODEX-MINIMAL-PROVIDER-CONTRACT.md).

Backend 0.3.6 separates two contracts that previously shared one JSON Schema.

## Transport contract

`CodexCliMatcherProvider` receives
`codex-transport-schema-v1`. It contains only the intentionally supported
Structured Outputs subset:

- `type`;
- `properties`;
- `required`;
- `additionalProperties: false`;
- `items`;
- primitive and container JSON types;
- `enum`;
- narrowly required `anyOf` branches for nullable fields.

The transport schema preserves every output field required by the matcher
contract, including all match, intent, variant group and clarification fields.
It does not encode numeric ranges, string/array bounds, regular expressions or
cross-field conditionals.

`validate_codex_transport_schema()` recursively validates the complete schema
before `provider.call_count` is incremented and before `subprocess.Popen`.
Unsupported or unknown schema keywords produce a typed,
content-free `CodexTransportSchemaError`. No schema, query or candidate data is
included in the error.

## Full application validation

The full internal schemas remain available as deterministic documentation.
The following constraints continue to be enforced after JSON parsing by
`MatcherOutputValidator` and `VariantOutputValidator`:

- exact output keys and required fields;
- finite score/confidence ranges;
- valid classifications and enum values;
- one match per input `offerId`;
- no missing, duplicate, unknown or invented `offerId`;
- exact variant-group coverage;
- valid provider difference codes and bounded text;
- resolved/clarification/no-suitable status consistency;
- intent/variant clarification symmetry;
- unique, non-overlapping clarification options and complete group coverage;
- app-owned provider-text sanitization;
- immutable deterministic candidate signals;
- app-owned safety, consent, eligibility and product-selection policies.

Accordingly, removing `allOf`, conditionals, bounds and patterns from the CLI
transport layer does not relax the FoodAgent trust boundary. Model output is
still untrusted until the full application validators accept it.

## Unchanged external boundary

The external plan remains `foodagent-pwa-basket-plan-v1.1`. PWA 0.7.2,
catalog/CDP behavior, retry policy, selection, consent and eligibility logic
are unchanged.

## Synthetic provider verification

The single authorized 0.3.6 real-provider smoke reached that transport boundary
with the CLI default model. The process exited successfully, created a
non-empty output file and produced parseable JSON. This confirms that the
previous pre-generation CLI failure was caused by the old transport schema.

The same response was then rejected by the unchanged application validator,
before `MatcherRun` creation. The safe stage is `application_validation` and
the safe reason is `application_validation_failed`. Raw model output was
deleted, so this release does not infer or patch a narrower validation rule.
The smoke was not repeated and controlled live scenario A remains disabled.
