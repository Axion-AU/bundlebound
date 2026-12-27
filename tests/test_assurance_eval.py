"""Tests for evidence-grounded prose verdicts, verdict-level evaluation and
zero-setup evidence directory ingestion (AX-218 / bundlebound #23, #24, #27)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import bundlebound as bb
from benchmark.evaluate import check_thresholds, score
from bundlebound.documents import parse_document_text
from bundlebound.models import Outcome
from bundlebound.util import parse_dates, parse_quantity_text

ROOT = Path(__file__).resolve().parent.parent


def verify(text: str, sources: dict[str, str], *, adopt: bool = True):
    store = bb.create_store()
    for sid, body in sources.items():
        store.add(id=sid, text=body, fmt="text")
    doc = parse_document_text(text, "doc.md", "markdown")
    return bb.verify_document(
        doc, store, semantic=bb.LexicalEntailmentProvider(),
        config={"semantic": {"adopt": adopt}})


def assessment_for(report, fragment: str):
    return next(a for a in report.assessments
                if fragment in a.claim.text and a.claim.kind.value != "link")


class WordNumberTests(unittest.TestCase):
    def test_compound_word_numbers(self):
        self.assertEqual(parse_quantity_text("four thousand households", 0)[0].value, 4000)
        self.assertEqual(parse_quantity_text("one hundred and twenty cases", 0)[0].value, 120)
        self.assertEqual(parse_quantity_text("twenty-one days", 0)[0].value, 21)
        self.assertEqual(parse_quantity_text("one hundred and twenty cases", 0)[0].unit, "cases")

    def test_round_labels_are_not_quantities(self):
        self.assertEqual(parse_quantity_text("in round one", 0), [])
        self.assertEqual(parse_quantity_text("in round-one budget", 0), [])

    def test_clock_times_are_temporals_not_quantities(self):
        text = "The page was acknowledged at 09:14 UTC."
        self.assertEqual([q.raw for q in parse_quantity_text(text, 0)], [])
        self.assertEqual([t.canonical for t in parse_dates(text)], ["09:14"])

    def test_bullet_dash_is_not_a_negative_sign(self):
        quantities = parse_quantity_text("- 09:14 UTC: 41 orders", 0)
        self.assertEqual([(q.raw, q.sign) for q in quantities], [("41", 1)])


class ProseVerdictTests(unittest.TestCase):
    def test_prose_supported_contradicted_and_insufficient(self):
        sources = {"evidence.md": (
            "The pilot reduced manual handling time across all teams. "
            "The scheme enrolled 4,000 households.")}
        report = verify(
            "# Summary\n\n"
            "The pilot reduced manual handling time.\n\n"
            "The pilot increased manual handling time.\n\n"
            "The scheme enrolled four thousand households.\n\n"
            "The project delivered twelve new facilities.\n", sources)
        reduced = assessment_for(report, "reduced manual handling time")
        increased = assessment_for(report, "increased manual handling time")
        enrolled = assessment_for(report, "scheme enrolled")
        delivered = assessment_for(report, "twelve new facilities")
        self.assertEqual(reduced.outcome, Outcome.SUPPORTED)
        self.assertEqual(reduced.basis, "semantic:lexical-local")
        self.assertTrue(reduced.evidence)
        self.assertTrue(reduced.evidence[0].quote in sources["evidence.md"])
        self.assertEqual(increased.outcome, Outcome.CONTRADICTED)
        self.assertEqual(enrolled.outcome, Outcome.SUPPORTED)
        self.assertEqual(delivered.outcome, Outcome.INSUFFICIENT_EVIDENCE)

    def test_prose_conflict_between_sources(self):
        report = verify(
            "# Summary\n\nThe committee approved the proposal.\n",
            {"a.md": "The committee approved the proposal.",
             "b.md": "The committee rejected the proposal."})
        a = assessment_for(report, "committee approved")
        self.assertEqual(a.outcome, Outcome.AMBIGUOUS)
        self.assertEqual(a.basis, "semantic:lexical-local")
        self.assertGreaterEqual(len(a.evidence), 2)
        self.assertEqual({r.relationship for r in a.evidence},
                         {"supports", "contradicts"})

    def test_deterministic_error_is_not_masked_by_semantic_support(self):
        report = verify(
            "The recommended supplier was Fabrikam Ltd at A$1.8 million.\n",
            {"ev.md": "The recommended supplier was Contoso Ltd at A$1.8 million."})
        a = assessment_for(report, "Fabrikam")
        self.assertEqual(a.outcome, Outcome.CONTRADICTED)
        self.assertTrue(any(f.code == "entity_attribution_mismatch"
                             for f in a.findings))

    def test_numeric_conflict_and_date_conflict(self):
        report = verify(
            "# Summary\n\n"
            "The supplier achieved a 96% service level in October.\n\n"
            "The supplier achieved an 80% service level in October.\n\n"
            "The board met on 12 March 2026.\n\n"
            "The board met on 12 March 2027.\n",
            {"minutes.md": (
                "The supplier achieved a 96% service level in October. "
                "The board met on 12 March 2026."),
             "dashboard.md": (
                "The supplier achieved a 76% service level in October.")})
        conflict = assessment_for(report, "96% service level")
        wrong_value = assessment_for(report, "80% service level")
        good_date = assessment_for(report, "12 March 2026")
        bad_date = assessment_for(report, "12 March 2027")
        self.assertEqual(conflict.outcome, Outcome.AMBIGUOUS)
        self.assertEqual(wrong_value.outcome, Outcome.CONTRADICTED)
        self.assertEqual(good_date.outcome, Outcome.SUPPORTED)
        self.assertEqual(bad_date.outcome, Outcome.CONTRADICTED)
        self.assertTrue(any(f.code == "date_conflict" for f in bad_date.findings))

    def test_json_report_serializes_duplicate_locations(self):
        report = verify(
            "Revenue was A$8,000. Again A$8,000.\n",
            {"ev.md": "Revenue was A$8,000."})
        payload = report.public()
        json.dumps(payload)  # must not raise
        self.assertTrue(payload["assessments"])

    def test_advisory_mode_keeps_deterministic_outcome(self):
        report = verify("The committee approved the proposal.\n",
                         {"ev.md": "The committee approved the proposal."},
                         adopt=False)
        a = assessment_for(report, "committee approved")
        self.assertEqual(a.outcome, Outcome.INSUFFICIENT_EVIDENCE)
        self.assertIsNotNone(a.semantic)
        self.assertEqual(a.semantic.suggested_outcome, Outcome.SEMANTICALLY_SUPPORTED)


class EvaluationProtocolTests(unittest.TestCase):
    def test_controls_and_denominators(self):
        gold = {"c1": "supported", "c2": "contradicted",
                "c3": "conflicted", "c4": "insufficient"}
        abstain = {k: {"verdict": "insufficient", "confidence": 0.0}
                    for k in gold}
        accept = {k: {"verdict": "supported", "confidence": 1.0}
                   for k in gold}
        a = score(gold, abstain)
        b = score(gold, accept)
        self.assertEqual(a["false_acceptance_count"], 0)
        self.assertEqual(a["supported_recall"], 0.0)
        self.assertEqual(b["false_acceptance_count"], 3)
        self.assertEqual(b["false_acceptance_rate"], 1.0)
        good = {"c1": {"verdict": "supported", "confidence": 1.0},
                "c2": {"verdict": "contradicted", "confidence": 1.0},
                "c3": {"verdict": "conflicted", "confidence": 1.0},
                "c4": {"verdict": "insufficient", "confidence": 0.0}}
        self.assertEqual(score(gold, good)["accuracy"], 1.0)

    def test_threshold_check_reports_failures(self):
        m = {"supported_precision": 0.6, "false_acceptance_rate": 0.01}
        check = check_thresholds(
            m, {"min": {"supported_precision": 0.8},
                "max": {"false_acceptance_rate": 0.05}})
        self.assertFalse(check["passed"])
        failed = [c["metric"] for c in check["checks"] if not c["passed"]]
        self.assertEqual(failed, ["supported_precision"])


class ZeroSetupIngestionTests(unittest.TestCase):
    def test_ingest_directory_is_sorted_and_skips_hidden_and_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sub").mkdir()
            (root / "b.md").write_text("Evidence B.")
            (root / "sub" / "a.txt").write_text("Evidence A.")
            (root / ".hidden.md").write_text("ignored")
            (root / "image.png").write_bytes(b"\x89PNG")
            store = bb.create_store()
            result = bb.ingest_directory(store, root)
            self.assertEqual([s["id"] for s in result["sources"]],
                             ["b.md", "sub/a.txt"])

    def test_cli_accepts_document_and_evidence_folder(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "evidence").mkdir()
            (root / "report.md").write_text(
                "The committee approved the proposal.\n\n"
                "The pilot reduced manual handling time.\n")
            (root / "evidence" / "minutes.md").write_text(
                "The committee approved the proposal.\n\n"
                "The pilot reduced manual handling time across all teams.\n")
            r = subprocess.run(
                [sys.executable, str(ROOT / "bundlebound.py"),
                 "--doc", str(root / "report.md"),
                 "--sources-dir", str(root / "evidence"),
                 "--format", "json"],
                capture_output=True, text=True, cwd=ROOT)
            # contradicted/error default policy: no contradiction here, so 0
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["inputs"]["semantic_provider"], "lexical-local")
            self.assertTrue(data["inputs"]["semantic_adopted"])
            outcomes = {a["claim"]["text"]: a["outcome"]
                        for a in data["assessments"]}
            self.assertEqual(outcomes["The committee approved the proposal."],
                             "supported")
            self.assertEqual(outcomes["The pilot reduced manual handling time."],
                             "supported")


if __name__ == "__main__":
    unittest.main()
