# Bundlebound baseline reconciliation (AX-218, 27 December 2026)

This document reconciles the three Bundlebound implementations that existed on
27 December 2026 and records exactly what may be combined. The short answer:
**do not combine their numbers**. They are different engines, with different
verdict semantics and different datasets.

## The three engines

| Engine | Where it lives | Version / release | What it does | Status |
|---|---|---|---|---|
| Original checker | Git tag `v0.1.0` (`afb585f5906c72c841714a9854c47139cc4dbdf0`), preserved unchanged in `bundlebound/legacy.py` (Git blob `467d95cae3693530cef90867166712c958017d7b`, identical to the tag's `bundlebound.py`) | **v0.1.0**, published GitHub release; the only release/tag on the public repository | Value-level, bag-of-number/quote/date/link/table checker; no claim outcomes, coverage or evidence provenance | Published, superseded by main's engine |
| Public main engine | `main` at `d51260c` (v0.2.0 development preview) | **v0.2.0** development preview (no v0.2.0 tag or release exists) | Claim-level evidence engine: typed quantities/dates/quotes/tables, immutable source versions and passages, explicit outcomes and coverage, policy gates, optional advisory semantic providers | This branch's base; bumped to 0.2.1 for this work |
| Strict research engine | Local assurance snapshot only (`.../cache/bundlebound-assure.PJBkEFs5/v030/bundlebound/__init__.py`, `__version__ = "0.3.0"`); **not present in any public Git branch or tag** | **v0.3.0** research evaluation | Requires complete passage equality for deterministic prose support; adds SQLite evidence persistence, table assurance, local NLI hooks; strict SciFact evaluation | Not released, not in the public repository |

The v0.3.0 snapshot's own report records that it is anchored to public commit
`3eeaa4c64b68672991efaac44b2cb2c5dd0dd5e2` (the v0.2.0 rebuild) with local
changes. Therefore the "v0.3.0 evaluation" figures on the website and in the
snapshot's report describe an evaluation implementation that a user cannot
check out from GitHub.

## What each evaluation actually measured

| Evidence | Engine | Dataset / denominator | Labels and semantics | Result |
|---|---|---|---|---|
| `benchmark/results/benchmark_adversarial.json` | v0.2.0 main (and frozen v0.1.0 functions) | 15 synthetic adversarial cases, 60 labelled claims | Binary `valid`/`invalid`; `invalid` includes contradicted, insufficient, ambiguous, unchecked | v0.1.0 P/R/F1 0.4643; main deterministic 1.000/1.000/1.000; mutations 8/8 |
| `benchmark/results/benchmark_heldout.json` | v0.2.0 main | 10 synthetic held-out cases, 42 labelled claims (2 labels were unmapped and dropped by the historical harness) | Same binary mapping | v0.1.0 0.4737/0.5625/0.5143; main deterministic 1.000/1.000/1.000 |
| `benchmark/results/dataset_semantic_eval.json` (historical) | v0.2.0 main | 8 hand-written prose claims | Binary mapping: insufficient counted as "invalid" | Deterministic 0.625 P / 1.000 R; lexical adopted 1.000 P/R |
| Snapshot `benchmark/results/assurance/scifact-v030.json` (local snapshot; copied into `docs/` context only) | v0.3.0 strict research engine | Official SciFact dev, 300 claims; top-5 full abstracts from the BEIR SciFact corpus (5,183 abstracts) | Three-way gold: 124 SUPPORT, 64 CONTRADICT, 112 insufficient; 296/300 exactly mapped | **0/300 decisive outcomes**: 0/176 non-SUPPORT claims falsely accepted, 0/124 SUPPORT claims accepted, 123 SUPPORT + 64 CONTRADICT + 109 insufficient abstained, 4 unmapped |
| `benchmark/results/scifact_dev.json` (this branch) | v0.2.1 candidate on main + deterministic offline lexical provider | Same official SciFact dev release, 300 claims, top-5 retrieved abstracts | Same three-way gold mapping; unmapped counted wrong | Candidate: 12/176 false accepts (6.8%), supported P/R 0.647/0.177, contradicted P/R 0.250/0.625, 64.7% useful resolution. See `docs/EVALUATION.md`; SciFact precision thresholds were **not** met |

### Why the public v0.3 evaluation abstained on everything

The v0.3.0 snapshot changed deterministic prose support to require complete
passage equality. A paraphrase such as "The scheme enrolled four thousand
households" against "The scheme enrolled 4,000 households" does not satisfy
complete passage equality, so every mapped SciFact claim fell back to
`insufficient_evidence`. Its zero false-acceptance count is therefore not
evidence of useful classification: the engine made no decisions. The strict
engine's abstention rate was 296/296 mapped claims.

## Reproduced on this host (27 December 2026)

Run from the public `main` checkout (`d51260c`) before this branch's engine
changes:

```bash
python3 -m unittest discover -s tests        # 66 tests OK
python3 -m benchmark.harness --engine both --out /tmp/bb-repro
python3 -m benchmark.harness --engine both \
  --fixtures benchmark/fixtures/heldout.json --out /tmp/bb-repro
```

Results matched the checked-in JSON exactly: adversarial v0.1.0 0.4643 F1,
main 1.000; held-out v0.1.0 0.5143, main 1.000, 2 unmapped; mutations 8/8.
Running the extracted `v0.1.0` tag code directly against the same fixtures
also gave 0.4643 and 0.5143, confirming `bundlebound/legacy.py` reproduces the
release.

## Conclusion / what not to claim

- **v0.1.0** is what the README tells a new user to install; it is the legacy
  checker, not the claim-level engine.
- **main** is an unreleased v0.2.0 development preview (now 0.2.1 on this
  branch). Its synthetic scores are not real-world accuracy.
- **v0.3.0** is a separate, unreleased research evaluation that abstained on
  all mapped SciFact prose claims. Its "0/176 false accepts" must never be
  presented as evidence of useful verification without the 0/124 supported
  claims accepted in the same sentence.
- **New evaluation numbers** in `docs/EVALUATION.md` use the public main engine
  (v0.2.1) and a verdict-level protocol: supported, contradicted, conflicted and
  insufficient are scored separately; unmapped and abstained claims stay in the
  denominator; abstain-all and accept-all controls are reported.
