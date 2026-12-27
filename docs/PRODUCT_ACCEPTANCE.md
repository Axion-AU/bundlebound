# Product acceptance: value gate v2 and the abstention stop rule

**Authority:** GM decision, 27 December 2026 (AX-218), following the
Strategist challenge `01a2b4d5-3ba6-7bd8-a82b-4bb205c5211b`. This is a
product acceptance rule, not a benchmark format.

## Scope of value gate v2

The headline job is now **deterministic evidence checking only**:
numbers, currency/units (including sign and magnitude), dates and reporting
periods, verbatim quotations, attribution, table arithmetic/derived
calculations, and links/JSON structure — checking a supplied document against
supplied evidence.

Explicit non-goals, kept out of marketing and paid offers:

- general prose or semantic verification (research-only; no marketing or paid
  CTA)
- omissions beyond explicit evidence clauses
- scientific/biomedical claims (SciFact remains a failed research record with
  unchanged labels and thresholds)
- source credibility scoring

## The rule (fail-closed)

1. If an honest evaluation shows the engine cannot perform the headline job,
   the product is not marketable for that job. A limitation that empties the
   value proposition blocks launch rather than qualifying it.
2. Every evaluation supplied to the gate must be marked
   `evidence_phase: "pre_registered"` and carry a `preregistration_sha256`
   matching the supplied pre-registration file. **Post-hoc or unlabelled
   evidence fails the gate.**
3. Every pre-registered threshold check must have run and passed.
4. An abstain-all result (zero supported resolution) always triggers the stop
   rule, regardless of false-acceptance counts.
5. If the gate fails: no marketing or paid CTA for the headline job. Permitted
   outcomes are a research note or a narrower page that promises only the
   demonstrated deterministic job with a worked before/after example.
6. Prose verification remains research-only with no marketing or paid CTA in
   either case.

## Implementation

- `benchmark/value_gate.py` (`evaluate_value_gate`, CLI below).
- `benchmark/preregistration_v2.json` — first narrowed protocol. Its pre-registered
  run failed (`benchmark/results/narrow_eval_v2_run1.json`): precision 0.900,
  seeded detection recall 1.000, false-flag rate 0.111 (3 of 27 controls),
  supported resolution 0.889. It found two general defects (mid-sentence
  function words counted as attribution entities; attribution read a truncated
  evidence excerpt; exact quantity lookup truncated at 8 passages) and a corpus
  filter that admitted RFC cross-reference/BNF sentences.
- `benchmark/preregistration_v3.json` — fresh pre-registered protocol with
  the same thresholds and labels rule, after those fixes and with cross-reference
  sentences excluded.
- `benchmark/narrow_eval.py` — deterministic mutation generator over real open
  documents (pinned RFC 2616, CPython v3.13.0 README, requests v2.32.3 README,
  plus Bundlebound's own MIT docs/examples) and mechanical labels: one exact
  control plus one seeded error per case for number/currency, date, quote,
  attribution, table and link checks.

```bash
python3 -m benchmark.narrow_eval \
  --prereg benchmark/preregistration_v3.json \
  --out benchmark/results/narrow_eval.json

python3 -m benchmark.value_gate \
  --prereg benchmark/preregistration_v3.json \
  --evaluation benchmark/results/narrow_eval.json \
  --out benchmark/results/value_gate.json
```

## Current result — pre-registered narrow run (v3)

`benchmark/results/narrow_eval.json` (54 cases: 27 controls + 27 seeded
errors), SHA-256 of pre-registration
`66c73a4ba3e46ac9419524d2cd752b8b669dc80e3d3f927cc2c3cb515e62f938`:

| Metric | Result | Threshold |
|---|---:|---:|
| Precision | 1.000 | >= 0.90 |
| Seeded-error detection recall | 1.000 | >= 0.90 |
| False-flag rate on correct controls | 0.000 | <= 0.05 |
| Supported resolution rate | 1.000 | >= 0.85 |
| Unmapped labels | 0 | = 0 |

Per-check case counts (each check has equal controls and seeded errors, all
1.000 precision / 1.000 seeded recall / 0.000 false-flag rate):
number/currency 10+10, date 3+3, quote 6+6, attribution 2+2, table 2+2,
link 4+4.

`benchmark/results/value_gate.json` records **PASS** for the narrow
deterministic headline job (`deterministic_evidence_checks`), with
`prose_research_only: true` and
`prose_marketing_or_paid_cta_allowed: false`.

## Limits of this evidence

- The narrow corpus is small (54 cases) and mutations are mechanical; this is
  not a population accuracy estimate and does not prove general-document
  usefulness.
- Quote controls are real document sentences used as quotations; speaker
  attribution semantics are not tested.
- The free MIT local tool and local API remain available regardless of the
  gate; the gate governs public marketing and paid offers.
- **v0.2.1** is tagged/released (27 December 2026) and the free deterministic
  hosted assessment is live at https://bundlebound.axionventures.com.au. The
  public page pin to v0.2.1 is handled in axion-website PR #285. The paid
  API/MCP is built and locally tested but is not publicly enabled or on sale.
