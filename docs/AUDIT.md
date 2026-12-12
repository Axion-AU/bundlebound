# Independent audit of Bundlebound v0.1.0

Scope: `bundlebound.py` (930 lines), `verifier.py`, tests, fixtures, README,
GitHub Action, CI and CHANGELOG at commit `d0e3e16`.  The original checker is
preserved unchanged as `bundlebound/legacy.py` so every claim below is
reproducible with the pinned code.

## Confirmed weaknesses (from the initial review)

| # | Weakness | Evidence in v0.1.0 |
|---|---|---|
| 1 | Currency, units and value types discarded | `canon_number()` reduces every number to a float string; `extract_numbers()` stores only `kind`, so `$490`, `A$490`, `490` and `490 kg` share one canonical value. A currency or unit substitution passes. |
| 2 | "Supported" means "appears somewhere" | `check_numbers()` builds one global `src_vals` set from concatenated sources; no passage, sentence, entity or citation relationship is required. |
| 3 | Table values excluded from verification | `check_numbers()` skips any line starting with `|`; only arithmetic is checked, so a fabricated cell with a correct total passes. |
| 4 | Numbers in Markdown links discarded | `re.sub(r"\[[^\]]*\]\([^)]*\)", "", line)` removes link text and URL before extraction. |
| 5 | Citation presence treated as support | `check_citations()` only checks for a marker via `CITATION_RE`; it never resolves the target or checks the cited passage. |
| 6 | Citation checks skip headings, bullets, tables and quotes | `check_citations()` returns early for lines starting `#`, `\|`, `>`, `-`, `*`. |
| 7 | Small integers ignored | `check_numbers()` skips plain integers ≤10, losing legitimate factual claims ("Three directors signed…"). |
| 8 | Unchecked documents can exit 0 | With no sources, only INFO/WARNING findings are produced; default `--fail-on error` returns 0. No coverage is reported. |
| 9 | Deduplication loses later locations | `verify()` dedupes on `(check, severity, claim)` and keeps only the first finding; later occurrences are counted but not located. |
| 10 | Regex-only Markdown parsing | `strip_code()`, `check_tables()`, `check_links()` and `check_citations()` use line regexes; fenced blocks, nested brackets, reference links, multi-line quotes and alignment tables create coverage gaps. |
| 11 | Synthetic fixtures only | All tests use hand-written fixtures; no real-document accuracy, no held-out set, no mutation testing. |

## Additional weaknesses found independently

| # | Weakness | Evidence / impact |
|---|---|---|
| 12 | Float arithmetic for financial values | `canon_number()` and `parse_cell()` use `float`. Values above 2^53 lose precision; `9007199254740993` and `9007199254740992` collide. |
| 13 | Signs and magnitude words discarded | `NUMBER_RE`'s lookbehind excludes a leading `-`, so a sign flip is invisible; `1.25 billion` and `1,250 million` are unrelated strings. |
| 14 | No entity attribution | There is no representation of *who* a value belongs to, so "correct number, wrong entity" is undetectable by construction. |
| 15 | No dates-with-context or reporting periods | Only four date formats are parsed; `FY2026`, `Q3 2026`, `year ended 31 December 2025` are not recognised. A wrong reporting period passes. |
| 16 | No verbatim quote provenance | Blockquotes are checked as isolated lines; multi-line quotations and inline attributed quotes are not mapped to a source passage. |
| 17 | Source-document boundaries erased | `"\n".join(...)` concatenates all sources; a number in an unrelated source supports any claim in any document. |
| 18 | No derived-calculation support | Every derived figure must be allowlisted per value; there is no reproducible computation, so users are trained to suppress signal. |
| 19 | No contradiction detection | Two sources giving different values for the same entity/period produce no finding. |
| 20 | No outcome taxonomy or coverage | Findings are the only output; there is no distinction between supported, contradicted, insufficient, ambiguous, derived, unchecked and exempted. |
| 21 | Non-reproducible runs | `date.today()` affects allowlist expiry; reports have no engine version, input hashes, timestamp or configuration fingerprint. |
| 22 | Unsafe relative link resolution | `(doc_path.parent / url).resolve()` does not confine the target; `../../etc/passwd` existence is reported without restriction. |
| 23 | Unbounded input | Source/document files are read with no size or line limits; oversized or malformed inputs can exhaust memory. |
| 24 | Fragile fixture handling | A malformed `links.json` entry (`status: "abc"`) raises an uncaught `ValueError` from `int()`; malformed schemas can raise `KeyError`/`TypeError` tracebacks. |
| 25 | JSON Schema subset is unsound | The `type` check has an operator-precedence bug when `type` is absent; `bool` handling is partial; many keywords are silently ignored. |
| 26 | No programmatic API or version contract | Only module-level functions with positional arguments; no typed models, no versioned report schema, no incremental verification. |
| 27 | Legacy CLI `--json-file` findings are not deduped | Extra schema findings are appended after deduplication and counts are recomputed without re-dedupe. |
| 28 | No packaging metadata | No `pyproject.toml`, version metadata or declared optional dependencies; the Action relies on the runner's `python3`. |
| 29 | Citation-target confusion | `CITATION_RE` accepts bare `https://` anywhere in a sentence and any `[digits]` (including list numbering) as a citation. |
| 30 | No security model for untrusted content | No injection boundary for any future model provider; no limits on transmitted content; no explicit opt-in concept. |

## Conclusion

The prototype is a useful *findings generator* but not an evidence verification
engine: it cannot distinguish "checked and supported" from "not checked", and
its value-level bag-of-numbers model is structurally incapable of detecting the
most important classes of AI-generated error. A claim-level architecture with
typed quantities, evidence provenance, explicit outcomes and coverage is
required rather than additional regex heuristics.
