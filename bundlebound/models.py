"""Core data model for Bundlebound.

Everything in this module is plain data: no I/O, no policy decisions, no model
calls.  The verification engine consumes and produces these types so that the
CLI, the GitHub Action and application code (e.g. Signal) share one contract.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any, Iterable


class Outcome(str, Enum):
    """Verification outcome of an individual claim.

    These are deliberately distinct from "finding present / no finding".  An
    absent finding is never reported as a successful verification.
    """

    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    CONTRADICTED = "contradicted"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    AMBIGUOUS = "ambiguous_conflicting_evidence"
    VERIFIED_DERIVED = "verified_derived_calculation"
    UNCHECKED = "unchecked"
    EXEMPTED = "explicitly_exempted"
    NOT_APPLICABLE = "not_applicable"
    SEMANTICALLY_SUPPORTED = "semantically_supported_advisory"
    SEMANTICALLY_CONTRADICTED = "semantically_contradicted_advisory"


MECHANICALLY_RESOLVED = frozenset({
    Outcome.SUPPORTED, Outcome.PARTIALLY_SUPPORTED, Outcome.CONTRADICTED,
    Outcome.VERIFIED_DERIVED, Outcome.EXEMPTED, Outcome.NOT_APPLICABLE,
})
UNVERIFIED_OUTCOMES = frozenset({
    Outcome.INSUFFICIENT_EVIDENCE, Outcome.UNCHECKED, Outcome.AMBIGUOUS,
})
ADVISORY_OUTCOMES = frozenset({
    Outcome.SEMANTICALLY_SUPPORTED, Outcome.SEMANTICALLY_CONTRADICTED,
})


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


SEVERITY_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


class ClaimKind(str, Enum):
    QUOTE = "quote"
    NUMERIC = "numeric"
    TEMPORAL = "temporal"
    CITATION = "citation"
    ENTITY = "entity"
    ASSERTION = "assertion"
    TABLE_CELL = "table_cell"
    COMPUTATION = "computation"
    LINK = "link"
    STRUCTURED = "structured"
    EXEMPT = "exempt"


class Authority(str, Enum):
    """Optional, application-neutral provenance label.

    Signal maps its own editorial authority taxonomy onto this field; the
    engine does not make editorial judgements.
    """

    UNKNOWN = "unknown"
    PRIMARY = "primary"
    SECONDARY = "secondary"
    COMMENTARY = "commentary"
    POLICY = "policy"
    SUPERSEDED = "superseded"


@dataclass(frozen=True)
class Span:
    start: int
    end: int

    def overlaps(self, other: "Span") -> bool:
        return self.start < other.end and other.start < self.end


@dataclass(frozen=True)
class Location:
    """A precise, portable pointer to a piece of text."""

    document: str
    line: int | None = None
    column: int | None = None
    span: Span | None = None
    block: str | None = None
    path: str | None = None
    page: int | None = None
    row: int | None = None
    cell: int | None = None

    def compact(self) -> str:
        parts = [self.document]
        if self.page is not None:
            parts.append(f"page {self.page}")
        if self.line is not None:
            parts.append(f"line {self.line}")
        if self.row is not None:
            parts.append(f"row {self.row}")
        if self.cell is not None:
            parts.append(f"col {self.cell}")
        if self.path:
            parts.append(self.path)
        return " · ".join(parts)


@dataclass(frozen=True)
class Quantity:
    """A number with its value type preserved.

    ``value`` is a Decimal (never float).  ``currency`` and ``unit`` are
    canonical strings, ``sign`` is -1/1, ``scale`` captures magnitude words
    such as "million"/"bn", and ``percent`` distinguishes 18% from 18.
    """

    value: Decimal
    raw: str
    currency: str | None = None
    unit: str | None = None
    sign: int = 1
    scale: int = 1
    percent: bool = False
    span: Span | None = None

    @property
    def canonical(self) -> str:
        s = f"{self.value:f}"
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return f"{'-' if self.sign < 0 else ''}{s}"

    def signature(self) -> tuple:
        return (self.canonical, self.currency or "", self.unit or "",
                self.sign, self.scale, self.percent)

    def describe(self) -> str:
        bits = [f"{'-' if self.sign < 0 else ''}{self.value:f}"]
        if self.currency:
            bits.insert(0, self.currency)
        if self.scale != 1:
            bits.append(f"×{self.scale}")
        if self.percent:
            bits.append("%")
        if self.unit:
            bits.append(self.unit)
        return " ".join(bits)


@dataclass(frozen=True)
class Temporal:
    raw: str
    iso: str | None = None
    year: int | None = None
    month: int | None = None
    day: int | None = None
    granularity: str = "day"
    period: str | None = None
    span: Span | None = None

    @property
    def canonical(self) -> str:
        if self.iso:
            return self.iso
        return self.period or self.raw


@dataclass(frozen=True)
class Entity:
    text: str
    kind: str = "unknown"
    span: Span | None = None


@dataclass
class Citation:
    raw: str
    marker: str | None = None
    target: str | None = None
    target_id: str | None = None
    quote: str | None = None
    span: Span | None = None
    resolved: bool = False


@dataclass(frozen=True)
class EvidenceRef:
    """Provenance for a piece of supporting or contradictory evidence."""

    passage_id: str
    source_id: str
    source_version: str
    quote: str
    score: float = 0.0
    hash: str = ""
    retrieved_at: str | None = None
    url: str | None = None
    locator: str | None = None
    relationship: str = "supports"  # supports | contradicts | context
    spans: tuple[Span, ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "passage_id": self.passage_id, "source_id": self.source_id,
            "source_version": self.source_version, "quote": self.quote,
            "score": round(self.score, 4), "hash": self.hash,
            "retrieved_at": self.retrieved_at, "url": self.url,
            "locator": self.locator, "relationship": self.relationship,
        }


@dataclass
class Claim:
    id: str
    text: str
    kind: ClaimKind
    location: Location
    context: str = ""
    headings: tuple[str, ...] = ()
    entities: list[Entity] = field(default_factory=list)
    quantities: list[Quantity] = field(default_factory=list)
    temporals: list[Temporal] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    quotes: list[str] = field(default_factory=list)
    table: dict[str, Any] | None = None
    tags: dict[str, str] = field(default_factory=dict)
    exempt_reason: str | None = None
    derived_expression: str | None = None
    hash: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id, "text": self.text, "kind": self.kind.value,
            "location": {
                "document": self.location.document, "line": self.location.line,
                "span": [self.location.span.start, self.location.span.end]
                if self.location.span else None,
                "block": self.location.block, "path": self.location.path,
                "page": self.location.page, "row": self.location.row,
                "cell": self.location.cell,
            },
            "context": self.context, "headings": list(self.headings),
            "entities": [e.text for e in self.entities],
            "quantities": [q.describe() for q in self.quantities],
            "dates": [t.canonical for t in self.temporals],
            "citations": [c.raw for c in self.citations],
            "quotes": self.quotes,
            "table": self.table, "tags": self.tags,
            "derived_expression": self.derived_expression,
            "hash": self.hash,
        }


def _jsonable(value: Any) -> Any:
    """Convert nested dataclasses in finding metadata to JSON-safe values."""
    if isinstance(value, Location):
        return {"document": value.document, "line": value.line,
                "column": value.column, "block": value.block,
                "path": value.path, "page": value.page,
                "row": value.row, "cell": value.cell}
    if isinstance(value, Span):
        return [value.start, value.end]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value") and isinstance(value, Enum):
        return value.value
    return value


@dataclass
class Finding:
    """An actionable, machine-readable problem report."""

    code: str
    message: str
    severity: Severity
    claim_id: str | None = None
    claim_text: str | None = None
    location: Location | None = None
    evidence: list[EvidenceRef] = field(default_factory=list)
    remediation: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "code": self.code, "message": self.message,
            "severity": self.severity.value, "claim_id": self.claim_id,
            "claim_text": self.claim_text,
            "location": {
                "document": self.location.document, "line": self.location.line,
                "path": self.location.path, "page": self.location.page,
                "row": self.location.row, "cell": self.location.cell,
            } if self.location else None,
            "evidence": [e.public() for e in self.evidence],
            "remediation": self.remediation, "meta": _jsonable(self.meta),
        }


@dataclass
class SemanticJudgement:
    """Evidence-grounded judgement.  Confidence is never factual certainty."""

    provider: str
    suggested_outcome: Outcome
    evidence: list[EvidenceRef] = field(default_factory=list)
    confidence: float = 0.0
    rationale: str = ""
    error: str | None = None
    confidence_basis: str = ""
    signals: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "suggested_outcome": self.suggested_outcome.value,
            "evidence": [e.public() for e in self.evidence],
            "confidence": round(self.confidence, 3),
            "confidence_is_probability": False,
            "confidence_basis": self.confidence_basis,
            "signals": self.signals,
            "rationale": self.rationale, "error": self.error,
            "advisory": True,
        }


@dataclass
class ClaimAssessment:
    claim: Claim
    outcome: Outcome
    basis: str = "deterministic"
    evidence: list[EvidenceRef] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    explanation: str = ""
    remediation: str = ""
    semantic: SemanticJudgement | None = None
    exempt_entry: dict[str, Any] | None = None
    incremental: str = "verified"  # verified | reused | changed

    def public(self) -> dict[str, Any]:
        return {
            "claim": self.claim.public(), "outcome": self.outcome.value,
            "basis": self.basis,
            "evidence": [e.public() for e in self.evidence],
            "findings": [f.public() for f in self.findings],
            "explanation": self.explanation, "remediation": self.remediation,
            "semantic": self.semantic.public() if self.semantic else None,
            "exempt_entry": self.exempt_entry, "incremental": self.incremental,
        }


@dataclass
class Coverage:
    total_claims: int = 0
    mechanically_verified: int = 0
    semantic_advisory: int = 0
    semantic_resolved: int = 0
    unverified: int = 0
    exempted: int = 0
    not_applicable: int = 0
    outcomes: dict[str, int] = field(default_factory=dict)
    evidence_backed_claims: int = 0

    @property
    def mechanical_rate(self) -> float:
        if not self.total_claims:
            return 0.0
        return round(self.mechanically_verified / self.total_claims, 4)

    @property
    def evidence_rate(self) -> float:
        if not self.total_claims:
            return 0.0
        return round(self.evidence_backed_claims / self.total_claims, 4)

    @property
    def resolution_rate(self) -> float:
        """Resolved claims: deterministic resolutions plus adopted semantic ones."""
        if not self.total_claims:
            return 0.0
        return round(
            (self.mechanically_verified + self.semantic_resolved)
            / self.total_claims, 4)

    def public(self) -> dict[str, Any]:
        return {
            "total_claims": self.total_claims,
            "mechanically_verified": self.mechanically_verified,
            "mechanical_coverage": self.mechanical_rate,
            "resolution_coverage": self.resolution_rate,
            "evidence_backed_claims": self.evidence_backed_claims,
            "evidence_coverage": self.evidence_rate,
            "semantic_advisory": self.semantic_advisory,
            "semantic_resolved": self.semantic_resolved,
            "unverified": self.unverified,
            "exempted": self.exempted,
            "not_applicable": self.not_applicable,
            "outcomes": self.outcomes,
        }


@dataclass
class PolicyDecision:
    passed: bool
    reasons: list[str] = field(default_factory=list)
    policy: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {"passed": self.passed, "reasons": self.reasons,
                "policy": self.policy}


@dataclass
class Report:
    schema_version: str = "2.0"
    engine_version: str = ""
    document: str = ""
    documents: list[str] = field(default_factory=list)
    generated_at: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    assessments: list[ClaimAssessment] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    coverage: Coverage = field(default_factory=Coverage)
    policy: PolicyDecision = field(default_factory=lambda: PolicyDecision(True))
    limitations: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    bundle: dict[str, Any] | None = None

    def public(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
            "document": self.document,
            "documents": self.documents,
            "generated_at": self.generated_at,
            "inputs": self.inputs,
            "coverage": self.coverage.public(),
            "summary": self.summary,
            "counts": self.summary.get("counts", {}),
            "outcomes": self.coverage.outcomes,
            "assessments": [a.public() for a in self.assessments],
            "findings": [f.public() for f in self.findings],
            "policy": self.policy.public(),
            "limitations": self.limitations,
            "bundle": self.bundle,
        }

    @property
    def passed(self) -> bool:
        return self.policy.passed


@dataclass
class BundleReport:
    schema_version: str = "2.0"
    engine_version: str = ""
    bundle: dict[str, Any] = field(default_factory=dict)
    reports: list[Report] = field(default_factory=list)
    coverage: Coverage = field(default_factory=Coverage)
    policy: PolicyDecision = field(default_factory=lambda: PolicyDecision(True))
    summary: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
            "bundle": self.bundle,
            "coverage": self.coverage.public(),
            "policy": self.policy.public(),
            "summary": self.summary,
            "reports": [r.public() for r in self.reports],
        }

    @property
    def passed(self) -> bool:
        return self.policy.passed


class BundleboundError(Exception):
    """Configuration, manifest or execution error (exit code 1)."""


class VerificationNotRun(BundleboundError):
    """Verification could not run safely (exit code 3, fail-safe)."""


def dedupe_keep_locations(findings: Iterable[Finding]) -> list[Finding]:
    """Deduplicate by (code, claim_id, message) while keeping every location."""
    seen: dict[tuple, Finding] = {}
    out: list[Finding] = []
    for f in findings:
        key = (f.code, f.claim_id, f.message)
        if key in seen:
            first = seen[key]
            first.meta.setdefault("other_locations", [])
            if f.location and f.location not in first.meta["other_locations"]:
                first.meta["other_locations"].append(f.location)
            first.meta["occurrences"] = first.meta.get("occurrences", 1) + 1
        else:
            seen[key] = f
            out.append(f)
    for f in out:
        if "occurrences" in f.meta and f.meta["occurrences"] == 1:
            f.meta.pop("occurrences", None)
    return out
