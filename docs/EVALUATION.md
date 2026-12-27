# Verdict-level evaluation and assurance evidence (AX-218)

Protocol and thresholds are frozen in
[`benchmark/preregistration.json`](../benchmark/preregistration.json) before
running the held-out and SciFact sets. Raw JSON is under `benchmark/results/`.
Reproduction commands are at the end of this document.

## Protocol

- Four user-facing verdicts are scored separately: `supported`,
  `contradicted`, `conflicted`, `insufficient`.
- Each labelled claim is matched to exactly one extracted claim by a verbatim
  text fragment. A label that does not match is `unmapped` and counted wrong.
  Abstentions count as `insufficient` and are never excluded.
- Engines:
  - `deterministic_only` — main engine, no semantic provider.
  - `candidate_lexical_adopted` — main engine plus the deterministic, offline,
    keyless `LexicalEntailmentProvider` with `semantic.adopt=true` (the new CLI
    single-document default).
  - `candidate_lexical_advisory` — same provider, not adopted.
  - `control_abstain_all` — always `insufficient`.
  - `control_accept_all` — always `supported`.
- `false_acceptance_rate` = predicted `supported` among labels whose expected
  verdict is not `supported` (contradicted + conflicted + insufficient).

## Author-labelled realistic sets

`benchmark/fixtures/realistic_dev.json` (10 cases, 51 labels) and
`benchmark/fixtures/realistic_heldout.json` (10 cases, 64 labels) contain
synthetic documents written as ordinary business reports, policy summaries,
prose narratives, numerical/table reports, quotations, conflicts, implied
facts and unverifiable statements, each with a supporting evidence folder.
**They are author-labelled by the same agent who wrote the provider.** They
are development evidence, not independent human annotation and not customer
data.

### Development set (final engine)

| Engine | Accuracy | Macro F1 | Supported P / R | Contradicted P / R | Conflicted P / R | False acceptance | Useful resolution |
|---|---:|---:|---:|---:|---:|---:|---:|
| deterministic_only | 0.745 | 0.759 | 1.00 / 0.727 | 1.00 / 0.647 | 1.00 / 0.750 | 0/29 (0.0%) | 0.529 |
| candidate_lexical_adopted | 0.961 | 0.954 | 1.00 / 1.00 | 0.941 / 0.941 | 1.00 / 1.00 | 0/29 (0.0%) | 0.765 |
| control abstain-all | 0.157 | 0.068 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0/29 (0.0%) | 0.000 |
| control accept-all | 0.431 | 0.151 | 0.431 / 1.00 | 0.00 / 0.00 | 0.00 / 0.00 | 29/29 (100%) | 1.000 |

### Held-out set

| Run / engine | Accuracy | Macro F1 | Supported P / R | Contradicted P / R | Conflicted P / R | False acceptance | Useful resolution |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Run 1 (pre-registered)** · deterministic_only | 0.641 | 0.619 | 1.00 / 0.724 | 1.00 / 0.500 | 1.00 / 0.500 | 0/35 (0.0%) | 0.531 |
| **Run 1 (pre-registered)** · candidate_lexical_adopted | 0.922 | 0.929 | 0.879 / 1.00 | 1.00 / 0.808 | 0.80 / 1.00 | **4/35 (11.4%)** | 0.844 |
| Run 3 (final engine, post-hoc) · deterministic_only | 0.719 | 0.670 | 1.00 / 0.724 | 1.00 / 0.692 | 1.00 / 0.500 | 0/35 (0.0%) | 0.609 |
| Run 3 (final engine, post-hoc) · candidate_lexical_adopted | 1.000 | 1.000 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0/35 (0.0%) | 0.859 |
| control abstain-all | 0.078 | 0.036 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0/35 (0.0%) | 0.000 |
| control accept-all | 0.453 | 0.156 | 0.453 / 1.00 | 0.00 / 0.00 | 0.00 / 0.00 | 35/35 (100%) | 1.000 |

**Run 1 is the pre-registered held-out result and it failed** the
false-acceptance limit (11.4% > 5%). It exposed two general engine bugs:
small integers were excluded from provider/conflict quantity signatures, and a
semantic support judgement could override a deterministic entity-attribution
error. Both were fixed in the shared engine without editing the held-out
fixture. Run 2 (after those fixes) and Run 3 (after tightening sentence-level
semantic polarity and identifier parsing from error analysis) both scored
1.000. **Runs 2 and 3 are post-hoc and are not presented as the pre-registered
held-out result.** The fixture was not modified between runs.

