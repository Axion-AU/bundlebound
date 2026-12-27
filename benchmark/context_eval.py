"""Evaluate evidence-backed contextual findings (#21).

Usage:
    python3 -m benchmark.context_eval \
        --fixtures benchmark/fixtures/context_eval.json \
        --out benchmark/results/context_eval.json
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import bundlebound as bb
from bundlebound.context import context_findings
from bundlebound.documents import parse_document_text

CONTEXT_CODES = {
    "qualification_omitted", "selective_quotation", "scope_mismatch",
    "unsupported_causal_inference",
}


def evaluate(fixtures: Path) -> dict[str, Any]:
    data = json.loads(fixtures.read_text())
    cases = data["cases"]
    started = time.perf_counter()
    tp = fp = fn = tn = 0
    rows = []
    for case in cases:
        store = bb.create_store()
        for s in case["sources"]:
            store.add(id=s["id"], text=s["text"], fmt=s.get("format", "text"))
        doc = parse_document_text(case["document"], f"{case['id']}.md", "markdown")
        report_on = bb.verify_document(
            doc, store, semantic=bb.LexicalEntailmentProvider(),
            config={"semantic": {"adopt": True},
                    "context": {"enabled": True}})
        report_off = bb.verify_document(
            doc, store, semantic=bb.LexicalEntailmentProvider(),
            config={"semantic": {"adopt": True},
                    "context": {"enabled": False}})
        on_outcomes = [a.outcome.value for a in report_on.assessments]
        off_outcomes = [a.outcome.value for a in report_off.assessments]
        for label in case["labels"]:
            assessment = next(
                (a for a in report_on.assessments
                 if label["match"] in a.claim.text
                 and a.claim.kind.value != "link"), None)
            detected = sorted({
                f.code for f in (assessment.findings if assessment else [])
                if f.code in CONTEXT_CODES})
            expected = sorted(set(label.get("expected_codes") or []))
            c_tp = len(set(detected) & set(expected))
            c_fp = len(set(detected) - set(expected))
            c_fn = len(set(expected) - set(detected))
            if not expected and not detected:
                tn += 1
            tp += c_tp
            fp += c_fp
            fn += c_fn
            rows.append({
                "case": case["id"], "category": case["category"],
                "match": label["match"],
                "expected_codes": expected, "detected_codes": detected,
                "verdict_preserved": on_outcomes == off_outcomes,
                "outcome": assessment.outcome.value if assessment else None,
            })
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall else 0.0)
    return {
        "protocol": "context_eval_v1",
        "engine_version": bb.__version__,
        "fixture_set": str(fixtures),
        "cases": len(cases),
        "labels": len(rows),
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "verdict_preserved_all": all(r["verdict_preserved"] for r in rows),
        "runtime_seconds": round(time.perf_counter() - started, 4),
        "provenance": data.get("provenance", ""),
        "limitations": [
            "Author-labelled synthetic examples, not independent human annotation.",
            "Rule-based detector covers explicit qualifiers, selective quotation, "
            "universal-vs-subset scope and association-vs-causation only; "
            "general omission and misleading-comparison detection is not claimed.",
            "Immaterial qualifiers can be flagged (see the disclosed counterexample).",
        ],
        "per_label": rows,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fixtures", type=Path,
                    default=Path("benchmark/fixtures/context_eval.json"))
    ap.add_argument("--out", type=Path,
                    default=Path("benchmark/results/context_eval.json"))
    args = ap.parse_args(argv)
    result = evaluate(args.fixtures)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(f"context eval: {result['labels']} labels, "
          f"TP={result['tp']} FP={result['fp']} FN={result['fn']} "
          f"TN={result['tn']} precision={result['precision']} "
          f"recall={result['recall']} f1={result['f1']} "
          f"verdict_preserved_all={result['verdict_preserved_all']}")
    for row in result["per_label"]:
        if row["detected_codes"] != row["expected_codes"]:
            print(f"  MISM {row['case']} ({row['category']}): "
                  f"expected={row['expected_codes']} "
                  f"detected={row['detected_codes']}")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
