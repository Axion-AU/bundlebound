"""Deterministic verification engine.

Produces claim-level outcomes, evidence provenance, actionable findings and
coverage.  No check here guesses: unresolved claims are reported as such, and
"no findings" is explicitly not treated as a pass.
"""
from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .claims import extract_claims
from .context import context_findings
from .documents import Document, TableData
from .evidence import EvidenceStore, Passage
from .models import (ADVISORY_OUTCOMES, MECHANICALLY_RESOLVED,
                     UNVERIFIED_OUTCOMES, BundleboundError, Claim, ClaimAssessment,
                     ClaimKind, Coverage, EvidenceRef, Finding, Location,
                     Outcome, PolicyDecision, Quantity, Report, Severity,
                     Temporal, dedupe_keep_locations)
from .semantic import (SemanticProvider, NullProvider, content_tokens,
                       quantity_signature, quantity_comparable,
                       non_date_quantities, decisive_quantity)
from .util import (normalise_text, parse_dates, parse_quantity_text,
                   safe_relative_path, sha256_text)

_TOLERANCE = Decimal("0.005")
_NUMERIC_TOLERANCE_REL = Decimal("0.0001")
_PCT_CLAIM_RE = re.compile(
    r"\d+(?:\.\d+)?\s*%[^.\n]{0,40}\b(?:of|on)\b", re.I)
_ROLE_WORDS = {"board", "committee", "council", "team", "ministry", "department",
               "commission", "authority", "agency", "office", "group", "panel"}
_DATE_WORDS = {"january", "february", "march", "april", "may", "june", "july",
               "august", "september", "sept", "october", "november", "december",
               "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
               "sunday", "source"}


_ATTRIBUTION_SKIP = {
    "the", "a", "an", "this", "that", "these", "those", "it", "its", "we",
    "our", "they", "their", "in", "on", "at", "for", "of", "and", "or",
    "but", "if", "when", "where", "which", "who", "what", "how", "as", "by",
    "from", "to", "with", "is", "are", "was", "were", "be", "been", "being",
    "has", "have", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "must", "not", "no", "never", "all", "any",
    "each", "every", "some", "many", "most", "several", "however", "although",
    "though", "while", "yet", "except", "unless", "only",
}
_SUBJECT_ENTITY_WORDS = {
    "revenue", "expenses", "expense", "cost", "costs", "profit", "income",
    "expenditure", "budget", "funding", "sales", "margin", "earnings",
    "price", "fee", "fees", "headcount", "orders", "submissions", "patients",
    "participants", "members", "applicants", "supplier", "vendor",
    "contractor", "council", "board", "committee", "department", "agency",
    "commission", "authority", "ministry", "hospital", "clinic", "university",
    "foundation", "company", "group", "bank", "fund", "pilot", "trial",
    "scheme", "program", "project", "service", "product", "policy", "report",
    "audit", "study", "regulator", "panel",
}


def _looks_like_code(word: str) -> bool:
    """Drop gene names/acronyms (APOE4, PPM1D, CX3CR1, HSCT-T, GABA)."""
    return any(ch.isdigit() for ch in word) or (
        word.isupper() and len(word) >= 2)


def attribution_tokens(text: str) -> set[str]:
    """Capitalised names and role nouns that indicate who/what a value belongs to.

    Sentence-initial capitals are only treated as entities when they are a
    known metric/entity/role word; arbitrary sentence-initial capitals and
    gene/acronym codes are not attribution mismatches.
    """
    out: set[str] = set()
    for sentence in re.finditer(r"[^.!?]+(?:[.!?]+|$)", text or ""):
        words = re.findall(r"[A-Za-z][A-Za-z'&-]*", sentence.group(0))
        for i, w in enumerate(words):
            lower = w.lower()
            if lower in _ROLE_WORDS:
                out.add(lower)
                continue
            if (_looks_like_code(w) or lower in _DATE_WORDS
                    or lower in _ATTRIBUTION_SKIP):
                continue
            if i == 0:
                if lower in _SUBJECT_ENTITY_WORDS:
                    out.add(lower)
                continue
            if w[:1].isupper() and len(w) > 2:
                out.add(lower)
    return out


def _close(a: Decimal, b: Decimal, tol: Decimal | None = None) -> bool:
    tol = tol or _TOLERANCE
    return abs(a - b) <= max(tol, _NUMERIC_TOLERANCE_REL * max(abs(a), abs(b)))


