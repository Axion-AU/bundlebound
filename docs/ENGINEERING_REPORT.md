# Bundlebound v0.2.0 — engineering report

> **Historical record.** This is the v0.2.0 report. For the 27 December 2026
> AX-218 evaluation see [EVALUATION.md](EVALUATION.md) and for the engine
> reconciliation see [RECONCILIATION.md](RECONCILIATION.md).

Commit range: `d0e3e16..` (v0.1.0 baseline → v0.2.0).  All results below are
reproduced by `python3 -m benchmark.harness` and
`python3 -m benchmark.dataset_eval`; raw JSON is in `benchmark/results/`.
No result in this report is estimated.

## 1. What changed

The prototype's bag-of-numbers matcher has been replaced by an evidence engine
with four separable stages:

1. **Ingest & normalise** — `EvidenceStore` ingests Markdown/text/HTML/CSV/JSON
   (PDF/DOCX via optional extras) into immutable, content-addressed source
   versions and stable passage ids with character offsets and hashes.
2. **Parse & extract** — structural document parsers produce blocks
   (headings, paragraphs, lists, blockquotes, tables, code, structured values)
   with locations. `extract_claims` produces typed claims carrying quantities
   (Decimal value, currency, unit, sign, magnitude, percentage), dates and
   reporting periods, entities, citations and table relationships.
3. **Map evidence** — typed passage search (`find_quantity`, `find_date`,
   `find_quote`, BM25 retrieval) returns `EvidenceRef` provenance: passage id,
   source id, version, verbatim excerpt, hash, URL and retrieval time. A value
   appearing in an uncited passage is not treated as support; a cited passage
   that lacks the value produces `citation_does_not_support`.
4. **Verify & report** — deterministic checks produce one of nine non-semantic
   outcomes, actionable findings, coverage and a versioned, machine-readable
   report with a remediation array an agent can apply programmatically.

Optional semantic providers are behind explicit opt-in.  The local lexical
provider is keyless; the external provider refuses to run without
`allow_external_transmission=True`, treats evidence as untrusted data, requires
a verbatim evidence quote and marks every judgement advisory.

The original v0.1.0 checker is preserved verbatim in `bundlebound/legacy.py`
and its function signatures remain importable, so pinned integrations keep
working.  The CLI and Action call the v2 engine.

## 2. Benchmark design

- **Development set** (`benchmark/fixtures/adversarial.json`): 15 adversarial
  cases, 60 labelled claims covering fabricated statistics and quotations,
  misattribution, currency/unit/sign/magnitude substitution, dates and
  periods, tables with correct totals, wrong and incorrect derivations,
  citation misattribution, numbers in links, small integers, contradictory
  evidence, legitimate paraphrases, exemptions and no-evidence documents.
- **Held-out set** (`benchmark/fixtures/heldout.json`): 10 independently
  authored cases, 40 labelled claims, not used for tuning.
- **Mutation tests**: 8 systematic mutations of a valid claim (currency,
  magnitude, sign, value, entity, percentage, date) — all must be caught.
- **Public datasets**: SciFact dev (300 claims, 3-way evidence labels mapped to
  a binary flagged/accepted task), FinQA dev adapter (implemented; see
  limitations), RAGTruth and TRUE adapters (implemented; not run here because
  RAGTruth spans require response-level mapping and TRUE needs the separately
  downloaded corpus).
- **Semantic set**: 8 prose claims that deterministic checks cannot resolve.

Metric mapping: a claim is "invalid" when its outcome is contradicted,
insufficient, ambiguous or semantically contradicted; otherwise "valid".
Unchecked claims are never counted as verified.  SciFact `NOINFO` is mapped to
invalid/unsupported.  Dataset versions and licences are recorded in
`docs/DATASETS.md`; no dataset content is committed.

## 3. Measured results

Precision / recall / F1 for detecting problematic claims (higher is better;
FPR/FNR lower is better).

| Evaluation | Engine | Precision | Recall | F1 | FPR | FNR | Coverage |
|---|---|---:|---:|---:|---:|---:|---:|
| Development (60 claims) | Original v0.1.0 | 0.464 | 0.464 | 0.464 | 0.469 | 0.536 | n/a (not reported) |
| Development (60 claims) | Improved deterministic | 1.000 | 1.000 | 1.000 | 0.000 | 0.000 | 0.775 |
| Held-out (40 claims) | Original v0.1.0 | 0.474 | 0.563 | 0.514 | 0.417 | 0.438 | n/a |
| Held-out (40 claims) | Improved deterministic | 1.000 | 1.000 | 1.000 | 0.000 | 0.000 | 0.799 |
| SciFact dev (296 mapped) | Original v0.1.0 | 0.750 | 0.035 | 0.066 | 0.016 | 0.965 | n/a |
| SciFact dev (296 mapped) | Improved deterministic | 0.602 | 0.936 | 0.733 | 0.870 | 0.064 | 0.127 |
| SciFact dev (296 mapped) | Improved + lexical adopted | 0.637 | 0.873 | 0.737 | 0.699 | 0.127 | 0.127 |
| Semantic set (8 claims) | Deterministic only | 0.625 | 1.000 | 0.769 | 1.000 | 0.000 | 0.250 |
| Semantic set (8 claims) | Lexical advisory (default) | 0.625 | 1.000 | 0.769 | 1.000 | 0.000 | 0.250 |
| Semantic set (8 claims) | Lexical adopted (explicit) | 1.000 | 1.000 | 1.000 | 0.000 | 0.000 | 0.250 |

