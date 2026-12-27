# Changelog

## Unreleased

- Corrected the hosted result-page caption for quote mismatches (`Closest source
  passage` instead of `Supports this claim`) and removed the `--derive` CLI
  flag from the browser-facing unsupported-number suggested fix.
- Rebuilt the hosted assessment UI to public-product standard: removed
  `/health` from navigation (endpoint kept for monitoring), removed internal
  governance jargon and the amber disclaimer banner, led above the fold with a
  concrete before/after example, and restyled the upload form and result page
  with Axion/Bundlebound visual tokens and responsive layouts. Added
  `PRODUCT.md`, `DESIGN.md` and `docs/DESIGN_ACCEPTANCE.md`. SlopCheck
  design-scan and Impeccable detect both report zero findings; rendered desktop
  (1440x1000) and mobile (390x844) pages have no horizontal overflow.
- Documented the live free hosted assessment at
  https://bundlebound.axionventures.com.au (v0.2.1), linked from README,
  API docs, evaluation docs and the hosted service module.
- Added `benchmark/live_dogfood.py` and
  `benchmark/results/live_dogfood.json`: 54 real-document narrow evaluation
  cases run end-to-end through the live hosted form; 27/27 seeded problems
  detected, 0 false positives on 27 controls, 27/27 controls resolved, 54/54
  results deleted, 0 HTTP errors; mean 0.423 s/request, median 0.399 s, p95
  1.051 s, max 1.396 s (total 22.865 s).

## v0.2.1 (development preview, AX-218)

- Added verdict-level evaluation (`benchmark/evaluate.py`) scoring
  supported/contradicted/conflicted/insufficient separately, with unmapped and
  abstained claims in the denominator, pre-registered thresholds
  (`benchmark/preregistration.json`), selective accuracy/coverage curves,
  calibration, controls (abstain-all/accept-all), and independent SciFact dev
  evaluation (`benchmark/scifact_eval.py`).
- Added author-labelled realistic development and held-out fixtures spanning
  business, policy, prose, numerical, table, quotation, conflict, implied and
  unverifiable claims.
- Rebuilt `LexicalEntailmentProvider` as an evidence-grounded deterministic
  provider: compound number words ("four thousand", "one hundred and twenty"),
  content-token coverage, quantity/date agreement, negation/antonym detection,
  cross-passage conflict detection, verbatim sentence evidence spans, and
  recorded confidence signals. `--semantic lexical-local` with adoption is now
  the single-document CLI default; `--semantic none` disables it and
  `--no-adopt-semantic` keeps it advisory.
- Added deterministic numeric and date contradiction/conflict detection across
  passages (wrong value in relevant evidence; conflicting values across
  sources; conflicting dates).
- Added zero-setup evidence folder ingestion: `--sources-dir DIR` on the CLI
  and `ingest_directory()` / `discover_evidence_files()` in the API.
- Added evidence-backed contextual findings (`bundlebound/context.py`):
  `qualification_omitted`, `selective_quotation`, `scope_mismatch` and
  `unsupported_causal_inference`, configurable severity and independent of the
  factual verdict (#21).
- Added reviewable corrections (`bundlebound/corrections.py`): unified-diff
  proposals with explicit opt-in, document-hash and evidence-fingerprint guards,
  original preservation, CLI `--propose-corrections` / `--apply-corrections` /
  `--corrected-out`, and re-verification; semantic/uncertain items stay manual
  review only (#25).
- Added a stdlib-only free hosted assessment service (`bundlebound/hosted.py`)
  with upload/paste form, evidence folder upload, result review, deletion,
  bounded inputs, retention, no content logging and no external inference;
  versioned hosted API with server-side paid entitlement checks
  (`bundlebound/entitlements.py`: token validity, expiry, revocation, quota,
  rate limit, tenant isolation, reverification) (#26, #22) and a thin stdio MCP
  adapter (`bundlebound/mcp.py`).
- Fixed sentence-initial capitals and gene/acronym identifiers being treated as
  attribution entities, and multiple-percentage prose being mistaken for a
  derived calculation.
- Added `--adopt-semantic/--no-adopt-semantic`; policy `min_coverage` now
  gates on resolution coverage (mechanical + adopted semantic), with
  `min_mechanical_coverage` available for deterministic-only gates.
- Fixed clock times and bullet dashes being mis-parsed as signed quantities,
  dotted release versions being parsed as numbers, and duplicated finding
  locations failing JSON serialisation.
- Added `benchmark/value_gate.py` implementing the abstention stop rule
  (GM decision 2026-12-27, AX-218) and value gate v2 narrowed to deterministic
  evidence checks. The gate accepts only `evidence_phase: pre_registered`
  results whose `preregistration_sha256` matches; post-hoc evidence fails.
  Prose/semantic verification remains research-only with no marketing or paid
  CTA.
- Added `benchmark/narrow_eval.py`, `benchmark/preregistration_v2.json` and
  `benchmark/preregistration_v3.json`: mechanically seeded errors and matched
  controls over real open documents (RFC 2616, CPython README, requests
  README, Bundlebound MIT docs/examples). The v2 pre-registered run failed
  (`narrow_eval_v2_run1.json`); after general attribution/truncation fixes and
  excluding RFC cross-reference lines, the fresh v3 pre-registered run passed
  (54 cases, precision 1.000, seeded recall 1.000, false-flag rate 0.000,
  supported resolution 1.000, 0 unmapped). `value_gate.json` records PASS for
  the narrow deterministic job; prose remains research-only.
- Added `docs/RECONCILIATION.md`, `docs/EVALUATION.md` and
  `docs/PRODUCT_ACCEPTANCE.md`; `docs/AUDIT.md` and
  `docs/ENGINEERING_REPORT.md` retained as historical v0.1.0/v0.2.0 records.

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
