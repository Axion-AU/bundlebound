"""Free hosted Bundlebound assessment (stdlib-only HTTP service).

This is the first hosted increment: a small, dependency-free web service that
accepts one document plus an evidence folder, runs the same engine as the CLI,
and renders claim-level verdicts, evidence excerpts, findings and fixes.
It has an explicit privacy contract:

* files are processed in-process and held in memory for at most RETAIN_SECONDS;
* results can be deleted by the visitor (POST /delete/<job_id>);
* document and evidence text are never logged;
* external model inference is never called.

The public website follows value gate v2 (see docs/PRODUCT_ACCEPTANCE.md):
this free service is offered for deterministic evidence checks only; prose /
semantic verification is research-only, and there is no paid CTA. The paid
API/MCP is not enabled on the public free service.

Public instance:
    https://bundlebound.axionventures.com.au

Run locally:
    python3 -m bundlebound.hosted --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import argparse
import base64
import email.parser
import email.policy
import html
import json
import re
import secrets
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import bundlebound as bb
from .api import SUPPORTED_EVIDENCE_SUFFIXES
from .documents import detect_format, load_document, parse_document_text
from .entitlements import EntitlementStore
from .models import BundleboundError, Report
from .util import decode_bytes

MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_DOCUMENT_BYTES = 1024 * 1024
MAX_EVIDENCE_FILE_BYTES = 1024 * 1024
MAX_EVIDENCE_FILES = 20
MAX_EVIDENCE_TOTAL_BYTES = 2 * 1024 * 1024
RETAIN_SECONDS = 3600
MAX_STORED_JOBS = 200

FREE_POLICY = {
    "require_sources": True,
    "min_coverage": 0.0,
    "max_contradictions": 2,
    "fail_on_outcomes": [],
    "fail_on_severities": [],
}

_JOBS: dict[str, dict[str, Any]] = {}
_API_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_ENTITLEMENTS = EntitlementStore()

EXAMPLE_DOCUMENT = (
    "# Pilot outcome assessment\n\n"
    "The pilot converted 1,250 statements and saved 18% of processing time.\n\n"
    "The pilot converted 1,520 statements in the second trial.\n\n"
    "The audit found a 28% error rate in the trial.\n\n"
    "Revenue was A$4,200 in the Northern trial.\n\n"
    "> manual review caught almost every exception before export\n"
)
EXAMPLE_EVIDENCE = {
    "pilot-notes.md": (
        "# Pilot evidence notes\n\n"
        "The pilot converted 1,250 statements and saved 18% of processing time.\n\n"
        "The audit found a 3% error rate.\n\n"
        "Revenue was A$4,200 in the Northern trial.\n\n"
        "The team said \"manual review caught every exception before export\".\n"
    ),
}


def _cleanup_jobs(now: float | None = None) -> None:
    current = time.time() if now is None else now
    with _JOBS_LOCK:
        for store in (_JOBS, _API_JOBS):
            expired = [jid for jid, job in store.items()
                       if current - job["created_at"] > RETAIN_SECONDS]
            for jid in expired:
                store.pop(jid, None)
            if len(store) > MAX_STORED_JOBS:
                oldest = sorted(store, key=lambda j: store[j]["created_at"])
                for jid in oldest[:len(store) - MAX_STORED_JOBS]:
                    store.pop(jid, None)


def get_entitlements() -> EntitlementStore:
    return _ENTITLEMENTS


def set_entitlements(store: EntitlementStore) -> None:
    global _ENTITLEMENTS
    _ENTITLEMENTS = store


def _safe_name(name: str) -> str:
    base = Path(str(name or "")).name
    base = re.sub(r"[^\w.\- ()]+", "_", base).strip()
    return base or "upload"


def _check_suffix(name: str, what: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED_EVIDENCE_SUFFIXES:
        raise BundleboundError(
            f"{what} {name!r} has unsupported type {suffix or '(none)'}; "
            f"supported: {', '.join(sorted(SUPPORTED_EVIDENCE_SUFFIXES))}")
    return suffix


def assess_bytes(document_name: str, document_bytes: bytes,
                 evidence: list[tuple[str, bytes]]) -> Report:
    """Run the shared Bundlebound engine on uploaded bytes (no network)."""
    document_name = _safe_name(document_name)
    _check_suffix(document_name, "document")
    if not document_bytes:
        raise BundleboundError("document is empty")
    if len(document_bytes) > MAX_DOCUMENT_BYTES:
        raise BundleboundError(
            f"document is too large (limit {MAX_DOCUMENT_BYTES} bytes)")
    if len(evidence) > MAX_EVIDENCE_FILES:
        raise BundleboundError(
            f"too many evidence files (limit {MAX_EVIDENCE_FILES})")
    total = 0
    cleaned_evidence: list[tuple[str, bytes]] = []
    for raw_name, data in evidence:
        name = _safe_name(raw_name)
        _check_suffix(name, "evidence file")
        if len(data) > MAX_EVIDENCE_FILE_BYTES:
            raise BundleboundError(
                f"evidence file {name!r} is too large "
                f"(limit {MAX_EVIDENCE_FILE_BYTES} bytes)")
        total += len(data)
        if total > MAX_EVIDENCE_TOTAL_BYTES:
            raise BundleboundError(
                f"evidence total is too large "
                f"(limit {MAX_EVIDENCE_TOTAL_BYTES} bytes)")
        cleaned_evidence.append((name, data))

    store = bb.create_store()
    for name, data in cleaned_evidence:
        fmt = detect_format(name, data)
        try:
            store.add(id=name, data=data, fmt=fmt)
        except Exception as exc:
            raise BundleboundError(
                f"could not read evidence file {name!r}: {exc}") from exc

    fmt = detect_format(document_name, document_bytes)
    if fmt in ("pdf", "docx"):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / document_name
            tmp.write_bytes(document_bytes)
            doc = load_document(tmp, doc_id=document_name, fmt=fmt)
    else:
        doc = parse_document_text(
            decode_bytes(document_bytes, document_name), document_name, fmt)

    semantic = bb.LexicalEntailmentProvider()
    return bb.verify_document(
        doc, store, semantic=semantic,
        config={"semantic": {"adopt": True}},
        policy=dict(FREE_POLICY))


def _store_job(document_name: str, report: Report) -> str:
    _cleanup_jobs()
    job_id = secrets.token_urlsafe(12)
    with _JOBS_LOCK:
        _JOBS[job_id] = {
            "id": job_id,
            "created_at": time.time(),
            "document_name": document_name,
            "report": report.public(),
            "document_hash": report.inputs.get("document_hash"),
            "evidence_fingerprint": report.inputs.get("evidence_fingerprint"),
        }
    return job_id


def get_job(job_id: str) -> dict[str, Any] | None:
    _cleanup_jobs()
    with _JOBS_LOCK:
        return _JOBS.get(job_id)


def delete_job(job_id: str) -> bool:
    with _JOBS_LOCK:
        return _JOBS.pop(job_id, None) is not None


def _decode_content_field(obj: Any, what: str) -> bytes:
    if not isinstance(obj, dict):
        raise BundleboundError(f"{what} must be an object with name and content")
    if obj.get("content_base64") is not None:
        try:
            return base64.b64decode(str(obj["content_base64"]), validate=True)
        except Exception as exc:
            raise BundleboundError(f"{what} content_base64 is invalid") from exc
    if obj.get("content") is not None:
        return str(obj["content"]).encode("utf-8")
    raise BundleboundError(f"{what} needs content or content_base64")
def _parse_api_payload(payload: Any) -> tuple[str, bytes, list[tuple[str, bytes]]]:
    if not isinstance(payload, dict):
        raise BundleboundError("request body must be a JSON object")
    doc = payload.get("document")
    if not isinstance(doc, dict) or not doc.get("name"):
        raise BundleboundError("document.name is required")
    doc_name = str(doc["name"])
    doc_bytes = _decode_content_field(doc, "document")
    evidence_raw = payload.get("evidence") or []
    if not isinstance(evidence_raw, list):
        raise BundleboundError("evidence must be a list")
    evidence: list[tuple[str, bytes]] = []
    for i, item in enumerate(evidence_raw):
        if not isinstance(item, dict) or not item.get("name"):
            raise BundleboundError(f"evidence[{i}].name is required")
        evidence.append((str(item["name"]),
                         _decode_content_field(item, f"evidence[{i}]")))
    return doc_name, doc_bytes, evidence


def _store_api_job(ent, document_name: str, document_bytes: bytes,
                    evidence: list[tuple[str, bytes]],
                    report: Report, revision: int = 1) -> dict[str, Any]:
    _cleanup_jobs()
    job_id = secrets.token_urlsafe(12)
    job = {
        "id": job_id,
        "tenant": ent.tenant,
        "created_at": time.time(),
        "revision": revision,
        "document_name": document_name,
        "document_bytes": document_bytes,
        "evidence": list(evidence),
        "report": report.public(),
        "document_hash": report.inputs.get("document_hash"),
        "evidence_fingerprint": report.inputs.get("evidence_fingerprint"),
    }
    with _JOBS_LOCK:
        _API_JOBS[job_id] = job
    return job


def _api_job_public(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job["id"],
        "status": "completed",
        "revision": job["revision"],
        "created_at": job["created_at"],
        "expires_after_seconds": RETAIN_SECONDS,
        "document_name": job["document_name"],
        "schema_version": job["report"].get("schema_version"),
        "engine_version": job["report"].get("engine_version"),
        "report": job["report"],
    }


def _parse_multipart(content_type: str,
                      body: bytes) -> list[dict[str, Any]]:
    header = (b"Content-Type: " + content_type.encode("latin-1")
              + b"\r\nMIME-Version: 1.0\r\n\r\n")
    message = email.parser.BytesParser(
        policy=email.policy.default).parsebytes(header + body)
    if not message.is_multipart():
        raise BundleboundError("expected multipart/form-data")
    parts: list[dict[str, Any]] = []
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition") or ""
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        parts.append({"name": name, "filename": filename, "data": payload})
    return parts


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


_CSS = """
:root {
  --bg: #ffffff;
  --surface: #f4f4f0;
  --surface-strong: #ecece6;
  --ink: #111315;
  --ink-mid: #424952;
  --muted: #5b626d;
  --rule: rgba(17, 19, 21, 0.14);
  --rule-strong: rgba(17, 19, 21, 0.32);
  --cobalt: #1a4bff;
  --cobalt-deep: #1035c2;
  --cobalt-wash: rgba(26, 75, 255, 0.08);
  --orange-ink: #b82807;
  --orange-wash: #fff1ec;
  --green-ink: #0e5a3a;
  --green-wash: #e8f5ee;
  --neutral-wash: #eef0f2;
  --radius: 4px;
  --font-sans: "Archivo Variable", "Archivo", "Inter", ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font-sans);
  font-size: 16px;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
