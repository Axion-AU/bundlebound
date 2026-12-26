# Verdict-level evaluation (AX-218 / bundlebound #23, #24)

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

| Set / engine | Accuracy | Macro F1 | Supported P / R | Contradicted P / R | Conflicted P / R | False acceptance | Useful resolution |
|---|---:|---:|---:|---:|---:|---:|---:|
| dev · deterministic_only | 0.745 | 0.759 | 1.00 / 0.727 | 1.00 / 0.647 | 1.00 / 0.750 | 0/29 (0.0%) | 0.529 |
| dev · candidate_lexical_adopted | 1.000 | 1.000 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0/29 (0.0%) | 0.765 |
| dev · control abstain-all | 0.157 | 0.068 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0/29 (0.0%) | 0.000 |
| dev · control accept-all | 0.431 | 0.151 | 0.43 / 1.00 | 0.00 / 0.00 | 0.00 / 0.00 | 29/29 (100%) | 1.000 |
| held-out run 1 (pre-registered) · deterministic_only | 0.641 | 0.619 | 1.00 / 0.724 | 1.00 / 0.500 | 1.00 / 0.500 | 0/35 (0.0%) | 0.531 |
| held-out run 1 (pre-registered) · candidate_lexical_adopted | 0.922 | 0.929 | 0.879 / 1.00 | 1.00 / 0.808 | 0.80 / 1.00 | **4/35 (11.4%)** | 0.844 |
| held-out run 2 (post-hoc bug fixes) · deterministic_only | 0.719 | 0.671 | 1.00 / 0.724 | 1.00 / 0.692 | 1.00 / 0.500 | 0/35 (0.0%) | 0.609 |
| held-out run 2 (post-hoc bug fixes) · candidate_lexical_adopted | 1.000 | 1.000 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0/35 (0.0%) | 0.859 |
| held-out · control abstain-all | 0.078 | 0.036 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0/35 (0.0%) | 0.000 |
| held-out · control accept-all | 0.453 | 0.156 | 0.45 / 1.00 | 0.00 / 0.00 | 0.00 / 0.00 | 35/35 (100%) | 1.000 |

### Honest note on the held-out run

The pre-registered held-out run is **run 1** (`benchmark/results/realistic_heldout_run1.json`).
It **failed** the pre-registered false-acceptance limit (11.4% > 5%). Its four
false acceptances exposed two general engine bugs:

1. Small integers (`three`/`four`, `two`/`three`, `six`/`eight`) were excluded
   from the provider and conflict quantity signatures, so a claim could be
   "supported" despite disagreeing with a small-number source value.
2. A semantic-provider support judgement could override a deterministic
   `entity_attribution_mismatch` error.

Both were fixed in the shared engine (not by editing the held-out fixture), and
run 2 (`benchmark/results/realistic_heldout.json`) passed every pre-registered
threshold. Because the fixes happened after seeing run 1, **run 2 is post-hoc
and is not presented as the pre-registered held-out result**; the threshold
check on run 2 is reported alongside run 1's failure. The held-out fixture was
not modified between runs. Calibration/selective curve on run 2: all 59
decisive predictions were correct; confidence bins 0.7–0.8 (n=4, mean 0.766),
0.8–0.9 (n=16, mean 0.832) and 0.9–1.0 (n=39, mean 1.000) all had empirical
accuracy 1.000. With n=64 author-labelled claims this calibration is
suggestive only.

## Independent public prose set: SciFact dev

`benchmark/scifact_eval.py` downloads the official SciFact release, retrieves
top-5 abstracts from the full 5,183-abstract corpus with the engine, and
verifies each of the 300 dev claims against only those abstracts. Gold labels
are the official SciFact annotations: 124 supported, 64 contradicted, 112
insufficient. Retrieval recall@5 against `cited_doc_ids` was 0.690.

| Engine | Accuracy | Macro F1 | Supported P / R | Contradicted P / R | Conflicted P / R | False acceptance | Useful resolution |
|---|---:|---:|---:|---:|---:|---:|---:|
| deterministic_only | 0.323 | 0.212 | 0.520 / 0.105 | 0.193 / 0.250 | 0.00 / 0.00 | 12/176 (6.8%) | 0.360 |
| candidate_lexical_adopted | 0.350 | 0.266 | 0.647 / 0.177 | 0.250 / 0.625 | 0.00 / 0.00 | 12/176 (6.8%) | 0.647 |

Per-verdict counts for the candidate: supported 22 TP / 12 FP / 102 FN;
contradicted 40 TP / 120 FP / 24 FN; conflicted 0 TP / 13 FP; insufficient
43 TP / 46 FP / 69 FN.

**Pre-registered SciFact thresholds were NOT met**:

- supported precision 0.647 < required 0.70 — **FAIL**
- contradicted precision 0.250 < required 0.50 — **FAIL**
- supported recall 0.177 ≥ 0.10 — pass
- useful resolution 0.647 ≥ 0.05 — pass
- false acceptance 0.068 ≤ 0.10 — pass

The candidate resolves 22/124 (17.7%) of supported SciFact claims and detects
40/64 (62.5%) of contradictions, versus 13/124 and 16/64 for deterministic-only,
but its contradiction precision is poor (120 false contradictions). It does not
add false acceptances over the deterministic baseline (both 12/176). The
lexical provider is not reliable enough on scientific paraphrase, negation and
entity-rich abstracts to be called a general semantic verifier.

## Preserved synthetic results

The existing synthetic harness still reports:
- `benchmark/fixtures/adversarial.json`: v0.1.0 P/R/F1 0.4643; main
  deterministic 1.000; mutations 8/8.
- `benchmark/fixtures/heldout.json`: v0.1.0 0.4737/0.5625/0.5143 (2 labels
  unmapped); main deterministic 1.000; mutations 8/8.

These are unchanged synthetic engineering checks, not real-world accuracy.

## What is not established

- No external/LLM provider was evaluated; zero external inference calls and
  A$0 inference spend were used.
- No independent human review of labels was performed.
- Omissions and selective quotation (#21) were not implemented or evaluated.
- Source credibility/authority assessment is deferred; only supplied
  provenance and tags are preserved.
- The SciFact failures above are the current limit of evidence-grounded
  prose verification: a deterministic lexical baseline improves recall but
  does not meet precision requirements on scientific prose.

## Reproduction

```bash
cd /path/to/bundlebound
python3 -m unittest discover -s tests -v

# Pre-registered held-out run (current code = run 2; run 1 evidence is checked in)
python3 -m benchmark.evaluate \
  --fixtures benchmark/fixtures/realistic_heldout.json \
  --prereg benchmark/preregistration.json \
  --out benchmark/results/realistic_heldout.json

# Development set (tuning split)
python3 -m benchmark.evaluate \
  --fixtures benchmark/fixtures/realistic_dev.json \
  --out benchmark/results/realistic_dev.json

# Independent public SciFact dev (downloads ~3 MB to benchmark/data_cache)
python3 -m benchmark.scifact_eval \
  --prereg benchmark/preregistration.json \
  --out benchmark/results/scifact_dev.json

# Existing synthetic harness
python3 -m benchmark.harness --engine both --out benchmark/results
python3 -m benchmark.harness --engine both \
  --fixtures benchmark/fixtures/heldout.json --out benchmark/results
```
