"""Independent SciFact dev evaluation with full-corpus retrieval.

Uses the official SciFact release (CC BY 4.0 claims; ODC-By 1.0 corpus):
  https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz
No dataset content is committed.  The official dev labels are kept as
supported / contradicted / insufficient (SUPPORT / CONTRADICT / no evidence).
The engine retrieves top-5 abstracts from the full 5,183-abstract corpus and
verifies the claim against only those abstracts; gold evidence sentences are
never used as input or for ranking.

Usage:
    python3 -m benchmark.scifact_eval \
        --prereg benchmark/preregistration.json \
        --out benchmark/results/scifact_dev.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
import time
from pathlib import Path
from typing import Any

import bundlebound as bb
from benchmark.adapters.base import CACHE, fetch
from benchmark.evaluate import check_thresholds, git_commit, score
from bundlebound.documents import parse_document_text

DATA_URL = "https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz"


def ensure_data(data_dir: Path | None = None) -> Path:
    if data_dir is not None:
        return data_dir
    archive = fetch(DATA_URL, CACHE / "scifact" / "data.tar.gz")
    target = CACHE / "scifact" / "data"
    if not (target / "claims_dev.jsonl").exists():
        target.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive) as tf:
            tf.extractall(CACHE / "scifact", filter="data")
    return target


def load_dataset(data_dir: Path) -> tuple[dict[str, str], list[dict[str, Any]]]:
    corpus: dict[str, str] = {}
    with (data_dir / "corpus.jsonl").open() as fh:
        for line in fh:
            row = json.loads(line)
            title = row.get("title") or ""
            abstract = row.get("abstract")
            if isinstance(abstract, list):
                abstract = " ".join(str(x) for x in abstract)
            text = (title + "\n\n" + str(abstract or "")).strip()
            corpus[str(row["doc_id"])] = text
    claims = [json.loads(line)
              for line in (data_dir / "claims_dev.jsonl").read_text().splitlines()
              if line.strip()]
    return corpus, claims


def gold_verdict(row: dict[str, Any]) -> str:
    labels = {e.get("label") for entries in (row.get("evidence") or {}).values()
              for e in entries}
    if labels == {"SUPPORT"}:
        return "supported"
    if labels == {"CONTRADICT"}:
        return "contradicted"
    if "SUPPORT" in labels and "CONTRADICT" in labels:
        return "conflicted"
    return "insufficient"


def predict_claim(claim: str, engine: str, corpus: dict[str, str],
                   retrieved: list[str]) -> dict[str, Any]:
    store = bb.create_store()
    for doc_id in retrieved:
        store.add(id=doc_id, text=corpus[doc_id], fmt="text")
    doc = parse_document_text(claim, "scifact_claim.txt", "text")
    if engine == "deterministic_only":
        report = bb.verify_document(
            doc, store, config={"semantic": {"adopt": False}})
    else:
        report = bb.verify_document(
            doc, store, semantic=bb.LexicalEntailmentProvider(),
            config={"semantic": {"adopt": True}})
    assessments = [a for a in report.assessments
                    if a.claim.kind.value != "link" and a.claim.text.strip() == claim.strip()]
    if len(assessments) != 1:
        return {"verdict": "unmapped", "confidence": 0.0,
                "outcome": None, "basis": "unmapped",
                "explanation": "claim was not mapped to exactly one assessment"}
    a = assessments[0]
    from benchmark.evaluate import OUTCOME_TO_VERDICT
    verdict = OUTCOME_TO_VERDICT.get(a.outcome.value, "insufficient")
    if a.basis.startswith("semantic:") and a.semantic is not None:
        confidence = float(a.semantic.confidence)
    elif verdict in {"supported", "contradicted", "conflicted"}:
        confidence = 1.0
    else:
        confidence = 0.0
    return {"verdict": verdict, "confidence": round(confidence, 4),
            "outcome": a.outcome.value, "basis": a.basis,
            "explanation": a.explanation}


def run(data_dir: Path, prereg: Path | None = None) -> dict[str, Any]:
    corpus, claims = load_dataset(data_dir)
    full_store = bb.create_store()
    for doc_id, text in corpus.items():
        full_store.add(id=doc_id, text=text, fmt="text")

    start = time.perf_counter()
    predictions = {"deterministic_only": {},
                    "candidate_lexical_adopted": {}}
    gold: dict[str, str] = {}
    unmapped_retrieval = 0
    retrieval_hits = {1: 0, 5: 0, 10: 0}
    retrieval_n = 0
    for row in claims:
        key = str(row["id"])
        claim = row["claim"]
        gold[key] = gold_verdict(row)
        passages = full_store.retrieve(claim, limit=25, max_chars=150_000)
        ranked = list(dict.fromkeys(p.source_id for p, _ in passages))
        relevant = set(str(d) for d in (row.get("cited_doc_ids") or []))
        if relevant:
            retrieval_n += 1
            for k in retrieval_hits:
                retrieval_hits[k] += int(bool(set(ranked[:k]) & relevant))
        retrieved = ranked[:5]
        if not retrieved:
            unmapped_retrieval += 1
        for engine in predictions:
            predictions[engine][key] = predict_claim(
                claim, engine, corpus, retrieved)
    elapsed = round(time.perf_counter() - start, 4)

    engines = {}
    for engine, preds in predictions.items():
        engines[engine] = {
            "runtime_seconds": elapsed if engine == "candidate_lexical_adopted" else None,
            "inference_cost_aud": 0.0,
            "external_inference_calls": 0,
            "metrics": score(gold, preds),
            "predictions": preds,
        }
    check = {"evaluated": False, "passed": None, "checks": []}
    if prereg is not None:
        config = json.loads(prereg.read_text())
        thresholds = (config.get("thresholds") or {}).get(
            "scifact_dev", {}).get("candidate")
        check = check_thresholds(
            engines["candidate_lexical_adopted"]["metrics"], thresholds)
    input_hash = ""
    for name in ("claims_dev.jsonl", "corpus.jsonl"):
        p = data_dir / name
        input_hash += f"{name}:{hashlib.sha256(p.read_bytes()).hexdigest()[:16]} "
    return {
        "protocol": "verdict_evaluation_v1",
        "engine_version": bb.__version__,
        "git_commit": git_commit(),
        "engine_configurations": {
            "deterministic_only": {"semantic_provider": "none",
                                     "semantic_adopt": False},
            "candidate_lexical_adopted": {"semantic_provider": "lexical-local",
                                            "semantic_adopt": True},
        },
        "dataset": "SciFact dev (official SciFact release)",
        "data_url": DATA_URL,
        "input_sha256_prefixes": input_hash.strip(),
        "corpus_abstracts": len(corpus),
        "cases": len(claims),
        "labelled_claims": len(gold),
        "retrieval": {
            "top_k": 5,
            "relevant_doc_source": "official cited_doc_ids",
            "claims_with_cited_docs": retrieval_n,
            "recall": {str(k): round(v / max(1, retrieval_n), 4)
                        for k, v in retrieval_hits.items()},
        },
        "engines": engines,
        "threshold_check": check,
        "evaluation_seconds": elapsed,
        "external_inference_cost_aud": 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--prereg", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--fail-on-threshold", action="store_true")
    args = ap.parse_args(argv)
    data_dir = ensure_data(args.data_dir)
    result = run(data_dir, args.prereg)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(f"SciFact dev: {result['cases']} claims, "
          f"{result['corpus_abstracts']} abstracts, "
          f"retrieval recall@5={result['retrieval']['recall']['5']}")
    for name in ("deterministic_only", "candidate_lexical_adopted"):
        m = result["engines"][name]["metrics"]
        print(
            f"{name:32s} acc={m['accuracy']:.3f} macroF1={m['macro_f1']:.3f} "
            f"P/R supported={m['supported_precision']:.2f}/"
            f"{m['supported_recall']:.2f} "
            f"contradicted={m['contradicted_precision']:.2f}/"
            f"{m['contradicted_recall']:.2f} "
            f"false_accept={m['false_acceptance_count']}"
            f"/{m['false_acceptance_denominator']} "
            f"resolved={m['useful_resolution_rate']:.2f}")
    if result["threshold_check"].get("evaluated"):
        print(f"pre-registered thresholds passed: "
              f"{result['threshold_check']['passed']}")
    if args.out:
        print(f"wrote {args.out}")
    if args.fail_on_threshold and result["threshold_check"].get("passed") is False:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
