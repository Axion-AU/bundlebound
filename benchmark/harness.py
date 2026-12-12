"""Reproducible evaluation harness.

Runs an engine over labelled adversarial cases plus mutation tests, and reports
precision / recall / F1 / FPR / FNR / coverage per category and overall.

Usage:
    python3 -m benchmark.harness --engine both --out benchmark/results/
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any, Callable

import bundlebound as bb
from bundlebound import legacy
from bundlebound.claims import extract_claims
from bundlebound.documents import parse_document_text
from bundlebound.models import Outcome

HERE = Path(__file__).parent
FIXTURES = HERE / "fixtures" / "adversarial.json"
INVALID_OUTCOMES = {Outcome.INSUFFICIENT_EVIDENCE, Outcome.UNCHECKED,
                    Outcome.CONTRADICTED, Outcome.AMBIGUOUS,
                    Outcome.SEMANTICALLY_CONTRADICTED}


def load_cases(path: Path = FIXTURES) -> list[dict[str, Any]]:
    return json.loads(path.read_text())["cases"]


def run_improved(case: dict[str, Any]) -> dict[str, Any]:
    store = bb.create_store()
    for s in case["sources"]:
        store.add(id=s["id"], text=s["text"], fmt="text")
    doc = parse_document_text(case["document"], f"{case['id']}.md", "markdown")
    report = bb.verify_document(doc, store)
    return {"report": report,
            "claims": {a.claim.id: a for a in report.assessments},
            "coverage": report.coverage.public()}


def run_legacy(case: dict[str, Any], directory: Path) -> dict[str, Any]:
    doc_path = directory / f"{case['id']}.md"
    doc_path.write_text(case["document"])
    source_paths = []
    for s in case["sources"]:
        p = directory / f"{s['id']}.md"
        p.write_text(s["text"])
        source_paths.append(p)
    report = legacy.verify(doc_path, source_paths)
    by_line: dict[int, list[dict[str, Any]]] = {}
    for f in report["findings"]:
        if f.get("line"):
            by_line.setdefault(f["line"], []).append(f)
    return {"report": report, "by_line": by_line,
            "coverage": {"mechanical_coverage": None}}


def predict(case: dict[str, Any], runner: str, result: dict[str, Any]) -> dict[str, str]:
    """Map labels to predictions: 'valid' or 'invalid'."""
    doc = parse_document_text(case["document"], f"{case['id']}.md", "markdown")
    claims = extract_claims(doc)
    preds: dict[str, str] = {}
    for label in case["labels"]:
        match = label["match"]
        claim = next((c for c in claims if match in c.text), None)
        if claim is None:
            preds[match] = "unmapped"
            continue
        if runner == "improved":
            assessment = result["claims"].get(claim.id)
            if assessment is None:
                assessment = next((a for a in result["claims"].values()
                                   if a.claim.text == claim.text), None)
            preds[match] = "invalid" if (assessment and assessment.outcome in INVALID_OUTCOMES) \
                else "valid"
        else:
            findings = result["by_line"].get(claim.location.line, [])
            strong = [f for f in findings
                      if f.get("severity") in ("error", "warning")
                      and f.get("check") not in ("citation_missing",)]
            preds[match] = "invalid" if strong else "valid"
    return preds


def score(cases: list[dict[str, Any]], runner: str,
          run_fn: Callable[[dict[str, Any], Path], dict[str, Any]]) -> dict[str, Any]:
    tp = fp = tn = fn = unmapped = 0
    per_category: dict[str, dict[str, int]] = {}
    total_time = 0.0
    coverages: list[float] = []
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        for case in cases:
            start = time.perf_counter()
            result = run_fn(case, directory)
            total_time += time.perf_counter() - start
            cov = result.get("coverage", {}).get("mechanical_coverage")
            if cov is not None:
                coverages.append(cov)
            preds = predict(case, runner, result)
            for label in case["labels"]:
                cat = label["category"]
                slot = per_category.setdefault(cat, {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
                gold, pred = label["expected"], preds.get(label["match"], "unmapped")
                if pred == "unmapped":
                    unmapped += 1
                    continue
                if gold == "invalid" and pred == "invalid":
                    tp += 1; slot["tp"] += 1
                elif gold == "valid" and pred == "invalid":
                    fp += 1; slot["fp"] += 1
                elif gold == "valid" and pred == "valid":
                    tn += 1; slot["tn"] += 1
                elif gold == "invalid" and pred == "valid":
                    fn += 1; slot["fn"] += 1
    return summarise(tp, fp, tn, fn, unmapped, per_category, total_time,
                     sum(coverages) / len(coverages) if coverages else None)


def summarise(tp, fp, tn, fn, unmapped, per_category, seconds, coverage):
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    fnr = fn / (fn + tp) if fn + tp else 0.0
    out = {
        "tp": tp, "fp": fp, "tn": tn, "fn": fn, "unmapped": unmapped,
        "precision": round(precision, 4), "recall": round(recall, 4),
        "f1": round(f1, 4), "false_positive_rate": round(fpr, 4),
        "false_negative_rate": round(fnr, 4),
        "accuracy": round((tp + tn) / max(1, tp + fp + tn + fn), 4),
        "mean_mechanical_coverage": round(coverage, 4) if coverage is not None else None,
        "runtime_seconds": round(seconds, 4),
        "per_category": {},
    }
    for cat, v in sorted(per_category.items()):
        p = v["tp"] / (v["tp"] + v["fp"]) if v["tp"] + v["fp"] else 0.0
        r = v["tp"] / (v["tp"] + v["fn"]) if v["tp"] + v["fn"] else 0.0
        out["per_category"][cat] = {**v, "precision": round(p, 4),
                                    "recall": round(r, 4),
                                    "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0}
    return out


def mutation_tests() -> dict[str, Any]:
    """Mutation-based testing: valid claims altered in specific ways must be caught."""
    source = "Revenue was A$4,200 in the trial. Revenue rose 18%. The board met on 2026-11-03."
    base = "Revenue was A$4,200 in the trial [s](s)."
    mutations = {
        "currency_aud_to_usd": "Revenue was US$4,200 in the trial [s](s).",
        "currency_aud_to_bare": "Revenue was $4,200 in the trial [s](s).",
        "magnitude": "Revenue was A$4,200 million in the trial [s](s).",
        "sign": "Revenue was A$-4,200 in the trial [s](s).",
        "value": "Revenue was A$4,201 in the trial [s](s).",
        "entity": "Expenses were A$4,200 in the trial [s](s).",
        "percent_value": "Revenue rose 28% [s](s).",
        "date": "The board met on 2026-11-30 [s](s).",
    }
    results = {}
    store = bb.create_store()
    store.add(id="s", text=source, fmt="text")
    baseline = bb.verify_document(parse_document_text(base, "m.md"), store)
    results["baseline"] = baseline.coverage.outcomes
    caught = 0
    for name, text in mutations.items():
        rep = bb.verify_document(
            parse_document_text(f"# Mutation\n\n{text}", "m.md"), store)
        invalid = any(a.outcome in INVALID_OUTCOMES for a in rep.assessments
                      if "link:" not in a.claim.text)
        caught += int(invalid)
        results[name] = {"caught": invalid, "outcomes": rep.coverage.outcomes}
    results["mutations_caught"] = caught
    results["total"] = len(mutations)
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--engine", choices=("legacy", "improved", "both"), default="both")
    ap.add_argument("--fixtures", type=Path, default=FIXTURES)
    ap.add_argument("--out", type=Path, default=HERE / "results")
    args = ap.parse_args(argv)
    cases = load_cases(args.fixtures)
    args.out.mkdir(parents=True, exist_ok=True)
    tracemalloc.start()
    results: dict[str, Any] = {
        "fixture_set": str(args.fixtures),
        "cases": len(cases),
        "labelled_claims": sum(len(c["labels"]) for c in cases),
    }
    if args.engine in ("legacy", "both"):
        results["original_v0_1_0"] = score(
            cases, "legacy", lambda c, d: run_legacy(c, d))
    if args.engine in ("improved", "both"):
        results["improved_deterministic"] = score(
            cases, "improved", lambda c, d: run_improved(c))
        results["mutation_tests"] = mutation_tests()
        results["improved_deterministic"]["peak_memory_mib"] = round(
            tracemalloc.get_traced_memory()[1] / 1024 / 1024, 2)
    tracemalloc.stop()
    out = args.out / f"benchmark_{args.fixtures.stem}.json"
    out.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({k: v for k, v in results.items() if k != "mutation_tests"
                      and k not in ("fixture_set",)}, indent=2))
    if "mutation_tests" in results:
        print("mutations caught:", results["mutation_tests"]["mutations_caught"],
              "/", results["mutation_tests"]["total"])
    print("wrote", out)


if __name__ == "__main__":
    main()
