# Bundlebound — agent output vs sources

Deterministic, offline checks that an agent-generated Markdown report matches
its sources. No model calls, no network access, Python standard library only.

**Bundlebound is not a truth oracle.** It reports exact, mechanically
checkable mismatches — a quote that is not in the source, a number that
appears nowhere in the sources, a table that does not add up — and labels
everything it cannot check offline as unchecked. A claim can pass every check
and still be wrong. A clean report means "no mechanical mismatches against
these sources", nothing more.

## Quickstart: start with a source bundle

The checks are only as good as the source set, so Bundlebound is
bundle-first. A bundle manifest declares, in one auditable JSON file, the
documents to check, the local source files they were written from, external
sources cited by URL, and the allowlist.

```bash
# Scaffold a starter manifest (refuses to overwrite an existing file)
python3 bundlebound.py --init-bundle bundle.json \
  --doc report.md --source sources/notes.md

# Edit bundle.json, then check
python3 bundlebound.py --bundle bundle.json
```

```json
{
  "version": 1,
  "name": "my-source-bundle",
  "documents": ["report.md", {"path": "pricing.md", "sources": ["sources/notes.md"]}],
  "sources": [
    {"path": "sources/notes.md", "role": "primary source notes"},
    {"url": "https://example.com/source-page", "title": "Cited page", "accessed": "2026-01-15"}
  ],
  "allowlist_file": "allowlist.json"
}
```

- Paths are relative to the manifest. Per-document `sources` override the
  bundle-level list; per-document `allowlist` entries add to it.
- `{"url": …}` sources are **citations only — never fetched** (offline by
  design). Each is reported as `external_source_not_fetched` info, so claims
  sourced from it are visibly unchecked unless allowlisted with a reason
  (category `cited_external`).
- Missing document/source/links/schema/allowlist files are collected into one
  clear error listing everything to fix. An empty `sources` list is an error
  unless `"allow_no_sources": true` acknowledges it deliberately. Unknown
  keys are rejected to catch typos. Configuration problems exit 1 — never a
  silent pass.
- Optional bundle metadata (`name`, `description`, `owner`, `created`,
  `notes`) is carried into the report.

A worked example you can copy lives in [`examples/`](examples/):

```bash
python3 bundlebound.py --bundle examples/bundle.json
```

Single-document mode is also available:

```bash
python3 bundlebound.py --doc report.md --source sources/notes.md
python3 bundlebound.py --doc report.md --source sources/notes.md --format json
```

Exit code is 2 when findings meet `--fail-on` (default: any error), so it can
gate CI. `--json-file data.json --schema schema.json` also validates a
standalone JSON file against the schema subset described below.

> Renamed from the working title "agent-output verifier": `bundlebound.py`
> is the entry point, and `verifier.py` remains as a compatibility shim so
> existing invocations keep working.

## GitHub Action

```yaml
- uses: Axion-AU/bundlebound@v0.1.0
  with:
    bundle: reports/bundle.json   # documents + sources + allowlist
    fail-on: error                # error | warning | never
```

Single-document mode, with `sources` as a multiline list (one path per line,
so paths may contain spaces) or space-separated on one line — both are
accepted:

```yaml
- uses: Axion-AU/bundlebound@v0.1.0
  with:
    doc: reports/summary.md
    sources: |
      sources/notes.md
      sources/data.md
    allowlist: reports/allowlist.json
    fail-on: error
```

### Inputs

| Input | Description | Required | Default |
|---|---|---|---|
| `bundle` | Source-bundle manifest JSON declaring documents, sources and allowlist (preferred) | No | `""` |
| `doc` | Markdown document to check (single-document mode; use `bundle` for multiple) | No | `""` |
| `sources` | Local source files (single-document mode): newline-separated, one path per line, or space-separated on one line | No | `""` |
| `allowlist` | Optional JSON allowlist file; suppressed findings are reported as allowlisted, never silent | No | `""` |
| `links` | Optional JSON fixture mapping URL to `{status, final_url}` (offline link checking) | No | `""` |
| `schema` | Optional simple JSON schema for embedded `json` blocks | No | `""` |
| `fail-on` | `error` \| `warning` \| `never` | No | `error` |

The report is written to the job summary. Pin to a version tag such as
`@v0.1.0`, never `@main`.

## Allowlist: own pricing, derived figures, examples, spec values

Values that legitimately are not in the sources — your own proposed pricing,
derived figures, illustrative examples, spec values — can be allowlisted, but
only explicitly and auditably:

