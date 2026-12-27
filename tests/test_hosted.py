"""Tests for the free hosted assessment, paid hosted API and MCP adapter
(AX-218 / bundlebound #26 and #22)."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from bundlebound.entitlements import EntitlementStore
from bundlebound.hosted import (create_server, delete_job, get_job,
                                 set_entitlements)
from bundlebound.mcp import handle_message


def _request(method: str, url: str, *, token: str | None = None,
             payload: dict | None = None,
             body: bytes | None = None,
             headers: dict | None = None):
    hdrs = dict(headers or {})
    data = body
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(raw) if "json" in ctype and raw else raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        ctype = exc.headers.get("Content-Type", "")
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = raw
        return exc.code, parsed


def _multipart(fields: dict[str, str],
                files: list[tuple[str, str, bytes]],
                file_fields: dict[str, str] | None = None) -> tuple[bytes, str]:
    boundary = "----bundleboundtestboundary"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        chunks.append(value.encode() + b"\r\n")
    for field_name, filename, data in files:
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode())
        chunks.append(data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class HostedTestCase(unittest.TestCase):
    def setUp(self):
        self.server = create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"
        self.ent_store = EntitlementStore()
        set_entitlements(self.ent_store)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        set_entitlements(EntitlementStore())


class FreeHostedTests(HostedTestCase):
    def test_home_health_example_and_delete(self):
        status, body = _request("GET", self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Check every number, date and quote", body)
        self.assertIn(b"What Bundlebound catches", body)
        self.assertIn(b"Needs attention", body)
        self.assertIn(b"Supported", body)
        # Public copy must not expose internal governance jargon or the
        # monitoring health endpoint in navigation.
        for forbidden in (b"value-gate", b"value gate", b"SciFact",
                           b"paid hosted", b"on sale"):
            self.assertNotIn(forbidden, body)
        self.assertNotIn(b'href="/health"', body)
        status, body = _request("GET", self.base + "/health")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": True, "service": "bundlebound-hosted",
                                 "paid_ctas": False})
        status, page = _request("GET", self.base + "/example")
        self.assertEqual(status, 200)
        self.assertIn(b"Assessment result", page)
        self.assertIn(b"contradicted", page)
        self.assertIn(b"Delete this assessment", page)

    def test_upload_document_and_evidence_folder(self):
        body, ctype = _multipart(
            {"document_text": "The committee approved the proposal.\n\n"
                               "The pilot reduced manual handling time.\n"},
            [("evidence", "minutes.md",
              b"The committee approved the proposal.\n\n"
              b"The pilot reduced manual handling time across all teams.\n")])
        status, page = _request(
            "POST", self.base + "/assess", body=body,
            headers={"Content-Type": ctype})
        self.assertEqual(status, 200)
        self.assertIn(b"Assessment result", page)
        self.assertIn(b"Local evidence wording match", page)
        self.assertIn(b"minutes.md", page)
        self.assertIn(b"Supported", page)
        for forbidden in (b"value-gate", b"SciFact", b"no paid hosted"):
            self.assertNotIn(forbidden, page)

    def test_quote_mismatch_uses_closest_source_caption(self):
        body, ctype = _multipart(
            {"document_text": "> manual review caught almost every exception before export\n"},
            [("evidence", "notes.md",
              b'The team said "manual review caught every exception before export".\n')])
        status, page = _request(
            "POST", self.base + "/assess", body=body,
            headers={"Content-Type": ctype})
        self.assertEqual(status, 200)
        self.assertIn(b"Needs attention", page)
        self.assertIn(b"Closest source passage", page)
        self.assertNotIn(b">Supports this claim</span>", page)

    def test_number_unsupported_remediation_has_no_cli_flag(self):
        body, ctype = _multipart(
            {"document_text": "The number of widgets was 9,999.\n"},
            [("evidence", "source.md",
              b"Revenue was A$4,200 in the trial.\n")])
        status, page = _request(
            "POST", self.base + "/assess", body=body,
            headers={"Content-Type": ctype})
        self.assertEqual(status, 200)
        self.assertNotIn(b"--derive", page)
        self.assertIn(b"include the calculation and its inputs", page)

    def test_validation_and_deletion(self):
        body, ctype = _multipart(
            {"document_text": "Revenue was A$4,200."},
            [])
        status, page = _request(
            "POST", self.base + "/assess", body=body,
            headers={"Content-Type": ctype})
        self.assertEqual(status, 400)
        self.assertIn(b"Add at least one evidence file", page)
        body, ctype = _multipart(
            {"document_text": "Revenue was A$4,200."},
            [("evidence", "bad.exe", b"binary")])
        status, page = _request(
            "POST", self.base + "/assess", body=body,
            headers={"Content-Type": ctype})
        self.assertEqual(status, 400)
        self.assertIn(b"unsupported type", page)
        # Create a job via /example, capture job id, delete it.
        req = urllib.request.Request(self.base + "/example")
        with urllib.request.urlopen(req, timeout=20) as resp:
            final_url = resp.geturl()
        job_id = final_url.rsplit("/", 1)[-1]
        self.assertIsNotNone(get_job(job_id))
        status, page = _request(
            "POST", self.base + f"/delete/{job_id}", body=b"",
            headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200)
        self.assertIn(b"deleted", page)
        self.assertIsNone(get_job(job_id))
        status, _ = _request("GET", self.base + f"/result/{job_id}")
        self.assertEqual(status, 404)


class PaidApiTests(HostedTestCase):
    def setUp(self):
        super().setUp()
        self.token_a = "token-a"
        self.token_b = "token-b"
        self.ent_store.add(self.token_a, tenant="tenant-a",
                            expires_at="2099-01-01T00:00:00+00:00",
                            monthly_limit=100, rate_limit_per_minute=100)
        self.ent_store.add(self.token_b, tenant="tenant-b",
                            expires_at="2099-01-01T00:00:00+00:00",
                            monthly_limit=100, rate_limit_per_minute=100)

    def payload(self, doc="The committee approved the proposal."):
        return {
            "document": {"name": "report.md", "content": doc},
            "evidence": [{"name": "minutes.md",
                           "content": "The committee approved the proposal."}],
        }

    def test_entitlement_errors(self):
        payload = self.payload()
        status, body = _request(
            "POST", self.base + "/api/v1/assessments", payload=payload)
        self.assertEqual(status, 401)
        self.assertEqual(body["code"], "invalid_token")
        status, body = _request(
            "POST", self.base + "/api/v1/assessments",
            token="not-a-token", payload=payload)
        self.assertEqual(status, 401)
        expired = "expired-token"
        self.ent_store.add(expired, tenant="old",
                            expires_at="2020-01-01T00:00:00+00:00")
        status, body = _request(
            "POST", self.base + "/api/v1/assessments",
            token=expired, payload=payload)
        self.assertEqual(status, 402)
        self.assertEqual(body["code"], "entitlement_expired")
        revoked = "revoked-token"
        self.ent_store.add(revoked, tenant="revoked",
                            expires_at="2099-01-01T00:00:00+00:00")
        self.ent_store.revoke(revoked)
        status, body = _request(
            "POST", self.base + "/api/v1/assessments",
            token=revoked, payload=payload)
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "entitlement_revoked")

    def test_tenant_isolation_and_reverification(self):
        status, created = _request(
            "POST", self.base + "/api/v1/assessments",
            token=self.token_a, payload=self.payload(
                "Revenue was US$4,200 in the trial."))
        self.assertEqual(status, 201, created)
        job_id = created["id"]
        self.assertEqual(created["report"]["schema_version"], "2.0")
        self.assertEqual(created["revision"], 1)
        # Tenant B cannot read or delete tenant A's assessment.
        status, _ = _request(
            "GET", self.base + f"/api/v1/assessments/{job_id}",
            token=self.token_b)
        self.assertEqual(status, 404)
        status, _ = _request(
            "DELETE", self.base + f"/api/v1/assessments/{job_id}",
            token=self.token_b)
        self.assertEqual(status, 404)
        status, got = _request(
            "GET", self.base + f"/api/v1/assessments/{job_id}",
            token=self.token_a)
        self.assertEqual(status, 200)
        self.assertEqual(got["id"], job_id)
        # Reverify with corrected document against the same stored evidence.
        status, revised = _request(
            "POST", self.base + f"/api/v1/assessments/{job_id}/reverify",
            token=self.token_a,
            payload={"document": {"name": "report.md",
                                   "content": "The committee approved the proposal."}})
        self.assertEqual(status, 200, revised)
        self.assertEqual(revised["revision"], 2)
        outcomes = [a["outcome"] for a in
                     revised["report"]["assessments"]
                     if a["claim"]["kind"] != "link"]
        self.assertIn("supported", outcomes)
        # Tenant A can delete its own assessment.
        status, _ = _request(
            "DELETE", self.base + f"/api/v1/assessments/{job_id}",
            token=self.token_a)
        self.assertEqual(status, 204)
        status, _ = _request(
            "GET", self.base + f"/api/v1/assessments/{job_id}",
            token=self.token_a)
        self.assertEqual(status, 404)

    def test_quota_and_rate_limit(self):
        quota_token = "quota-token"
        self.ent_store.add(quota_token, tenant="quota",
                            expires_at="2099-01-01T00:00:00+00:00",
                            monthly_limit=1, rate_limit_per_minute=100)
        status, _ = _request("POST", self.base + "/api/v1/assessments",
                              token=quota_token, payload=self.payload())
        self.assertEqual(status, 201)
        status, body = _request("POST", self.base + "/api/v1/assessments",
                                 token=quota_token, payload=self.payload())
        self.assertEqual(status, 402)
        self.assertEqual(body["code"], "quota_exceeded")
        rate_token = "rate-token"
        self.ent_store.add(rate_token, tenant="rate",
                            expires_at="2099-01-01T00:00:00+00:00",
                            monthly_limit=100, rate_limit_per_minute=1)
        status, _ = _request("POST", self.base + "/api/v1/assessments",
                              token=rate_token, payload=self.payload())
        self.assertEqual(status, 201)
        status, body = _request("POST", self.base + "/api/v1/assessments",
                                 token=rate_token, payload=self.payload())
        self.assertEqual(status, 429)
        self.assertEqual(body["code"], "rate_limited")

    def test_mcp_adapter_uses_hosted_api_same_engine(self):
        init = handle_message({"jsonrpc": "2.0", "id": 1,
                                "method": "initialize", "params": {}},
                               base_url=self.base, token=self.token_a)
        self.assertEqual(init["result"]["serverInfo"]["name"],
                         "bundlebound-hosted-mcp")
        listed = handle_message({"jsonrpc": "2.0", "id": 2,
                                  "method": "tools/list"},
                                 base_url=self.base, token=self.token_a)
        names = [t["name"] for t in listed["result"]["tools"]]
        self.assertIn("bundlebound_assess", names)
        self.assertIn("bundlebound_reverify_assessment", names)
        called = handle_message({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "bundlebound_assess", "arguments": {
                "document_name": "report.md",
                "document": "The committee approved the proposal.",
                "evidence": [{"name": "minutes.md",
                               "content": "The committee approved the proposal."}]}},
        }, base_url=self.base, token=self.token_a)
        self.assertFalse(called["result"]["isError"])
        assessed = json.loads(called["result"]["content"][0]["text"])
        self.assertEqual(assessed["report"]["schema_version"], "2.0")
        # Invalid token is a structured error, not a local bypass.
        bad = handle_message({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "bundlebound_assess", "arguments": {
                "document_name": "report.md",
                "document": "The committee approved the proposal.",
                "evidence": [{"name": "minutes.md",
                               "content": "The committee approved the proposal."}]}},
        }, base_url=self.base, token="invalid")
        self.assertTrue(bad["result"]["isError"])
        self.assertEqual(bad["result"]["_meta"]["http_status"], 401)


    def test_mcp_stdio_process_smoke(self):
        root = Path(__file__).resolve().parent.parent
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "bundlebound_assess", "arguments": {
                 "document_name": "report.md",
                 "document": "The committee approved the proposal.",
                 "evidence": [{"name": "minutes.md",
                                "content": "The committee approved the proposal."}]}}},
        ]
        proc = subprocess.run(
            [sys.executable, "-m", "bundlebound.mcp",
             "--api-url", self.base, "--token", self.token_a],
            input="\n".join(json.dumps(x) for x in lines) + "\n",
            cwd=root, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = [json.loads(line) for line in proc.stdout.splitlines()
                     if line.strip()]
        self.assertEqual([r["id"] for r in responses], [1, 2, 3])
        self.assertFalse(responses[2]["result"]["isError"])
        self.assertNotIn(self.token_a, proc.stdout)
        self.assertNotIn(self.token_a, proc.stderr)


if __name__ == "__main__":
    unittest.main()
