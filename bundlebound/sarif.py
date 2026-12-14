"""Offline SARIF 2.1.0 rendering for verification reports."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import __version__
from .models import BundleReport, Report, Severity


def _artifact_uri(document: str) -> str:
    # Bundle paths are absolute. Keep paths in the checkout portable, and
    # don't turn an external file into a misleading repository-relative URI.
    path = Path(document)
    if path.is_absolute():
        try:
            path = path.relative_to(Path.cwd())
        except ValueError:
            return path.as_uri()
    return quote(path.as_posix())


def report_sarif(report: Report | BundleReport) -> str:
    """Emit one run, retaining each finding but sharing rules across documents."""
    reports = report.reports if isinstance(report, BundleReport) else [report]
    rules: dict[str, int] = {}
    results = []
    for doc in reports:
        for finding in doc.findings:
            code = finding.code
            result: dict[str, Any] = {
                "ruleId": code,
                "ruleIndex": rules.setdefault(code, len(rules)),
                "level": "note" if finding.severity == Severity.INFO else finding.severity.value,
                "message": {"text": finding.message},
            }
            # Location.document can be a manifest ID rather than the file path.
            loc = finding.location
            document = doc.document or (loc.document if loc else None)
            if document:
                physical: dict[str, Any] = {"artifactLocation": {"uri": _artifact_uri(document)}}
                if loc and loc.line is not None and loc.line > 0:
                    physical["region"] = {"startLine": loc.line}
                result["locations"] = [{"physicalLocation": physical}]
            results.append(result)

    driver = {"name": "bundlebound", "version": __version__,
              "rules": [{"id": code} for code in rules]}
    return json.dumps({
        "$schema": "https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/schemas/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": {"driver": driver}, "results": results}],
    }, indent=2) + "\n"
