# Changelog

## v0.2.0

- Replaced the value-level checker with a claim-level evidence engine:
  structured document parsers, typed claims with quantities/units/currency/
  sign/magnitude, dates and periods, entities and table relationships.
- Added immutable, content-addressed source versions, passage provenance,
  lexical retrieval, pre-generation grounding and citation generation.
- Added deterministic verification with explicit outcomes, evidence mapping,
  contradiction and attribution detection, reproducible derived calculations,
  Decimal arithmetic, coverage metrics and configurable CI policy.
- Added optional semantic providers (keyless local baseline and explicit
  opt-in external provider) with advisory judgements and evidence quotes.
- Added machine-readable report schema 2.0 with per-claim assessments and an
  agent-actionable remediation array.
- Added PDF/DOCX/HTML/CSV/JSON support, bounded input handling and path
  confinement; core remains standard-library-only.
- Added public-dataset adapters (SciFact, RAGTruth, FinQA, TRUE), adversarial
  and held-out benchmark sets, mutation tests and a reproduction harness.
- Preserved v0.1 functions in `bundlebound/legacy.py` and the `verifier.py`
  shim. CLI/Action now use the v2 engine; exit 3 means "verification did not
  run".

## v0.1.0

- Initial deterministic, offline checker with source bundles and allowlists.
