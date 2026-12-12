# Benchmark datasets and licences

No dataset content is committed to this repository. Adapters download on
demand into `benchmark/data_cache/` and preserve official splits.

| Dataset | Version / source | Licence | Official split used | Adapter | Notes |
|---|---|---|---|---|---|
| SciFact | `release/latest` tarball (`scifact.s3-us-west-2.amazonaws.com`) | claims CC BY 4.0; corpus ODC-By 1.0; code Apache-2.0 | `dev` (300 claims) | `benchmark/adapters/scifact.py` | Test labels are withheld upstream. Evidence sentences come from published annotations. |
| RAGTruth | GitHub `ParticleMedia/RAGTruth`, 2024-02 data | MIT (upstream corpora may impose separate terms) | `test`, `quality=good` | `benchmark/adapters/ragtruth.py` | Group by `source_id` to avoid leakage; span-to-sentence mapping is approximate. |
| FinQA | GitHub `czyssrs/FinQA` | MIT (project page also states CC BY 4.0; CDLA-Permissive source tables) | `dev` (883) | `benchmark/adapters/finqa.py` | Numeric reasoning, not fact verification; adapter is a structural smoke test. Known upstream label-leakage note (2022/05). |
| TRUE | GitHub `google-research/true` | Code Apache-2.0; source datasets retain their own terms | standardised `valid`/`dev` CSVs | `benchmark/adapters/true_adapter.py` | Requires separate manual corpus download; pooled FEVER/VitaminC have documented leakage. |
| AttributionBench | HF `osunlp/AttributionBench` | apache-2.0 (upstream sources vary) | `dev` / `test` | not yet implemented | ID and OOD splits must be reported separately. |

## Comparable engines (reviewed, not redistributed)

All six are MIT-licensed: `fc0web/grounded`, `yuh-zha/AlignScore`,
`aberaio/sourcecheck`, `hearthresearch/citefact`, `vbcdng/claim-grounding`,
`Robinfxa/citation-grounding-verifier`.

- **grounded** is the closest analogue: zero-dependency, offline, typed literal
  claim checks with exit 2 for "check did not run". Bundlebound adopts its
  fail-safe exit semantics and typed-claim separation.
- **sourcecheck** contributes the resolve-source-before-judging order, explicit
  `not_verifiable` verdict, reason codes and calibrated abstention idea.
- **citefact** contributes cost-ordered checks (deterministic before model),
  evidence quote + reasoning on every judgement, and content-addressed caching.
- **citation-grounding-verifier** contributes the entailment / same-scope
  refutation / unresolved-conflict contract and bounded evaluation with
  verdict-blind matching.
- **AlignScore** (RoBERTa 125M/355M, PyTorch) is a genuine learned entailment
  metric; adopting it would add a model download and GPU/CPU inference, so it
  was not bundled. The optional provider interface can host it later.

No external model judgement is included in the headline results; no paid
service was used.