## Independent public prose set: SciFact dev

`benchmark/scifact_eval.py` downloads the official SciFact release, retrieves
top-5 abstracts from the full 5,183-abstract corpus with the engine, and
verifies each of the 300 dev claims against only those abstracts. Gold labels
are the official SciFact annotations: 124 supported, 64 contradicted, 112
insufficient. Retrieval recall@5 against `cited_doc_ids` was 0.690.

| Engine | Accuracy | Macro F1 | Supported P / R | Contradicted P / R | Conflicted P / R | False acceptance | Useful resolution |
|---|---:|---:|---:|---:|---:|---:|---:|
| deterministic_only (final) | 0.343 | 0.153 | 0.290 / 0.040 | 0.100 / 0.020 | 0.00 / 0.00 | 12/176 (6.8%) | 0.090 |
| **Pre-registered candidate** (`scifact_dev.json`) | 0.350 | 0.266 | 0.647 / 0.177 | 0.250 / 0.625 | 0.00 / 0.00 | 12/176 (6.8%) | 0.647 |
| Post-hoc candidate (`scifact_dev_posthoc.json`) | 0.380 | 0.210 | 0.480 / 0.097 | 0.273 / 0.094 | 0.00 / 0.00 | 13/176 (7.4%) | 0.157 |

Per-verdict counts for the post-hoc candidate: supported 12 TP / 13 FP / 112
FN; contradicted 6 TP / 16 FP / 58 FN; conflicted 0 TP / 5 FP; insufficient 96
TP / 148 FP / 16 FN.

**Pre-registered SciFact thresholds were NOT met** (both pre-registered and
post-hoc runs fail):
- supported precision 0.647 (pre-registered) / 0.480 (post-hoc) < required 0.70
- contradicted precision 0.250 / 0.273 < required 0.50
- supported recall 0.177 passed / 0.097 failed against required 0.10
- useful resolution 0.647 / 0.157 ≥ 0.05
- false acceptance 0.068 / 0.074 ≤ 0.10

The candidate resolves some supported SciFact claims and detects some
contradictions, but it is not precise enough on scientific paraphrase,
negation and entity-rich abstracts to be called a general semantic verifier.
The value gate therefore remains **STOP** (`benchmark/results/value_gate.json`).

### Post-hoc changes from SciFact error analysis (disclosed)

After the pre-registered SciFact run, error analysis found general parsing and
matching defects, which were fixed without changing SciFact thresholds or
labels:
- identifiers and gene names (`Th2`, `p53`, `APOE4`, `CX3CR1`) were being
  parsed as quantities; now skipped;
- sentence-initial capitals and all-caps/acronym codes are no longer treated
  as entity-attribution tokens; attribution mismatch is limited to role nouns,
  known subject/metric words and title-case names;
- semantic contradiction is limited to sentence-level antonym/negation
  conflict rather than any differing number in a related abstract;
- an ordinary-prose claim with several percentages is no longer mistaken for
  a percentage-of derived calculation.

These changes improved some precision signals but reduced SciFact resolution
recall (see table); they are reported as post-hoc results.

## Contextual findings (#21)

`bundlebound/context.py` adds evidence-backed findings independent of the
factual verdict:
- `qualification_omitted` — a supporting evidence sentence carries a
  qualification/contrast clause the claim omits;
- `selective_quotation` — the quoted words are verbatim but the same source
  sentence contains omitted qualifying material;
- `scope_mismatch` — claim states a universal but evidence is limited to a
  subset/condition;
- `unsupported_causal_inference` — claim states causation while the evidence
  reports only association.