def _evaluate(expression: str, variables: dict[str, Decimal]) -> Decimal:
    """Safe arithmetic evaluator: no attribute access, imports or arbitrary calls."""
    tree = ast.parse(expression, mode="eval")

    def ev(node) -> Decimal:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            if node.id not in variables:
                raise ValueError(f"unknown variable {node.id!r}")
            return variables[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -ev(node.operand)
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
            if isinstance(node.op, ast.Mod):
                return a % b
            if isinstance(node.op, ast.Pow) and abs(b) <= 6:
                return a ** int(b)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            args = [ev(a) for a in node.args]
            if node.func.id == "abs" and len(args) == 1:
                return abs(args[0])
            if node.func.id == "pct" and len(args) == 2:
                return args[0] / args[1] * 100
            if node.func.id == "growth" and len(args) == 2:
                return (args[1] - args[0]) / args[0] * 100
            if node.func.id == "round" and len(args) <= 2:
                return ev(node.args[0]).quantize(
                    Decimal("1") if len(args) == 1 else Decimal(str(args[1])))
        raise ValueError(f"unsupported expression element: {ast.dump(node)}")

    return ev(tree)


def auto_derived(claim: Claim) -> tuple[str, dict[str, Decimal]] | None:
    """Detect a small, reproducible class of derived calculations."""
    qs = claim.quantities
    if len(qs) < 2:
        return None
    text = normalise_text(claim.text, aggressive=True)
    nums = [q.value * q.scale for q in qs]
    pcts = [q.value for q in qs if q.percent]
    m = re.search(r"(?:growth|grew|increase(?:d)?|rose|risen)\s+from\s+[\d,\.]+%?\s+to\s+[\d,\.]+%?(?:\s+[a-z,]+){0,5}\s+(?:an?\s+increase\s+of|increase\s+of|by|was|is|of|=)\s+[\d,\.]+%", text)
    if m:
        return "growth(v0, v1)", {"v0": nums[0], "v1": nums[1]}
    m = re.search(r"(?:total|sum)\s+of\s+[\d,\.]+\s+and\s+[\d,\.]+\s+(?:is|=)\s+[\d,\.]+", text)
    if m:
        return "v0 + v1", {"v0": nums[0], "v1": nums[1]}
    if pcts and len(nums) >= 3 and _PCT_CLAIM_RE.search(claim.text):
        # "18% of 4,200 is 756" — only when the text actually states a
        # percentage-of relationship; ordinary prose with several percentages
        # (e.g. "reduced by 18%, but error rates rose from 2% to 5%") is not
        # a derived calculation.
        base = next((n for n in nums if n != pcts[0]), None)
        result = next((n for n in nums if n != pcts[0] and n != base), None)
        if base is not None and result is not None:
            return f"({base}) * ({pcts[0]}) / 100", {}
    return None


class Verifier:
    def __init__(self, store: EvidenceStore, config: dict[str, Any] | None = None,
                 semantic: SemanticProvider | None = None,
                 link_fixture: dict[str, Any] | None = None):
        self.store = store
        self.config = config or {}
        self.semantic = semantic or NullProvider()
        self.link_fixture = link_fixture or {}
        self.tolerance = Decimal(str(self.config.get("numeric_tolerance", _TOLERANCE)))
        self.exemptions = self.config.get("exemptions") or []
        self.sources_required = self.config.get("sources_required", True)
        self.adopt_semantic = bool((self.config.get("semantic") or {}).get("adopt", False))
        self.context_config = self.config.get("context") or {}
        self.context_enabled = bool(self.context_config.get("enabled", True))
        try:
            self.context_severity = Severity(
                str(self.context_config.get("severity", "warning")).lower())
        except ValueError:
            self.context_severity = Severity.WARNING

    # -- evidence helpers --------------------------------------------------
    def _refs(self, hits: Iterable, relationship: str = "supports") -> list[EvidenceRef]:
        out: list[EvidenceRef] = []
        for item in hits:
            if isinstance(item, tuple):
                p, rest = item[0], item[1:]
                quote = rest[0] if isinstance(rest[0], str) else None
                score = next((r for r in rest if isinstance(r, (int, float))), 0.0)
                src = self.store.sources.get(p.source_id)
                out.append(p.ref(quote, float(score), relationship, src))
            elif isinstance(item, Passage):
                out.append(item.ref(relationship=relationship,
                                    source=self.store.sources.get(item.source_id)))
        return out

    def _exemption_for(self, claim: Claim) -> dict[str, Any] | None:
        for entry in self.exemptions:
            if not isinstance(entry, dict):
                continue
            value = str(entry.get("value", "")).strip()
            if not value:
                continue
            scope = entry.get("scope") or {}
            if scope.get("documents"):
                import fnmatch
                if not any(fnmatch.fnmatch(claim.location.document, p)
                           or fnmatch.fnmatch(Path(claim.location.document).name, p)
                           for p in scope["documents"]):
                    continue
            if scope.get("line_contains"):
                if normalise_text(scope["line_contains"]) not in normalise_text(claim.text):
                    continue
            matched = (value in claim.text
                       or any(value in (q.raw or "") for q in claim.quantities)
                       or any(value == t.raw for t in claim.temporals))
            if not matched:
                continue
            return entry
        return None

    def _restrict_to_cited(self, refs: list[EvidenceRef], cited: set[str]) -> list[EvidenceRef]:
        if not cited:
            return refs
        return [r for r in refs if r.passage_id in cited or r.source_id in cited]

    def _allowed_passages(self, cited: set[str]) -> list[Passage]:
        if not cited:
            return list(self.store.passages.values())
        return [p for p in self.store.passages.values()
                if p.id in cited or p.source_id in cited]

    def _context_coverage(self, claim_text: str, passage_text: str) -> float:
        ct = content_tokens(claim_text)
        if not ct:
            return 0.0
        return len(ct & content_tokens(passage_text)) / len(ct)

    def _attribution_compatible(self, claim_text: str, passage_text: str) -> bool:
        ct = attribution_tokens(claim_text)
        if not ct:
            return True
        return not (ct - attribution_tokens(passage_text))

    def _conflicting_quantities(self, claim: Claim, q, cited: set[str],
                                 exclude_passages: set[str]) -> list[tuple[Passage, Any]]:
        """Passages about the same subject that state a different value of the same kind."""
        signature = quantity_signature(q)
        out: list[tuple[Passage, Any]] = []
        for p in self._allowed_passages(cited):
            if p.id in exclude_passages:
                continue
            if self._context_coverage(claim.text, p.text) < 0.7:
                continue
            if not self._attribution_compatible(claim.text, p.text):
                continue
            found = list(non_date_quantities(p.text))
            if any(quantity_signature(fq) == signature for fq in found):
                continue
            conflict = [fq for fq in found
                        if quantity_comparable(signature, quantity_signature(fq))]
            if conflict:
                out.append((p, conflict[0]))
        return out

    # -- checks ------------------------------------------------------------
    def _check_quantities(self, claim: Claim, findings: list[Finding],
                          cited: set[str]) -> tuple[Outcome, list[EvidenceRef], str, str]:
        all_refs: list[EvidenceRef] = []
        problems: list[str] = []
        contradictions: list[EvidenceRef] = []
        conflicted = False
        for q in claim.quantities:
            hits = self.store.find_quantity(q, limit=10000)
            exact_all = [(p, f, c) for p, f, c in hits if c == "exact"]
            exact = exact_all
            near = [(p, f, c) for p, f, c in hits if c == "near"]
            value_only = [(p, f, c) for p, f, c in hits if c == "value_only"]
            if exact_all:
                all_exact_refs = self._refs(exact_all)
                cited_all_refs = self._restrict_to_cited(all_exact_refs, cited)
                contextual_exact = [
                    h for h in exact_all
                    if self._context_coverage(claim.text, h[0].text) >= 0.5]
                attribution_refs = (
                    self._restrict_to_cited(
                        self._refs(contextual_exact), cited)
                    if contextual_exact else None) or cited_all_refs or all_exact_refs
                if cited and not cited_all_refs:
                    findings.append(Finding(
                        code="citation_does_not_support", severity=Severity.ERROR,
                        claim_id=claim.id, claim_text=claim.text,
                        location=claim.location,
                        message=f"Cited evidence does not contain {q.describe()!r}; "
                                "the value appears only in uncited passages.",
                        evidence=all_exact_refs[:3],
                        remediation="Cite the passage that contains this value, or correct the value."))
                    problems.append(f"cited source does not contain {q.describe()!r}")
                    continue
                # Attribution: the value must be attached to the same entity/role.
                ctokens = attribution_tokens(claim.text) if claim.kind != ClaimKind.TABLE_CELL else set()
                if ctokens:
                    evidence_tokens: set[str] = set()
                    for r in attribution_refs:
                        passage = self.store.passages.get(r.passage_id)
                        evidence_tokens |= attribution_tokens(
                            passage.text if passage is not None else r.quote)
                    missing = ctokens - evidence_tokens
                    different = evidence_tokens - ctokens
                    if missing and different:
                        findings.append(Finding(
                            code="entity_attribution_mismatch", severity=Severity.ERROR,
                            claim_id=claim.id, claim_text=claim.text,
                            location=claim.location,
                            message=f"{q.describe()!r} appears in a source, but with different "
                                    f"attribution ({', '.join(sorted(different))} instead of "
                                    f"{', '.join(sorted(missing))}).",
                            evidence=attribution_refs[:3],
                            remediation="Correct the entity/role attributed to this value."))
                        problems.append("attribution mismatch: value attributed to a different entity")
                        continue
                if not exact:
                    # The value appears, but only in passages about something
                    # else; fall through to conflict/unsupported handling.
                    pass
                else:
                    refs = self._refs(exact)
                    exact_passages = {p.id for p, _, _ in exact_all}
                    cited_refs = self._restrict_to_cited(refs, cited)
                    all_refs.extend(cited_refs or refs)
                    # Cross-source conflict: one passage matches, another
                    # relevant passage states a different value of the same kind.
                    conflicts = self._conflicting_quantities(
                        claim, q, cited, exact_passages)
                    if conflicts:
                        conflict_refs = self._refs(
                            [(p, fq.raw, 0.7) for p, fq in conflicts],
                            relationship="contradicts")
                        all_refs.extend(conflict_refs)
                        findings.append(Finding(
                            code="conflicting_evidence", severity=Severity.WARNING,
                            claim_id=claim.id, claim_text=claim.text,
                            location=claim.location,
                            message=(
                                f"{q.describe()!r} matches one supplied source but another "
                                f"relevant source states {conflicts[0][1].describe()!r}; "
                                "evidence conflicts."),
                            evidence=(cited_refs or refs)[:2] + conflict_refs[:2],
                            remediation=(
                                "Determine which source is authoritative for this metric "
                                "and period, then correct the claim or supply the "
                                "superseding evidence.")))
                        problems.append(f"conflicting evidence for {q.describe()!r}")
                        conflicted = True
                    continue
            if near:
                refs = self._refs(near)
                all_refs.extend(refs)
                problems.append(f"magnitude mismatch for {q.describe()!r}")
                findings.append(Finding(
                    code="magnitude_mismatch", severity=Severity.ERROR,
                    claim_id=claim.id, claim_text=claim.text, location=claim.location,
                    message=f"Claim uses {q.describe()!r}; sources use a different magnitude "
                            f"for the same number (e.g. {near[0][1].describe()!r}).",
                    evidence=refs[:3],
                    remediation="Correct the magnitude (million/billion/thousand) or the value."))
                continue
            if value_only:
                refs = self._refs(value_only)
                all_refs.extend(refs)
                problems.append(f"value type mismatch for {q.describe()!r}")
                findings.append(Finding(
                    code="value_type_mismatch", severity=Severity.ERROR,
                    claim_id=claim.id, claim_text=claim.text, location=claim.location,
                    message=f"{q.describe()!r} is not in the sources with that value type; "
                            f"sources have {value_only[0][1].describe()!r} "
                            "(currency, unit, sign or percentage differs).",
                    evidence=refs[:3],
                    remediation="Correct the currency/unit/sign/percentage or supply a source "
                                "that contains the exact value type."))
                continue
            # No occurrence at all: is there a same-context passage stating a
            # different value (a fabricated/substituted number)?
            conflicts = self._conflicting_quantities(claim, q, cited, set())
            if conflicts:
                conflict_refs = self._refs(
                    [(p, fq.raw, 0.7) for p, fq in conflicts],
                    relationship="contradicts")
                all_refs.extend(conflict_refs)
                p0, fq0 = conflicts[0]
                findings.append(Finding(
                    code="contradicted_by_evidence", severity=Severity.ERROR,
                    claim_id=claim.id, claim_text=claim.text,
                    location=claim.location,
                    message=(
                        f"Claim states {q.describe()!r}, but the relevant supplied "
                        f"evidence ({p0.source_id}) states {fq0.describe()!r}."),
                    evidence=conflict_refs[:3],
                    remediation=(
                        f"Correct the figure to the evidence value or supply a source "
                        f"that states {q.describe()!r}.")))
                problems.append(f"{q.describe()!r} conflicts with evidence")
                continue
            findings.append(Finding(
                code="number_unsupported", severity=Severity.ERROR,
                claim_id=claim.id, claim_text=claim.text, location=claim.location,
                message=f"{q.describe()!r} does not appear as a supported value in any source.",
                remediation="Supply the source that establishes this figure or correct it. "
                            "For a derived figure, include the calculation and its inputs "
                            "so it can be reproduced."))
            problems.append(f"{q.describe()!r} unsupported")
        if conflicted:
            return Outcome.AMBIGUOUS, all_refs, "; ".join(problems), \
                "Resolve the conflicting evidence before relying on this figure."
        if contradictions or any("mismatch" in p or "conflicts" in p for p in problems):
            return Outcome.CONTRADICTED, all_refs, "; ".join(problems), \
                "Correct the contradicted value or its attribution."
        if problems:
            return Outcome.INSUFFICIENT_EVIDENCE, all_refs, "; ".join(problems), \
                "Supply the missing source or remove the unsupported figure."
        return Outcome.SUPPORTED, all_refs, "All quantities matched evidence with value type preserved.", ""

    def _check_temporal(self, claim: Claim, findings: list[Finding],
                        cited: set[str]) -> tuple[Outcome, list[EvidenceRef], str, str]:
        refs: list[EvidenceRef] = []
        problems: list[str] = []
        for t in claim.temporals:
            hits = self.store.find_date(t, limit=6)
            if hits:
                rr = self._refs(hits)
                rr = self._restrict_to_cited(rr, cited) or rr
                refs.extend(rr)
                continue
            # Same period/entity with a different date?
            key = t.period or (t.iso[:7] if t.iso else t.raw)
            alt: list[EvidenceRef] = []
            for p in self.store.passages.values():
                if normalise_text(key) in normalise_text(p.text) and t.raw not in p.text:
                    alt.append(p.ref("different date for same period", 0.4,
                                     "contradicts", self.store.sources.get(p.source_id)))
            if alt:
                refs.extend(alt)
                problems.append(f"date conflict for {t.raw!r}")
                findings.append(Finding(
                    code="date_conflict", severity=Severity.ERROR,
                    claim_id=claim.id, claim_text=claim.text, location=claim.location,
                    message=f"Date {t.raw!r} ({t.canonical}) conflicts with source evidence "
                            f"for the same period.",
                    evidence=alt[:3],
                    remediation="Correct the date/reporting period to match the cited source."))
            else:
                # Context-based date conflict: same subject, different date.
                conflict_date: tuple[Passage, Any] | None = None
                if len(claim.temporals) == 1:
                    for p in self._allowed_passages(cited):
                        if self._context_coverage(claim.text, p.text) < 0.7:
                            continue
                        if not self._attribution_compatible(claim.text, p.text):
                            continue
                        pds = [d for d in parse_dates(p.text, 0)
                               if d.canonical != t.canonical]
                        if pds:
                            conflict_date = (p, pds[0])
                            break
                if conflict_date is not None:
                    p0, d0 = conflict_date
                    alt_refs = self._refs(
                        [(p0, d0.raw, 0.7)], relationship="contradicts")
                    refs.extend(alt_refs)
                    problems.append(f"date conflict for {t.raw!r}")
                    findings.append(Finding(
                        code="date_conflict", severity=Severity.ERROR,
                        claim_id=claim.id, claim_text=claim.text,
                        location=claim.location,
                        message=f"Claim states date {t.raw!r} ({t.canonical}), but the "
                                f"relevant evidence ({p0.source_id}) states {d0.raw!r} "
                                f"({d0.canonical}).",
                        evidence=alt_refs[:3],
                        remediation="Correct the date/reporting period to match the "
                                    "cited source."))
                else:
                    problems.append(f"date {t.raw!r} not in sources")
                    findings.append(Finding(
                        code="date_unsupported", severity=Severity.ERROR,
                        claim_id=claim.id, claim_text=claim.text, location=claim.location,
                        message=f"Date {t.raw!r} ({t.canonical}) does not appear in any source.",
                        remediation="Supply the source establishing this date or correct it."))
        if any("conflict" in p for p in problems):
            return Outcome.CONTRADICTED, refs, "; ".join(problems), "Correct the date or period."
        if problems:
            return Outcome.INSUFFICIENT_EVIDENCE, refs, "; ".join(problems), "Supply the missing source."
        return Outcome.SUPPORTED, refs, "Dates matched evidence.", ""

    def _check_quotes(self, claim: Claim, findings: list[Finding],
                      cited: set[str]) -> tuple[Outcome, list[EvidenceRef], str, str]:
        quote = claim.quotes[0] if claim.quotes else claim.text
        hits = self.store.find_quote(quote, limit=6)
        exact = [h for h in hits if h[2] >= 1.0]
        if exact:
            refs = self._refs(exact)
            cited_refs = self._restrict_to_cited(refs, cited)
            return Outcome.SUPPORTED, cited_refs or refs, "Quote found verbatim in a source.", ""
        fuzzy = [h for h in hits if h[2] >= 0.7]
        if fuzzy:
            refs = self._refs(fuzzy)
            findings.append(Finding(
                code="quote_modified", severity=Severity.ERROR,
                claim_id=claim.id, claim_text=claim.text, location=claim.location,
                message=f"Attributed quotation does not appear verbatim; closest source text: "
                        f"\"{fuzzy[0][1][:180]}\"",
                evidence=refs[:3],
                remediation="Reproduce the quotation verbatim or remove the quotation marks."))
            return Outcome.CONTRADICTED, refs, "Quote text differs from the closest source passage.", \
                "Restore verbatim wording or drop the quotation marks."
        findings.append(Finding(
            code="quote_not_in_source", severity=Severity.ERROR,
            claim_id=claim.id, claim_text=claim.text, location=claim.location,
            message="Attributed quotation was not found in any supplied source.",
            remediation="Supply the source containing the quotation, or remove it."))
        return Outcome.INSUFFICIENT_EVIDENCE, [], "Quote not found in sources.", \
            "Supply the quotation's source or remove it."

    def _check_derived(self, claim: Claim, findings: list[Finding]) -> tuple[Outcome, list[EvidenceRef], str, str] | None:
        expr = claim.derived_expression
        variables: dict[str, Decimal] = {}
        if not expr:
            auto = auto_derived(claim)
            if not auto:
                return None
            expr, variables = auto
        else:
            for i, m in enumerate(re.finditer(r"-?\d+(?:\.\d+)?", expr)):
                variables.setdefault(f"v{i}", Decimal(m.group(0)))
        try:
            expected = _evaluate(expr, variables)
        except (ValueError, SyntaxError, InvalidOperation, ZeroDivisionError) as exc:
            findings.append(Finding(
                code="derived_expression_invalid", severity=Severity.ERROR,
                claim_id=claim.id, claim_text=claim.text, location=claim.location,
                message=f"Derived expression {expr!r} could not be evaluated: {exc}",
                remediation="Use a simple arithmetic expression (numbers, + - * /, pct/growth)."))
            return Outcome.CONTRADICTED, [], f"Invalid derivation: {exc}", "Fix the expression."
        result_q = next((q for q in claim.quantities
                         if _close(q.value * q.scale, expected, self.tolerance)), None)
        if result_q is None:
            findings.append(Finding(
                code="derived_calculation_wrong", severity=Severity.ERROR,
                claim_id=claim.id, claim_text=claim.text, location=claim.location,
                message=f"Recomputing {expr!r} gives {expected:f}, which does not match "
                        f"the stated figure.",
                remediation=f"Correct the figure to {expected:f} or fix the derivation."))
            return Outcome.CONTRADICTED, [], f"Derived value should be {expected:f}", \
                f"Use {expected:f}."
        inputs = [q for q in claim.quantities if q is not result_q]
        unsupported = [q.describe() for q in inputs
                       if not self.store.find_quantity(q, limit=2)]
        if unsupported:
            findings.append(Finding(
                code="derived_input_unsupported", severity=Severity.ERROR,
                claim_id=claim.id, claim_text=claim.text, location=claim.location,
                message=f"Derived calculation uses inputs not present in the sources: "
                        f"{', '.join(unsupported)}.",
                remediation="Supply a source for each input of the calculation."))
            return Outcome.INSUFFICIENT_EVIDENCE, [], \
                f"Derived inputs unsupported: {', '.join(unsupported)}", \
                "Supply the source figures used by the calculation."
        return Outcome.VERIFIED_DERIVED, [], \
            f"Reproducible derivation {expr!r} = {expected:f} from source-backed inputs.", ""

    def _check_table(self, claim: Claim, findings: list[Finding]) -> tuple[Outcome, list[EvidenceRef], str, str]:
        value = (claim.table or {}).get("value", "")
        qs = parse_quantity_text(value, 0)
        if not qs:
            return Outcome.SUPPORTED, [], "Non-numeric table cell.", ""
        q = qs[0]
        hits = self.store.find_quantity(q, limit=6)
        exact = [h for h in hits if h[2] == "exact"]
        header = normalise_text((claim.table or {}).get("header") or "")
        unit_hint = normalise_text((claim.table or {}).get("unit_hint") or "")
        def header_accepts(found: Quantity) -> bool:
            if unit_hint and found.unit and unit_hint.startswith(found.unit[:4]):
                return True
            if any(k in header for k in ("revenue", "cost", "amount", "price", "fee", "total")) \
                    and found.currency:
                return True
            return bool(unit_hint == "%" and found.percent)
        compatible = [h for h in hits if h[2] == "value_only" and header_accepts(h[1])]
        if exact or compatible:
            return Outcome.SUPPORTED, self._refs(exact or compatible), \
                "Table cell value found in a source with its column value type.", ""
        derived = self._check_derived(claim, findings)
        if derived and derived[0] == Outcome.VERIFIED_DERIVED:
            return derived
        findings.append(Finding(
            code="table_cell_unsupported", severity=Severity.ERROR,
            claim_id=claim.id, claim_text=claim.text, location=claim.location,
            message=f"Table cell {value!r} ({claim.table.get('header')}) does not appear in "
                    "any source as that value and is not a reproducible total.",
            remediation="Supply the source for this cell or correct the entry; a correct total "
                        "does not make an unsourced entry authentic."))
        return Outcome.INSUFFICIENT_EVIDENCE, [], "Table cell not found in sources.", \
            "Supply a source for this cell or remove it."

    def _check_link(self, claim: Claim, findings: list[Finding]) -> tuple[Outcome, list[EvidenceRef], str, str]:
        target = claim.tags.get("link_target", "")
        src, passage = self.store.resolve_citation(target)
        if src is not None:
            ref = (passage or (src.passages[0] if src.passages else None))
            return Outcome.SUPPORTED, ([ref.ref("citation target", 1.0, "supports", src)]
                                       if ref else []), "Link resolves to a supplied evidence source.", ""
        if target.startswith("#") or target.startswith("mailto:"):
            return Outcome.NOT_APPLICABLE, [], "Internal/anchor link.", ""
        if re.match(r"https?://", target):
            info = self.link_fixture.get(target)
            if info is None:
                findings.append(Finding(
                    code="link_unchecked_offline", severity=Severity.INFO,
                    claim_id=claim.id, claim_text=claim.text, location=claim.location,
                    message=f"External link {target!r} was not checked (offline).",
                    remediation="Supply a link-status fixture to check this URL."))
                return Outcome.UNCHECKED, [], "External link not checked offline.", ""
            status = int(info.get("status", 200))
            if status >= 400:
                findings.append(Finding(
                    code="link_broken", severity=Severity.ERROR,
                    claim_id=claim.id, claim_text=claim.text, location=claim.location,
                    message=f"Link {target!r} returns HTTP {status} per fixture.",
                    remediation="Fix or remove the broken link."))
                return Outcome.CONTRADICTED, [], f"HTTP {status}", "Fix the link."
            final = info.get("final_url")
            if final and final != target:
                findings.append(Finding(
                    code="link_changed", severity=Severity.WARNING,
                    claim_id=claim.id, claim_text=claim.text, location=claim.location,
                    message=f"Link {target!r} now resolves to {final!r} per fixture.",
                    remediation="Update the URL if the new destination is intended."))
            return Outcome.SUPPORTED, [], "Link status checked against fixture.", ""
        base = Path(claim.location.document).resolve().parent
        resolved = safe_relative_path(base, target)
        if resolved is None:
            findings.append(Finding(
                code="link_unsafe_path", severity=Severity.WARNING,
                claim_id=claim.id, claim_text=claim.text, location=claim.location,
                message=f"Relative link {target!r} escapes the document directory and was not resolved.",
                remediation="Use a path inside the document directory."))
            return Outcome.UNCHECKED, [], "Unsafe link path.", ""
        if resolved.is_file():
            return Outcome.SUPPORTED, [], "Relative link resolves to an existing file.", ""
        findings.append(Finding(
            code="link_broken", severity=Severity.ERROR,
            claim_id=claim.id, claim_text=claim.text, location=claim.location,
            message=f"Relative link {target!r} does not resolve to an existing file.",
            remediation="Fix the path or add the target file."))
        return Outcome.CONTRADICTED, [], "Missing link target.", "Fix the path."

    def _check_tables_arithmetic(self, blocks: list, doc: Document,
                                 findings: list[Finding]) -> list[Finding]:
        """Column/row totals with Decimal; never trusts a correct total as proof of cells."""
        out: list[Finding] = []
        for blk in blocks:
            td: TableData | None = getattr(blk, "table", None)
            if not td or not td.rows:
                continue
            def cell(s: str) -> Decimal | None:
                s = s.replace(",", "").replace("$", "").replace("%", "").strip()
                s = s.replace("AUD", "").replace("USD", "").strip()
                neg = s.startswith("(") and s.endswith(")")
                s = s.strip("()").replace("−", "-")
                try:
                    v = Decimal(s)
                except InvalidOperation:
                    return None
                return -v if neg else v
            if td.has_total_row:
                total_row = td.rows[-1][1]
                for col in range(1, len(td.header[0])):
                    vals = [cell(r[1][col]) for r in td.rows[:-1] if col < len(r[1])]
                    claimed = cell(total_row[col]) if col < len(total_row) else None
                    if claimed is not None and vals and all(v is not None for v in vals):
                        s = sum(vals, Decimal(0))
                        if not _close(s, claimed, self.tolerance):
                            out.append(Finding(
                                code="table_arithmetic", severity=Severity.ERROR,
                                claim_text=f"{td.header[0][col]} total = {total_row[col]}",
                                location=doc.location(blk),
                                message=f"Column {td.header[0][col]!r} sums to {s:f}, not {claimed:f}.",
                                remediation=f"Correct the total to {s:f} or fix the entries."))
            if td.has_total_col:
                h = td.header[0]
                last = len(h) - 1
                for line_no, row in td.rows:
                    vals = [cell(c) for c in row[1:last]]
                    claimed = cell(row[last]) if last < len(row) else None
                    if claimed is not None and vals and all(v is not None for v in vals):
                        s = sum(vals, Decimal(0))
                        if not _close(s, claimed, self.tolerance):
                            out.append(Finding(
                                code="table_arithmetic", severity=Severity.ERROR,
                                claim_text=f"{row[0]} total = {row[last]}",
                                location=doc.location(blk, row=line_no),
                                message=f"Row {row[0]!r} sums to {s:f}, not {claimed:f}.",
                                remediation=f"Correct the total to {s:f} or fix the entries."))
        return out

    # -- orchestration -----------------------------------------------------
    def verify(self, doc: Document, claims: list[Claim] | None = None,
               previous: Report | None = None,
               generated_at: str | None = None) -> Report:
        claims = claims if claims is not None else extract_claims(doc)
        findings: list[Finding] = []
        assessments: list[ClaimAssessment] = []
        previous_map = {a.claim.id: a for a in (previous.assessments if previous else [])}
        previous_fp = (previous.inputs.get("evidence_fingerprint")
                       if previous else None)
        current_fp = self.store.fingerprint()

        if not self.store.sources:
            findings.append(Finding(
                code="sources_not_supplied", severity=Severity.ERROR
                if self.sources_required else Severity.INFO,
                message="No evidence sources were supplied; quote, number, date, entity and "
                        "table-content claims cannot be verified.",
                remediation="Supply the sources the document was written from, or deliberately "
                            "set sources_required=false and accept UNCHECKED outcomes."))

        findings.extend(self._check_tables_arithmetic(doc.blocks, doc, findings))
        # Citations: resolve against supplied evidence and check marker presence.
        for claim in claims:
            cited: set[str] = set()
            strong = bool(claim.quantities) or bool(claim.temporals) or bool(claim.quotes)
            for c in claim.citations:
                src, passage = self.store.resolve_citation(c.target or c.raw)
                if src:
                    c.resolved = True
                    cited.add(src.id)
                    if passage:
                        cited.add(passage.id)
                    else:
                        findings.append(Finding(
                            code="citation_unresolved", severity=Severity.WARNING,
                            claim_id=claim.id, claim_text=claim.text, location=claim.location,
                            message=f"Citation {c.raw!r} resolves to a source but not a specific "
                                    "passage; support cannot be established from it alone.",
                            remediation="Cite a stable passage id or include the passage text."))
                elif c.target and (c.target.startswith("http") or c.target.startswith("[")):
                    findings.append(Finding(
                        code="citation_unresolved", severity=Severity.ERROR,
                        claim_id=claim.id, claim_text=claim.text, location=claim.location,
                        message=f"Citation {c.raw!r} does not resolve to any supplied source.",
                        remediation="Supply the cited source, or correct the citation."))
            if strong and not claim.citations:
                findings.append(Finding(
                    code="citation_missing", severity=Severity.WARNING,
                    claim_id=claim.id, claim_text=claim.text, location=claim.location,
                    message="Factual claim has no citation marker or resolvable citation.",
                    remediation="Add a citation to the exact supporting passage."))

        for claim in claims:
            before = len(findings)
            explanation = remediation = ""
            refs = []
            cited_ids: set[str] = set()
            for c in claim.citations:
                s0, p0 = self.store.resolve_citation(c.target or c.raw)
                if p0:
                    cited_ids.add(p0.id)
                if s0:
                    cited_ids.add(s0.id)
            exemption = self._exemption_for(claim)
            if claim.tags.get("non_factual"):
                outcome, refs = Outcome.NOT_APPLICABLE, []
                explanation = f"Non-factual document element: {claim.tags['non_factual']}"
            elif claim.exempt_reason:
                outcome, refs = Outcome.EXEMPTED, []
                explanation = f"Explicitly exempted: {claim.exempt_reason}"
            elif exemption:
                outcome, refs, explanation, remediation = (
                    Outcome.EXEMPTED, [], f"Explicitly exempted: {exemption.get('reason', '')}", "")
            elif claim.kind == ClaimKind.EXEMPT:
                outcome, refs = Outcome.EXEMPTED, []
                explanation = f"Non-factual content: {claim.exempt_reason}"
                remediation = ""
            elif not self.store.sources:
                outcome, refs = Outcome.UNCHECKED, []
                explanation = "No evidence supplied."
                remediation = "Supply sources or accept an unverified claim."
            elif claim.derived_expression or auto_derived(claim):
                outcome, refs, explanation, remediation = self._check_derived(claim, findings) or (
                    Outcome.UNCHECKED, [], "Derivation unavailable", "")
            elif claim.kind == ClaimKind.TABLE_CELL:
                outcome, refs, explanation, remediation = self._check_table(claim, findings)
            elif claim.kind == ClaimKind.LINK:
                outcome, refs, explanation, remediation = self._check_link(claim, findings)
            elif claim.quotes and claim.kind == ClaimKind.QUOTE:
                outcome, refs, explanation, remediation = self._check_quotes(claim, findings, cited_ids)
            else:
                q_outcome, q_refs, q_expl, q_rem = (
                    self._check_quantities(claim, findings, cited_ids)
                    if claim.quantities else (None, [], "", ""))
                t_outcome, t_refs, t_expl, t_rem = (
                    self._check_temporal(claim, findings, cited_ids)
                    if claim.temporals else (None, [], "", ""))
                # Citation restriction: support must come from cited passages.
                if cited_ids:
                    q_refs = self._restrict_to_cited(q_refs, cited_ids) or [
                        r for r in q_refs if r.relationship == "contradicts"]
                    t_refs = self._restrict_to_cited(t_refs, cited_ids) or [
                        r for r in t_refs if r.relationship == "contradicts"]
                quote_outcome, quote_refs, quote_expl, quote_rem = (
                    self._check_quotes(claim, findings, cited_ids)
                    if claim.quotes else (None, [], "", ""))
                outcomes = [o for o in (q_outcome, t_outcome, quote_outcome) if o]
                refs = list(dict.fromkeys(q_refs + t_refs + quote_refs))
                if quote_outcome == Outcome.CONTRADICTED:
                    outcome = Outcome.CONTRADICTED
                elif any(o == Outcome.CONTRADICTED for o in outcomes):
                    outcome = Outcome.CONTRADICTED
                elif any(o == Outcome.INSUFFICIENT_EVIDENCE for o in outcomes):
                    outcome = Outcome.INSUFFICIENT_EVIDENCE
                elif any(o == Outcome.AMBIGUOUS for o in outcomes):
                    outcome = Outcome.AMBIGUOUS
                elif outcomes:
                    outcome = Outcome.SUPPORTED
                elif claim.citations:
                    # A citation by itself does not establish support.
                    outcome = Outcome.INSUFFICIENT_EVIDENCE
                    explanation = "Claim has a citation but no mechanically checkable content."
                else:
                    outcome = Outcome.INSUFFICIENT_EVIDENCE
                    explanation = "Assertion requires semantic interpretation; not verified deterministically."
                    findings.append(Finding(
                        code="assertion_unverified", severity=Severity.WARNING,
                        claim_id=claim.id, claim_text=claim.text, location=claim.location,
                        message="Factual assertion cannot be verified by deterministic checks.",
                        remediation="Supply a source with a verifiable figure/date/quote, or "
                                    "enable an optional semantic provider and review its advisory result."))
                explanation = explanation or " ".join(
                    x for x in (q_expl, t_expl, quote_expl) if x)
                remediation = remediation or " ".join(
                    x for x in (q_rem, t_rem, quote_rem) if x)
                if outcome == Outcome.SUPPORTED and not refs:
                    refs = self._refs(self.store.passages_for_claim(claim.text, 3))

            claim_findings = findings[before:]
            assessment = ClaimAssessment(
                claim=claim, outcome=outcome,
                evidence=refs, findings=claim_findings,
                explanation=explanation, remediation=remediation,
                exempt_entry=exemption)
            if previous_map and previous_fp == current_fp:
                old = previous_map.get(claim.id)
                if old and old.outcome == outcome and old.claim.hash == claim.hash:
                    assessment.incremental = "reused"
            if outcome in (Outcome.INSUFFICIENT_EVIDENCE, Outcome.UNCHECKED, Outcome.AMBIGUOUS):
                judgement = self.semantic.verify(
                    claim.text, [p for p, _ in self.store.passages_for_claim(claim.text, 6)])
                if judgement and not judgement.error:
                    # Fill in provenance the provider cannot see directly.
                    enriched = []
                    for ref in judgement.evidence:
                        src = self.store.sources.get(ref.source_id)
                        if src and (not ref.url or not ref.retrieved_at):
                            ref = replace(ref, url=ref.url or src.url,
                                          retrieved_at=ref.retrieved_at or src.retrieved_at)
                        enriched.append(ref)
                    judgement.evidence = enriched
                    assessment.semantic = judgement
                    adoptable = ADVISORY_OUTCOMES | {Outcome.AMBIGUOUS}
                    # A semantic-provider support judgement must never mask a
                    # deterministic error (e.g. attribution/value mismatch).
                    deterministic_objection = (
                        any(f.severity == Severity.ERROR
                            for f in assessment.findings)
                        or outcome == Outcome.AMBIGUOUS)
                    support_blocked = (
                        deterministic_objection
                        and judgement.suggested_outcome == Outcome.SEMANTICALLY_SUPPORTED)
                    if (self.adopt_semantic and judgement.suggested_outcome in adoptable
                            and not support_blocked):
                        assessment.outcome = {
                            Outcome.SEMANTICALLY_SUPPORTED: Outcome.SUPPORTED,
                            Outcome.SEMANTICALLY_CONTRADICTED: Outcome.CONTRADICTED,
                            Outcome.AMBIGUOUS: Outcome.AMBIGUOUS,
                        }[judgement.suggested_outcome]
                        assessment.basis = f"semantic:{judgement.provider}"
                        if judgement.evidence:
                            assessment.evidence = list(judgement.evidence)
                        assessment.explanation = (
                            f"Evidence-grounded {judgement.provider} judgement "
                            f"(confidence {judgement.confidence:.2f}, derived from "
                            "recorded signals, not factual certainty): "
                            + judgement.rationale)
                        if judgement.suggested_outcome == Outcome.SEMANTICALLY_CONTRADICTED:
                            f = Finding(
                                code="semantic_contradiction",
                                severity=Severity.ERROR,
                                claim_id=claim.id, claim_text=claim.text,
                                location=claim.location,
                                message="Supplied evidence contradicts this claim: "
                                        + judgement.rationale,
                                evidence=judgement.evidence[:3],
                                remediation="Correct or remove this claim to match the "
                                            "evidence, then re-run verification.")
                        elif judgement.suggested_outcome == Outcome.AMBIGUOUS:
                            f = Finding(
                                code="conflicting_evidence",
                                severity=Severity.WARNING,
                                claim_id=claim.id, claim_text=claim.text,
                                location=claim.location,
                                message="Supplied evidence conflicts about this claim: "
                                        + judgement.rationale,
                                evidence=judgement.evidence[:3],
                                remediation="Determine which evidence is authoritative "
                                            "for the claim's scope and period, then "
                                            "correct or qualify the claim.")
                        else:
                            f = None
                        if f is not None:
                            findings.append(f)
                            assessment.findings.append(f)
            # Evidence-backed contextual findings are independent of the
            # factual verdict: check linked evidence passages plus bounded
            # topical retrieval when the claim is otherwise unresolved.
            if (self.context_enabled and self.store.sources
                    and claim.kind not in (ClaimKind.TABLE_CELL, ClaimKind.LINK)
                    and not claim.tags.get("non_factual")
                    and outcome not in (Outcome.EXEMPTED,
                                         Outcome.NOT_APPLICABLE)):
                seen_passages: set[str] = set()
                context_passages = []
                for ref in assessment.evidence:
                    if ref.passage_id in seen_passages:
                        continue
                    passage = self.store.passages.get(ref.passage_id)
                    if passage is not None:
                        context_passages.append(passage)
                        seen_passages.add(ref.passage_id)
                for passage, _score in self.store.passages_for_claim(
                        claim.text, 4):
                    if passage.id not in seen_passages:
                        context_passages.append(passage)
                        seen_passages.add(passage.id)
                for cf in context_findings(
                        claim, context_passages, severity=self.context_severity,
                        sources=self.store.sources):
                    findings.append(cf)
                    assessment.findings.append(cf)
            assessments.append(assessment)

        coverage = build_coverage(assessments)
        findings = dedupe_keep_locations(findings)
        findings.sort(key=lambda f: (Severity_order(f.severity),
                                     f.location.line if f.location and f.location.line else 0,
                                     f.code))
        summary = {
            "counts": dict(Counter(f.severity.value for f in findings)),
            "outcomes": coverage.outcomes,
            "mechanical_coverage": coverage.mechanical_rate,
            "evidence_coverage": coverage.evidence_rate,
            "total_claims": coverage.total_claims,
        }
        report = Report(
            engine_version=__version__,
            document=doc.path or doc.id,
            documents=[doc.path or doc.id],
            generated_at=generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            inputs={
                "document_hash": doc.hash, "document_format": doc.format,
                "evidence_fingerprint": current_fp,
                "source_count": len(self.store.sources),
                "semantic_provider": self.semantic.name,
                "semantic_adopted": self.adopt_semantic,
            },
            assessments=assessments, findings=findings, coverage=coverage,
            summary=summary,
            limitations=[
                "Deterministic checks establish mechanical consistency with supplied "
                "evidence only; they are not a truth oracle.",
                "A claim marked supported may still be wrong if the source is wrong.",
                "Model judgements are advisory and their confidence is not factual certainty.",
                "External URLs are not fetched; citations must resolve to supplied passages.",
            ])
        return report


def Severity_order(s: Severity) -> int:
    return {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}[s]


def build_coverage(assessments: list[ClaimAssessment]) -> Coverage:
    c = Coverage(total_claims=len(assessments))
    counts: Counter[str] = Counter(a.outcome.value for a in assessments)
    c.outcomes = dict(counts)
    c.mechanically_verified = sum(
        1 for a in assessments if a.outcome in MECHANICALLY_RESOLVED
        and a.basis == "deterministic")
    c.semantic_advisory = sum(1 for a in assessments if a.semantic is not None
                              and a.outcome in UNVERIFIED_OUTCOMES)
    c.semantic_resolved = sum(
        1 for a in assessments
        if a.basis.startswith("semantic:")
        and a.outcome in ({Outcome.SUPPORTED, Outcome.CONTRADICTED,
                            Outcome.AMBIGUOUS} | ADVISORY_OUTCOMES))
    c.unverified = sum(1 for a in assessments if a.outcome in UNVERIFIED_OUTCOMES)
    c.exempted = counts.get(Outcome.EXEMPTED.value, 0)
    c.not_applicable = counts.get(Outcome.NOT_APPLICABLE.value, 0)
    c.evidence_backed_claims = sum(1 for a in assessments if a.evidence)
    return c
