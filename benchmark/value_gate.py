"""Abstention stop rule / value gate v2 (narrow deterministic evidence checks).

GM decision 2026-12-27 (AX-218), following the Strategist challenge:
value gate v2 is narrowed to deterministic evidence checks only — numbers,
currency/units, dates, verbatim quotes, attribution, table arithmetic,
links/JSON.  Prose/semantic verification, omissions beyond explicit clauses
and science claims are explicit non-goals: prose is research-only with no
marketing or paid CTA.

The gate is fail-closed:
- every supplied evaluation must be marked ``evidence_phase ==
  "pre_registered"`` (post-hoc evidence fails);
- its ``preregistration_sha256`` must match the supplied pre-registration;
- its pre-registered threshold check must have run and passed;
- an abstain-all result (zero supported resolution) triggers the stop rule.

Usage:
    python3 -m benchmark.value_gate \
        --prereg benchmark/preregistration_v3.json \
        --evaluation benchmark/results/narrow_eval.json \
        --out benchmark/results/value_gate.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

HEADLINE_JOB = (
    "Check deterministic factual claims in a supplied document against "
    "supplied evidence: numbers, currency/units, dates, verbatim quotations, "
    "attribution, table arithmetic, links/JSON")
NON_GOALS = [
    "general prose or semantic verification (research-only, no marketing or paid CTA)",
    "omissions beyond explicit evidence clauses",
    "science/biomedical claim verification (SciFact stays a failed research record)",
    "source credibility scoring",
]
DEMONSTRATED_NARROW_JOB = [
    "numeric, currency, unit, sign and magnitude claims against supplied evidence",
    "dates and reporting periods",
    "verbatim quotations and modified quotations",
    "entity/attribution swaps",
    "table totals and reproducible derived calculations",
    "relative links and JSON structure",
]


def _summary(evaluation: dict[str, Any],
             expected_prereg_sha256: str | None) -> dict[str, Any]:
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
    phase = evaluation.get("evidence_phase")
    prereg_sha = evaluation.get("preregistration_sha256")
    if "supported_resolution_rate" in metrics:
        abstain_all = metrics.get("supported_resolution_rate") == 0
    else:
        abstain_all = (metrics.get("supported_recall") == 0
                        and metrics.get("useful_resolution_rate") == 0)
    reasons: list[str] = []
    if phase != "pre_registered":
        reasons.append(
            f"evidence_phase is {phase!r}, not 'pre_registered': post-hoc or "
            "unlabelled evidence fails this gate")
    if expected_prereg_sha256 is not None:
        if prereg_sha != expected_prereg_sha256:
            reasons.append(
                "preregistration_sha256 does not match the supplied "
                "pre-registration file")
    elif not prereg_sha:
        reasons.append("no preregistration_sha256 recorded")
    if not evaluated:
        reasons.append("no pre-registered threshold check: value is unproven")
    elif passed is not True:
        reasons.append("pre-registered thresholds failed: "
                        + (", ".join(str(x) for x in failed) or "see result file"))
    if abstain_all:
        reasons.append("abstain-all result: zero supported resolution")
    keys = ("precision", "seeded_detection_recall", "supported_resolution_rate",
            "false_flag_rate", "unmapped", "controls", "tp", "fp", "fn", "tn",
            "supported_precision", "supported_recall",
            "contradicted_precision", "contradicted_recall",
            "conflicted_precision", "conflicted_recall",
            "insufficient_recall", "false_acceptance_rate",
            "false_acceptance_count", "false_acceptance_denominator",
            "useful_resolution_rate", "decisive_resolution_rate",
            "macro_f1", "accuracy")
    return {
        "evaluation": fixture,
        "evidence_phase": phase,
        "preregistration_sha256": prereg_sha,
        "threshold_check_evaluated": evaluated,
        "threshold_check_passed": passed,
        "failed_checks": failed,
        "abstain_all": abstain_all,
        "candidate_metrics": {k: metrics.get(k) for k in keys},
        "blocking_reasons": reasons,
    }


def evaluate_value_gate(
        evaluations: list[dict[str, Any]],
        expected_prereg_sha256: str | None = None) -> dict[str, Any]:
    summaries = [_summary(e, expected_prereg_sha256) for e in evaluations]
    blocking: list[str] = []
    for s in summaries:
        blocking.extend(f"{s['evaluation']}: {r}" for r in s["blocking_reasons"])
    if not summaries:
        blocking.append("no evaluation supplied: value is unproven")
    gate_passed = not blocking
    return {
        "rule": "narrow_deterministic_value_gate_v2",
        "authority": (
            "GM decision 2026-12-27 (AX-218): value gate v2 narrowed to "
            "deterministic evidence checks only, following the Strategist "
            "challenge 01a2b4d5-3ba6-7bd8-a82b-4bb205c5211b"),
        "headline_job": HEADLINE_JOB,
        "non_goals": NON_GOALS,
        "prose_research_only": True,
        "prose_marketing_or_paid_cta_allowed": False,
        "evidence_phase_policy": (
            "pre_registered only; post-hoc or missing phase fails the gate"),
        "expected_preregistration_sha256": expected_prereg_sha256,
        "gate_passed": gate_passed,
        "abstention_stop_triggered": not gate_passed,
        "marketing_allowed_for_headline_job": gate_passed,
        "paid_cta_allowed_for_headline_job": gate_passed,
        "public_position": (
            "deterministic_evidence_checks" if gate_passed
            else "research_note_or_narrow_page_only"),
        "permitted_outcomes": (
            ["narrower_product_page_for_demonstrated_deterministic_job",
             "research_note_for_prose"]
            if not gate_passed else
            ["narrower_product_page_for_demonstrated_deterministic_job",
             "research_note_for_prose", "paid_offer_for_deterministic_job"]),
        "demonstrated_narrow_job": DEMONSTRATED_NARROW_JOB,
        "blocking_reasons": blocking,
        "evaluations": summaries,
        "limitations": [
            "Passing this gate does not prove general accuracy; it only means "
            "the pre-registered narrow deterministic evaluation did not fail.",
            "Any absent, untested or post-hoc evaluation is treated as unproven, "
            "not passed.",
            "The free MIT local tool and local API remain available regardless; "
            "the gate governs public marketing and paid offers.",
            "Prose/semantic verification remains research-only and requires a "
            "new independent pre-registered in-domain human-labelled evaluation.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--evaluation", action="append", type=Path, default=[],
                    help="evaluation result JSON (repeatable)")
    ap.add_argument("--prereg", type=Path,
                    help="pre-registration JSON; its SHA-256 must match each evaluation")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--fail-on-stop", action="store_true",
                    help="exit 2 when the abstention stop rule is triggered")
    args = ap.parse_args(argv)
    evaluations = [json.loads(p.read_text()) for p in args.evaluation]
    expected_hash = None
    if args.prereg is not None:
        expected_hash = hashlib.sha256(args.prereg.read_bytes()).hexdigest()
    result = evaluate_value_gate(evaluations, expected_hash)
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
