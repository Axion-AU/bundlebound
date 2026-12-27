"""Live dogfooding of the public free hosted assessment.

Runs the real-document narrow evaluation cases through the deployed free
hosted service (default https://bundlebound.axionventures.com.au) using the
same multipart upload as the public form, parses the returned HTML verdicts,
and records per-case latency, problems detected, false positives and
deletions.  No API token is required (the free form is unauthenticated and
bounded by the service's upload limits).

Usage:
    python3 -m benchmark.live_dogfood \
        --base-url https://bundlebound.axionventures.com.au \
        --out benchmark/results/live_dogfood.json
"""
from __future__ import annotations

import argparse
import html
import json
import re
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from benchmark.narrow_eval import build_cases, ensure_corpus

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) BundleboundDogfood/1.0"
DEFAULT_BASE_URL = "https://bundlebound.axionventures.com.au"


def _request(url: str, *, data: bytes | None = None,
             headers: dict[str, str] | None = None,
             method: str | None = None, timeout: int = 90):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=dict(headers or {}))
    req.add_header("User-Agent", USER_AGENT)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, resp.geturl(), body, time.perf_counter() - started
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return exc.code, url, body, time.perf_counter() - started


def _multipart(fields: dict[str, str],
                files: list[tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = "----bundleboundlivedogfood"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        chunks.append(value.encode("utf-8") + b"\r\n")
    for field_name, filename, data in files:
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode())
        chunks.append(data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def parse_result_html(page: str) -> list[dict[str, Any]]:
    """Extract claim verdicts and error findings from the hosted result page."""
    out = []
    for match in re.finditer(
            r'<article class="claim"(.*?)</article>', page, re.S):
        article = match.group(1)
        data_verdict = re.search(r'data-verdict="([^"]+)"', article)
        verdict_m = re.search(
            r'<span class="verdict [^"]+">([^<]+)</span>', article)
        claim_m = re.search(r"<p[^>]*class=\"claim-text\"[^>]*>\s*<strong>(.*?)</strong>",
                            article, re.S)
        if claim_m is None:
            claim_m = re.search(r"<p><strong>(.*?)</strong></p>", article, re.S)
        errors = re.findall(
            r'data-severity="error"[^>]*data-code="([^"]+)"', article)
        if not errors:
            errors = re.findall(
                r"<strong>error</strong>\s*<code>([^<]+)</code>", article)
        out.append({
            "verdict": (html.unescape(data_verdict.group(1))
                         if data_verdict else
                         (html.unescape(verdict_m.group(1))
                          if verdict_m else "unknown")),
            "claim": html.unescape(claim_m.group(1)) if claim_m else "",
            "error_codes": [html.unescape(x) for x in errors],
        })
    return out


def _assess_case(base_url: str, case: dict[str, Any],
                  docs: dict[str, str]) -> dict[str, Any]:
    source_text = docs[case["source_id"]]
    source_name = Path(case["source_id"]).name
    body, ctype = _multipart(
        {"document_text": case["document"]},
        [("evidence", source_name, source_text.encode("utf-8"))])
    status, final_url, raw, elapsed = _request(
        base_url + "/assess", data=body, method="POST",
        headers={"Content-Type": ctype})
    page = raw.decode("utf-8", "replace")
    claims = parse_result_html(page) if status == 200 else []
    matched = next(
        (c for c in claims if case["match"] in c["claim"]), None)
    if matched is None and len(claims) == 1:
        matched = claims[0]
    verdict = matched["verdict"] if matched else "unmapped"
    error_codes = matched["error_codes"] if matched else []
    error_findings = [c for c in error_codes
                       if c not in ("citation_missing", "citation_unresolved")]
    if case["expected_error"]:
        detected = (verdict in ("contradicted",
                                 "ambiguous_conflicting_evidence")
                     or (verdict == "insufficient_evidence"
                         and bool(error_findings)))
        false_positive = False
        resolved = False
    else:
        detected = False
        false_positive = (verdict in ("contradicted",
                                       "ambiguous_conflicting_evidence")
                           or bool(error_findings))
        resolved = verdict == "supported"
    job_id = final_url.rsplit("/", 1)[-1] if "/result/" in final_url else ""
    delete_status = None
    if job_id:
        delete_status, _, _, _ = _request(
            base_url + f"/delete/{job_id}", data=b"", method="POST",
            headers={"Content-Type": "application/octet-stream"})
    return {
        "id": case["id"], "check": case["check"],
        "expected_error": case["expected_error"],
        "mutation": case["mutation"],
        "match": case["match"],
        "http_status": status,
        "result_url": final_url if status == 200 else None,
        "verdict": verdict,
        "error_codes": error_codes,
        "detected": detected,
        "false_positive": false_positive,
        "resolved_supported": resolved,
        "elapsed_seconds": round(elapsed, 4),
        "delete_status": delete_status,
    }


def run_live_dogfood(base_url: str = DEFAULT_BASE_URL) -> dict[str, Any]:
    docs = ensure_corpus()
    cases = build_cases(docs)
    health_started = time.perf_counter()
    h_status, _, h_body, h_elapsed = _request(base_url + "/health")
    try:
        health_json = json.loads(h_body.decode("utf-8"))
    except Exception:
        health_json = None
    rows = []
    for case in cases:
        rows.append(_assess_case(base_url, case, docs))
    elapsed = [r["elapsed_seconds"] for r in rows]
    sorted_elapsed = sorted(elapsed)
    p95 = (sorted_elapsed[max(0, int(len(sorted_elapsed) * 0.95) - 1)]
           if sorted_elapsed else 0.0)
    controls = [r for r in rows if not r["expected_error"]]
    seeded = [r for r in rows if r["expected_error"]]
    problems_corrected = sum(1 for r in seeded if r["detected"])
    false_positives = sum(1 for r in controls if r["false_positive"])
    controls_resolved = sum(1 for r in controls if r["resolved_supported"])
    http_errors = sum(1 for r in rows if r["http_status"] != 200)
    delete_ok = sum(1 for r in rows if r["delete_status"] == 200)
    return {
        "protocol": "live_hosted_dogfood_v1",
        "service_url": base_url,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "health_start": {
            "status": h_status, "body": health_json,
            "elapsed_seconds": round(h_elapsed, 4)},
        "cases": len(rows),
        "controls": len(controls),
        "seeded_errors": len(seeded),
        "problems_detected": problems_corrected,
        "false_positives_on_controls": false_positives,
        "supported_controls_resolved": controls_resolved,
        "http_errors": http_errors,
        "results_deleted": delete_ok,
        "timing": {
            "total_seconds": round(sum(elapsed), 4),
            "mean_seconds": round(statistics.mean(elapsed), 4) if elapsed else 0.0,
            "median_seconds": round(statistics.median(elapsed), 4) if elapsed else 0.0,
            "p95_seconds": round(p95, 4),
            "max_seconds": round(max(elapsed), 4) if elapsed else 0.0,
        },
        "limitations": [
            "Real open documents are turned into claims with mechanically seeded mutations; seeded errors are not real-world customer errors.",
            "The live free form returns HTML; the parser matches the hosted result page's article/verdict structure.",
            "No API token was issued; this exercises the free unauthenticated assessment, not the paid API/MCP.",
        ],
        "per_case": rows,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--out", type=Path,
                    default=Path("benchmark/results/live_dogfood.json"))
    args = ap.parse_args(argv)
    result = run_live_dogfood(args.base_url)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("per_case",)}, indent=2))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
