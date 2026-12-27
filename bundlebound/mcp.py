"""Thin MCP adapter over the hosted Bundlebound API (bundlebound #22).

MCP tools are a transport adapter only: they call the versioned hosted API
(``/api/v1/assessments``) and never run a second engine or a separate
permission/billing path.  The API enforces the paid entitlement server-side.

The token is read from ``BUNDLEBOUND_API_TOKEN`` (or ``--token``) and is never
logged.  Document and evidence content travel only to the configured API URL.

Run as a stdio MCP server:
    BUNDLEBOUND_API_URL=http://127.0.0.1:8000 \
    BUNDLEBOUND_API_TOKEN=... python3 -m bundlebound.mcp
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

from . import __version__

TOOLS = [
    {
        "name": "bundlebound_assess",
        "description": (
            "Submit a document plus supporting evidence text to the hosted "
            "Bundlebound evidence-assurance API and return the versioned "
            "claim-level report. Requires a paid hosted API entitlement."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "document_name": {"type": "string",
                                   "description": "File name, e.g. report.md"},
                "document": {"type": "string",
                              "description": "Document text to verify"},
                "evidence": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["name", "content"],
                    },
                    "description": "Supporting evidence files as text",
                },
            },
            "required": ["document_name", "document", "evidence"],
        },
    },
    {
        "name": "bundlebound_get_assessment",
        "description": "Fetch a previously stored hosted assessment by id.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    },
    {
        "name": "bundlebound_reverify_assessment",
        "description": (
            "Re-run a stored assessment after revising its document, using the "
            "same evidence and a new revision of the report."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "document_name": {"type": "string"},
                "document": {"type": "string"},
            },
            "required": ["id", "document"],
        },
    },
]


def api_request(base_url: str, token: str, method: str, path: str,
                 payload: dict[str, Any] | None = None,
                 timeout: int = 30) -> tuple[int, Any]:
    url = base_url.rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            body = {"error": raw[:500]}
        return exc.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, {"error": f"hosted API unavailable: {type(exc).__name__}",
                    "code": "service_unavailable"}


def handle_message(message: Any, *, base_url: str, token: str) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    method = message.get("method")
    msg_id = message.get("id")
    if not isinstance(method, str):
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32600, "message": "Invalid Request"}}
    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "bundlebound-hosted-mcp",
                            "version": __version__},
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id,
                "result": {"tools": TOOLS}}
    if method != "tools/call":
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32601,
                          "message": f"Method not found: {method}"}}
    params = message.get("params") or {}
    name = params.get("name")
    args = params.get("arguments") or {}
    if name == "bundlebound_assess":
        status, body = api_request(
            base_url, token, "POST", "/api/v1/assessments",
            {"document": {"name": args.get("document_name", "report.md"),
                           "content": args.get("document", "")},
             "evidence": args.get("evidence") or []})
    elif name == "bundlebound_get_assessment":
        status, body = api_request(
            base_url, token, "GET",
            f"/api/v1/assessments/{args.get('id', '')}")
    elif name == "bundlebound_reverify_assessment":
        doc = {"name": args.get("document_name", "report.md"),
               "content": args.get("document", "")}
        status, body = api_request(
            base_url, token, "POST",
            f"/api/v1/assessments/{args.get('id', '')}/reverify",
            {"document": doc})
    else:
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "content": [{"type": "text",
                          "text": json.dumps({"error": "unknown tool",
                                               "tool": name})}],
            "isError": True,
        }}
    is_error = status < 200 or status >= 300
    return {"jsonrpc": "2.0", "id": msg_id, "result": {
        "content": [{"type": "text",
                      "text": json.dumps(body, indent=2)}],
        "isError": is_error,
        "_meta": {"http_status": status},
    }}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--api-url",
                    default=os.environ.get("BUNDLEBOUND_API_URL",
                                            "http://127.0.0.1:8000"))
    ap.add_argument("--token",
                    default=os.environ.get("BUNDLEBOUND_API_TOKEN", ""))
    args = ap.parse_args(argv)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Parse error"}}
        else:
            response = handle_message(message, base_url=args.api_url,
                                       token=args.token)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
