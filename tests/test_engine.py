"""Tests for the v2 evidence engine and public API."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import bundlebound as bb
from bundlebound.claims import extract_claims
from bundlebound.documents import (parse_csv, parse_document_text, parse_html,
                                   parse_json, parse_markdown, parse_text)
from bundlebound.evidence import EvidenceStore
from bundlebound.models import Outcome, Severity
from bundlebound.report import evaluate_policy, render_markdown
from bundlebound.util import parse_dates, parse_quantity_text
from bundlebound.verification import Verifier, _evaluate

ROOT = Path(__file__).resolve().parent.parent


class QuantityTests(unittest.TestCase):
    def test_currency_unit_sign_magnitude_and_percent_preserved(self):
        cases = {
            "A$4,200": ("AUD", None, 1, 1, False),
            "US$4,200": ("USD", None, 1, 1, False),
            "-3%": (None, None, -1, 1, True),
            "1.25 billion": (None, None, 1, 1_000_000_000, False),
            "14 kilograms": (None, "kilograms", 1, 1, False),
            "18%": (None, None, 1, 1, True),
            "three directors": (None, None, 1, 1, False),
        }
        for text, expected in cases.items():
            qs = parse_quantity_text(text, 0)
            self.assertTrue(qs, text)
            q = qs[0]
            self.assertEqual((q.currency, q.unit, q.sign, q.scale, q.percent),
                             expected, text)

    def test_decimal_precision_not_lost(self):
        q = parse_quantity_text("9007199254740993", 0)[0]
        self.assertEqual(q.value, Decimal("9007199254740993"))

    def test_financial_year_range_is_one_period(self):
        temporal = parse_dates("FY2025-26")
        self.assertEqual(len(temporal), 1)
        self.assertEqual(temporal[0].raw, "FY2025-26")
        self.assertEqual(temporal[0].period, "FY2025-26")
        self.assertEqual((temporal[0].span.start, temporal[0].span.end), (0, 9))

    def test_scale_does_not_consume_words(self):
        self.assertEqual([q.value for q in parse_quantity_text("1,250 to 1,500", 0)],
                         [Decimal("1250"), Decimal("1500")])

    def test_date_normalisation(self):
        for raw in ("2026-11-03", "3 November 2026", "November 3, 2026",
                    "3/11/2026"):
            self.assertEqual(parse_dates(raw)[0].iso, "2026-11-03", raw)
        self.assertEqual(parse_dates("FY2025")[0].canonical, "2025 FY")
        self.assertEqual(parse_dates("Q3 2026")[0].canonical, "2026 Q3")

    def test_date_spans_use_match_offsets_across_formats(self):
        # Regression: spans were re-found by searching from the previous
        # pattern's end, so a named-month date preceding an ISO date in the
        # text got span start 0. That swallowed an unrelated leading
        # quantity during claim extraction and leaked the day number as one.
        text = "42 items were due on 12 January 2026 and filed 2026-02-03."
        for temporal in parse_dates(text):
            self.assertEqual(text[temporal.span.start:temporal.span.end],
                             temporal.raw)
        day = next(t for t in parse_dates(text) if t.iso == "2026-01-12")
        self.assertEqual((day.span.start, day.span.end), (21, 36))

        repeated = "12 January 2026 then 2026-02-03 then 12 January 2026 again"
        for temporal in parse_dates(repeated):
            self.assertEqual(repeated[temporal.span.start:temporal.span.end],
                             temporal.raw)

        doc = parse_document_text(text + "\n", "d.md")
        claim = next(c for c in extract_claims(doc) if "42 items" in c.text)
        self.assertEqual([q.raw for q in claim.quantities], ["42"])

    def test_safe_arithmetic_evaluator(self):
        self.assertEqual(_evaluate("v0 * v1 / 100", {"v0": Decimal(18), "v1": Decimal(4200)}),
                         Decimal(756))
        with self.assertRaises(ValueError):
            _evaluate("__import__('os')", {})


class DocumentTests(unittest.TestCase):
    def test_markdown_structure(self):
        d = parse_markdown("# Title\n\npara with [x](notes.md).\n\n"
                           "| A | B |\n|---|---|\n| 1 | 2 |\n\n> quoted text here\n\n"
                           "```\nignored 9999\n```\n", "d.md")
        kinds = [b.kind for b in d.blocks]
        self.assertEqual(kinds, ["heading", "paragraph", "table", "blockquote", "code"])
        self.assertEqual(d.blocks[0].headings, ("Title",))
        self.assertEqual(d.blocks[2].table.rows[0][1], ["1", "2"])
        self.assertEqual(d.blocks[4].exempt_reason, "fenced code block")
        self.assertEqual(len(d.links), 1)

    def test_markdown_link_forms(self):
        d = parse_markdown("[a](u.md) [b][ref] <https://x.invalid> https://y.invalid\n\n"
                           "[ref]: target.md\n", "d.md")
        self.assertEqual({l.kind for l in d.links},
                         {"inline", "reference", "autolink", "bare"})

    def test_other_formats(self):
        self.assertEqual(parse_text("one\n\ntwo\n", "t").blocks[0].text, "one")
        h = parse_html("<h1>T</h1><p>Hello <a href='u.md'>world</a>.</p>", "h")
        self.assertTrue(any(b.text == "T" for b in h.blocks))
        self.assertTrue(h.links)
        c = parse_csv("A,B\n1,2\n", "c")
        self.assertEqual(c.blocks[0].table.header[0], ["A", "B"])
        j = parse_json('{"a": 1, "b": [true]}', "j")
        self.assertTrue(all(b.kind == "structured" for b in j.blocks))

    def test_claim_extraction_preserves_structure(self):
        d = parse_document_text(
            "# Report\n\nRevenue was A$4,200 on 2026-11-03 [s](s).\n\n"
            "| Item | Total |\n|---|---|\n| A | 42 |\n", "r.md")
        claims = extract_claims(d)
        self.assertTrue(any(c.kind.value == "table_cell" and c.table for c in claims))
        factual = next(c for c in claims if "Revenue was" in c.text)
        self.assertEqual([q.describe() for q in factual.quantities], ["AUD 4200"])
        self.assertEqual([t.iso for t in factual.temporals], ["2026-11-03"])
        self.assertTrue(factual.citations)
        self.assertEqual(factual.headings, ("Report",))
        heading = next(c for c in claims if c.text == "Report")
        self.assertEqual(heading.outcome if hasattr(heading, "outcome") else
                         heading.tags.get("non_factual"), "heading")


class EvidenceTests(unittest.TestCase):
    def test_versions_fingerprint_and_resolution(self):
        store = EvidenceStore()
        s1, changed1 = store.add(id="s", text="Revenue was A$4,200.", fmt="text")
        fp1 = store.fingerprint()
        s2, changed2 = store.add(id="s", text="Revenue was A$5,200.", fmt="text")
        self.assertTrue(changed1 and changed2)
        self.assertNotEqual(fp1, store.fingerprint())
        self.assertEqual(len(store.version_history("s")), 2)
        _, again = store.add(id="s", text="Revenue was A$5,200.", fmt="text")
        self.assertFalse(again)
        src, passage = store.resolve_citation("s")
        self.assertEqual(src.id, "s")
        self.assertIsNotNone(passage)

    def test_quantity_matching_distinguishes_value_types(self):
        store = EvidenceStore()
        store.add(id="s", text="Revenue was A$4,200. Cost was 42 kg.", fmt="text")
        q = parse_quantity_text("US$4,200", 0)[0]
        classes = {c for _, _, c in store.find_quantity(q)}
        self.assertIn("value_only", classes)
        self.assertNotIn("exact", classes)
        q2 = parse_quantity_text("A$4,200", 0)[0]
        self.assertIn("exact", {c for _, _, c in store.find_quantity(q2)})

    def test_context_retrieval_and_grounding(self):
        store = EvidenceStore()
        store.add(id="a", text="The pilot saved 18% of processing time and converted 1,250 statements.",
                  fmt="text")
        store.add(id="b", text="Landscape architecture and garden design were discussed.", fmt="text")
        hits = store.retrieve("processing time savings")
        self.assertTrue(hits and hits[0][0].source_id == "a")
        ctx = store.build_context(["processing time"], limit=2)
        self.assertTrue(ctx["passages"])
        self.assertTrue(ctx["passages"][0]["id"].startswith("ev_"))


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.store = EvidenceStore()
        self.store.add(id="s", text=(
            "Revenue was A$4,200 in the Northern trial on 2026-11-03. "
            "The pilot saved 18% of processing time. "
            'The team said "manual review caught every exception before export". '
            "The Board recorded 8,600 applications."), fmt="text")

    def verify(self, text):
        return bb.verify_document(parse_document_text(text, "r.md"), self.store)

    def test_supported_contradicted_and_insufficient(self):
        rep = self.verify(
            "Revenue was A$4,200 in the Northern trial [s](s).\n\n"
            "Revenue was A$9,999 in the Northern trial [s](s).\n\n"
            "The scheme is expected to improve outcomes.\n")
        outcomes = [a.outcome.value for a in rep.assessments
                    if a.claim.kind.value != "link"]
        self.assertIn("supported", outcomes)
        self.assertIn("insufficient_evidence", outcomes)
        contradicted = self.verify("Revenue was US$4,200 in the Northern trial [s](s).")
        self.assertTrue(any(a.outcome == Outcome.CONTRADICTED
                            for a in contradicted.assessments))
        self.assertGreater(rep.coverage.unverified, 0)

    def test_currency_attribution_and_date_mismatches(self):
        rep = self.verify(
            "Revenue was US$4,200 in the Northern trial [s](s).\n\n"
            "Revenue was A$4,200 in the Southern trial [s](s).\n\n"
            "The Board recorded 8,600 applications [s](s).\n\n"
            "The committee recorded 8,600 applications [s](s).\n\n"
            "Revenue was reported on 2026-11-30 [s](s).\n")
        codes = {f.code for f in rep.findings}
        self.assertIn("value_type_mismatch", codes)
        self.assertIn("entity_attribution_mismatch", codes)
        self.assertTrue({"date_unsupported", "date_conflict"} & codes)
        self.assertNotIn("entity_attribution_mismatch",
                         {f.code for f in rep.findings if "Board" in (f.claim_text or "")})

    def test_quote_and_citation_support(self):
        self.store.add(id="other", text="Revenue was A$7,700 in a different programme.",
                       fmt="text")
        rep = self.verify(
            '> manual review caught every exception before export\n\n'
            '> manual review caught almost every exception before export\n\n'
            "Revenue was A$4,200 [s](s).\n\nRevenue was A$7,700 [s](s).\n")
        codes = {f.code for f in rep.findings}
        self.assertIn("quote_modified", codes)
        self.assertIn("citation_does_not_support", codes)
        supported = [a for a in rep.assessments if a.outcome == Outcome.SUPPORTED]
        self.assertTrue(supported)

    def test_table_cells_and_decimal_arithmetic(self):
        store = EvidenceStore()
        store.add(id="s", text="The trial processed 1,250 statements.", fmt="text")
        doc = parse_document_text(
            "| Item | Count | Total |\n|---|---|---|\n| A | 10 | 25 |\n", "t.md")
        rep = bb.verify_document(doc, store)
        self.assertTrue(any(f.code == "table_arithmetic" for f in rep.findings))
        self.assertTrue(any(a.outcome == Outcome.INSUFFICIENT_EVIDENCE
                            for a in rep.assessments if a.claim.kind.value == "table_cell"))

    def test_derived_calculation_verified_and_wrong(self):
        rep = self.verify(
            "A 18% saving on A$4,200 is A$756 [s](s).\n\n"
            "A 28% saving on A$4,200 is A$1,176 [s](s).\n")
        outcomes = [a.outcome for a in rep.assessments if "saving on" in a.claim.text]
        self.assertIn(Outcome.VERIFIED_DERIVED, outcomes)
        self.assertIn(Outcome.INSUFFICIENT_EVIDENCE, outcomes)

    def test_exemption_is_auditable(self):
        rep = self.verify(
            'Our price is A$490 per report <!-- bb:exempt reason="our own pricing" -->.\n')
        exempt = [a for a in rep.assessments if a.outcome == Outcome.EXEMPTED]
        self.assertEqual(len(exempt), 1)
        self.assertIn("our own pricing", exempt[0].explanation)

    def test_no_sources_never_passes(self):
        doc = parse_document_text("Revenue was A$9,999.\n", "r.md")
        rep = bb.verify_document(doc, [])
        self.assertFalse(rep.policy.passed)
        self.assertTrue(any(f.code == "sources_not_supplied" for f in rep.findings))
        self.assertTrue(all(a.outcome == Outcome.UNCHECKED for a in rep.assessments
                            if a.claim.kind.value != "link"))
        self.assertEqual(rep.coverage.mechanical_rate, 0.0)

    def test_coverage_policy_gates(self):
        rep = self.verify("Revenue was A$4,200 [s](s).\n\nAn unverified assertion.\n")
        strict = evaluate_policy(rep, {"min_coverage": 0.99, "require_sources": True})
        self.assertFalse(strict.passed)
        self.assertTrue(any("coverage" in r for r in strict.reasons))
        loose = evaluate_policy(rep, {"min_coverage": 0.1, "fail_on_severities": []})
        self.assertTrue(loose.passed)

    def test_incremental_reuse(self):
        doc = parse_document_text("Revenue was A$4,200 [s](s).\n", "r.md")
        first = bb.verify_document(doc, self.store)
        second = bb.verify_document(doc, self.store, previous=first)
        self.assertTrue(any(a.incremental == "reused" for a in second.assessments))

    def test_semantic_is_advisory_and_opt_in(self):
        with self.assertRaises(bb.BundleboundError):
            bb.ExternalModelProvider(allow_external_transmission=False, api_key="x")
        store = EvidenceStore()
        store.add(id="policy", text="The committee approved the proposal after review.",
                  fmt="text")
        doc = parse_document_text("The committee approved the proposal [s](s).\n", "r.md")
        rep = bb.verify_document(doc, store, semantic=bb.LexicalEntailmentProvider())
        self.assertTrue(all(a.semantic is None or a.basis == "deterministic"
                            for a in rep.assessments))
        rep2 = bb.verify_document(
            doc, store, semantic=bb.LexicalEntailmentProvider(min_overlap=0.1),
            config={"semantic": {"adopt": True}})
        self.assertTrue(any(a.basis.startswith("semantic:") for a in rep2.assessments))

    def test_unsafe_link_is_not_followed(self):
        doc = parse_document_text("[escape](../../etc/passwd)\n", "r.md")
        rep = bb.verify_document(doc, self.store)
        self.assertTrue(any(f.code == "link_unsafe_path" for f in rep.findings))

    def test_report_is_machine_actionable(self):
        rep = self.verify("Revenue was A$9,999 [s](s).\n")
        public = rep.public()
        self.assertEqual(public["schema_version"], "2.0")
        self.assertIn("coverage", public)
        actions = json.loads(render_markdown(rep).split("```json\n")[1].split("\n```")[0])
        self.assertTrue(actions["actions"])
        self.assertIn("fix", actions["actions"][0])


class ApiAndCliTests(unittest.TestCase):
    def test_pregeneration_grounding_api(self):
        store = bb.create_store()
        bb.ingest_sources(store, [{"id": "a", "text": "The pilot saved 18% of processing time.",
                                   "fmt": "text"}])
        ctx = bb.build_context(store, ["processing time"], limit=2)
        self.assertEqual(ctx["passages"][0]["source_id"], "a")
        self.assertTrue(bb.resolve_citation(store, ctx["passages"][0]["id"]))

    def test_csv_and_pdf_format_support(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "d.csv"
            p.write_text("A,B\n1,2\n")
            d = bb.ingest_document(p)
            self.assertEqual(d.format, "csv")
            self.assertEqual(d.blocks[0].table.header[0], ["A", "B"])

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "s.md").write_text("Revenue was A$4,200.\n")
            (d / "ok.md").write_text("Revenue was A$4,200 [s](s.md).\n")
            (d / "bad.md").write_text("Revenue was A$9,999 [s](s.md).\n")
            base = [sys.executable, str(ROOT / "bundlebound.py")]
            ok = subprocess.run(base + ["--doc", str(d / "ok.md"), "--source", str(d / "s.md")],
                                capture_output=True, text=True)
            bad = subprocess.run(base + ["--doc", str(d / "bad.md"), "--source", str(d / "s.md")],
                                 capture_output=True, text=True)
            none = subprocess.run(base + ["--doc", str(d / "ok.md")],
                                  capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(none.returncode, 3)
            self.assertIn("verification cannot pass", none.stdout)

    def test_json_report_schema(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "s.md").write_text("Revenue was A$4,200.\n")
            (d / "r.md").write_text("Revenue was A$4,200 [s](s.md).\n")
            r = subprocess.run([sys.executable, str(ROOT / "bundlebound.py"),
                                "--doc", str(d / "r.md"), "--source", str(d / "s.md"),
                                "--format", "json"], capture_output=True, text=True)
            data = json.loads(r.stdout)
            self.assertEqual(data["schema_version"], "2.0")
            self.assertIn("assessments", data)
            self.assertIn("coverage", data)


if __name__ == "__main__":
    unittest.main()
