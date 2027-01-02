"""Tests for evidence-backed contextual findings (#21)."""
from __future__ import annotations

import unittest

import bundlebound as bb
from bundlebound.documents import parse_document_text


def verify(text: str, source: str, severity: str = "warning"):
    store = bb.create_store()
    store.add(id="evidence.md", text=source, fmt="text")
    doc = parse_document_text(text, "report.md", "markdown")
    return bb.verify_document(
        doc, store, semantic=bb.LexicalEntailmentProvider(),
        config={"semantic": {"adopt": True},
                "context": {"enabled": True, "severity": severity}})


def findings_for(report, fragment: str):
    return [f for a in report.assessments if fragment in a.claim.text
            for f in a.findings]


class ContextFindingTests(unittest.TestCase):
    def test_omitted_qualification_is_reported_with_evidence(self):
        source = ("The trial reduced processing time by 18%, but error rates "
                  "rose from 2% to 5%.")
        report = verify("The trial reduced processing time by 18%.\n", source)
        claim = next(a for a in report.assessments
                      if "processing time" in a.claim.text)
        self.assertEqual(claim.outcome.value, "supported")
        omitted = [f for f in claim.findings
                    if f.code == "qualification_omitted"]
        self.assertEqual(len(omitted), 1)
        self.assertTrue(omitted[0].meta["contextual"])
        self.assertIn("error rates", omitted[0].meta["omitted_context"])
        self.assertEqual(omitted[0].evidence[0].quote,
                         "The trial reduced processing time by 18%, but error "
                         "rates rose from 2% to 5%.")
        self.assertEqual(omitted[0].evidence[0].relationship, "context")

    def test_claim_including_the_qualification_has_no_omission_finding(self):
        source = ("The trial reduced processing time by 18%, but error rates "
                  "rose from 2% to 5%.")
        report = verify(
            "The trial reduced processing time by 18%, but error rates rose "
            "from 2% to 5%.\n", source)
        self.assertEqual(findings_for(report, "processing time"), [])
        # outcome for the combined claim is contradicted by deterministic qty?
        # The finding check is what this test covers.

    def test_selective_quotation_is_reported(self):
        source = ('The team said "manual review caught every exception before '
                  'export, but only for small exports".')
        report = verify("> manual review caught every exception before export\n",
                         source)
        findings = findings_for(report, "manual review")
        codes = {f.code for f in findings}
        self.assertIn("selective_quotation", codes)
        f = next(f for f in findings if f.code == "selective_quotation")
        self.assertIn("only for small exports", f.meta["omitted_context"])
        self.assertIn("but only for small exports", f.message)

    def test_scope_mismatch_is_reported(self):
        source = "Two of the five teams reduced handling time."
        report = verify("All teams reduced handling time.\n", source)
        codes = {f.code for f in findings_for(report, "All teams")}
        self.assertIn("scope_mismatch", codes)

    def test_unsupported_causal_inference_is_reported(self):
        source = "The treatment was associated with lower costs."
        report = verify("The treatment causes lower costs.\n", source)
        codes = {f.code for f in findings_for(report, "causes")}
        self.assertIn("unsupported_causal_inference", codes)

    def test_severity_is_configurable(self):
        source = "The trial reduced processing time, but error rates rose."
        report = verify("The trial reduced processing time.\n", source,
                         severity="error")
        f = next(f for f in findings_for(report, "processing time")
                 if f.code == "qualification_omitted")
        self.assertEqual(f.severity.value, "error")
        self.assertFalse(report.policy.passed)

    def test_material_omission_reports_dropped_forecast_qualifier(self):
        source = ("Net debt is forecast to reach $199 billion by 2025, "
                  "subject to policy changes.")
        report = verify("Net debt is $199 billion.\n", source)
        claim = next(a for a in report.assessments
                      if "Net debt" in a.claim.text)
        self.assertEqual(claim.outcome.value, "supported")
        omitted = [f for f in claim.findings
                    if f.code == "material_omission"]
        self.assertEqual(len(omitted), 1)
        self.assertIn("forecast", omitted[0].meta["omitted_context"])
        self.assertTrue(omitted[0].meta["contextual"])

    def test_unsupported_generalisation_is_reported(self):
        source = "Three of the five teams reduced handling time in Q1."
        report = verify("Teams generally reduced handling time.\n", source)
        codes = {f.code for f in findings_for(report, "Teams generally")}
        self.assertIn("unsupported_generalisation", codes)


if __name__ == "__main__":
    unittest.main()
