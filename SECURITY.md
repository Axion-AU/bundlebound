# Security policy

## Reporting

Report vulnerabilities privately via GitHub's private vulnerability reporting
button under the repository Security tab. Do not include secrets, credentials
or personal data. Include the version or commit affected.

## Scope and mitigations

- Untrusted documents and sources are bounded: 12 MiB per file by default,
  with line/block/cell limits. Malformed input is a configuration/execution
  error (exit 1), never a silent pass.
- Relative links are confined to the document directory; escaping paths are
  reported and never resolved.
- The derived-expression evaluator permits arithmetic only — no attribute
  access, imports or arbitrary calls.
- Semantic providers are disabled by default. External transmission requires
  explicit `allow_external_transmission=True` and a key; evidence is delimited
  as untrusted data, model instructions inside evidence are ignored by
  contract, payloads are capped and timed out, and judgements without a
  verbatim quote are rejected.
- URL sources are recorded as citations and never fetched by the core engine.
- A clean report is not a security or correctness guarantee for the checked
  document. See `docs/ENGINEERING_REPORT.md` for limitations.
