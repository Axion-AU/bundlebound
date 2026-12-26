"""Tests for the abstention stop rule / value gate (AX-218, bundlebound #23)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from benchmark.value_gate import evaluate_value_gate

ROOT = Path(__file__).resolve().parent.parent


def evaluation(name: str, *, passed: bool = True,
               supported_recall: float = 0.8,
               useful_resolution: float = 0.75,
               evaluated: bool = True) -> dict:
    return {
        "fixture_set": name,
        "engines": {
            "candidate_lexical_adopted": {
                "metrics": {
                    "supported_precision": 0.9,
                    "supported_recall": supported_recall,
                    "contradicted_precision": 0.9,
                    "contradicted_recall": 0.8,
                    "conflicted_precision": 0.9,
                    "conflicted_recall": 0.8,
                    "insufficient_recall": 0.8,
                    "false_acceptance_rate": 0.0,
                    "false_acceptance_count": 0,
                    "false_acceptance_denominator": 30,
                    "useful_resolution_rate": useful_resolution,
                    "decisive_resolution_rate": useful_resolution,
                    "macro_f1": 0.85,
                    "accuracy": 0.9,
                }
            }
        },
        "threshold_check": {
            "evaluated": evaluated,
            "passed": passed if evaluated else None,
            "checks": [
                {"metric": "supported_precision", "op": ">=",
                 "threshold": 0.85, "value": 0.9, "passed": passed},
            ] if evaluated else [],
        },
    }


class ValueGateTests(unittest.TestCase):
    def test_all_evaluations_passing_allows_marketing_and_paid_cta(self):
        result = evaluate_value_gate([evaluation("heldout"),
                                       evaluation("scifact")])
        self.assertTrue(result["gate_passed"])
        self.assertFalse(result["abstention_stop_triggered"])
        self.assertTrue(result["marketing_allowed_for_headline_job"])
        self.assertTrue(result["paid_cta_allowed_for_headline_job"])

    def test_any_failing_evaluation_triggers_stop_rule(self):
        result = evaluate_value_gate([
            evaluation("heldout"),
            evaluation("scifact", passed=False),
        ])
        self.assertFalse(result["gate_passed"])
        self.assertTrue(result["abstention_stop_triggered"])
        self.assertFalse(result["marketing_allowed_for_headline_job"])
        self.assertFalse(result["paid_cta_allowed_for_headline_job"])
        self.assertEqual(result["public_position"],
                         "narrow_deterministic_evidence_check_only")
        self.assertIn("scifact", " ".join(result["blocking_reasons"]))

    def test_abstain_all_triggers_stop_even_without_threshold_failure(self):
        result = evaluate_value_gate([
            evaluation("prose", passed=True, supported_recall=0.0,
                       useful_resolution=0.0)])
        self.assertTrue(result["abstention_stop_triggered"])
        self.assertIn("abstain-all", " ".join(result["blocking_reasons"]))

    def test_missing_evaluation_or_threshold_check_is_unproven_not_passed(self):
        self.assertTrue(evaluate_value_gate([])["abstention_stop_triggered"])
        result = evaluate_value_gate([evaluation("no-check", evaluated=False)])
        self.assertTrue(result["abstention_stop_triggered"])
        self.assertIn("unproven", " ".join(result["blocking_reasons"]))

    def test_checked_in_results_trigger_stop_rule_on_scifact_precision(self):
        heldout = json.loads(
            (ROOT / "benchmark/results/realistic_heldout.json").read_text())
        scifact = json.loads(
            (ROOT / "benchmark/results/scifact_dev.json").read_text())
        result = evaluate_value_gate([heldout, scifact])
        self.assertTrue(result["abstention_stop_triggered"])
        reasons = "\n".join(result["blocking_reasons"])
        self.assertIn("scifact", reasons.lower())
        self.assertIn("supported_precision", reasons)
        self.assertIn("contradicted_precision", reasons)
        self.assertFalse(result["paid_cta_allowed_for_headline_job"])

    def test_cli_writes_gate_result_and_can_fail_on_stop(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good = root / "good.json"
            bad = root / "bad.json"
            good.write_text(json.dumps(evaluation("heldout")))
            bad.write_text(json.dumps(evaluation("scifact", passed=False)))
            out = root / "gate.json"
            r = subprocess.run(
                [sys.executable, "-m", "benchmark.value_gate",
                 "--evaluation", str(good), "--evaluation", str(bad),
                 "--out", str(out), "--fail-on-stop"],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertTrue(json.loads(out.read_text())["abstention_stop_triggered"])


if __name__ == "__main__":
    unittest.main()
