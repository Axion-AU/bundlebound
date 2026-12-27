"""Tests for reviewable correction proposals and opt-in application (#25)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import bundlebound as bb
from bundlebound.documents import parse_document_text

ROOT = Path(__file__).resolve().parent.parent


def verify(text: str, source: str):
    store = bb.create_store()
    store.add(id="source.md", text=source, fmt="text")
    doc = parse_document_text(text, "report.md", "markdown")
    return doc, bb.verify_document(
        doc, store, semantic=bb.LexicalEntailmentProvider(),
        config={"semantic": {"adopt": True}})


class CorrectionTests(unittest.TestCase):
    def test_currency_mismatch_proposes_exact_diff(self):
        doc, report = verify(
            "Revenue was US$4,200 in the trial.\n\n"
            "The committee approved the proposal.\n",
            "Revenue was A$4,200 in the trial. "
            "The committee approved the proposal.")
        proposal = bb.propose_corrections(report, doc)
        self.assertEqual(proposal["summary"]["auto_correctable"], 1)
        item = proposal["corrections"][0]
        self.assertTrue(item["safe_to_apply"])
        self.assertEqual(item["original_text"],
                         "Revenue was US$4,200 in the trial.")
        self.assertEqual(item["replacement_text"],
                         "Revenue was A$4,200 in the trial.")
        self.assertIn("-Revenue was US$4,200 in the trial.", item["diff"])
        self.assertIn("+Revenue was A$4,200 in the trial.", item["diff"])
        self.assertEqual(proposal["document_hash"],
                         report.inputs["document_hash"])

    def test_apply_requires_explicit_opt_in_and_preserves_original(self):
        source = "Revenue was A$4,200 in the trial. The committee approved the proposal."
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            report_path = root / "report.md"
            original = ("Revenue was US$4,200 in the trial.\n\n"
                         "The committee approved the proposal.\n")
            report_path.write_text(original)
            doc, report = verify(original, source)
            proposal = bb.propose_corrections(report, doc)
            with self.assertRaises(bb.BundleboundError):
                bb.apply_corrections(report_path, report, proposal)
            out = root / "fixed.md"
            result = bb.apply_corrections(
                report_path, report, proposal, out_path=out, allow_apply=True)
            self.assertTrue(result["original_preserved"])
            self.assertEqual(report_path.read_text(), original)
            fixed = out.read_text()
            self.assertIn("Revenue was A$4,200 in the trial.", fixed)
            self.assertIn("The committee approved the proposal.", fixed)
            self.assertNotIn("US$4,200", fixed)

    def test_changed_input_hash_is_refused(self):
        source = "Revenue was A$4,200 in the trial."
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            report_path = root / "report.md"
            report_path.write_text("Revenue was US$4,200 in the trial.\n")
            doc, report = verify(report_path.read_text(), source)
            proposal = bb.propose_corrections(report, doc)
            report_path.write_text("Revenue was US$4,200 in the trial.\nChanged.\n")
            with self.assertRaises(bb.BundleboundError) as ctx:
                bb.apply_corrections(
                    report_path, report, proposal,
                    out_path=root / "fixed.md", allow_apply=True)
            self.assertIn("hash mismatch", str(ctx.exception))

    def test_manual_review_items_are_not_applied(self):
        doc, report = verify(
            "The supplier achieved a 80% service level in October.\n",
            "The supplier achieved a 96% service level in October.")
        proposal = bb.propose_corrections(report, doc)
        # The wrong figure can be replaced deterministically.
        self.assertTrue(proposal["corrections"])
        doc2, report2 = verify(
            "The pilot increased manual handling time.\n",
            "The pilot reduced manual handling time.")
        proposal2 = bb.propose_corrections(report2, doc2)
        self.assertEqual(proposal2["summary"]["auto_correctable"], 0)
        self.assertTrue(proposal2["manual_review"])
        self.assertFalse(proposal2["manual_review"][0]["safe_to_apply"])

    def test_cli_propose_and_apply_reverifies(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            report = root / "report.md"
            source = root / "source.md"
            proposals = root / "proposals.json"
            fixed = root / "report-fixed.md"
            report.write_text(
                "Revenue was US$4,200 in the trial.\n\n"
                "The committee approved the proposal.\n")
            source.write_text(
                "Revenue was A$4,200 in the trial. "
                "The committee approved the proposal.")
            r1 = subprocess.run(
                [sys.executable, "-m", "bundlebound", "--doc", str(report),
                 "--source", str(source), "--propose-corrections", str(proposals),
                 "--format", "json"],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r1.returncode, 2, r1.stderr)
            self.assertTrue(proposals.is_file())
            r2 = subprocess.run(
                [sys.executable, "-m", "bundlebound", "--doc", str(report),
                 "--source", str(source), "--apply-corrections", str(proposals),
                 "--corrected-out", str(fixed), "--format", "json"],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            data = json.loads(r2.stdout)
            self.assertEqual(data["document"], str(fixed))
            self.assertTrue(data["policy"]["passed"])
            self.assertIn("Revenue was A$4,200", fixed.read_text())
            self.assertIn("US$4,200", report.read_text())  # original untouched
            outcomes = {a["claim"]["text"]: a["outcome"]
                         for a in data["assessments"]}
            self.assertEqual(
                outcomes["Revenue was A$4,200 in the trial."], "supported")
            self.assertEqual(
                outcomes["The committee approved the proposal."], "supported")


if __name__ == "__main__":
    unittest.main()
