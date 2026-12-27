# Bundlebound API (v2)

`import bundlebound as bb` — the CLI and GitHub Action consume exactly these
functions.  The API is application-agnostic: Signal's authority taxonomy,
branch scope and editorial policy remain in Signal; Bundlebound only stores
them as opaque `tags`/`metadata` and never makes editorial judgements.

## Objects

| Object | Purpose |
|---|---|
| `EvidenceStore` | Content-addressed, versioned source store with passage index. |
| `Source`, `Passage` | Immutable source version and a citable text passage with offsets/hash. |
| `Document`, `Block`, `TableData` | Parsed document with structural blocks and locations. |
| `Claim`, `Quantity`, `Temporal`, `Citation`, `Entity` | Structured claim representation. |
| `EvidenceRef` | Provenance: passage id, source id, version, verbatim quote, hash, URL, retrieval time. |
| `ClaimAssessment`, `Finding`, `Report`, `BundleReport`, `Coverage` | Versioned report schema (`schema_version: "2.0"`). |
| `Outcome` | `supported`, `partially_supported`, `contradicted`, `insufficient_evidence`, `ambiguous_conflicting_evidence`, `verified_derived_calculation`, `unchecked`, `explicitly_exempted`, `not_applicable`, and two explicitly advisory semantic outcomes. |

## Ingestion and normalisation

```python
store = bb.create_store()
ingest = bb.ingest_sources(store, [
    {"id": "gov-2026-01", "path": "evidence/gov.pdf", "authority": "primary",
     "retrieved_at": "2026-12-12T00:00:00Z",
     "tags": {"branch": "default", "topic": "budget"}},
    {"id": "news-1", "text": "Captured article text…", "url": "https://…",
     "retrieved_at": "2026-12-12T00:00:00Z", "authority": "secondary"},
    {"url": "https://…"},  # citation only: recorded, never fetched
])
ingest["fingerprint"]           # changes only when evidence changes
store.version_history("gov-2026-01")
bb.resolve_citation(store, "ev_…")
```

Supported formats: Markdown, plain text, HTML, CSV, JSON (stdlib) and PDF/DOCX
via optional extras (`pip install 'bundlebound[pdf,docx]'`).  Re-adding the same
content is a no-op; changed content creates a new immutable version while the
old one remains resolvable, so previous reports stay explainable.

## Pre-generation grounding (Signal-style)

```python
context = bb.ground(store, queries=["budget 2026 allocation", "inflation figure"],
                    limit=6, max_chars=8000)
# context["passages"]: [{id, source_id, version, text, hash, url, authority, ...}]
# Pass only these stable ids to a generator; a citation is an id, never a URL invented by a model.
```

`bb.retrieve(store, query)` returns scored passages with provenance.  Retrieval
is deterministic BM25-style scoring with source diversity; it is unit-tested and
is the only place that decides which evidence is exposed.

## Citation generation and resolution

```python
doc = bb.ingest_document("draft.md")
claims = bb.extract_claims(doc)
citations = bb.generate_citations(claims, context, store)
# [{claim_id, claim_text, citations: [{passage_id, source_id, quote, ...}]}]
```

`generate_citations` maps claim quantities/dates/quotes only to passages in the
supplied grounding context.  A model may then cite `passage_id`; the backend
resolves the id to a source version, offsets and URL.

## Post-generation verification

```python
report = bb.verify_document(
    "draft.md", store,
    policy={"require_sources": True, "min_coverage": 0.8,
            "max_contradictions": 0,
            "fail_on_outcomes": ["contradicted"]},
    semantic=bb.LexicalEntailmentProvider(),   # optional, advisory by default
)
report.policy.passed
report.coverage.public()          # mechanical_rate, evidence_rate, outcomes
for a in report.assessments:
    a.outcome, a.evidence, a.explanation, a.remediation
bb.report_json(report); bb.report_markdown(report)
```

Exit-code contract: `0` pass, `2` policy fail, `3` verification could not run
(no sources when required), `1` configuration/execution error.

`bb.verify_bundle("bundle.json")` applies one policy across multiple documents;
`bb.verify_incremental(doc, store, previous_report)` reuses assessments whose
claim hash and evidence fingerprint are unchanged.

## Optional semantic providers

- `NullProvider` (default): no network, no model, fully deterministic.
- `LexicalEntailmentProvider`: local, keyless conservative baseline.  It
  abstains unless there is high lexical overlap, decisive quantity/date
  agreement and no polarity conflict.
- `ExternalModelProvider`: requires `allow_external_transmission=True` and a
  key; evidence is delimited as untrusted data; judgements must include a
  verbatim quote from supplied passages.  Confidence is advisory, never
  factual certainty.  Adoption into outcomes requires `config={"semantic":
  {"adopt": True}}` explicitly.

An unavailable provider produces an explicit error/advisory with no evidence;
it never turns into a successful verification.

## Reviewable corrections

```python
proposal = bb.propose_corrections(report, document)
# proposal["corrections"]: safe_to_apply diffs; proposal["manual_review"]: no auto rewrite
applied = bb.apply_corrections(
    "report.md", report, proposal, out_path="report-fixed.md", allow_apply=True)
fixed_doc = bb.ingest_document("report-fixed.md")
fixed_report = bb.verify_document(fixed_doc, store)  # re-verify same evidence
```

Applying corrections requires `allow_apply=True`, refuses a changed document hash
or evidence fingerprint, never overwrites the original, and cannot be used for
manual-review items.

## Hosted service, versioned API and MCP

The free deterministic hosted assessment is live at
**https://bundlebound.axionventures.com.au** (health:
`/health`). It runs release `v0.2.1`. The paid API/MCP below is built and
tested locally but is **not publicly enabled or on sale** (no API tokens issued,
no live billing); prose/semantic verification remains research-only.

Run the free service locally with `python3 -m bundlebound.hosted --port 8000`.
It serves the upload form at `/`, a worked example at `/example`, and a
stdlib-only API:
- `POST /api/v1/assessments` (Bearer token; JSON `{document: {name, content},
  evidence: [{name, content}]}`)
- `GET /api/v1/assessments/<id>`
- `POST /api/v1/assessments/<id>/reverify`
- `DELETE /api/v1/assessments/<id>`

API access is paid-entitlement gated server-side by
`bundlebound.entitlements.EntitlementStore` (configured through
`BUNDLEBOUND_API_TOKENS`). The MCP adapter in `bundlebound.mcp` calls the same
API (`bundlebound_assess`, `bundlebound_get_assessment`,
`bundlebound_reverify_assessment`) and does not duplicate the engine or
entitlement path. The local library and CLI remain free and offline.

## Extension points

`Claim` carries arbitrary `tags`; `Source` carries arbitrary `tags`/`metadata`
and `Authority`.  Add a new verifier by returning a `ClaimAssessment` from a
`Verifier` subclass; add a provider by implementing
`SemanticProvider.verify(claim_text, passages) -> SemanticJudgement | None`.