a { color: var(--cobalt); text-decoration-thickness: 1px; text-underline-offset: 3px; }
a:hover { color: var(--cobalt-deep); }
:focus-visible { outline: 3px solid var(--cobalt); outline-offset: 2px; }
.skip { position: absolute; left: -9999px; top: 0; background: var(--ink); color: #fff; padding: 10px 14px; z-index: 100; }
.skip:focus { left: 12px; top: 12px; }
.skip:hover { color: #fff; }
.wrap { max-width: 1120px; margin: 0 auto; padding: 0 32px; }

.topbar { border-bottom: 1px solid var(--rule); background: rgba(255, 255, 255, 0.96); }
.topbar-inner { display: flex; align-items: center; justify-content: space-between; gap: 24px; min-height: 68px; }
.wordmark { display: inline-flex; align-items: center; gap: 10px; color: var(--ink); text-decoration: none; font-weight: 750; font-size: 1.15rem; letter-spacing: -0.02em; }
.wordmark:hover { color: var(--ink); }
.mark { display: inline-block; width: 22px; height: 22px; border-radius: 3px; background: var(--ink); position: relative; }
.mark::before { content: ""; position: absolute; left: 5px; top: 5px; width: 12px; height: 12px; border: 2px solid var(--cobalt); border-radius: 1px; }
.nav { display: flex; align-items: center; gap: 22px; font-size: 0.92rem; white-space: nowrap; }
.nav a { color: var(--ink-mid); text-decoration: none; font-weight: 600; }
.nav a:hover { color: var(--cobalt); }

.hero { padding: 54px 0 44px; border-bottom: 1px solid var(--rule); }
.hero-grid { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr); gap: 48px; align-items: start; }
h1, h2, h3 { line-height: 1.12; letter-spacing: -0.025em; margin-top: 0; text-wrap: balance; }
h1 { font-size: clamp(2.25rem, 4.5vw, 3.75rem); font-weight: 780; margin-bottom: 18px; letter-spacing: -0.035em; }
h2 { font-size: clamp(1.6rem, 2.6vw, 2.2rem); font-weight: 760; margin-bottom: 12px; }
h3 { font-size: 1.08rem; font-weight: 740; margin-bottom: 8px; }
.lede { font-size: 1.16rem; color: var(--ink-mid); max-width: 60ch; margin: 0 0 24px; text-wrap: pretty; }
.hero-actions { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
.button { display: inline-flex; align-items: center; justify-content: center; min-height: 46px; padding: 0 20px; border-radius: var(--radius); font: inherit; font-weight: 700; text-decoration: none; cursor: pointer; border: 1px solid transparent; transition: background-color 160ms ease-out, color 160ms ease-out, border-color 160ms ease-out; }
.button-primary { background: var(--cobalt); color: #fff; }
.button-primary:hover { background: var(--cobalt-deep); color: #fff; }
.button-secondary { background: #fff; color: var(--ink); border-color: var(--rule-strong); }
.button-secondary:hover { border-color: var(--ink); color: var(--ink); }
.trust-line { color: var(--muted); font-size: 0.9rem; margin: 0; }

.demo { border: 1px solid var(--rule-strong); border-radius: 8px; background: var(--surface); padding: 24px; }
.demo-title { font-size: 0.95rem; font-weight: 750; color: var(--ink); margin-bottom: 14px; }
.demo-row { background: #fff; border: 1px solid var(--rule); border-radius: var(--radius); padding: 16px; }
.demo-label { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: 0.82rem; font-weight: 650; color: var(--muted); }
.mini-badge { display: inline-block; padding: 2px 7px; border-radius: 3px; font-size: 0.75rem; font-weight: 700; }
.mini-bad { background: var(--orange-wash); color: var(--orange-ink); }
.mini-good { background: var(--green-wash); color: var(--green-ink); }
.demo-claim { margin: 0 0 8px; font-weight: 700; font-size: 1.02rem; }
.demo-claim mark { background: var(--orange-wash); color: var(--orange-ink); padding: 0 3px; border-radius: 2px; }
.demo-good .demo-claim mark { background: var(--green-wash); color: var(--green-ink); }
.demo-evidence { margin: 0; font-size: 0.88rem; color: var(--ink-mid); }
.demo-fix { margin: 8px 0 0; font-size: 0.88rem; color: var(--orange-ink); font-weight: 600; }
.demo-arrow { text-align: center; color: var(--muted); font-size: 1.1rem; padding: 6px 0; }
.demo-link { margin: 14px 0 0; font-size: 0.88rem; }

.section { padding: 46px 0; }
.section-intro { max-width: 64ch; margin-bottom: 24px; }
.section-intro p { color: var(--ink-mid); margin: 0; }
.form-panel { border: 1px solid var(--rule-strong); border-radius: 8px; padding: 28px; background: #fff; }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 28px; align-items: start; }
fieldset { border: 0; padding: 0; margin: 0; min-width: 0; }
legend { font-weight: 760; font-size: 1.02rem; padding: 0; margin-bottom: 14px; }
.field-label { display: block; font-weight: 700; margin: 14px 0 6px; }
.field-help { color: var(--muted); font-size: 0.85rem; margin: 6px 0 0; }
input[type=file], textarea { display: block; width: 100%; padding: 10px 12px; border: 1px solid var(--rule-strong); border-radius: var(--radius); background: #fff; color: var(--ink); font: inherit; }
input[type=file] { background: var(--surface); }
textarea { min-height: 150px; resize: vertical; }
input[type=file]:hover, textarea:hover { border-color: var(--ink); }
.submit-row { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-top: 22px; }
.fine-print { color: var(--muted); font-size: 0.84rem; margin: 16px 0 0; max-width: 78ch; }

.checks-list { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 32px; }
.checks-list li { padding: 12px 0; border-top: 1px solid var(--rule); }
.checks-list strong { display: block; margin-bottom: 2px; }
.checks-list span { color: var(--ink-mid); font-size: 0.94rem; }
.scope-note { margin-top: 20px; padding: 16px 18px; background: var(--surface); border: 1px solid var(--rule); border-radius: var(--radius); color: var(--ink-mid); font-size: 0.94rem; max-width: 78ch; }

.inline-status { border: 1px solid var(--rule-strong); background: var(--surface); padding: 12px 16px; border-radius: var(--radius); margin-bottom: 20px; }
.error-panel { border: 1px solid rgba(184, 40, 7, 0.35); background: var(--orange-wash); color: var(--orange-ink); padding: 16px 18px; border-radius: var(--radius); }
.error-actions { margin-top: 20px; }
.result-head { padding: 36px 0 24px; border-bottom: 1px solid var(--rule); }
.result-head h1 { font-size: clamp(2rem, 4vw, 2.8rem); margin-bottom: 8px; }
.result-meta { color: var(--muted); font-size: 0.9rem; margin: 0; }
.summary-row { display: flex; flex-wrap: wrap; gap: 10px; margin: 0 0 24px; }
.summary-chip { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--rule); border-radius: 999px; padding: 6px 12px; font-size: 0.88rem; background: #fff; }
.summary-chip b { font-weight: 760; }
.chip-supported { background: var(--green-wash); border-color: rgba(14, 90, 58, 0.25); color: var(--green-ink); }
.chip-attention { background: var(--orange-wash); border-color: rgba(184, 40, 7, 0.25); color: var(--orange-ink); }
.chip-conflict { background: #fff8e6; border-color: rgba(146, 94, 0, 0.28); color: #744600; }
.chip-unresolved { background: var(--neutral-wash); color: var(--muted); }

.claim { border: 1px solid var(--rule-strong); border-radius: var(--radius); padding: 22px; margin: 18px 0; background: #fff; }
.claim-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 10px; }
.verdict { display: inline-block; padding: 3px 9px; border-radius: 3px; font-weight: 760; font-size: 0.82rem; }
.v-supported { background: var(--green-wash); color: var(--green-ink); }
.v-contradicted { background: var(--orange-wash); color: var(--orange-ink); }
.v-conflicted { background: #fff8e6; color: #744600; }
.v-insufficient { background: var(--neutral-wash); color: var(--muted); }
.v-other { background: var(--cobalt-wash); color: var(--cobalt-deep); }
.claim-meta { color: var(--muted); font-size: 0.84rem; }
.claim-text { margin: 0 0 10px; font-weight: 720; font-size: 1.04rem; }
.explanation { color: var(--ink-mid); margin: 0 0 14px; max-width: 72ch; }
.evidence { margin: 12px 0; padding: 12px 14px; background: var(--surface); border-radius: var(--radius); border: 1px solid var(--rule); }
.evidence blockquote { margin: 0 0 8px; padding: 10px 12px; border: 1px solid var(--rule); border-radius: 3px; background: #fff; color: var(--ink); overflow-wrap: anywhere; }
.evidence figcaption { color: var(--muted); font-size: 0.84rem; }
.relationship { font-weight: 700; color: var(--ink-mid); }
.findings { margin: 14px 0 0; padding: 0; list-style: none; display: grid; gap: 10px; }
.finding { border-top: 1px solid var(--rule); padding-top: 10px; }
.finding p { margin: 0; }
.finding-label { display: inline-block; font-weight: 760; font-size: 0.8rem; margin-right: 6px; }
.finding-error { color: var(--orange-ink); }
.finding-warning { color: #744600; }
.finding-info, .finding-note { color: var(--muted); }
.finding-fix { margin-top: 4px !important; color: var(--ink-mid); }
.technical { margin-top: 12px; color: var(--muted); font-size: 0.84rem; }
.technical summary { cursor: pointer; font-weight: 650; }
.technical p { margin: 6px 0 0; }
.result-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 14px; margin-top: 26px; padding-top: 18px; border-top: 1px solid var(--rule); }
.button-danger { background: #fff; color: var(--orange-ink); border: 1px solid rgba(184, 40, 7, 0.4); }
.button-danger:hover { background: var(--orange-wash); color: var(--orange-ink); }
.muted { color: var(--muted); }
.footer { border-top: 1px solid var(--rule); padding: 22px 0 36px; color: var(--muted); font-size: 0.86rem; }
.footer-inner { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 12px; }
code { font-family: var(--font-mono); font-size: 0.88em; }

@media (max-width: 860px) {
  .wrap { padding: 0 20px; }
  .hero { padding: 34px 0 30px; }
  .hero-grid, .form-grid { grid-template-columns: 1fr; gap: 26px; }
  .checks-list { grid-template-columns: 1fr; }
  .nav { gap: 14px; }
  .form-panel { padding: 20px; }
}
@media (max-width: 520px) {
  .topbar-inner { min-height: 58px; gap: 12px; }
  .wordmark { font-size: 1.04rem; }
  .nav { gap: 10px; font-size: 0.78rem; }
  .button { width: 100%; }
  .hero-actions { flex-direction: column; }
  .claim { padding: 16px; }
}
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
  *, *::before, *::after { transition: none !important; animation: none !important; }
}
"""

_VERDICT_DISPLAY = {
    "supported": ("Supported", "v-supported"),
    "verified_derived_calculation": ("Supported", "v-supported"),
    "partially_supported": ("Partly supported", "v-supported"),
    "contradicted": ("Needs attention", "v-contradicted"),
    "ambiguous_conflicting_evidence": ("Conflicting evidence", "v-conflicted"),
    "insufficient_evidence": ("Unresolved", "v-insufficient"),
    "unchecked": ("Unresolved", "v-insufficient"),
    "semantically_supported_advisory": ("Supported (advisory)", "v-supported"),
    "semantically_contradicted_advisory": ("Needs attention (advisory)", "v-contradicted"),
}
_RELATIONSHIP_LABEL = {
    "supports": "Supports this claim",
    "contradicts": "Contradicts this claim",
    "context": "Context from the evidence",
}
_SEVERITY_LABEL = {"error": "Problem", "warning": "Note", "info": "Note"}


def _page(title: str, body: str) -> bytes:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<link rel=\"icon\" href=\"data:,\">"
        f"<title>{_esc(title)}</title>"
        "<meta name=\"description\" content=\"Check the numbers, dates, quotes and "
        "tables in a document against its supporting evidence with Bundlebound.\">"
        f"<style>{_CSS}</style></head><body>"
        "<a class=\"skip\" href=\"#main\">Skip to content</a>"
        "<header class=\"topbar\"><div class=\"wrap topbar-inner\">"
        "<a class=\"wordmark\" href=\"/\"><span class=\"mark\" aria-hidden=\"true\"></span>"
        "Bundlebound</a>"
        "<nav class=\"nav\" aria-label=\"Primary\">"
        "<a href=\"/#check\">Check a document</a>"
        "<a href=\"/#checks\">What it checks</a>"
        "</nav></div></header>"
        f"<main id=\"main\">{body}</main>"
        "<footer class=\"footer\"><div class=\"wrap footer-inner\">"
        "<span>Bundlebound is free and open source under the MIT licence.</span>"
        "<span>Results are kept in memory for up to 60 minutes and can be deleted "
        "from the result page.</span></div></footer></body></html>"
    ).encode("utf-8")


def render_home(message: str = "") -> bytes:
    msg = (f'<p class="inline-status" role="status">{_esc(message)}</p>'
           if message else "")
    body = f"""
<section class="hero"><div class="wrap hero-grid">
  <div>
    <h1>Check every number, date and quote against your evidence.</h1>
    <p class="lede">Upload a report and the source files it was built from.
    Bundlebound flags claims that do not match, shows the exact passage, and
    tells you what to fix.</p>
    <div class="hero-actions">
      <a class="button button-primary" href="#check">Check a document</a>
      <a class="button button-secondary" href="/example">Run the example</a>
    </div>
    <p class="trust-line">Free · No account · Markdown, text, HTML, CSV, JSON, PDF and DOCX</p>
  </div>
  <aside class="demo" aria-labelledby="demo-title">
    <p class="demo-title" id="demo-title">What Bundlebound catches</p>
    <div class="demo-row">
      <div class="demo-label"><span class="mini-badge mini-bad">Needs attention</span> Draft claim</div>
      <p class="demo-claim">The audit found a <mark>28%</mark> error rate in the trial.</p>
      <p class="demo-evidence">Evidence in <code>pilot-notes.md</code>: “The audit found a 3% error rate.”</p>
      <p class="demo-fix">Fix: change 28% to 3%.</p>
    </div>
    <div class="demo-arrow" aria-hidden="true">↓</div>
    <div class="demo-row demo-good">
      <div class="demo-label"><span class="mini-badge mini-good">Supported</span> Corrected claim</div>
      <p class="demo-claim">The audit found a <mark>3%</mark> error rate in the trial.</p>
      <p class="demo-evidence">Matches the evidence exactly.</p>
    </div>
    <p class="demo-link"><a href="/example">Run the full example →</a></p>
  </aside>
</div></section>

<section class="section" id="check" aria-labelledby="check-title"><div class="wrap">
  <div class="section-intro">
    <h2 id="check-title">Check your document</h2>
    <p>One report and the evidence it depends on. Nothing else to configure.</p>
  </div>
  {msg}
  <div class="form-panel">
    <form method="post" action="/assess" enctype="multipart/form-data">
      <div class="form-grid">
        <fieldset>
          <legend>1. Your document</legend>
          <label class="field-label" for="document">Upload a file</label>
          <input id="document" type="file" name="document"
            accept=".md,.markdown,.txt,.text,.html,.htm,.csv,.json,.pdf,.docx">
          <p class="field-help">Markdown, text, HTML, CSV, JSON, PDF or DOCX. Up to 1 MiB.</p>
          <label class="field-label" for="document_text">Or paste the text</label>
          <textarea id="document_text" name="document_text"
            placeholder="Paste the document you want checked"></textarea>
        </fieldset>
        <fieldset>
          <legend>2. Supporting evidence</legend>
          <label class="field-label" for="evidence">Evidence files</label>
          <input id="evidence" type="file" name="evidence" multiple
            accept=".md,.markdown,.txt,.text,.html,.htm,.csv,.json,.pdf,.docx">
          <p class="field-help">Up to 20 files, 1 MiB each and 2 MiB total.
          These are the files your document should match.</p>
          <div class="scope-note">
            <strong>What happens to your files:</strong> they are processed by
            this service, kept in memory for at most 60 minutes, can be deleted
            from the result page, are never logged, and are not sent to an
            external model.
          </div>
        </fieldset>
      </div>
      <div class="submit-row">
        <button class="button button-primary" type="submit">Check against evidence</button>
        <span class="muted">You will get a claim-by-claim result with evidence excerpts.</span>
      </div>
    </form>
  </div>
</div></section>

<section class="section" id="checks" aria-labelledby="checks-title"><div class="wrap">
  <div class="section-intro">
    <h2 id="checks-title">What Bundlebound checks</h2>
    <p>Bundlebound verifies the claims that can be checked mechanically against
    the evidence you supply.</p>
  </div>
  <ul class="checks-list">
    <li><strong>Numbers and money</strong><span>Values, currency, units, signs, percentages and magnitude words.</span></li>
    <li><strong>Dates and periods</strong><span>Dates, financial years and reporting periods.</span></li>
    <li><strong>Quotations</strong><span>Verbatim quotes, and quotes that were changed or attributed loosely.</span></li>
    <li><strong>Who or what a fact is about</strong><span>Attribution swaps between entities or roles.</span></li>
    <li><strong>Tables and totals</strong><span>Table cells, column and row totals, and reproducible calculations.</span></li>
    <li><strong>Links and JSON</strong><span>Relative links that resolve, and structured values in JSON documents.</span></li>
  </ul>
  <p class="scope-note"><strong>What it does not do:</strong> Bundlebound checks
  the evidence you supply. It does not decide whether a conclusion is right,
  complete or wise, and it does not verify general prose or scientific claims.
  A claim it cannot check is shown as unresolved, never as clean.</p>
</div></section>
"""
    return _page("Bundlebound — check a document against its evidence", body)


def _plain_explanation(assessment: dict[str, Any]) -> str:
    explanation = str(assessment.get("explanation") or "")
    if explanation.startswith("Assertion requires semantic interpretation"):
        return ("No passage in the evidence supports or contradicts this claim, "
                "and it has no number, date or quotation to check directly.")
    if not explanation and assessment.get("outcome") == "supported":
        return "The evidence contains the matching figures, dates, wording or table values."
    return explanation


def _basis_label(assessment: dict[str, Any]) -> str:
    basis = str(assessment.get("basis") or "")
    if basis == "deterministic":
        return "Direct check against the evidence"
    if basis.startswith("semantic:"):
        return "Local evidence wording match (deterministic, not a model)"
    return basis or "Checked against the evidence"


def _render_finding(finding: dict[str, Any]) -> str:
    severity = str(finding.get("severity") or "info").lower()
    code = str(finding.get("code") or "")
    label = _SEVERITY_LABEL.get(severity, severity.title())
    bits = [f'<li class="finding" data-severity="{_esc(severity)}" '
            f'data-code="{_esc(code)}">'
            f'<p><span class="finding-label finding-{_esc(severity)}">'
            f'{_esc(label)}:</span> {_esc(finding.get("message"))}</p>']
    if finding.get("remediation"):
        bits.append(f'<p class="finding-fix"><strong>Suggested fix:</strong> '
                    f'{_esc(finding["remediation"])}</p>')
    bits.append("</li>")
    return "".join(bits)


def _render_evidence_refs(refs: list[dict[str, Any]],
                           verdict_outcome: str = "") -> str:
    out = []
    for e in refs:
        rel = str(e.get("relationship") or "supports")
        if rel == "supports" and verdict_outcome == "contradicted":
            label = "Closest source passage"
        else:
            label = _RELATIONSHIP_LABEL.get(rel, rel)
        out.append(
            '<figure class="evidence">'
            f'<blockquote>{_esc(e.get("quote"))}</blockquote>'
            f'<figcaption><span class="relationship">'
            f'{_esc(label)}</span> · source '
            f'<strong>{_esc(e.get("source_id"))}</strong>'
            f'</figcaption></figure>')
    return "".join(out)


def render_result(job: dict[str, Any]) -> bytes:
    report = job["report"]
    cov = report.get("coverage") or {}
    outcomes = cov.get("outcomes") or {}
    supported = sum(outcomes.get(k, 0) for k in (
        "supported", "verified_derived_calculation", "partially_supported"))
    attention = int(outcomes.get("contradicted", 0))
    conflict = int(outcomes.get("ambiguous_conflicting_evidence", 0))
    unresolved = int(outcomes.get("insufficient_evidence", 0)) + int(
        outcomes.get("unchecked", 0))
    summary = (
        '<div class="summary-row">'
        f'<span class="summary-chip chip-supported"><b>{supported}</b> Supported</span>'
        f'<span class="summary-chip chip-attention"><b>{attention}</b> Needs attention</span>'
        f'<span class="summary-chip chip-conflict"><b>{conflict}</b> Conflicting evidence</span>'
        f'<span class="summary-chip chip-unresolved"><b>{unresolved}</b> Unresolved</span>'
        '</div>')
    claims_html = []
    for a in report.get("assessments") or []:
        claim = a.get("claim") or {}
        outcome = str(a.get("outcome"))
        if outcome == "not_applicable":
            continue
        display, cls = _VERDICT_DISPLAY.get(
            outcome, (outcome.replace("_", " ").title(), "v-other"))
        loc = claim.get("location") or {}
        findings = [
            f for f in (a.get("findings") or [])
            if f.get("code") != "assertion_unverified"
        ]
        findings_html = (
            '<ul class="findings">'
            + "".join(_render_finding(f) for f in findings)
            + "</ul>" if findings else "")
        explanation = _plain_explanation(a)
        method = _basis_label(a)
        technical = f"<p>Method: {_esc(a.get('basis'))} · {_esc(method)}</p>"
        if a.get("semantic"):
            sem = a["semantic"]
            technical += (
                f"<p>Evidence-grounded confidence: {_esc(sem.get('confidence'))} "
                f"({_esc(sem.get('confidence_basis') or 'derived from recorded signals')}); "
                "this is not a probability or a model self-rating.</p>")
        claims_html.append(f"""
<article class="claim" data-verdict="{_esc(outcome)}">
  <div class="claim-head">
    <span class="verdict {cls}" data-verdict="{_esc(outcome)}">{_esc(display)}</span>
    <span class="claim-meta">Line {_esc(loc.get('line'))} · {_esc(method)}</span>
  </div>
  <p class="claim-text"><strong>{_esc(claim.get('text'))}</strong></p>
  <p class="explanation">{_esc(explanation)}</p>
  {_render_evidence_refs(a.get('evidence') or [], outcome)}
  {findings_html}
  <details class="technical"><summary>How this was checked</summary>{technical}</details>
</article>""")
    body = f"""
<section class="result-head"><div class="wrap">
  <h1>Assessment result</h1>
  <p class="result-meta">Document: <code>{_esc(job.get('document_name'))}</code>
  · Checked against the uploaded evidence only · Result ID <code>{_esc(job.get('id'))}</code></p>
</div></section>
<section class="section"><div class="wrap">
  {summary}
  <p class="muted">Supported means a matching figure, date, quotation, table
  value or directly checkable statement was found in the evidence. Needs
  attention means the evidence disagrees. Unresolved means the evidence did
  not contain enough to check the claim.</p>
  {''.join(claims_html) or '<p>No checkable claims were found in this document.</p>'}
  <div class="result-actions">
    <a class="button button-secondary" href="/">Check another document</a>
    <form method="post" action="/delete/{_esc(job.get('id'))}">
      <button class="button button-danger" type="submit">Delete this assessment</button>
    </form>
  </div>
  <p class="fine-print">This assessment checks the uploaded document against the
  uploaded evidence only. It is not a truth oracle. Where the engine matched
  wording through the local deterministic evidence check, the “How this was
  checked” detail identifies it; those verdicts are evidence-grounded rules,
  not a model's factual certainty. Stored results expire after
  {RETAIN_SECONDS // 60} minutes or when deleted.</p>
</div></section>
"""
    return _page("Assessment result — Bundlebound", body)


def render_error(message: str, status: int = 400) -> bytes:
    return _page(
        f"Could not process the request — Bundlebound",
        f'<section class="section"><div class="wrap">'
        f'<h1>Could not process that document</h1>'
        f'<div class="error-panel" role="alert">{_esc(message)}</div>'
        f'<p class="error-actions"><a class="button button-secondary" href="/">'
        f'Back to Bundlebound</a></p></div></section>')


def _run_example() -> str:
    report = assess_bytes("example-report.md", EXAMPLE_DOCUMENT.encode(),
                           [(name, body.encode())
                            for name, body in EXAMPLE_EVIDENCE.items()])
    return _store_job("example-report.md", report)


class HostedHandler(BaseHTTPRequestHandler):
    server_version = "BundleboundHosted/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Never log request bodies or document text; method/path/status only.
        requestline = str(args[0]) if args else "-"
        parts = requestline.split()
        path = (parts[1] if len(parts) > 1 else requestline).split("?")[0]
        status = args[1] if len(args) > 1 else "-"
        sys.stderr.write(f"{self.command} {path} {status}\n")

    def _send(self, status: int, body: bytes,
              content_type: str = "text/html; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any,
                    headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_no_content(self) -> None:
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _redirect(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _authorize_api(self):
        header = self.headers.get("Authorization") or ""
        token = None
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
        ok, code, ent = _ENTITLEMENTS.authorize(token)
        if ok:
            return ent, None
        status_map = {
            "invalid_token": (401, "unauthorized"),
            "entitlement_expired": (402, "payment_required"),
            "entitlement_revoked": (403, "forbidden"),
            "quota_exceeded": (402, "payment_required"),
            "rate_limited": (429, "rate_limited"),
        }
        status, error = status_map.get(code, (403, "forbidden"))
        return None, (status, error, code)

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise BundleboundError("invalid Content-Length")
        if length < 0:
            raise BundleboundError("invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise ValueError(
                f"request is too large (limit {MAX_BODY_BYTES} bytes)")
        return self.rfile.read(length) if length else b""

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/v1/"):
            self._handle_api_get(path)
            return
        if path == "/":
            self._send(200, render_home())
        elif path == "/health":
            self._send(200, json.dumps({"ok": True, "service": "bundlebound-hosted",
                                         "paid_ctas": False}).encode(),
                       "application/json")
        elif path == "/example":
            job_id = _run_example()
            self._redirect(f"/result/{job_id}")
        elif path.startswith("/result/"):
            job_id = path.split("/result/", 1)[1].strip("/")
            job = get_job(job_id)
            if job is None:
                self._send(404, render_error(
                    "Assessment not found (it may have expired or been deleted).", 404))
            else:
                self._send(200, render_result(job))
        else:
            self._send(404, render_error("Page not found.", 404))

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            body = self._read_body()
        except ValueError as exc:
            if path.startswith("/api/v1/"):
                self._send_json(413, {"error": "request_too_large",
                                       "code": "request_too_large"})
            else:
                self._send(413, render_error(str(exc), 413))
            return
        except BundleboundError as exc:
            if path.startswith("/api/v1/"):
                self._send_json(400, {"error": str(exc), "code": "bad_request"})
            else:
                self._send(400, render_error(str(exc), 400))
            return
        if path.startswith("/api/v1/"):
            self._handle_api_post(path, body)
        elif path == "/assess":
            self._handle_assess(body)
        elif path.startswith("/delete/"):
            job_id = path.split("/delete/", 1)[1].strip("/")
            deleted = delete_job(job_id)
            self._send(200 if deleted else 404, render_home(
                "The assessment and its stored results were deleted." if deleted
                else "That assessment was already gone."))
        else:
            self._send(404, render_error("Page not found.", 404))

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/v1/"):
            self._handle_api_delete(path)
        else:
            self._send_json(404, {"error": "not_found", "code": "not_found"})

    # -- hosted API v1 (#22) --------------------------------------------
    def _api_error(self, failure) -> None:
        status, error, code = failure
        self._send_json(status, {"error": error, "code": code})

    def _handle_api_get(self, path: str) -> None:
        ent, failure = self._authorize_api()
        if failure:
            self._api_error(failure)
            return
        if not path.startswith("/api/v1/assessments/"):
            self._send_json(404, {"error": "not_found", "code": "not_found"})
            return
        job_id = path.split("/api/v1/assessments/", 1)[1].strip("/")
        if "/" in job_id:
            self._send_json(404, {"error": "not_found", "code": "not_found"})
            return
        _cleanup_jobs()
        with _JOBS_LOCK:
            job = _API_JOBS.get(job_id)
        if job is None or job["tenant"] != ent.tenant:
            self._send_json(404, {"error": "not_found", "code": "not_found"})
            return
        self._send_json(200, _api_job_public(job))

    def _handle_api_delete(self, path: str) -> None:
        ent, failure = self._authorize_api()
        if failure:
            self._api_error(failure)
            return
        if not path.startswith("/api/v1/assessments/"):
            self._send_json(404, {"error": "not_found", "code": "not_found"})
            return
        job_id = path.split("/api/v1/assessments/", 1)[1].strip("/")
        _cleanup_jobs()
        with _JOBS_LOCK:
            job = _API_JOBS.get(job_id)
            if job is not None and job["tenant"] != ent.tenant:
                job = None
            if job is not None:
                _API_JOBS.pop(job_id, None)
        if job is None:
            self._send_json(404, {"error": "not_found", "code": "not_found"})
            return
        self._send_no_content()

    def _handle_api_post(self, path: str, body: bytes) -> None:
        ent, failure = self._authorize_api()
        if failure:
            self._api_error(failure)
            return
        if not path.startswith("/api/v1/assessments"):
            self._send_json(404, {"error": "not_found", "code": "not_found"})
            return
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid_json", "code": "bad_request"})
            return
        try:
            if path == "/api/v1/assessments":
                doc_name, doc_bytes, evidence = _parse_api_payload(payload)
                report = assess_bytes(doc_name, doc_bytes, evidence)
                _ENTITLEMENTS.record_request(ent)
                job = _store_api_job(ent, _safe_name(doc_name), doc_bytes,
                                      evidence, report)
                self._send_json(201, _api_job_public(job))
                return
            if (path.startswith("/api/v1/assessments/")
                    and path.endswith("/reverify")):
                job_id = path.split("/api/v1/assessments/", 1)[1].rsplit(
                    "/reverify", 1)[0].strip("/")
                _cleanup_jobs()
                with _JOBS_LOCK:
                    job = _API_JOBS.get(job_id)
                if job is None or job["tenant"] != ent.tenant:
                    self._send_json(404, {"error": "not_found",
                                           "code": "not_found"})
                    return
                doc = payload.get("document")
                if isinstance(doc, dict) and doc.get("name"):
                    doc_name = str(doc["name"])
                    doc_bytes = _decode_content_field(doc, "document")
                else:
                    doc_name = job["document_name"]
                    doc_bytes = job["document_bytes"]
                report = assess_bytes(doc_name, doc_bytes, job["evidence"])
                _ENTITLEMENTS.record_request(ent)
                updated = _store_api_job(
                    ent, _safe_name(doc_name), doc_bytes, job["evidence"],
                    report, revision=int(job.get("revision", 1)) + 1)
                self._send_json(200, _api_job_public(updated))
                return
        except BundleboundError as exc:
            self._send_json(400, {"error": str(exc), "code": "bad_request"})
            return
        except Exception:
            self._send_json(500, {"error": "assessment_failed",
                                   "code": "internal_error"})
            return
        self._send_json(404, {"error": "not_found", "code": "not_found"})

    def _handle_assess(self, body: bytes) -> None:
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("multipart/form-data"):
            self._send(400, render_error(
                "Upload the document and evidence using the form "
                "(multipart/form-data).", 400))
            return
        try:
            parts = _parse_multipart(content_type, body)
            document_name = None
            document_bytes = b""
            document_text = ""
            evidence: list[tuple[str, bytes]] = []
            for part in parts:
                if part["name"] == "document" and part["filename"]:
                    document_name = part["filename"]
                    document_bytes = part["data"]
                elif part["name"] == "document_text":
                    document_text = part["data"].decode("utf-8", "replace")
                elif part["name"] in ("evidence", "evidence[]"):
                    if part["filename"]:
                        evidence.append((part["filename"], part["data"]))
            if document_name is None:
                if not document_text.strip():
                    raise BundleboundError(
                        "Choose a report file or paste the report text.")
                document_name = "report.md"
                document_bytes = document_text.encode("utf-8")
            if not evidence:
                raise BundleboundError("Add at least one evidence file.")
            report = assess_bytes(document_name, document_bytes, evidence)
            job_id = _store_job(_safe_name(document_name), report)
            self._redirect(f"/result/{job_id}")
        except BundleboundError as exc:
            self._send(400, render_error(str(exc), 400))
        except Exception:
            self._send(500, render_error(
                "The assessment could not be completed.", 500))


def create_server(host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), HostedHandler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    global _ENTITLEMENTS
    _ENTITLEMENTS = EntitlementStore.from_env()
    server = create_server(args.host, args.port)
    print(f"Bundlebound free assessment listening on "
          f"http://{args.host}:{server.server_address[1]}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
