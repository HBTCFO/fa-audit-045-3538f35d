# Pre-publication verification

Date: 2026-07-29

This report describes the local audit-only snapshot before any public
publication. It is not a substitute for the requested independent review.

## Integrity

- review ZIP size: `768019` bytes
- review ZIP SHA-256:
  `3538f35d53458ddd7b9ee77eb33c7a5bbb0df4493a23b1c0919449cf57096469`
- ZIP members: `243`
- original payloads declared by the manifest: `242`
- all `242` payload sizes and SHA-256 values: `PASS`
- source-tree SHA-256 stated by the release:
  `900c78ad76ce303e62c44d3df8d88aad21ab062018701b81b55f9b221b073fca`

The original manifest-covered payload was not edited. Repository-root
navigation and publication files were added separately.

## Publication safety scan

- symlinks or special filesystem objects: `0`
- embedded ZIP, database, HAR, packet capture, log, key or certificate files:
  `0`
- Git history from the working project: excluded
- raw provider request/response, cookies, headers and browser state: excluded
- high-confidence OpenAI, Anthropic, GitHub, AWS, Slack, Google, bearer-token
  and private-key patterns: no matches
- local user paths or iCloud paths: no values found
- personal email addresses: no values found
- file MIME inventory: `123` Python source, `71` plain text, `53` JSON and
  `2` unified diff files

Email-like strings found by the broad scanner are synthetic test fixtures
under `example.invalid` or `example.com`, plus Python decorator syntax. They
are retained because they are part of the reviewed tests.

Provider URLs and product evidence are intentionally retained because they
are necessary to review the acquisition and semantic boundaries. The snapshot
contains no authentication material.

## Offline verification

- Python: `3.13.11`
- collected tests: `1973`
- complete extracted-snapshot run: `1963 passed, 10 skipped`
- dedicated 0.4.5 M01-M08 suite: `75 passed`
- current combined 0.4.5 artifact checker: `PASS`
- Python compileall with an external cache directory: `PASS`
- `pip check`: `PASS`

The ten skips are expected for this standalone audit snapshot:

- eight workspace-only tests require a protected sibling 0.4.3 review ZIP;
- two legacy 0.3.11 metadata tests self-skip outside their immutable release
  context.

## Observation for independent classification

The current release checker reports:

```text
combined_release=0.4.5 tests=75 status=PASS
```

The legacy command:

```text
python3 scripts/cucumber_semantic_hardening_audit.py --check
```

reports mismatches for:

```text
artifacts/review/cucumber-semantic-hardening-regressions-v1.json
artifacts/review/cucumber-semantic-matrix-v2.json
```

No file was changed as a result. The independent auditor should determine
whether those 0.4.4-era artifacts are intentionally immutable, whether the
legacy checker is no longer an authoritative 0.4.5 command, or whether this
reveals a reproducibility or release defect. This observation is disclosed
instead of being silently ignored.
