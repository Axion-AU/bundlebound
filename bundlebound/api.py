"""Public, application-agnostic API.

The CLI and GitHub Action consume these same functions.  Signal (or any other
Axion product) can call them directly for pre-generation grounding, evidence
retrieval, citation resolution and post-generation verification.  No editorial,
brand or political policy lives here.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .claims import extract_claims
from .documents import Document, load_document, parse_document_text
from .evidence import EvidenceStore, Passage, Source
from .models import (BundleboundError, BundleReport, Claim, EvidenceRef, Finding,
                     PolicyDecision, Report, Severity)
from .report import evaluate_policy, render_bundle_markdown, render_markdown
from .semantic import NullProvider, SemanticProvider
from .util import load_json_file, read_bytes_limited, sha256_text
from .verification import Verifier

BUNDLE_KEYS = {"version", "name", "description", "owner", "created", "notes",
               "documents", "sources", "links", "schema", "allowlist",
               "allowlist_file", "allow_no_sources", "policy", "semantic",
               "config"}
SOURCE_KEYS = {"id", "path", "text", "url", "title", "role", "retrieved_at",
               "authority", "tags", "metadata", "format"}
DOCUMENT_KEYS = {"path", "id", "format", "sources", "allowlist", "tags"}


SUPPORTED_EVIDENCE_SUFFIXES = frozenset({
    ".md", ".markdown", ".txt", ".text", ".html", ".htm", ".csv", ".json",
    ".pdf", ".docx",
})


def discover_evidence_files(directory: str | Path, *, recursive: bool = True,
                              max_files: int = 1000) -> list[Path]:
    """Deterministically list supported evidence files inside a directory."""
    d = Path(directory)
    if not d.is_dir():
        raise BundleboundError(f"evidence directory not found: {directory}")
    root = d.resolve()
    candidates = sorted(
        (d.rglob("*") if recursive else d.glob("*")),
        key=lambda p: p.as_posix())
    files: list[Path] = []
    for p in candidates:
        if not p.is_file() or p.is_symlink():
            continue
        try:
            rel = p.resolve().relative_to(root)
        except ValueError:
            continue
        if any(part.startswith(".") for part in rel.parts):
            continue
        if p.suffix.lower() not in SUPPORTED_EVIDENCE_SUFFIXES:
            continue
        files.append(p)
        if len(files) >= max_files:
            break
    if not files:
        raise BundleboundError(
            f"no supported evidence files found in {directory} "
            f"(supported: {', '.join(sorted(SUPPORTED_EVIDENCE_SUFFIXES))})")
    return files


def ingest_directory(store: EvidenceStore, directory: str | Path, *,
                       recursive: bool = True,
                       max_files: int = 1000) -> dict[str, Any]:
    """Ingest every supported evidence file under a directory into a store."""
    root = Path(directory).resolve()
    files = discover_evidence_files(directory, recursive=recursive,
                                     max_files=max_files)
    items = []
    for p in files:
        rel = p.resolve().relative_to(root).as_posix()
        items.append({"path": str(p), "id": rel, "title": rel})
    return ingest_sources(store, items)


def create_store(**kw) -> EvidenceStore:
    return EvidenceStore(**kw)


def ingest_sources(store: EvidenceStore, items: Iterable[Any]) -> dict[str, Any]:
    """Ingest and normalise sources; returns repositories with content hashes."""
    ingested: list[dict[str, Any]] = []
    citation_only: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, (str, Path)):
            src, changed = store.add(path=str(item))
        elif isinstance(item, dict):
            if item.get("url") and not (item.get("path") or item.get("text")):
                citation_only.append(dict(item))
                continue
            kwargs = {k: v for k, v in item.items() if k in SOURCE_KEYS and k != "role"}
            if kwargs.get("path"):
                kwargs["title"] = kwargs.get("title") or item.get("role")
            src, changed = store.add(**kwargs)
        else:
            raise BundleboundError(f"unsupported source entry: {item!r}")
        ingested.append({**src.public(), "changed": changed})
    return {"sources": ingested, "citation_only": citation_only,
            "fingerprint": store.fingerprint()}


def ingest_document(path: str | Path, doc_id: str | None = None,
                    fmt: str | None = None, max_bytes: int = 12 * 1024 * 1024) -> Document:
    return load_document(path, doc_id=doc_id, fmt=fmt, max_bytes=max_bytes)


def retrieve(store: EvidenceStore, query: str, limit: int = 8,
             max_chars: int = 8000,
             source_ids: list[str] | None = None) -> list[dict[str, Any]]:
    return [{"passage_id": p.id, "source_id": p.source_id,
             "source_version": p.source_version, "text": p.text,
             "hash": p.hash, "score": round(score, 4),
             "url": store.sources[p.source_id].url,
             "retrieved_at": store.sources[p.source_id].retrieved_at}
            for p, score in store.retrieve(query, limit, max_chars, source_ids)]


def build_context(store: EvidenceStore, queries: list[str], limit: int = 6,
                  max_chars: int = 8000,
                  source_ids: list[str] | None = None) -> dict[str, Any]:
    """Pre-generation grounding context with stable, citable passage ids."""
    return store.build_context(queries, limit, max_chars, source_ids)


ground = build_context


def resolve_citation(store: EvidenceStore, target: str) -> dict[str, Any] | None:
    src, passage = store.resolve_citation(target)
    if src is None:
        return None
    return {"source": src.public(),
            "passage": ({"id": passage.id, "text": passage.text,
                         "start": passage.start, "end": passage.end,
                         "hash": passage.hash} if passage else None),
            "resolved_url": src.url}


def generate_citations(claims: list[Claim], context: dict[str, Any],
                       store: EvidenceStore) -> list[dict[str, Any]]:
    """Map claims to stable evidence ids in a supplied grounding context."""
    passages = [store.passages[p["id"]] for p in context.get("passages", [])
                if p.get("id") in store.passages]
    out: list[dict[str, Any]] = []
    for claim in claims:
        refs: list[EvidenceRef] = []
        for q in claim.quantities:
            for p, _, cls in store.find_quantity(q, limit=4):
                if cls == "exact" and p in passages:
                    refs.append(p.ref(q.raw, 1.0, "supports",
                                      store.sources.get(p.source_id)))
        for t in claim.temporals:
            for p, _ in store.find_date(t, limit=4):
                if p in passages:
                    refs.append(p.ref(t.raw, 0.9, "supports",
                                      store.sources.get(p.source_id)))
        for quote in claim.quotes:
            for p, qtext, score in store.find_quote(quote, limit=4):
                if p in passages and score >= 1.0:
                    refs.append(p.ref(qtext, score, "supports",
                                      store.sources.get(p.source_id)))
        unique = {r.passage_id: r for r in refs}
        out.append({"claim_id": claim.id, "claim_text": claim.text,
                    "citations": [r.public() for r in unique.values()]})
    return out


def map_claims(document: Document, store: EvidenceStore,
               claims: list[Claim] | None = None) -> list[dict[str, Any]]:
    claims = claims or extract_claims(document)
    v = Verifier(store)
    report = v.verify(document, claims)
    return [a.public() for a in report.assessments]


def verify_document(doc: str | Path | Document,
                    sources: EvidenceStore | Iterable[Any] | None = None,
                    *, config: dict[str, Any] | None = None,
                    policy: dict[str, Any] | None = None,
                    semantic: SemanticProvider | None = None,
                    link_fixture: dict[str, Any] | None = None,
                    previous: Report | None = None,
                    fmt: str | None = None,
                    generated_at: str | None = None) -> Report:
    """Verify one document against supplied evidence sources."""
    if isinstance(sources, EvidenceStore):
        store = sources
        external: list[dict[str, Any]] = []
    else:
        store = create_store()
        result = ingest_sources(store, sources or [])
        external = result["citation_only"]
    document = doc if isinstance(doc, Document) else ingest_document(doc, fmt=fmt)
    verifier = Verifier(store, config=config, semantic=semantic,
                        link_fixture=link_fixture)
    report = verifier.verify(document, previous=previous, generated_at=generated_at)
    for ext in external:
        report.findings.append(Finding(
            code="external_source_not_fetched",
            message=f"External source {ext.get('url')} was cited but never fetched; "
                    "claims sourced from it remain unchecked.",
            severity=Severity.INFO))
    report.policy = evaluate_policy(report, policy)
    return report


def _legacy_exemptions(raw: Any) -> list[dict[str, Any]]:
    if not raw:
        return []
    if isinstance(raw, dict):
        raw = raw.get("allowlist") or raw.get("entries") or []
    out = []
    for e in raw:
        if isinstance(e, dict) and e.get("value"):
            out.append(dict(e))
    return out


def load_bundle(path: str | Path) -> dict[str, Any]:
    """Load a bundle manifest (v2, with v1 compatibility)."""
    bp = Path(path)
    if not bp.is_file():
        raise BundleboundError(f"bundle manifest not found: {path}")
    data = load_json_file(bp)
    if not isinstance(data, dict):
        raise BundleboundError(f"bundle manifest {path} must be a JSON object")
    unknown = set(data) - BUNDLE_KEYS
    if unknown:
        raise BundleboundError(f"bundle manifest: unknown key(s) {sorted(unknown)}")
    if int(data.get("version", 1)) not in (1, 2):
        raise BundleboundError(f"unsupported bundle version {data.get('version')!r}")
    base = bp.resolve().parent
    missing: list[str] = []
    raw_docs = data.get("documents")
    if not isinstance(raw_docs, list) or not raw_docs:
        raise BundleboundError("bundle manifest: 'documents' must be a non-empty list")
    sources_raw = data.get("sources") or []
    if not isinstance(sources_raw, list):
        raise BundleboundError("bundle 'sources' must be a list")
    documents: list[dict[str, Any]] = []
    for i, entry in enumerate(raw_docs):
        if isinstance(entry, str):
            entry = {"path": entry}
        if not isinstance(entry, dict) or set(entry) - DOCUMENT_KEYS or not entry.get("path"):
            raise BundleboundError(f"bundle document {i + 1}: invalid entry {entry!r}")
        p = Path(entry["path"])
        dp = p if p.is_absolute() else base / p
        if not dp.is_file():
            missing.append(f"document not found: {entry['path']} (looked for {dp.resolve()})")
        else:
            documents.append({
                "path": dp, "id": entry.get("id") or dp.name, "format": entry.get("format"),
                "sources": entry.get("sources", sources_raw),
                "allowlist": entry.get("allowlist", data.get("allowlist") or []),
            })
    # Check referenced local source files.
    for d in documents:
        for s in d["sources"]:
            if isinstance(s, str):
                sp = Path(s); sp = sp if sp.is_absolute() else base / sp
                if not sp.is_file():
                    missing.append(f"source file not found: {s} (looked for {sp.resolve()})")
            elif isinstance(s, dict) and s.get("path"):
                sp = Path(s["path"]); sp = sp if sp.is_absolute() else base / sp
                if not sp.is_file():
                    missing.append(f"source file not found: {s['path']} (looked for {sp.resolve()})")
    if missing:
        raise BundleboundError("bundle is incomplete — fix these before trusting any result:\n- "
                               + "\n- ".join(missing))
    allowlist_file = data.get("allowlist_file")
    allowlist = list(data.get("allowlist") or [])
    if allowlist_file:
        af = base / allowlist_file
        if not af.is_file():
            raise BundleboundError(f"allowlist file not found: {allowlist_file}")
        extra = load_json_file(af)
        allowlist += _legacy_exemptions(extra)
    links = None
    if data.get("links"):
        lp = base / data["links"]
        if not lp.is_file():
            raise BundleboundError(f"links fixture not found: {data['links']}")
        links = load_json_file(lp)
    config = dict(data.get("config") or {})
    config["exemptions"] = _legacy_exemptions(allowlist)
    meta = {k: data[k] for k in ("name", "description", "owner", "created", "notes")
            if data.get(k) is not None}
    meta["manifest"] = str(bp)
    meta["version"] = data.get("version", 1)
    return {"meta": meta, "documents": documents, "policy": data.get("policy"),
            "semantic_config": data.get("semantic"), "config": config,
            "links": links, "base": base}


def verify_bundle(path: str | Path, *, semantic: SemanticProvider | None = None,
                  previous: BundleReport | None = None,
                  generated_at: str | None = None) -> BundleReport:
    bundle = load_bundle(path)
    base = bundle["base"]
    semantic_cfg = bundle["semantic_config"] or {}
    if semantic is None and semantic_cfg.get("provider") == "lexical-local":
        from .semantic import LexicalEntailmentProvider
        semantic = LexicalEntailmentProvider()
    config = dict(bundle["config"])
    if semantic_cfg:
        config["semantic"] = {
            "adopt": bool(semantic_cfg.get("adopt", False)),
        }
    reports: list[Report] = []
    prev_map = {r.document: r for r in (previous.reports if previous else [])}
    for d in bundle["documents"]:
        store = create_store()
        raw_sources: list[Any] = []
        for s in d["sources"]:
            if isinstance(s, str) or (isinstance(s, dict) and s.get("path")):
                sp = Path(s if isinstance(s, str) else s["path"])
                if not sp.is_absolute():
                    sp = base / sp
                item = dict(s) if isinstance(s, dict) else {"path": str(sp)}
                item["path"] = str(sp)
                raw_sources.append(item)
            elif isinstance(s, dict):
                raw_sources.append(s)
        ingested = ingest_sources(store, raw_sources)
        doc = ingest_document(d["path"], doc_id=d["id"], fmt=d.get("format"))
        config_d = dict(config)
        config_d["exemptions"] = list(config.get("exemptions") or []) + _legacy_exemptions(
            d.get("allowlist"))
        v = Verifier(store, config=config_d, semantic=semantic,
                     link_fixture=bundle["links"])
        report = v.verify(doc, previous=prev_map.get(str(d["path"])),
                          generated_at=generated_at)
        for ext in ingested["citation_only"]:
            report.findings.append(Finding(
                code="external_source_not_fetched",
                message=f"External source {ext.get('url')} was cited but never fetched; "
                        "claims sourced from it remain unchecked.",
                severity=Severity.INFO))
        report.findings.sort(key=lambda f: ({"error": 0, "warning": 1, "info": 2}[f.severity],
                                            f.location.line if f.location and f.location.line else 0,
                                            f.code))
        report.policy = evaluate_policy(report, bundle["policy"])
        report.bundle = bundle["meta"]
        reports.append(report)
    coverage = _combine_coverage(reports)
    counts: dict[str, int] = {}
    for r in reports:
        for k, v in r.summary.get("counts", {}).items():
            counts[k] = counts.get(k, 0) + v
    decisions = [r.policy for r in reports]
    decision = PolicyDecision(
        passed=all(d.passed for d in decisions),
        reasons=[f"{r.document}: {reason}" for r, d in zip(reports, decisions)
                 for reason in d.reasons])
    return BundleReport(engine_version=__version__, bundle=bundle["meta"],
                        reports=reports, coverage=coverage, policy=decision,
                        summary={"counts": counts,
                                 "documents": len(reports),
                                 "mechanical_coverage": coverage.mechanical_rate})


def verify_incremental(doc: str | Path | Document, sources: EvidenceStore | Iterable[Any],
                       previous: Report, **kw) -> Report:
    return verify_document(doc, sources, previous=previous, **kw)


def _combine_coverage(reports: list[Report]):
    from .models import Coverage
    c = Coverage()
    c.total_claims = sum(r.coverage.total_claims for r in reports)
    c.mechanically_verified = sum(r.coverage.mechanically_verified for r in reports)
    c.semantic_advisory = sum(r.coverage.semantic_advisory for r in reports)
    c.semantic_resolved = sum(r.coverage.semantic_resolved for r in reports)
    c.unverified = sum(r.coverage.unverified for r in reports)
    c.exempted = sum(r.coverage.exempted for r in reports)
    c.not_applicable = sum(r.coverage.not_applicable for r in reports)
    c.evidence_backed_claims = sum(r.coverage.evidence_backed_claims for r in reports)
    counts: dict[str, int] = {}
    for r in reports:
        for k, v in r.coverage.outcomes.items():
            counts[k] = counts.get(k, 0) + v
    c.outcomes = counts
    return c


def report_json(report: Report | BundleReport) -> str:
    return json.dumps(report.public(), indent=2) + "\n"


def report_markdown(report: Report | BundleReport) -> str:
    return (render_bundle_markdown(report) if isinstance(report, BundleReport)
            else render_markdown(report))
