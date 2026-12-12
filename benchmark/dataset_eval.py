"""Run the evaluation harness on public-dataset adapters.

Usage: python3 -m benchmark.dataset_eval --dataset scifact --limit 300
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import bundlebound as bb
from benchmark.harness import score, summarise
from benchmark.adapters import scifact, ragtruth, true_adapter, finqa

DATASETS = {"scifact": scifact, "ragtruth": ragtruth, "true": true_adapter,
            "finqa": finqa}


def run(cases, semantic=None, legacy=True, adopt=False):
    out = {}
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        if legacy:
            from benchmark.harness import run_legacy
            try:
                out["original_v0_1_0"] = score(cases, "legacy",
                    lambda c, _: run_legacy(c, d))
            except Exception as exc:
                out["original_v0_1_0"] = {"error": f"{type(exc).__name__}: {exc}"}
        def improved(c, _):
            import bundlebound as bb
            from bundlebound.documents import parse_document_text
            store = bb.create_store()
            for s in c["sources"]:
                store.add(id=s["id"], text=s["text"], fmt="text")
            doc = parse_document_text(c["document"], c["id"], "markdown")
            report = bb.verify_document(doc, store, semantic=semantic,
                                        config={"semantic": {"adopt": adopt}})
            return {"report": report,
                    "claims": {a.claim.id: a for a in report.assessments},
                    "coverage": report.coverage.public()}
        out[("improved_semantic_adopted" if adopt else "improved_deterministic") if semantic is None else ("improved_semantic_adopted" if adopt else "improved_semantic")] = score(
            cases, "improved", improved)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", choices=DATASETS, required=True)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--csv", type=Path, help="TRUE: path to standardised CSV")
    ap.add_argument("--semantic", choices=("none", "lexical-local"), default="none")
    ap.add_argument("--adopt-semantic", action="store_true")
    ap.add_argument("--out", type=Path, default=Path("benchmark/results"))
    args = ap.parse_args(argv)
    mod = DATASETS[args.dataset]
    if args.dataset == "scifact":
        cases = mod.load(args.data_dir)[:args.limit]
    elif args.dataset == "true":
        cases = mod.load(args.csv, args.limit)
    else:
        cases = mod.load(args.limit)
    sem = bb.LexicalEntailmentProvider() if args.semantic == "lexical-local" else None
    results = run(cases, semantic=sem, adopt=args.adopt_semantic)
    results["dataset"] = args.dataset
    results["split"] = "dev" if args.dataset in ("scifact", "finqa") else "test"
    results["cases"] = len(cases)
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / f"dataset_{args.dataset}_{args.semantic}.json"
    out.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({k: v for k, v in results.items()
                      if isinstance(v, dict) and "precision" in v}, indent=2))
    print("wrote", out)


if __name__ == "__main__":
    main()
