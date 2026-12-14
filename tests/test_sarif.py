"""Synthetic verification reports and CLI fixtures for SARIF output."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from bundlebound.cli import main
from bundlebound.models import BundleReport, Finding, Location, Report, Severity
from bundlebound.sarif import report_sarif


FIXTURES = Path(__file__).resolve().parents[1] / "examples/dogfood"


class SarifTests(unittest.TestCase):
    def test_shared_rules_and_document_locations(self):
        bundle = BundleReport(reports=[
            Report(document=str(Path.cwd() / "drafts/a #1.md"), findings=[
                Finding("number_unsupported", "Check 42", Severity.ERROR,
                        location=Location("alias", line=7)),
                Finding("review", "Check source", Severity.WARNING),
            ]),
            Report(document="final/b.md", findings=[
                Finding("number_unsupported", "Check 43", Severity.INFO,
                        location=Location("b.md", line=0)),
            ]),
        ])
        log = json.loads(report_sarif(bundle))
        self.assertEqual(log["version"], "2.1.0")
        run, = log["runs"]
        driver = run["tool"]["driver"]
        self.assertEqual(driver["name"], "bundlebound")
        ids = [rule["id"] for rule in driver["rules"]]
        self.assertEqual(ids, ["number_unsupported", "review"])
        results = run["results"]
        self.assertEqual([r["level"] for r in results], ["error", "warning", "note"])
        self.assertEqual(results[0]["message"], {"text": "Check 42"})
        for result in results:
            self.assertEqual(ids[result["ruleIndex"]], result["ruleId"])
        a, b, c = [r["locations"][0]["physicalLocation"] for r in results]
        self.assertEqual(a["artifactLocation"]["uri"], "drafts/a%20%231.md")
        self.assertEqual(a["region"], {"startLine": 7})
        self.assertEqual(c["artifactLocation"]["uri"], "final/b.md")
        self.assertNotIn("region", b)
        self.assertNotIn("region", c)

    def test_empty_report(self):
        run, = json.loads(report_sarif(Report()))["runs"]
        self.assertEqual(run["results"], [])
        self.assertEqual(run["tool"]["driver"]["rules"], [])

    def test_cli_exit_codes(self):
        for expected, args in [
            (0, ["--bundle", str(FIXTURES / "bundle-after.json")]),
            (1, ["--doc", str(FIXTURES / "missing.md")]),
            (2, ["--bundle", str(FIXTURES / "bundle-before.json")]),
            (3, ["--text", "The pilot saved 28% of processing time."]),
        ]:
            with self.subTest(args=args), redirect_stdout(io.StringIO()) as out, \
                    redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main([*args, "--format", "sarif"]), expected, err.getvalue())
                if expected == 1:
                    self.assertIn("document not found", err.getvalue())
                    self.assertEqual(out.getvalue(), "")
                    continue
                run, = json.loads(out.getvalue())["runs"]
                if expected == 2:
                    places = [r["locations"][0]["physicalLocation"] for r in run["results"]]
                    document = FIXTURES / "before.md"
                    uri = (document.relative_to(Path.cwd()).as_posix()
                           if document.is_relative_to(Path.cwd()) else document.as_uri())
                    self.assertIn({"artifactLocation": {"uri": uri},
                                   "region": {"startLine": 3}}, places)

    def test_single_document_output_file(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            path = Path(tmp) / "report.sarif"
            args = ["--doc", str(FIXTURES / "before.md"),
                    "--source", str(FIXTURES / "sources/pilot-notes.md"), "--out", str(path)]
            expected = main([*args, "--format", "json"])
            findings = json.loads(path.read_text())["findings"]
            self.assertTrue(findings)
            status = main([*args, "--format", "sarif"])
            self.assertEqual(status, expected)
            self.assertEqual(out.getvalue(), "")
            run, = json.loads(path.read_text())["runs"]
            self.assertEqual([r["ruleId"] for r in run["results"]],
                             [f["code"] for f in findings])
