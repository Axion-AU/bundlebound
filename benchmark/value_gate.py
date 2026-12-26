"""Abstention stop rule / value gate for Bundlebound public claims.

GM decision 2026-12-27 (AX-218, adopting the Bundlebound pre-mortem
recommendation 3): if an honest evaluation shows the engine cannot perform the
headline job, the product is not marketable for that job.  Permitted outcomes
are a research note or a narrower product page that promises only the
demonstrated job, with a worked before/after example.  A limitation that
empties the value proposition blocks launch rather than qualifying it.

The gate is fail-closed: every supplied evaluation must carry a passing
pre-registered threshold check, and an abstain-all result always triggers the
stop rule.  No evaluation supplied means the value is unproven.

Usage:
    python3 -m benchmark.value_gate \
        --evaluation benchmark/results/realistic_heldout.json \
        --evaluation benchmark/results/scifact_dev.json \
        --out benchmark/results/value_gate.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

HEADLINE_JOB = "Verify ordinary prose claims in a document against supplied evidence"
DEMONSTRATED_NARROW_JOB = [
    "numeric, currency, unit, sign and magnitude claims against supplied evidence",
    "dates and reporting periods",
    "verbatim quotations and modified quotations",
    "entity/attribution swaps",
    "table totals and reproducible derived calculations",
    "relative links and JSON structure",
]


def _summary(evaluation: dict[str, Any]) -> dict[str, Any]:
    fixture = (evaluation.get("fixture_set")
               or evaluation.get("dataset") or "unknown")
    engine = (evaluation.get("engines") or {}).get(
        "candidate_lexical_adopted") or {}
    metrics = engine.get("metrics") or {}
    check = evaluation.get("threshold_check") or {}
    evaluated = bool(check.get("evaluated"))
    passed = check.get("passed") if evaluated else None
    failed = [c.get("metric") for c in (check.get("checks") or [])
              if not c.get("passed")]
    abstain_all = (metrics.get("supported_recall") == 0
                    and metrics.get("useful_resolution_rate") == 0)
    reasons: list[str] = []
    if not evaluated:
        reasons.append("no pre-registered threshold check: value is unproven")
    elif passed is not True:
        reasons.append("pre-registered thresholds failed: "
                        + (", ".join(str(x) for x in failed) or "see result file"))
    if abstain_all:
        reasons.append("abstain-all result: 0 supported recall and 0 useful resolution")
    keys = ("supported_precision", "supported_recall",
            "contradicted_precision", "contradicted_recall",
            "conflicted_precision", "conflicted_recall",
            "insufficient_recall", "false_acceptance_rate",
            "false_acceptance_count", "false_acceptance_denominator",
            "useful_resolution_rate", "decisive_resolution_rate",
            "macro_f1", "accuracy")
    return {
        "evaluation": fixture,
        "threshold_check_evaluated": evaluated,
        "threshold_check_passed": passed,
        "failed_checks": failed,
        "abstain_all": abstain_all,
        "candidate_metrics": {k: metrics.get(k) for k in keys},
        "blocking_reasons": reasons,
    }


def evaluate_value_gate(evaluations: list[dict[str, Any]]) -> dict[str, Any]:
    summaries = [_summary(e) for e in evaluations]
    blocking: list[str] = []
    for s in summaries:
        blocking.extend(f"{s['evaluation']}: {r}" for r in s["blocking_reasons"])
    if not summaries:
        blocking.append("no evaluation supplied: value is unproven")
    gate_passed = not blocking
    return {
        "rule": "abstention_stop_rule_v1",
        "authority": "GM decision 2026-12-27 (AX-218), pre-mortem recommendation 3",
        "headline_job": HEADLINE_JOB,
        "gate_passed": gate_passed,
        "abstention_stop_triggered": not gate_passed,
        "marketing_allowed_for_headline_job": gate_passed,
        "paid_cta_allowed_for_headline_job": gate_passed,
        "public_position": (
            "evidence_assurance" if gate_passed
            else "narrow_deterministic_evidence_check_only"),
        "permitted_outcomes": (
            ["research_note", "narrower_product_page_for_demonstrated_job"]
            if not gate_passed else ["full_product_page", "paid_offer"]),
        "demonstrated_narrow_job": DEMONSTRATED_NARROW_JOB,
        "blocking_reasons": blocking,
        "evaluations": summaries,
        "limitations": [
            "Passing this gate does not prove general accuracy; it only means the "
            "pre-registered evaluations did not fail.",
            "Any absent or untested evaluation is treated as unproven, not passed.",
            "The gate governs marketing and paid offers, not the free MIT local tool.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--evaluation", action="append", type=Path, default=[],
                    help="evaluation result JSON (repeatable)")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--fail-on-stop", action="store_true",
                    help="exit 2 when the abstention stop rule is triggered")
    args = ap.parse_args(argv)
    evaluations = [json.loads(p.read_text()) for p in args.evaluation]
    result = evaluate_value_gate(evaluations)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(f"value gate: {'PASS' if result['gate_passed'] else 'STOP'} "
          f"({result['public_position']})")
    for reason in result["blocking_reasons"]:
        print(f"  - {reason}")
    if args.out:
        print(f"wrote {args.out}")
    if args.fail_on_stop and not result["gate_passed"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
