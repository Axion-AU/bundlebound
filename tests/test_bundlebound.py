import json, subprocess, sys, unittest
from pathlib import Path
HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import bundlebound as verifier

FIX = HERE / "fixtures"

def run(doc):
    return verifier.verify(FIX / doc, [FIX / "source.md"],
                           json.loads((FIX / "links.json").read_text()),
                           json.loads((FIX / "schema.json").read_text()))

class VerifierTests(unittest.TestCase):
    def test_good_document_has_no_findings(self):
        report = run("good.md")
        self.assertEqual(report["findings"], [], report["findings"])

    def test_bad_document_catches_planted_errors(self):
        report = run("bad.md")
        checks = {(f["check"], f["severity"]) for f in report["findings"]}
        for expected in [("quote_not_in_source", "error"),
                         ("percentage_not_in_source", "error"),
                         ("currency_not_in_source", "error"),
                         ("date_not_in_source", "error"),
                         ("number_not_in_source", "warning"),
                         ("link_broken", "error"),
                         ("link_changed", "warning"),
                         ("table_arithmetic", "error"),
                         ("json_schema", "error"),
                         ("citation_missing", "warning")]:
            self.assertIn(expected, checks)
        # both column-total and row-total arithmetic errors
        self.assertEqual(sum(1 for f in report["findings"] if f["check"] == "table_arithmetic"), 2)
        # exact claim/expected values are reported
        pct = next(f for f in report["findings"] if f["check"] == "percentage_not_in_source")
        self.assertIn("28", pct["claim"])
        date_f = next(f for f in report["findings"] if f["check"] == "date_not_in_source")
        self.assertEqual(date_f["expected_in_source"], "2026-11-30")

    def test_date_formats_normalise(self):
        for raw in ("2026-11-03", "3 November 2026", "November 3, 2026", "3/11/2026"):
            self.assertEqual(verifier.extract_dates(raw)[0][0], "2026-11-03", raw)

    def test_small_numbers_and_code_ignored(self):
        findings = verifier.check_numbers(
            ["There are 3 steps and 10 items.", "Use `version 9999` here."],
            "no numbers here", set())
        # inline code is stripped by strip_code in verify(); check_numbers alone
        # still ignores small integers
        self.assertTrue(all("9999" in f["claim"] for f in findings))

    def test_external_link_without_fixture_is_info_not_error(self):
        findings = verifier.check_links(["[x](https://example.invalid/unknown)"], FIX / "good.md", {})
        self.assertEqual([(f["check"], f["severity"]) for f in findings],
                         [("link_unchecked_offline", "info")])

    def test_json_schema_subset(self):
        schema = json.loads((FIX / "schema.json").read_text())
        self.assertEqual(verifier.check_json_schema({"name": "a", "count": 1, "status": "done"}, schema), [])
        bad = verifier.check_json_schema({"count": "many", "status": "nope"}, schema)
        self.assertEqual(len(bad), 3)  # missing name, count type, status enum

    def test_cli_exit_codes_and_json_format(self):
        base = [sys.executable, str(ROOT / "bundlebound.py"), "--source", str(FIX / "source.md"),
                "--links", str(FIX / "links.json"), "--schema", str(FIX / "schema.json")]
        r = subprocess.run(base + ["--doc", str(FIX / "verifiable.md")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Policy: PASS", r.stdout)
        r = subprocess.run(base + ["--doc", str(FIX / "bad.md"), "--format", "json"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertGreater(json.loads(r.stdout)["counts"]["error"], 0)

if __name__ == "__main__":
    unittest.main()

class RegressionTests(unittest.TestCase):
    def test_no_sources_is_info_not_silent_pass(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
            fh.write("Revenue was A$9,999 last month.\n"); path = fh.name
        try:
            report = verifier.verify(Path(path), [])
        finally:
            os.unlink(path)
        checks = {(f["check"], f["severity"]) for f in report["findings"]}
        self.assertIn(("sources_not_supplied", "info"), checks)
        self.assertIn(("citation_missing", "warning"), checks)  # runs without sources

    def test_inline_scare_quote_warns_blockquote_errors(self):
        src = verifier.normalise_text("unrelated source text")
        inline = verifier.check_quotes(['This is the "negligible maintenance" claim.'], src)
        block = verifier.check_quotes(['> a genuinely attributed quotation here'], src)
        self.assertEqual([(f["check"], f["severity"]) for f in inline],
                         [("quote_not_in_source", "warning")])
        self.assertEqual([(f["check"], f["severity"]) for f in block],
                         [("quote_not_in_source", "error")])

    def test_duplicate_claims_deduped_with_occurrences(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
            fh.write("Price is $490 here.\nAgain $490 there.\nAnd $490 once more.\n"); path = fh.name
        try:
            report = verifier.verify(Path(path), [FIX / "source.md"])
        finally:
            os.unlink(path)
        cur = [f for f in report["findings"] if f["check"] == "currency_not_in_source"]
        self.assertEqual(len(cur), 1)
        self.assertEqual(cur[0].get("occurrences"), 3)

    def test_slash_dates_accept_us_order(self):
        from bundlebound.util import parse_dates
        self.assertEqual([(t.raw, t.iso) for t in parse_dates("12/25/2024")],
                         [("12/25/2024", "2024-12-25")])
        # Unambiguous day-first input keeps its meaning.
        self.assertEqual([(t.raw, t.iso) for t in parse_dates("25/12/2024")],
                         [("25/12/2024", "2024-12-25")])
        # Ambiguous input stays day first, the documented default.
        self.assertEqual([(t.raw, t.iso) for t in parse_dates("03/04/2024")],
                         [("03/04/2024", "2024-04-03")])

    def test_month_year_is_not_duplicated_inside_a_full_date(self):
        from bundlebound.util import parse_dates
        temporals = [(t.raw, t.iso) for t in parse_dates("15 March 2024")]
        self.assertEqual(temporals, [("15 March 2024", "2024-03-15")])
        # A standalone month and year is still read as a month.
        self.assertEqual([(t.raw, t.iso) for t in parse_dates("March 2024")],
                         [("March 2024", "2024-03")])

class BundleAllowlistTests(unittest.TestCase):
    """Dogfood false-positive classes must be handled by explicit,
    auditable allowlist entries — without weakening genuine errors."""

    def setUp(self):
        import tempfile
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "source.md").write_text(
            "Revenue was A$4,200 on 2026-11-03, up 18%.\n"
            'The team said "manual review caught every exception before export".\n')

    def verify_text(self, text, allowlist=None, name="doc.md"):
        doc = self.dir / name
        doc.write_text(text)
        return verifier.verify(doc, [self.dir / "source.md"], allowlist=allowlist)

    def test_own_pricing_allowlisted_genuine_currency_still_errors(self):
        report = self.verify_text(
            "Our proposed price is $490 per report.\n"
            "Revenue was A$5,200 in the trial month [source](source.md).\n",
            allowlist=[{"value": "$490", "category": "own_pricing",
                        "reason": "our proposed price, not a sourced claim"}])
        self.assertEqual([f["claim"] for f in report["allowlisted"]
                          if f["check"] == "currency_not_in_source"], ["$490"])
        errors = [f for f in report["findings"] if f["check"] == "currency_not_in_source"]
        self.assertEqual([f["claim"] for f in errors], ["A$5,200"])
        self.assertEqual(errors[0]["severity"], "error")
        # Suppression is reported, with its reason — never silent.
        entry = report["allowlisted"][0]["allowlist"]
        self.assertEqual(entry["category"], "own_pricing")
        self.assertIn("proposed price", entry["reason"])
        self.assertEqual(report["counts"]["allowlisted"], len(report["allowlisted"]))

    def test_derived_illustrative_and_spec_values(self):
        report = self.verify_text(
            "That is a 42% margin on the example balance of A$9,999.\n"
            "Thresholds are 400 and 600, tolerance 0.011, Python 3.12, HTTP 500.\n"
            "An unrelated count of 777 widgets appeared.\n",
            allowlist=[
                {"value": "42%", "category": "derived", "reason": "computed from sourced figures"},
                {"value": "A$9,999", "category": "illustrative", "reason": "worked example"},
                {"value": "400", "category": "spec", "reason": "configured threshold"},
                {"value": "600", "category": "spec", "reason": "configured threshold"},
                {"value": "0.011", "category": "spec", "reason": "arithmetic tolerance"},
                {"value": "3.12", "category": "spec", "reason": "Python version"},
                {"value": "500", "category": "spec", "reason": "HTTP status code"},
            ])
        allowlisted = {f["claim"] for f in report["allowlisted"]}
        self.assertTrue({"42%", "A$9,999", "400", "600", "0.011", "3.12", "500"} <= allowlisted)
        remaining = [f for f in report["findings"] if f["check"] == "number_not_in_source"]
        self.assertEqual([f["claim"] for f in remaining], ["777"])  # genuine signal kept

    def test_date_and_quote_allowlist_genuine_errors_kept(self):
        report = self.verify_text(
            "The reforms commence on 1 July 2027 [source](source.md).\n"
            "Revenue was reported on 2026-11-30 [source](source.md).\n"
            '> a fabricated attributed quotation that is not in the source\n'
            'This is the "negligible maintenance" pitch.\n',
            allowlist=[
                {"value": "2027-07-01", "category": "cited_external",
                 "reason": "commencement date in cited legislation summary"},
                {"value": "negligible maintenance", "category": "illustrative",
                 "reason": "our own coined phrase, not a quotation"},
            ])
        checks = {(f["check"], f["severity"]) for f in report["findings"]}
        self.assertIn(("date_not_in_source", "error"), checks)       # 2026-11-30
        self.assertIn(("quote_not_in_source", "error"), checks)      # blockquote
        self.assertEqual({f["check"] for f in report["allowlisted"]},
                         {"date_not_in_source", "quote_not_in_source"})

    def test_citation_warning_suppressed_only_when_values_allowlisted(self):
        report = self.verify_text(
            "Our price is $490 per report.\nRevenue was A$5,200 last month.\n",
            allowlist=[{"value": "$490", "category": "own_pricing",
                        "reason": "our proposed price"}])
        cited = [f for f in report["findings"] if f["check"] == "citation_missing"]
        self.assertEqual(len(cited), 1)
        self.assertIn("5,200", cited[0]["claim"])
        self.assertIn("citation_missing", {f["check"] for f in report["allowlisted"]})

    def test_reason_category_and_exact_value_required(self):
        for bad in ([{"value": "$490", "category": "own_pricing"}],
                    [{"value": "$490", "reason": "x"}],
                    [{"value": "$490", "category": "whatever", "reason": "x"}],
                    [{"value": "$*", "category": "own_pricing", "reason": "x"}],
                    [{"value": "$490", "category": "own_pricing", "reason": "  "}]):
            with self.assertRaises(verifier.BundleError, msg=str(bad)):
                verifier.parse_allowlist(bad)
        with self.assertRaises(verifier.BundleError):  # duplicate entry
            verifier.parse_allowlist([
                {"value": "$490", "category": "own_pricing", "reason": "a"},
                {"value": "$490", "category": "own_pricing", "reason": "b"}])

    def test_expired_entry_does_not_suppress_review_overdue_warns(self):
        report = self.verify_text(
            "Price is $490 and the example fee is $149.\n",
            allowlist=[
                {"value": "$490", "category": "own_pricing", "reason": "old price",
                 "expires": "2020-01-01"},
                {"value": "$149", "category": "own_pricing", "reason": "current price",
                 "review_date": "2020-06-01"},
            ])
        errors = [f["claim"] for f in report["findings"]
                  if f["check"] == "currency_not_in_source"]
        self.assertEqual(errors, ["$490"])  # expired: genuine error stands
        self.assertEqual([f["claim"] for f in report["allowlisted"]
                          if f["check"] == "currency_not_in_source"], ["$149"])
        checks = {f["check"] for f in report["findings"]}
        self.assertIn("allowlist_expired", checks)
        self.assertIn("allowlist_review_overdue", checks)

    def test_scope_limits_suppression(self):
        entry = {"value": "$490", "category": "own_pricing", "reason": "price",
                 "scope": {"documents": ["pricing.md"]}}
        other = self.verify_text("Price is $490.\n", allowlist=[entry], name="report.md")
        self.assertEqual(other["allowlisted"], [])
        self.assertIn("currency_not_in_source", {f["check"] for f in other["findings"]})
        scoped = self.verify_text("Price is $490.\n", allowlist=[entry], name="pricing.md")
        self.assertEqual(len([f for f in scoped["allowlisted"]
                              if f["check"] == "currency_not_in_source"]), 1)
        ctx = {"value": "$490", "category": "own_pricing", "reason": "price",
               "scope": {"line_contains": "founding"}}
        miss = self.verify_text("Revenue was $490.\n", allowlist=[ctx])
        self.assertEqual(miss["allowlisted"], [])
        hit = self.verify_text("Founding price is $490.\n", allowlist=[ctx])
        self.assertEqual(len([f for f in hit["allowlisted"]
                              if f["check"] == "currency_not_in_source"]), 1)

    def test_unused_entry_reported_as_info(self):
        report = self.verify_text(
            "Revenue was A$4,200 [source](source.md).\n",
            allowlist=[{"value": "$490", "category": "own_pricing", "reason": "price"}])
        unused = [f for f in report["findings"] if f["check"] == "allowlist_unused"]
        self.assertEqual([(f["severity"], f["claim"]) for f in unused], [("info", "$490")])

    # ---- bundles ----

    def write_bundle(self, data, name="bundle.json"):
        p = self.dir / name
        p.write_text(json.dumps(data))
        return p

    def test_bundle_missing_sources_clear_collected_error(self):
        (self.dir / "report.md").write_text("Revenue was A$4,200.\n")
        bundle = self.write_bundle({
            "name": "t", "documents": ["report.md", "gone.md"],
            "sources": ["source.md", "missing-notes.md",
                        {"url": "https://example.com/page", "title": "Cited"}]})
        with self.assertRaises(verifier.BundleError) as ctx:
            verifier.load_bundle(bundle)
        msg = str(ctx.exception)
        self.assertIn("source file not found: missing-notes.md", msg)
        self.assertIn("document not found: gone.md", msg)
        self.assertIn("unchecked", msg)

    def test_bundle_requires_sources_or_explicit_opt_out(self):
        (self.dir / "report.md").write_text("Hello.\n")
        with self.assertRaises(verifier.BundleError):
            verifier.load_bundle(self.write_bundle({"documents": ["report.md"]}))
        with self.assertRaises(verifier.BundleError):
            verifier.load_bundle(self.write_bundle(
                {"documents": ["report.md"], "sources": []}, "b2.json"))
        ok = verifier.verify_bundle(self.write_bundle(
            {"documents": ["report.md"], "sources": [], "allow_no_sources": True}, "b3.json"))
        checks = {f["check"] for f in ok["reports"][0]["findings"]}
        self.assertIn("sources_not_supplied", checks)

    def test_bundle_url_sources_are_citations_never_fetched(self):
        (self.dir / "report.md").write_text("Revenue was A$4,200 [x](https://example.com/page).\n")
        report = verifier.verify_bundle(self.write_bundle({
            "name": "t", "documents": ["report.md"],
            "sources": ["source.md", {"url": "https://example.com/page",
                                      "title": "Cited page", "accessed": "2026-12-12"}]}))
        r = report["reports"][0]
        self.assertEqual(r["external_sources"][0]["fetched"], False)
        info = [f for f in r["findings"] if f["check"] == "external_source_not_fetched"]
        self.assertEqual([(f["severity"], f["claim"]) for f in info],
                         [("info", "https://example.com/page")])

    def test_bundle_multi_doc_per_doc_sources_and_allowlist_file(self):
        (self.dir / "pricing.md").write_text("Our price is $490 per report.\n")
        (self.dir / "report.md").write_text("Revenue was A$5,200 [source](source.md).\n")
        (self.dir / "allow.json").write_text(json.dumps(
            [{"value": "$490", "category": "own_pricing", "reason": "our price",
              "scope": {"documents": ["pricing.md"]}}]))
        report = verifier.verify_bundle(self.write_bundle({
            "name": "example", "owner": "Example Team",
            "documents": ["pricing.md",
                          {"path": "report.md", "sources": ["source.md"]}],
            "sources": ["source.md"], "allowlist_file": "allow.json"}))
        self.assertEqual(report["bundle"]["owner"], "Example Team")
        self.assertEqual(report["counts"]["allowlisted"], 2)  # currency + citation
        self.assertEqual(report["counts"]["error"], 1)        # genuine A$5,200
        md = verifier.render_bundle_markdown(report)
        self.assertIn("Allowlisted (suppressed by explicit entry", md)
        self.assertIn("own_pricing: our price", md)

    def test_bundle_unknown_key_and_bad_source_entry_rejected(self):
        (self.dir / "report.md").write_text("Hello.\n")
        with self.assertRaises(verifier.BundleError):
            verifier.load_bundle(self.write_bundle(
                {"documents": ["report.md"], "sources": ["source.md"], "sorces": []}))
        with self.assertRaises(verifier.BundleError):
            verifier.load_bundle(self.write_bundle(
                {"documents": ["report.md"],
                 "sources": [{"path": "source.md", "url": "https://example.com"}]}, "b2.json"))

    def test_cli_bundle_exit_codes_and_init_bundle(self):
        (self.dir / "pricing.md").write_text("Our price is $490 per report.\n")
        bundle = self.write_bundle({
            "documents": ["pricing.md"], "sources": ["source.md"],
            "allowlist": [{"value": "$490", "category": "own_pricing",
                           "reason": "our price"}]})
        base = [sys.executable, str(ROOT / "bundlebound.py")]
        r = subprocess.run(base + ["--bundle", str(bundle)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # allowlisted, not failed
        self.assertIn("allowlisted", r.stdout)
        (self.dir / "pricing.md").write_text("Revenue was A$5,200 [s](source.md).\n")
        r = subprocess.run(base + ["--bundle", str(bundle)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)  # genuine error still gates CI
        # init-bundle: writes a template, refuses overwrite, and the
        # template's placeholder sources produce a clear missing-file error.
        init = self.dir / "starter.json"
        r = subprocess.run(base + ["--init-bundle", str(init)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = subprocess.run(base + ["--init-bundle", str(init)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("refusing to overwrite", r.stderr)
        r = subprocess.run(base + ["--bundle", str(init)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not found", r.stderr)


class SourcesInputTests(unittest.TestCase):
    def test_parse_list_input_space_separated(self):
        self.assertEqual(verifier.parse_list_input("a.md b.md  c.md"),
                         ["a.md", "b.md", "c.md"])

    def test_parse_list_input_newline_separated_with_spaces(self):
        self.assertEqual(
            verifier.parse_list_input("sources/my notes.md\nsources/other.md\n"),
            ["sources/my notes.md", "sources/other.md"])

    def test_parse_list_input_empty(self):
        self.assertEqual(verifier.parse_list_input(""), [])
        self.assertEqual(verifier.parse_list_input("  \n  "), [])

    def test_cli_sources_input_multiline_and_space(self):
        for value in (str(FIX / "source.md") + "\n" + str(FIX / "notes.md"),
                      str(FIX / "source.md") + " " + str(FIX / "notes.md")):
            r = subprocess.run(
                [sys.executable, str(ROOT / "bundlebound.py"),
                 "--doc", str(FIX / "verifiable.md"), "--sources-input", value,
                 "--links", str(FIX / "links.json"),
                 "--schema", str(FIX / "schema.json")],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_verifier_shim_still_runs(self):
        r = subprocess.run(
            [sys.executable, str(ROOT / "verifier.py"),
             "--doc", str(FIX / "verifiable.md"), "--source", str(FIX / "source.md"),
             "--links", str(FIX / "links.json"),
             "--schema", str(FIX / "schema.json")],
            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
