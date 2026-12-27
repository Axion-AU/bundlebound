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
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
max-width:920px;margin:0 auto;padding:24px;color:#111827;line-height:1.5}
h1,h2,h3{line-height:1.2}label{display:block;font-weight:600;margin:16px 0 6px}
input[type=file],textarea{display:block;width:100%;max-width:100%;padding:8px;
border:1px solid #9ca3af;border-radius:4px;font:inherit;box-sizing:border-box}
textarea{min-height:140px}button{margin-top:16px;padding:10px 18px;
border:0;border-radius:4px;background:#1d4ed8;color:#fff;font:inherit;
font-weight:600;cursor:pointer}.note{background:#fef3c7;border-left:4px solid #d97706;
padding:12px 14px;margin:16px 0}.summary{display:flex;flex-wrap:wrap;gap:12px;
margin:16px 0}.pill{border:1px solid #9ca3af;border-radius:999px;
padding:6px 12px;font-size:14px}.claim{border:1px solid #d1d5db;
border-radius:6px;padding:16px;margin:14px 0}.verdict{display:inline-block;
padding:2px 8px;border-radius:4px;font-weight:700;font-size:13px}
.v-supported{background:#dcfce7}.v-contradicted{background:#fee2e2}
.v-conflicted{background:#fef3c7}.v-insufficient{background:#e5e7eb}
.v-other{background:#e0e7ff}blockquote{margin:8px 0;padding:8px 12px;
border-left:3px solid #9ca3af;background:#f9fafb}code{background:#f3f4f6;
padding:1px 4px;border-radius:3px}.muted{color:#4b5563;font-size:14px}
.error{background:#fee2e2;padding:12px;border-left:4px solid #b91c1c}
"""

_VERDICT_CLASS = {
    "supported": "v-supported",
    "verified_derived_calculation": "v-supported",
    "contradicted": "v-contradicted",
    "ambiguous_conflicting_evidence": "v-conflicted",
    "insufficient_evidence": "v-insufficient",
    "unchecked": "v-insufficient",
}


def _page(title: str, body: str) -> bytes:
    nav = ('<p><a href="/">New assessment</a> · '
           '<a href="/example">Run the example</a> · '
           '<a href="/health">Health</a></p>')
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{_esc(title)}</title><style>{_CSS}</style></head>"
        f"<body>{nav}{body}</body></html>").encode("utf-8")


def render_home(message: str = "") -> bytes:
    msg = f'<p class="note">{_esc(message)}</p>' if message else ""
    body = f"""
<h1>Bundlebound free assessment</h1>
<p>Submit one document and the evidence files it should be checked against.
Bundlebound reports, claim by claim, what is supported, contradicted,
conflicted or unresolved, with evidence excerpts and fixes.</p>
<div class="note"><strong>What this free service does today:</strong>
deterministic evidence checks (numbers, currency, units, dates, quotations,
attribution, table totals, relative links). The separate prose-verification
experiment is under a value-gate STOP because its SciFact precision thresholds
were not met, so prose verification is not promised here and no paid hosted
option is on sale. It checks only the evidence you upload and is not a truth
oracle.</div>
{msg}
<form method="post" action="/assess" enctype="multipart/form-data">
  <label for="document">Report file (Markdown, text, HTML, CSV, JSON;
  optional PDF/DOCX)</label>
  <input id="document" type="file" name="document"
    accept=".md,.markdown,.txt,.text,.html,.htm,.csv,.json,.pdf,.docx">
  <label for="document_text">or paste the report text</label>
  <textarea id="document_text" name="document_text"
    placeholder="Paste the document to verify"></textarea>
  <label for="evidence">Evidence files (select one or more; up to 20)</label>
  <input id="evidence" type="file" name="evidence" multiple
    accept=".md,.markdown,.txt,.text,.html,.htm,.csv,.json,.pdf,.docx">
  <button type="submit">Assess against evidence</button>
</form>
<p class="muted">Limits: document up to 1 MiB; each evidence file up to 1 MiB,
up to 20 files and 2 MiB total. Files are processed locally by this service,
kept in memory for at most {RETAIN_SECONDS // 60} minutes, can be deleted from
the result page, and are never logged or sent to an external model.</p>
"""
    return _page("Bundlebound free assessment", body)


def _render_finding(finding: dict[str, Any]) -> str:
    bits = [f"<li><strong>{_esc(finding.get('severity'))}</strong> "
            f"<code>{_esc(finding.get('code'))}</code>: "
            f"{_esc(finding.get('message'))}"]
    if finding.get("remediation"):
        bits.append(f"<br><span class=\"muted\">Fix: "
                    f"{_esc(finding['remediation'])}</span>")
    for e in finding.get("evidence") or []:
        bits.append(f"<blockquote>{_esc(e.get('quote'))}"
                    f"<br><span class=\"muted\">source "
                    f"<code>{_esc(e.get('source_id'))}</code> · "
                    f"passage <code>{_esc(e.get('passage_id'))}</code> · "
                    f"{_esc(e.get('relationship'))}</span></blockquote>")
    bits.append("</li>")
    return "".join(bits)


def render_result(job: dict[str, Any]) -> bytes:
    report = job["report"]
    cov = report.get("coverage") or {}
    outcomes = cov.get("outcomes") or {}
    counts = report.get("summary", {}).get("counts", {})
    summary = "".join(
        f'<span class="pill">{_esc(k)}: {_esc(v)}</span>'
        for k, v in sorted(outcomes.items()))
    claims_html = []
    for a in report.get("assessments") or []:
        claim = a.get("claim") or {}
        if a.get("outcome") == "not_applicable":
            continue
        outcome = str(a.get("outcome"))
        cls = _VERDICT_CLASS.get(outcome, "v-other")
        loc = claim.get("location") or {}
        ev_html = []
        for e in a.get("evidence") or []:
            ev_html.append(
                f"<blockquote>{_esc(e.get('quote'))}"
                f"<br><span class=\"muted\">source "
                f"<code>{_esc(e.get('source_id'))}</code> · "
                f"passage <code>{_esc(e.get('passage_id'))}</code> · "
                f"{_esc(e.get('relationship'))}</span></blockquote>")
        findings_html = "".join(
            _render_finding(f) for f in a.get("findings") or [])
        basis = a.get("basis")
        conf = ""
        if a.get("semantic"):
            sem = a["semantic"]
            conf = (f" · evidence-grounded confidence "
                    f"{_esc(sem.get('confidence'))} "
                    f"({_esc(sem.get('confidence_basis'))})")
        claims_html.append(f"""
<article class="claim">
  <p><span class="verdict {cls}">{_esc(outcome)}</span>
  <span class="muted">line {_esc(loc.get('line'))} · basis {_esc(basis)}{conf}</span></p>
  <p><strong>{_esc(claim.get('text'))}</strong></p>
  {f'<p class="muted">{_esc(a.get("explanation"))}</p>' if a.get("explanation") else ''}
  {''.join(ev_html)}
  {f'<h3>Findings</h3><ul>{findings_html}</ul>' if findings_html else ''}
</article>""")
    body = f"""
<h1>Assessment result</h1>
<p class="muted">Document: <code>{_esc(job.get('document_name'))}</code> ·
job <code>{_esc(job.get('id'))}</code></p>
<div class="summary">{summary}</div>
<p class="muted">Claims: {_esc(cov.get('total_claims'))} ·
supported {_esc(outcomes.get('supported', 0))} ·
contradicted {_esc(outcomes.get('contradicted', 0))} ·
conflicted {_esc(outcomes.get('ambiguous_conflicting_evidence', 0))} ·
unresolved {_esc(outcomes.get('insufficient_evidence', 0))} ·
findings: {_esc(counts)}</p>
<form method="post" action="/delete/{_esc(job.get('id'))}">
  <button type="submit">Delete this assessment</button>
</form>
{''.join(claims_html) or '<p>No checkable claims were found.</p>'}
<p class="muted">This assessment checks the uploaded document against the
uploaded evidence only. It is not a truth oracle. Adopted prose verdicts are
evidence-grounded deterministic lexical judgements, not a model's factual
certainty. Stored results expire after {RETAIN_SECONDS // 60} minutes or when
deleted.</p>
"""
    return _page("Assessment result", body)


def render_error(message: str, status: int = 400) -> bytes:
    return _page(f"Error {status}",
                 f'<h1>Could not process the request</h1>'
                 f'<p class="error">{_esc(message)}</p>')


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
