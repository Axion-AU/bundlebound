"""Report rendering and configurable CI policy evaluation."""
from __future__ import annotations

import json
from typing import Any

from .models import (ADVISORY_OUTCOMES, UNVERIFIED_OUTCOMES, BundleReport,
                     ClaimAssessment, Coverage, Outcome, PolicyDecision, Report,
                     Severity)

DEFAULT_POLICY: dict[str, Any] = {
    "require_sources": True,
    "min_coverage": 0.75,
    "min_evidence_coverage": 0.0,
    "max_unverified_ratio": 1.0,
    "max_contradictions": 0,
    "fail_on_outcomes": ["contradicted"],
    "fail_on_severities": ["error"],
    "semantic_mode": "advisory",
}


def merge_policy(*layers: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_POLICY)
    for layer in layers:
        if layer:
            out.update({k: v for k, v in layer.items() if v is not None})
    return out


def evaluate_policy(report: Report, policy: dict[str, Any] | None = None) -> PolicyDecision:
    p = merge_policy(policy)
    reasons: list[str] = []
    c = report.coverage
    if p.get("require_sources") and report.inputs.get("source_count", 0) == 0:
        reasons.append("no evidence sources were supplied (verification cannot pass)")
    minimum = float(p.get("min_coverage", 0))
    if c.total_claims and c.resolution_rate < minimum:
        reasons.append(f"resolution coverage {c.resolution_rate:.0%} is below "
                       f"the required {minimum:.0%} (mechanical "
                       f"{c.mechanical_rate:.0%}, semantic "
                       f"{c.semantic_resolved}/{c.total_claims})")
    min_mech = float(p.get("min_mechanical_coverage", 0))
    if c.total_claims and c.mechanical_rate < min_mech:
        reasons.append(f"mechanical coverage {c.mechanical_rate:.0%} is below "
                       f"the required {min_mech:.0%}")
    min_ev = float(p.get("min_evidence_coverage", 0))
    if c.total_claims and c.evidence_rate < min_ev:
        reasons.append(f"evidence-backed coverage {c.evidence_rate:.0%} is below "
                       f"the required {min_ev:.0%}")
    max_unverified = float(p.get("max_unverified_ratio", 1))
    if c.total_claims and c.unverified / c.total_claims > max_unverified:
        reasons.append(f"unverified claims {c.unverified}/{c.total_claims} exceed "
                       f"the allowed ratio {max_unverified:.0%}")
    max_contra = int(p.get("max_contradictions", 0))
    n_contra = c.outcomes.get(Outcome.CONTRADICTED.value, 0)
    if n_contra > max_contra:
        reasons.append(f"{n_contra} contradicted claim(s) exceed the maximum {max_contra}")
    fail_outcomes = {str(x).lower() for x in (p.get("fail_on_outcomes") or [])}
    for outcome in fail_outcomes:
        n = c.outcomes.get(outcome, 0)
        if n:
            reasons.append(f"{n} claim(s) have outcome '{outcome}'")
    fail_sev = {str(x).lower() for x in (p.get("fail_on_severities") or [])}
    counts = report.summary.get("counts", {})
    for sev in fail_sev:
        if counts.get(sev, 0):
            reasons.append(f"{counts[sev]} finding(s) at severity '{sev}'")
    return PolicyDecision(passed=not reasons, reasons=reasons, policy=p)


def _remediation_actions(report: Report) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for f in report.findings:
        if f.severity == Severity.INFO:
            continue
        loc = f.location
        actions.append({
            "claim_id": f.claim_id, "code": f.code,
            "location": {
                "document": loc.document if loc else report.document,
                "line": loc.line if loc else None,
                "row": loc.row if loc else None, "cell": loc.cell if loc else None,
            },
            "problem": f.message, "fix": f.remediation,
            "evidence": [e.public() for e in f.evidence[:3]],
        })
    for a in report.assessments:
        if a.outcome == Outcome.INSUFFICIENT_EVIDENCE and not a.remediation:
            actions.append({
                "claim_id": a.claim.id, "code": "insufficient_evidence",
                "location": {"document": a.claim.location.document,
                             "line": a.claim.location.line},
                "problem": a.explanation or "Claim lacks supporting evidence.",
                "fix": a.remediation or "Supply evidence, correct the claim, or remove it.",
                "evidence": [],
            })
    return actions


