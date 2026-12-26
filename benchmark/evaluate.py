"""Verdict-level evaluation protocol for Bundlebound.

Unlike the historical binary harness, this protocol evaluates the four
user-facing verdicts separately (supported, contradicted, conflicted,
insufficient) and keeps unmapped/missing/abstained labels in the denominator.
It reports precision/recall per verdict, macro F1, false acceptance,
selective accuracy/coverage curves, calibration, runtime and inference cost,
and includes the two trivial controls (abstain-all and accept-all).

Usage:
    python3 -m benchmark.evaluate \
        --fixtures benchmark/fixtures/realistic_heldout.json \
        --prereg benchmark/preregistration.json \
        --out benchmark/results/realistic_heldout.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import bundlebound as bb
from bundlebound.documents import parse_document_text

VERDICTS = ("supported", "contradicted", "conflicted", "insufficient")
PREDICTIONS = VERDICTS + ("unmapped",)
DECISIVE = {"supported", "contradicted", "conflicted"}

OUTCOME_TO_VERDICT = {
    "supported": "supported",
    "verified_derived_calculation": "supported",
    "partially_supported": "supported",
    "semantically_supported_advisory": "supported",
    "contradicted": "contradicted",
    "semantically_contradicted_advisory": "contradicted",
    "ambiguous_conflicting_evidence": "conflicted",
    "insufficient_evidence": "insufficient",
    "unchecked": "insufficient",
    "explicitly_exempted": "insufficient",
    "not_applicable": "insufficient",
}


def git_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[1],
            text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None


ENGINE_CONFIGURATIONS = {
    "deterministic_only": {"semantic_provider": "none", "semantic_adopt": False},
    "candidate_lexical_advisory": {"semantic_provider": "lexical-local",
                                     "semantic_adopt": False},
    "candidate_lexical_adopted": {"semantic_provider": "lexical-local",
                                    "semantic_adopt": True},
    "control_abstain_all": {"control": "always insufficient"},
    "control_accept_all": {"control": "always supported"},
}


def load_cases(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    cases = data["cases"] if isinstance(data, dict) else data
    for case in cases:
        for label in case["labels"]:
            if label["expected"] not in VERDICTS:
                raise ValueError(
                    f"{case['id']}: expected verdict {label['expected']!r} "
                    f"not in {VERDICTS}")
    return cases


def _verify(case: dict[str, Any], engine: str) -> Any:
    store = bb.create_store()
    for s in case["sources"]:
        store.add(id=s["id"], text=s["text"], fmt=s.get("format", "text"))
    doc = parse_document_text(case["document"], f"{case['id']}.md", "markdown")
    if engine == "deterministic_only":
        return bb.verify_document(doc, store, config={"semantic": {"adopt": False}})
    if engine == "candidate_lexical_adopted":
        return bb.verify_document(
            doc, store, semantic=bb.LexicalEntailmentProvider(),
            config={"semantic": {"adopt": True}})
    if engine == "candidate_lexical_advisory":
        return bb.verify_document(
            doc, store, semantic=bb.LexicalEntailmentProvider(),
            config={"semantic": {"adopt": False}})
    raise ValueError(f"unknown engine: {engine}")


def predict_case(case: dict[str, Any], engine: str) -> dict[str, dict[str, Any]]:
    report = _verify(case, engine)
    out: dict[str, dict[str, Any]] = {}
    for index, label in enumerate(case["labels"]):
        key = f"{case['id']}#{index}"
        match = label["match"]
        assessment = None
        for a in report.assessments:
            if a.claim.kind.value == "link":
                continue
            if match in a.claim.text:
                assessment = a
                break
        if assessment is None:
            out[key] = {"verdict": "unmapped", "confidence": 0.0,
                         "outcome": None, "basis": "unmapped",
                         "claim_id": None, "explanation": "label did not match a claim"}
            continue
        verdict = OUTCOME_TO_VERDICT.get(assessment.outcome.value, "insufficient")
        if assessment.basis.startswith("semantic:") and assessment.semantic is not None:
            confidence = float(assessment.semantic.confidence)
        elif verdict in DECISIVE:
            confidence = 1.0
        else:
            confidence = 0.0
        out[key] = {
            "verdict": verdict,
            "confidence": round(confidence, 4),
            "outcome": assessment.outcome.value,
            "basis": assessment.basis,
            "claim_id": assessment.claim.id,
            "explanation": assessment.explanation,
        }
    return out


def run_engine(cases: list[dict[str, Any]], engine: str) -> dict[str, Any]:
    start = time.perf_counter()
    predictions: dict[str, dict[str, Any]] = {}
    for case in cases:
        predictions.update(predict_case(case, engine))
    return {"predictions": predictions,
            "runtime_seconds": round(time.perf_counter() - start, 4)}


def control_predictions(cases: list[dict[str, Any]],
                         verdict: str) -> dict[str, dict[str, Any]]:
    out = {}
    for case in cases:
        for index in range(len(case["labels"])):
            out[f"{case['id']}#{index}"] = {
                "verdict": verdict, "confidence": 1.0,
                "outcome": None, "basis": f"control:{verdict}",
                "claim_id": None, "explanation": "trivial control"}
    return out


def _gold_labels(cases: list[dict[str, Any]]) -> dict[str, str]:
    out = {}
    for case in cases:
        for index, label in enumerate(case["labels"]):
            out[f"{case['id']}#{index}"] = label["expected"]
    return out


def score(gold: dict[str, str],
          predictions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    n = len(gold)
    confusion = {g: {p: 0 for p in PREDICTIONS} for g in VERDICTS}
    for key, g in gold.items():
        p = predictions.get(key, {}).get("verdict", "unmapped")
        if p not in PREDICTIONS:
            p = "unmapped"
        confusion[g][p] += 1

    per_verdict: dict[str, dict[str, Any]] = {}
    for v in VERDICTS:
        tp = confusion[v][v]
        fp = sum(confusion[g][v] for g in VERDICTS if g != v)
        fn = sum(confusion[v][p] for p in PREDICTIONS if p != v)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = (2 * precision * recall / (precision + recall)
              if precision + recall else 0.0)
        per_verdict[v] = {
            "gold": tp + fn, "predicted": tp + fp,
            "tp": tp, "fp": fp, "fn": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        }

    correct = sum(confusion[v][v] for v in VERDICTS)
    non_supported = [k for k, g in gold.items() if g != "supported"]
    false_accepts = sum(
        1 for k in non_supported
        if predictions.get(k, {}).get("verdict") == "supported")
    decisive = sum(
        1 for k in gold
        if predictions.get(k, {}).get("verdict") in DECISIVE)
    resolved = sum(
        1 for k in gold
        if predictions.get(k, {}).get("verdict") in ("supported", "contradicted"))
    mapped = sum(
        1 for k in gold if predictions.get(k, {}).get("verdict") != "unmapped")

    # Selective accuracy / coverage curve and calibration over decisive
    # predictions using the reported confidence.
    curve = {}
    for threshold in (0.5, 0.7, 0.8, 0.9):
        selected = [k for k in gold
                     if predictions.get(k, {}).get("verdict") in VERDICTS
                     and predictions[k]["confidence"] >= threshold]
        hits = sum(1 for k in selected
                    if predictions[k]["verdict"] == gold[k])
        curve[str(threshold)] = {
            "selected": len(selected),
            "coverage": round(len(selected) / max(1, n), 4),
            "accuracy": round(hits / len(selected), 4) if selected else None,
        }
    bins: dict[str, dict[str, Any]] = {}
    for k in gold:
        pred = predictions.get(k, {})
        if pred.get("verdict") not in DECISIVE:
            continue
        conf = float(pred.get("confidence", 0.0))
        low = min(0.9, max(0.0, int(conf * 10) / 10))
        key = f"{low:.1f}-{low + 0.1:.1f}"
        slot = bins.setdefault(key, {"n": 0, "sum_confidence": 0.0,
                                      "correct": 0})
        slot["n"] += 1
        slot["sum_confidence"] += conf
        slot["correct"] += int(pred["verdict"] == gold[k])
    calibration = {}
    for key in sorted(bins):
        slot = bins[key]
        mean_conf = slot["sum_confidence"] / slot["n"]
        acc = slot["correct"] / slot["n"]
        calibration[key] = {
            "n": slot["n"],
            "mean_confidence": round(mean_conf, 4),
            "empirical_accuracy": round(acc, 4),
            "calibration_gap": round(mean_conf - acc, 4),
        }

    macro_f1 = sum(per_verdict[v]["f1"] for v in VERDICTS) / len(VERDICTS)
    return {
        "labelled_claims": n,
        "mapped": mapped,
        "unmapped": n - mapped,
        "confusion": confusion,
        "per_verdict": per_verdict,
        "accuracy": round(correct / max(1, n), 4),
        "macro_f1": round(macro_f1, 4),
        "decisive_resolution_rate": round(decisive / max(1, n), 4),
        "useful_resolution_rate": round(resolved / max(1, n), 4),
        "supported_precision": per_verdict["supported"]["precision"],
        "supported_recall": per_verdict["supported"]["recall"],
        "contradicted_precision": per_verdict["contradicted"]["precision"],
        "contradicted_recall": per_verdict["contradicted"]["recall"],
        "conflicted_precision": per_verdict["conflicted"]["precision"],
        "conflicted_recall": per_verdict["conflicted"]["recall"],
        "insufficient_precision": per_verdict["insufficient"]["precision"],
        "insufficient_recall": per_verdict["insufficient"]["recall"],
        "false_acceptance_count": false_accepts,
        "false_acceptance_rate": round(
            false_accepts / max(1, len(non_supported)), 4),
        "false_acceptance_denominator": len(non_supported),
        "selective_accuracy_curve": curve,
        "calibration": calibration,
    }


def check_thresholds(metrics: dict[str, Any],
                      thresholds: dict[str, Any] | None) -> dict[str, Any]:
    if not thresholds:
        return {"evaluated": False, "passed": None, "checks": []}
    checks = []
    passed = True
    for metric, minimum in sorted((thresholds.get("min") or {}).items()):
        value = metrics.get(metric)
        ok = value is not None and value >= minimum
        passed = passed and ok
        checks.append({"metric": metric, "op": ">=", "threshold": minimum,
                        "value": value, "passed": ok})
    for metric, maximum in sorted((thresholds.get("max") or {}).items()):
        value = metrics.get(metric)
        ok = value is not None and value <= maximum
        passed = passed and ok
        checks.append({"metric": metric, "op": "<=", "threshold": maximum,
                        "value": value, "passed": ok})
    return {"evaluated": True, "passed": passed, "checks": checks}


def evaluate(fixtures: Path, prereg: Path | None = None,
             dataset_key: str | None = None) -> dict[str, Any]:
    cases = load_cases(fixtures)
    gold = _gold_labels(cases)
    engines: dict[str, Any] = {}
    for name in ("deterministic_only", "candidate_lexical_advisory",
                 "candidate_lexical_adopted"):
        run = run_engine(cases, name)
        engines[name] = {
            "runtime_seconds": run["runtime_seconds"],
            "inference_cost_aud": 0.0,
            "external_inference_calls": 0,
            "metrics": score(gold, run["predictions"]),
            "predictions": run["predictions"],
        }
    for control, verdict in (("control_abstain_all", "insufficient"),
                              ("control_accept_all", "supported")):
        engines[control] = {
            "runtime_seconds": 0.0,
            "inference_cost_aud": 0.0,
            "external_inference_calls": 0,
            "metrics": score(gold, control_predictions(cases, verdict)),
        }
    check = {"evaluated": False, "passed": None, "checks": []}
    if prereg is not None:
        config = json.loads(prereg.read_text())
        key = dataset_key or fixtures.stem
        thresholds = (config.get("thresholds") or {}).get(key, {}).get("candidate")
        check = check_thresholds(
            engines["candidate_lexical_adopted"]["metrics"], thresholds)
    return {
        "protocol": "verdict_evaluation_v1",
        "engine_version": bb.__version__,
        "git_commit": git_commit(),
        "engine_configurations": ENGINE_CONFIGURATIONS,
        "fixture_set": str(fixtures),
        "preregistration": str(prereg) if prereg else None,
        "cases": len(cases),
        "labelled_claims": len(gold),
        "engines": engines,
        "threshold_check": check,
    }


def summary_lines(result: dict[str, Any]) -> list[str]:
    lines = [f"fixtures: {result['fixture_set']} "
             f"({result['cases']} cases, {result['labelled_claims']} labels)"]
    for name, entry in result["engines"].items():
        m = entry["metrics"]
        lines.append(
            f"{name:32s} acc={m['accuracy']:.3f} macroF1={m['macro_f1']:.3f} "
            f"P/R supported={m['supported_precision']:.2f}/"
            f"{m['supported_recall']:.2f} "
            f"contradicted={m['contradicted_precision']:.2f}/"
            f"{m['contradicted_recall']:.2f} "
            f"conflicted={m['conflicted_precision']:.2f}/"
            f"{m['conflicted_recall']:.2f} "
            f"false_accept={m['false_acceptance_count']}"
            f"/{m['false_acceptance_denominator']} "
            f"resolved={m['useful_resolution_rate']:.2f} "
            f"t={entry['runtime_seconds']:.3f}s")
    if result["threshold_check"].get("evaluated"):
        lines.append(f"pre-registered thresholds passed: "
                     f"{result['threshold_check']['passed']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fixtures", type=Path, required=True)
    ap.add_argument("--prereg", type=Path)
    ap.add_argument("--dataset-key")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--fail-on-threshold", action="store_true")
    args = ap.parse_args(argv)
    result = evaluate(args.fixtures, args.prereg, args.dataset_key)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    print("\n".join(summary_lines(result)))
    if args.out:
        print(f"wrote {args.out}")
    if args.fail_on_threshold and result["threshold_check"].get("passed") is False:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
