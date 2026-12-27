# Product acceptance: the abstention stop rule (value gate)

**Authority:** GM decision, 27 December 2026 (AX-218), adopting recommendation 3
of the Bundlebound pre-mortem. This is a product acceptance rule, not a
benchmark format.

## Rule

If an honest evaluation shows the engine cannot perform the headline job, the
product is **not marketable for that job**. A limitation that empties the value
proposition blocks launch; it is never a footnote beside a purchase CTA.

- **Headline job:** verify ordinary prose claims in a document against
  supplied evidence.
- **If the gate fails:** no marketing or paid CTA for the headline job. The
  permitted outcomes are:
  1. a research note; or
  2. a narrower product page that promises only the demonstrated job
     (numeric/currency/unit/sign/magnitude, dates, quotations, attribution,
     table totals, reproducible derivations, relative links and JSON
     structure) with a worked before/after example.
- **If the gate passes:** a full product page and paid offer may be considered,
  subject to the evidence still being honest and reproducible.
- **Absent or untested evaluation = unproven = stop.** The gate is fail-closed.
- **Abstain-all always triggers the stop rule**, regardless of a zero
  false-acceptance count.

## Implementation

`benchmark/value_gate.py` (`evaluate_value_gate`, CLI below) reads verdict-level
evaluation result files (`benchmark/evaluate.py` / `benchmark/scifact_eval.py`).
It requires every supplied evaluation to have a passing pre-registered
threshold check (`benchmark/preregistration.json`) and no abstain-all result.

```bash
python3 -m benchmark.value_gate \
  --evaluation benchmark/results/realistic_heldout.json \
  --evaluation benchmark/results/scifact_dev.json \
  --out benchmark/results/value_gate.json
```

`--fail-on-stop` exits 2 when the stop rule is triggered.

## Current result (27 December 2026)

`benchmark/results/value_gate.json`:

- **Gate: STOP** — `narrow_deterministic_evidence_check_only`
- Blocking reason: SciFact dev thresholds failed. The pre-registered run had
  `supported_precision` 0.647 < 0.70 and `contradicted_precision` 0.250 <
  0.50; the current engine's post-hoc SciFact run has `supported_precision`
  0.480, `contradicted_precision` 0.273 and `supported_recall` 0.097 < 0.10.
  See `docs/EVALUATION.md`.
- `marketing_allowed_for_headline_job`: **false**
- `paid_cta_allowed_for_headline_job`: **false**

Therefore Bundlebound's public surface must describe only the demonstrated
deterministic job with a worked example, or be a labelled research note. It must
not market prose verification or a paid offer for it until the gate passes.

The real held-out result (run 2, post-hoc) passed its thresholds, but the gate
is an AND across all supplied evaluations: one failing independent evaluation
is enough to stop. Held-out run 1's false-acceptance failure and the SciFact
precision failure are described in `docs/EVALUATION.md`.