def render_markdown(report: Report) -> str:
    c = report.coverage
    counts = report.summary.get("counts", {})
    s = [f"# Bundlebound report — `{report.document}`", "",
         f"**Policy: {'PASS' if report.policy.passed else 'FAIL'}**"
         + ("" if report.policy.passed else " — " + "; ".join(report.policy.reasons)), "",
         f"Verification coverage: **{c.mechanical_rate:.0%}** "
         f"({c.mechanically_verified}/{c.total_claims} mechanically resolved); "
         f"semantic evidence-grounded: {c.semantic_resolved}; "
         f"evidence-backed: **{c.evidence_rate:.0%}**; "
         f"unverified: {c.unverified}; exempted: {c.exempted}; "
         f"not applicable: {c.not_applicable}.", "",
         f"{counts.get('error', 0)} errors · {counts.get('warning', 0)} warnings · "
         f"{counts.get('info', 0)} info.", "",
         "Outcomes: " + ", ".join(f"{k}={v}" for k, v in sorted(c.outcomes.items())) or "none",
         "", f"Evidence fingerprint: `{report.inputs.get('evidence_fingerprint', '-')}`", ""]
    if not report.findings:
        s.append("No findings.")
    else:
        s += ["## Findings", ""]
        for f in report.findings:
            loc = f.location.compact() if f.location else "document"
            occ = f" (×{f.meta['occurrences']})" if f.meta.get("occurrences") else ""
            s.append(f"- **{f.severity.value}** `{f.code}` @ {loc}{occ}: {f.message}")
            if f.claim_text:
                s.append(f"  - Claim: {f.claim_text[:240]!r}")
            if f.remediation:
                s.append(f"  - Fix: {f.remediation}")
            for e in f.evidence[:3]:
                s.append(f"  - Evidence [{e.source_id}/{e.passage_id}] "
                         f"({e.relationship}): {e.quote[:180]!r}")
        s.append("")
    exempted = [a for a in report.assessments if a.outcome.value == "explicitly_exempted"]
    if exempted:
        s += ["## Allowlisted / explicitly exempted (shown for audit, never silent)", ""]
        for a in exempted:
            reason = (a.exempt_entry or {}).get("reason") or a.explanation
            s.append(f"- `{a.claim.id}` @ {a.claim.location.compact()}: "
                     f"{a.claim.text[:200]!r} — allowlisted: {reason}")
        s.append("")
    s += ["## Claim outcomes", "",
          "| Claim | Outcome | Basis | Evidence | Location |",
          "|---|---|---|---|---|"]
    for a in report.assessments:
        s.append(f"| `{a.claim.id}` | {a.outcome.value} | {a.basis} | "
                 f"{len(a.evidence)} | {a.claim.location.compact()} |")
    s += ["", "## Machine-readable remediation", "", "```json",
          json.dumps({"document": report.document, "actions": _remediation_actions(report)},
                     indent=2), "```", "",
          "## Limitations", ""]
    s += [f"- {lim}" for lim in report.limitations]
    return "\n".join(s) + "\n"


def render_bundle_markdown(report: BundleReport) -> str:
    c = report.coverage
    name = report.bundle.get("name") or report.bundle.get("manifest", "bundle")
    s = [f"# Bundlebound report — bundle: {name}", "",
         f"**Policy: {'PASS' if report.policy.passed else 'FAIL'}**", "",
         f"Combined mechanical coverage: {c.mechanical_rate:.0%} "
         f"({c.mechanically_verified}/{c.total_claims}); "
         f"unverified: {c.unverified}", "",
         "Outcomes: " + ", ".join(f"{k}={v}" for k, v in sorted(c.outcomes.items())), "",
         f"Documents: {len(report.reports)}", ""]
    if report.policy.reasons:
        s += ["Policy reasons:"] + [f"- {r}" for r in report.policy.reasons] + [""]
    for r in report.reports:
        s += [render_markdown(r), "---", ""]
    return "\n".join(s)