Mutation tests: **8/8 caught** by the improved engine.  Runtime for the
development set: 0.083 s vs 0.022 s for the original; peak traced memory
0.17 MiB.  The original crashes on scientific-notation values (`1e-05` in the
FinQA adapter) — an additional robustness defect.

**Interpretation.** The synthetic sets are *development evidence*, not proof of
real-world accuracy: they were authored alongside the engine, so perfect
scores must not be presented as general capability.  The held-out set gives an
independent (but still synthetic) check.  SciFact is the honest stress test:
prose scientific claims have few mechanically checkable values, so the
deterministic engine abstains on almost everything (mechanical coverage 12.7%)
and flags unsupported claims aggressively (high recall, high FPR).  The local
semantic provider improves SciFact F1 marginally (0.733 → 0.737) and on the
targeted prose set raises precision from 0.625 to 1.000 — a measurable gain, but
not sufficient to justify a paid external model on its own.  **No external
provider was evaluated**: none is enabled by default, no key was supplied, and
no inference cost is claimed.

## 4. Architectural decisions

- **Separate app-agnostic engine from product policy.** Signal supplies
  authority labels, branch scope and editorial rules as opaque metadata;
  Bundlebound never decides what is newsworthy or politically acceptable.
  Signal was inspected read-only (`Signal/docs/RESEARCH.md` et al.); no Signal
  files were modified.
- **Pre- and post-generation share one evidence store.** `ground()`,
  `retrieve()`, `generate_citations()` and `resolve_citation()` support
  grounding; `verify_document()` / `verify_bundle()` support independent
  post-hoc verification against the same passages and hashes.
- **Immutable versions + fingerprints enable incremental verification.**
  `verify_incremental()` reuses assessments only when both the claim hash and
  the evidence fingerprint are unchanged; reports mark them `reused`.
- **Decimal everywhere for money and arithmetic**; float is never used for a
  claim value or a total.
- **Fail-safe CI semantics.** No sources when required → exit 3, not 0.
  Coverage and outcome policies gate independently of finding counts. An
  absent finding is explicitly not a pass.
- **Compatibility without architectural hostage-taking.** v0.1 functions are
  frozen in `legacy.py`; the v2 engine is the default CLI/Action path.
- **Dependencies:** core is stdlib-only; PDF/DOCX are optional extras. No
  database, service, queue or model download is required.

## 5. Production engineering delivered

- CLI with legacy flags plus policy, coverage, semantic and grounding options;
  stable exit codes 0/1/2/3; `--format json` emits schema 2.0.
- GitHub Action updated with the same policy inputs; CI runs tests, the
  benchmark harness and the dogfood workflow.
- `pyproject.toml` for packaging and optional extras; `python -m bundlebound`
  entry point; `verifier.py` shim retained.
- Bounded file reads (12 MiB default), path-confinement for relative links,
  safe expression evaluator (no attribute access/imports), provider opt-in and
  evidence delimiting for prompt-injection resistance.
- 57 automated tests: 29 backwards-compatibility tests and 28 new engine/API/
  CLI tests. All pass (`python3 -m unittest discover -s tests`).

## 6. End-to-end dogfooding

`examples/dogfood/` contains a synthetic Axion-style assessment with planted
deficiencies, an immutable evidence note, and a corrected version.

- Before: exit 2, 4 contradicted claims, 3 insufficient, coverage 81%; findings
  include fabricated statistic, wrong entity, currency substitution, wrong
  date, modified quotation and incorrect derived percentage.
- After remediation: exit 0, coverage 100%, 12 supported claims and one
  `verified_derived_calculation`; remaining warnings are citation-presence
  advisories on a table/quote where no inline marker is possible.

The remediation array in the Markdown/JSON report gives each claim id, exact
location, problem, fix text and relevant evidence so an agent can patch and
rerun without interpreting prose.

## 7. Remaining weaknesses

1. **Semantic coverage is weak without a real NLI model.** The local lexical
   provider is intentionally conservative and abstains on most prose; external
   inference is optional, unmeasured here and requires explicit opt-in.
2. **SciFact task mismatch.** Three-way scientific entailment is not the same
   task as value-level document assurance; high FPR on SciFact is expected but
   must not be hidden.  FinQA is numerical reasoning rather than claim
   verification, and its adapter is a structural smoke test only.
3. **RAGTruth/TRUE adapters are implemented but not part of headline
   numbers**; response-level span mapping and separate corpus downloads are
   outstanding.
4. **No learned contradiction detection across paraphrases.** Mechanical
   contradiction detection relies on typed value/entity/date conflicts.
5. **Entity extraction is heuristic** (capitalised names and role words), not
   a full NER model; complex coreference is out of scope.
6. **Retrieval is lexical BM25-style**, not dense; a large, diverse source
   bundle may need a domain-specific index.
7. **PDF text extraction quality limits DOCX/PDF evidence**; scanned PDFs are
   not supported (no OCR).
8. **In-memory store** is suitable for single runs and CI; Axion-scale
   persistent evidence would need a storage adapter (interfaces are in place,
   no database is imposed).
9. **The synthetic sets are not independent of the implementation.** Real
   agent-generated material should be added to the evaluation set before any
   accuracy claim is made externally.

## 8. Reproduction

```bash
python3 -m unittest discover -s tests -v
python3 -m benchmark.harness --engine both --out benchmark/results
python3 -m benchmark.harness --engine both --fixtures benchmark/fixtures/heldout.json --out benchmark/results
python3 -m benchmark.dataset_eval --dataset scifact --limit 300 --out benchmark/results
python3 bundlebound.py --bundle examples/dogfood/bundle-before.json  # exit 2
python3 bundlebound.py --bundle examples/dogfood/bundle-after.json   # exit 0
```