`benchmark/context_eval.py` on `benchmark/fixtures/context_eval.json` (11
author-labelled synthetic cases) reports:
- TP=5, FP=1, FN=0, TN=5; precision 0.833, recall 1.000, F1 0.909
- `verdict_preserved_all=true` (findings never change the factual verdict)
- disclosed false positive: `ctx_09` flags an immaterial qualifier ("but lunch
  was provided") as an omission.
- Limitations: rule-based and explicit-clause only; general omission,
  misleading comparisons and causal inference beyond association wording are
  not claimed. Severity defaults to `warning` and is configurable via
  `config={"context": {"severity": "error"}}`; policy `fail_on_severities`
  can make it blocking.

## Reviewable corrections (#25)

`bundlebound/corrections.py`:
- `propose_corrections()` returns unified diffs for unambiguous deterministic
  value/currency/magnitude/contradicted-value replacements (`safe_to_apply:
  true`) and a separate `manual_review` list for semantic contradictions,
  missing evidence and entity/quote issues (never auto-rewritten).
- `apply_corrections()` requires explicit `allow_apply=True`, verifies the
  report's document hash and evidence fingerprint, refuses to overwrite the
  original, writes a new file, and re-verification is run by the CLI via
  `--apply-corrections ... --corrected-out ...`.
- Tests: `tests/test_corrections.py` 5/5 pass, including unchanged valid
  claim preservation, hash-mismatch refusal, manual-only items, and CLI
  propose → apply → re-verify.

## Hosted free assessment, paid API and MCP (#26, #22)

- `bundlebound/hosted.py` is a stdlib-only HTTP service: free upload/paste
  form, evidence multi-file upload, claim-level results with evidence excerpts
  and findings, `/example`, `/health`, deletion, bounded upload limits,
  in-memory 60-minute retention, no document text in logs, and no external
  model calls. Public deployment was not made because no hosting/payment
  authorization or credential was available in this run.
- Versioned API: `POST /api/v1/assessments`, `GET
  /api/v1/assessments/<id>`, `POST /api/v1/assessments/<id>/reverify`, `DELETE
  /api/v1/assessments/<id>`. Server-side `EntitlementStore`
  (`bundlebound/entitlements.py`) enforces bearer tokens, expiry, revocation,
  monthly quota, per-minute rate limits and tenant isolation. Configuration is
  `BUNDLEBOUND_API_TOKENS` (JSON list); no token is logged.
- `bundlebound/mcp.py` is a thin stdio MCP adapter over the same hosted API
  (`bundlebound_assess`, `bundlebound_get_assessment`,
  `bundlebound_reverify_assessment`), with no second engine or permission path.
- Tests: `tests/test_hosted.py` 7/7 pass (free example/upload/validation/
  delete, invalid/expired/revoked tokens, quota/rate limits, tenant isolation,
  reverify, MCP adapter and paid-token error path).
- Remaining gaps: no public deployment, no live checkout/payment gateway
  integration, and no MCP registration in a client.

## Preserved synthetic results

- `benchmark/fixtures/adversarial.json`: v0.1.0 P/R/F1 0.4643; main
  deterministic 1.000; mutations 8/8.
- `benchmark/fixtures/heldout.json`: v0.1.0 0.4737/0.5625/0.5143 (2 labels
  unmapped); main deterministic 1.000; mutations 8/8.

## What is not established

- No external/LLM provider was evaluated; zero external inference calls and
  A$0 inference spend were used.
- No independent human review of labels was performed.
- SciFact precision thresholds fail; prose verification is not presented as
  generally useful.
- The hosted service has not been publicly deployed or connected to billing.
- Source credibility/authority assessment remains deferred; supplied provenance
  and tags are preserved.

## Reproduction

```bash
cd /path/to/bundlebound
python3 -m unittest discover -s tests -v

# Author-labelled dev / held-out (current engine = post-hoc run 3)
python3 -m benchmark.evaluate \
  --fixtures benchmark/fixtures/realistic_dev.json \
  --out benchmark/results/realistic_dev.json
python3 -m benchmark.evaluate \
  --fixtures benchmark/fixtures/realistic_heldout.json \
  --prereg benchmark/preregistration.json \
  --out benchmark/results/realistic_heldout.json

# Independent public SciFact dev (pre-registered result is scifact_dev.json;
# current engine output is scifact_dev_posthoc.json)
python3 -m benchmark.scifact_eval \
  --prereg benchmark/preregistration.json \
  --out benchmark/results/scifact_dev_posthoc.json

# Contextual findings evaluation (#21)
python3 -m benchmark.context_eval

# Value gate (abstention stop rule)
python3 -m benchmark.value_gate \
  --evaluation benchmark/results/realistic_heldout.json \
  --evaluation benchmark/results/scifact_dev_posthoc.json \
  --out benchmark/results/value_gate.json

# Existing synthetic harness
python3 -m benchmark.harness --engine both --out benchmark/results
python3 -m benchmark.harness --engine both \
  --fixtures benchmark/fixtures/heldout.json --out benchmark/results
```