```json
[{"value": "$490", "category": "own_pricing",
  "reason": "our proposed per-report price, not a sourced claim",
  "scope": {"documents": ["pricing.md"]},
  "review_date": "2027-01-31"}]
```

- `value`, `category` (`own_pricing` | `derived` | `illustrative` | `spec` |
  `cited_external` | `other`) and a non-empty `reason` are required. Exact
  values only — no wildcards. Kind (currency / percentage / number / date /
  quote) is inferred from the value or can be declared. Use it via a bundle
  (`allowlist` inline or `allowlist_file`) or single-document
  `--allowlist allowlist.json`.
- `scope` is optional but recommended: `documents` (filename globs) and/or
  `line_contains` (context text) limit where an entry applies, so a price
  allowed in `pricing.md` does not suppress the same amount appearing as a
  revenue claim elsewhere.
- `expires` (hard) and `review_date` (soft) are optional. Expired entries
  stop suppressing and warn; overdue reviews warn while still suppressing;
  entries matching nothing in a document are reported as `allowlist_unused`
  info. Duplicates are rejected.
- **Suppression is never silent.** Allowlisted findings are listed in a
  separate "Allowlisted" section (and `allowlisted` array in JSON) with
  category, reason, scope and expiry/review date, and counted separately.
  They do not trigger `--fail-on`. Citation warnings are allowlisted only
  when every strong value in the sentence is allowlisted.

## Checks

- **Quotes**: blockquotes must appear verbatim (normalised for curly
  quotes/whitespace/markup) in a source, and error if they do not. Inline
  quotes of 20+ characters warn, because they are often scare quotes or
  coined phrases rather than attributed quotations.
- **Numbers/dates/percentages/currency**: extracted values must appear in a
  source. Dates normalise across `2026-11-03`, `3 November 2026`,
  `November 3, 2026`, and day/month/year `3/11/2026`. Percentages, currency
  and dates are errors when unmatched; plain numbers are warnings; small
  integers (≤10), code blocks, inline code, URLs and table cells are ignored
  to keep false positives low.
- **Links**: relative links must resolve to existing files. External links
  are only checked against a supplied fixture map
  (`URL -> {status, final_url}`): broken (≥400) is an error, changed final
  URL is a warning, absent from the fixture is `info` unchecked. No network
  access is ever made.
- **Table arithmetic**: a `Total` row checks column sums; a `Total` column
  checks row sums (tolerance 0.011).
- **Citation presence**: sentences with a percentage, currency amount or
  date but no citation link/marker in the same sentence get a warning. This
  check always runs; a run with no sources reports that quote and number
  checks were not run, rather than passing silently.
- **JSON schema-ish**: embedded `json` blocks (and `--json-file`) are checked
  against a deliberately tiny schema subset: `type`, `required`,
  `properties`, `items`, `enum`.

## Limitations

- Source matching is value-level, not claim-level: "revenue was A$4,200"
  passes if `4200` appears anywhere in a source, even in an unrelated
  sentence. Derived numbers (growth rates, per-unit figures) will be flagged
  unless they appear in a source or are allowlisted with a reason — the main
  false-positive risk, manageable through the allowlist but still a per-value
  decision a human must make and review.
- Allowlist scope is document/context level, not claim level: an entry scoped
  to `pricing.md` suppresses that value anywhere in that file.
  `line_contains` narrows it further; expiry/review dates keep it honest.
- URL sources are never fetched, so externally cited claims remain unchecked
  (labelled info) unless their values are allowlisted as `cited_external` —
  an auditable assertion, not a verification.
- No semantic/entailment checking, no paraphrase detection, no external
  fact-checking, no live link checking.
- Citation check is sentence-scoped; a citation in the next sentence or a
  footnote style it does not recognise will warn.
- Schema subset only; not full JSON Schema.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 bundlebound.py --bundle examples/bundle.json
```

All fixtures are synthetic. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Commercial support

Bundlebound is free and MIT-licensed. If you use it in production and need help getting value from it, Axion Ventures offers:

- **Priority support — A$49/month ex GST:** questions answered by email, configuration and allowlist reviews, and upgrade guidance for your pinned version.
- **Implementation help — A$990 ex GST:** we wire Bundlebound into your CI, bundle your documents and sources, and tune the allowlist with your team.

For tender or grant documents, see [Tender Check](https://axionventures.com.au/tender-check) (A$490 ex GST). For combined code and document assurance, see [Axion Assure](https://axionventures.com.au/assure) (from A$990 ex GST).

Contact: ethan@axionventures.com.au

## Licence

MIT — see [LICENSE](LICENSE).
