# Changelog

## v0.1.0 — unreleased

- Initial release: deterministic, offline checks that agent-generated
  Markdown matches its supplied sources — quotes, numbers, dates,
  percentages and currency, relative and fixture-checked external links,
  table arithmetic, citation presence, and a small JSON-schema subset.
- Source-bundle manifests declaring documents, local sources, URL citations
  (recorded, never fetched), and an auditable allowlist for own pricing,
  derived figures, illustrative examples, and spec values. Allowlisted
  findings are reported with their reasons, never silently dropped.
- GitHub Action with bundle-first inputs; the `sources` input accepts both
  newline-separated and space-separated file lists.
- `bundlebound.py` is the CLI entry point; `verifier.py` remains as a
  compatibility shim.
