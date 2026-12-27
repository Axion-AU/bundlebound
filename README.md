# Bundlebound — evidence integrity verification

Bundlebound verifies AI-generated documents against the evidence they were
written from. It is application-agnostic infrastructure: the same engine
powers a CLI, a GitHub Action and programmatic consumers such as Signal.

**Start with [v0.1.0](https://github.com/Axion-AU/bundlebound/releases/tag/v0.1.0), the published release.** The claim-level engine described below is the unreleased v0.2 development preview. If you're setting up a workflow today, use the instructions and examples at the v0.1.0 tag.

**Bundlebound is not a truth oracle.** It establishes *mechanical consistency
with supplied evidence*, reports explicit outcomes and coverage, and labels
everything it cannot resolve. A clean report means "these claims were checked
against this evidence and no mismatch was found", nothing more.

> **Current public position (27 December 2026): value gate v2 narrowed to
> deterministic evidence checks only.** Prose/semantic verification is
> research-only with no marketing or paid CTA: the pre-registered SciFact
> precision thresholds failed and remain an unchanged failed record. The
> narrow deterministic job (numbers, currency/units, dates, quotations,
> attribution, table arithmetic, links/JSON) passed its own pre-registered
> evaluation (`benchmark/results/narrow_eval.json`: 54 cases from real open
> documents, precision 1.000, seeded recall 1.000, false-flag rate 0.000). See
> [docs/PRODUCT_ACCEPTANCE.md](docs/PRODUCT_ACCEPTANCE.md). **Live free
> deterministic hosted assessment: https://bundlebound.axionventures.com.au**
> (paid API/MCP is not enabled or on sale). A public release/tag and page pin
> remain required before this is a released product.

## Run the v0.2 development preview locally

```bash
python3 -m pip install -e .            # core: standard library only
python3 -m pip install -e '.[pdf,docx]' # optional document extras

python3 -m bundlebound --bundle bundle.json
python3 -m bundlebound --doc report.md --source sources/notes.md --format json

# Zero-setup: one document plus an evidence folder (recursive, hidden files skipped)
python3 -m bundlebound --doc report.md --sources-dir evidence/
```

Single-document mode uses the deterministic, offline `lexical-local` evidence
provider by default and adopts its evidence-grounded judgements (`--semantic
none` disables it; `--no-adopt-semantic` keeps it advisory). External model
providers remain explicit opt-in.

For GitHub Code Scanning, run verification from the repository root so
SARIF paths match the checkout. For example:

```bash
python3 -m bundlebound --bundle examples/dogfood/bundle-after.json --format sarif --out results.sarif
```

`--format sarif` writes SARIF 2.1.0 locally for bundles and single documents.
It does not upload anything or change policy exits. Check the exit code even
when the results array is empty.

`bundlebound.py` and `verifier.py` remain as compatibility entry points.

## GitHub Action: published v0.1.0

```yaml
- uses: Axion-AU/bundlebound@v0.1.0
  with:
    bundle: reports/bundle.json
```

Use a v0.1 bundle manifest. See the [released manifest example and action inputs](https://github.com/Axion-AU/bundlebound/blob/v0.1.0/README.md#quickstart-start-with-a-source-bundle). The v0.2 bundle format and policy inputs below are for the development preview.

## What it checks

- **Claim-level verification**: numbers with currency, unit, sign, magnitude
  and percentage; dates and reporting periods; entities and attribution;
  verbatim quotations; table cells and relationships; derived calculations;
  link resolution and JSON structure.
- **Evidence provenance**: every supporting or contradictory item records the
  source id, immutable version, passage id, verbatim excerpt, content hash,
  URL and retrieval time. A value merely appearing somewhere in a source is
  **not** support.
- **Outcomes**: `supported`, `partially_supported`, `contradicted`,
  `insufficient_evidence`, `ambiguous_conflicting_evidence`,
  `verified_derived_calculation`, `unchecked`, `explicitly_exempted`,
  `not_applicable`, plus two clearly labelled advisory semantic outcomes.
- **Coverage**: mechanical and evidence-backed coverage are reported alongside
  findings. No findings is never presented as a successful verification.
- **CI policy**: configurable minimum coverage, maximum contradictions,
  outcome gates and finding-severity gates. Exit codes: `0` pass, `2` policy
  fail, `3` verification could not run (no sources when required), `1` config
  or execution error.
- **Context findings** (`bundlebound/context.py`): omitted qualifications,
  selective quotation, universal-vs-subset scope mismatch and
  association-vs-causation overreach, reported as evidence-backed findings
  independent of the factual verdict.
- **Reviewable corrections** (`bundlebound/corrections.py`): unified-diff
  proposals for unambiguous deterministic errors; explicit opt-in to apply,
  document-hash and evidence-fingerprint guards, original preserved, and
  re-verification after editing. Uncertain items stay manual review only.
- **Free hosted assessment + hosted API/MCP** (`bundlebound/hosted.py`,
  `bundlebound/entitlements.py`, `bundlebound/mcp.py`): the free deterministic
  hosted assessment is live at
  **https://bundlebound.axionventures.com.au** (stdlib HTTP service accepting a
  document and evidence folder, with deletion, 60-minute retention and no
  content logging). Versioned `/api/v1/assessments` API with server-side paid
  entitlement checks (token, expiry, revocation, quota, rate limit, tenant
  isolation, reverification) and thin stdio MCP adapter are built and tested
  locally, but **not on sale and not publicly enabled** (no live billing or API
  tokens issued). Run locally with `python3 -m bundlebound.hosted`.

## Bundles

```json
{
  "version": 2,
  "name": "assurance-deliverable",
  "documents": [
    {"path": "report.md", "sources": ["sources/notes.md"]}
  ],
  "sources": [
    {"path": "sources/notes.md", "id": "notes", "authority": "primary",
     "retrieved_at": "2026-12-12T00:00:00Z"},
    {"url": "https://example.com/page", "title": "Cited, never fetched"}
  ],
  "config": {"numeric_tolerance": 0.005},
  "policy": {"require_sources": true, "min_coverage": 0.8,
             "max_contradictions": 0, "fail_on_severities": ["error"]},
  "semantic": {"provider": "none", "adopt": false}
}
```

Paths are relative to the manifest. `{"url": …}` entries are citations only
and are never fetched; claims sourced from them remain unchecked and are
reported as such. Missing files are collected into one error. Source versions
are content-addressed, so a changed source can be re-verified incrementally.

## Pre-generation grounding and API

The same engine supplies application-agnostic capabilities for agents:

```python
import bundlebound as bb
store = bb.create_store()
bb.ingest_sources(store, [{"id": "notes", "path": "sources/notes.md"}])
context = bb.ground(store, ["budget 2026 allocation"], limit=6)
claims = bb.extract_claims(bb.ingest_document("draft.md"))
citations = bb.generate_citations(claims, context, store)
report = bb.verify_document("draft.md", store, policy={"min_coverage": 0.8})
bb.resolve_citation(store, context["passages"][0]["id"])
bb.verify_incremental("draft.md", store, report)
```

See [docs/API.md](docs/API.md) for the full contract. Bundlebound stores
authority, branch and editorial metadata as opaque tags; editorial and
political judgement stays in the consuming product.

## Optional semantic verification

No model, API key or network access is needed by default. The keyless
`LexicalEntailmentProvider` is a deterministic local baseline: it matches
claim content against supplied passages (including compound number words such
as "four thousand"), checks quantities and dates, detects negation/antonym
conflicts and cross-passage conflicts, and abstains when overlap is
insufficient. It is not a general NLI model. Adopted outcomes remain
distinguishable from mechanically verified outcomes (`basis` is
`semantic:lexical-local`; `Coverage.semantic_resolved` counts them).

An external provider is available but refuses to run without
`allow_external_transmission=True` and a key; evidence is delimited as
untrusted data and every judgement must quote supplied evidence. Confidence is
derived from recorded signals, never a model's self-rating and never factual
certainty. Model outcomes are distinct from mechanically verified outcomes and
are not adopted unless explicitly configured.

## Reports

Human-readable reports include the claim, exact location, why it could not be
verified, supporting or contradictory excerpts, a concrete fix and overall
coverage. The JSON report (`schema_version: "2.0"`) includes an assessment per
claim and a `machine-readable remediation` block in Markdown so an agent can
patch a deliverable and rerun the gate.

## Accuracy and limitations

**Read these together:**
- [docs/PRODUCT_ACCEPTANCE.md](docs/PRODUCT_ACCEPTANCE.md) states value gate
  v2: deterministic evidence checks are the headline job; prose is
  research-only. Post-hoc evidence fails the gate. The narrow pre-registered
  evaluation passed (`benchmark/results/value_gate.json`); prose remains
  stopped after the SciFact precision failure.
- [docs/RECONCILIATION.md](docs/RECONCILIATION.md) distinguishes the published
  v0.1.0 checker, the public main v0.2.x development preview and the separate
  unreleased v0.3.0 research evaluation (which abstained on all 296 mapped
  SciFact claims). Do not combine their numbers.
- [docs/EVALUATION.md](docs/EVALUATION.md) gives the verdict-level protocol,
  pre-registered thresholds, controls, per-verdict precision/recall, the
  honest result that SciFact precision thresholds were **not** met, and all
  limitations.
- [docs/ENGINEERING_REPORT.md](docs/ENGINEERING_REPORT.md) is the historical
  v0.2.0 report; [docs/AUDIT.md](docs/AUDIT.md) is the v0.1.0 audit.

In short: perfect scores on synthetic/author-labelled fixtures are **not**
independent evidence of general accuracy. On SciFact dev the candidate resolves
22/124 supported claims and detects 40/64 contradictions, but contradiction
precision is only 0.25 and supported precision 0.647 (below the pre-registered
0.70). No external inference was evaluated and no accuracy figure is claimed
beyond the recorded results.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 -m benchmark.harness --engine both --out benchmark/results
python3 -m benchmark.evaluate --fixtures benchmark/fixtures/realistic_heldout.json \
  --prereg benchmark/preregistration.json --out benchmark/results/realistic_heldout.json
python3 -m benchmark.scifact_eval --prereg benchmark/preregistration.json \
  --out benchmark/results/scifact_dev.json
python3 -m bundlebound --bundle examples/dogfood/bundle-before.json
python3 -m bundlebound --bundle examples/dogfood/bundle-after.json
```

## Commercial support

Bundlebound is free and MIT-licensed. If you use it in production and need help getting value from it, Axion Ventures offers:

- **Priority support — A$49/month ex GST:** questions answered by email, configuration and allowlist reviews, and upgrade guidance for your pinned version.
- **Implementation help — A$990 ex GST:** we wire Bundlebound into your CI, bundle your documents and sources, and tune the allowlist with your team.

For tender or grant documents, see [Tender Check](https://axionventures.com.au/tender-check) (A$490 ex GST). For combined code and document assurance, see [Axion Assure](https://axionventures.com.au/assure) (from A$990 ex GST).

Contact: ethan@axionventures.com.au

## Contributions

Outside engineers have merged changes into this repository after independent review. Who
they are and what landed is listed at [axionventures.com.au/contributors](https://axionventures.com.au/contributors?utm_source=github&utm_medium=referral&utm_campaign=first-external-contributions).

## Licence

MIT — see [LICENSE](LICENSE).
