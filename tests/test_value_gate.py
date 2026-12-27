"""Tests for the narrow deterministic value gate v2 / abstention stop rule."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from benchmark.value_gate import evaluate_value_gate

ROOT = Path(__file__).resolve().parent.parent


def evaluation(name: str, *, passed: bool = True,
               supported_resolution: float = 0.9,
               phase: str | None = "pre_registered",
               prereg_sha: str = "sha-v3",
               evaluated: bool = True) -> dict:
    result = {
        "fixture_set": name,
        "evidence_phase": phase,
        "preregistration_sha256": prereg_sha,
        "engines": {
            "candidate_lexical_adopted": {
                "metrics": {
                    "precision": 1.0,
                    "seeded_detection_recall": 1.0,
                    "supported_resolution_rate": supported_resolution,
                    "false_flag_rate": 0.0,
                    "unmapped": 0,
                    "controls": 27,
                    "tp": 27, "fp": 0, "fn": 0, "tn": 27,
                }
            }
        },
        "threshold_check": {
            "evaluated": evaluated,
            "passed": passed if evaluated else None,
            "checks": [
                {"metric": "precision", "op": ">=",
                 "threshold": 0.9, "value": 1.0, "passed": passed},
            ] if evaluated else [],
        },
    }
    if phase is None:
        result.pop("evidence_phase")
    return result


class ValueGateTests(unittest.TestCase):
    def test_passing_pre_registered_narrow_evaluation_allows_narrow_marketing(self):
        result = evaluate_value_gate(
            [evaluation("narrow")], expected_prereg_sha256="sha-v3")
        self.assertTrue(result["gate_passed"])
        self.assertFalse(result["abstention_stop_triggered"])
        self.assertTrue(result["marketing_allowed_for_headline_job"])
        self.assertTrue(result["paid_cta_allowed_for_headline_job"])
        self.assertEqual(result["public_position"], "deterministic_evidence_checks")
        # Prose remains research-only regardless of the narrow pass.
        self.assertTrue(result["prose_research_only"])
        self.assertFalse(result["prose_marketing_or_paid_cta_allowed"])

    def test_post_hoc_or_missing_phase_fails_even_when_thresholds_pass(self):
        for phase in ("post_hoc", None, ""):
            with self.subTest(phase=phase):
                result = evaluate_value_gate(
                    [evaluation("narrow", phase=phase)],
                    expected_prereg_sha256="sha-v3")
                self.assertFalse(result["gate_passed"])
                self.assertTrue(result["abstention_stop_triggered"])
                self.assertIn("post-hoc",
                              " ".join(result["blocking_reasons"]))

    def test_threshold_failure_triggers_stop(self):
        result = evaluate_value_gate(
            [evaluation("narrow", passed=False)],
            expected_prereg_sha256="sha-v3")
        self.assertTrue(result["abstention_stop_triggered"])
        self.assertFalse(result["marketing_allowed_for_headline_job"])

    def test_abstain_all_triggers_stop(self):
        result = evaluate_value_gate(
            [evaluation("narrow", supported_resolution=0.0)],
            expected_prereg_sha256="sha-v3")
        self.assertTrue(result["abstention_stop_triggered"])
        self.assertIn("abstain-all", " ".join(result["blocking_reasons"]))

    def test_preregistration_hash_mismatch_triggers_stop(self):
        result = evaluate_value_gate(
            [evaluation("narrow", prereg_sha="other")],
            expected_prereg_sha256="sha-v3")
        self.assertTrue(result["abstention_stop_triggered"])
        self.assertIn("preregistration_sha256",
                      " ".join(result["blocking_reasons"]))

    def test_missing_threshold_check_is_unproven(self):
        result = evaluate_value_gate(
            [evaluation("narrow", evaluated=False)],
            expected_prereg_sha256="sha-v3")
        self.assertTrue(result["abstention_stop_triggered"])
        self.assertIn("unproven", " ".join(result["blocking_reasons"]))

    def test_no_evaluation_is_unproven(self):
        self.assertTrue(evaluate_value_gate([])["abstention_stop_triggered"])

    def test_checked_in_results(self):
        prereg = ROOT / "benchmark/preregistration_v3.json"
        expected = hashlib.sha256(prereg.read_bytes()).hexdigest()
        passed = json.loads(
            (ROOT / "benchmark/results/narrow_eval.json").read_text())
        failed = json.loads(
            (ROOT / "benchmark/results/narrow_eval_v2_run1.json").read_text())
        self.assertTrue(evaluate_value_gate(
            [passed], expected_prereg_sha256=expected)["gate_passed"])
        self.assertTrue(evaluate_value_gate(
            [failed], expected_prereg_sha256=expected)["abstention_stop_triggered"])

    def test_cli_can_fail_on_stop(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prereg = root / "prereg.json"
            prereg.write_text("{}")
            ev = root / "ev.json"
            ev.write_text(json.dumps(evaluation("p", passed=False)))
            out = root / "gate.json"
            r = subprocess.run(
                [sys.executable, "-m", "benchmark.value_gate",
                 "--prereg", str(prereg), "--evaluation", str(ev),
                 "--out", str(out), "--fail-on-stop"],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertTrue(json.loads(out.read_text())["abstention_stop_triggered"])


if __name__ == "__main__":
    unittest.main()
