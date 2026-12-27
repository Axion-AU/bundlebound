"""Server-side entitlements for hosted API/MCP access.

The local MIT library, CLI and GitHub Action remain free and offline.  This
module only gates the hosted API surface (bundlebound #22).  Tokens are read
from configuration/environment and never logged; no document text is stored
here.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class Entitlement:
    token: str
    tenant: str
    plan: str = "paid"
    expires_at: datetime | None = None
    monthly_limit: int = 1000
    rate_limit_per_minute: int = 20
    revoked: bool = False
    window_started: float = field(default_factory=time.time)
    window_requests: int = 0
    month_key: str = ""
    month_requests: int = 0


def _parse_time(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class EntitlementStore:
    """In-memory entitlement registry with quota and rate-limit checks."""

    def __init__(self) -> None:
        self._by_token: dict[str, Entitlement] = {}

    def add(self, token: str, *, tenant: str | None = None,
            plan: str = "paid", expires_at: Any = None,
            monthly_limit: int = 1000,
            rate_limit_per_minute: int = 20) -> Entitlement:
        if not token:
            raise ValueError("token is required")
        ent = Entitlement(
            token=token,
            tenant=tenant or f"tenant-{len(self._by_token) + 1}",
            plan=plan,
            expires_at=_parse_time(expires_at),
            monthly_limit=int(monthly_limit),
            rate_limit_per_minute=int(rate_limit_per_minute))
        self._by_token[token] = ent
        return ent

    def revoke(self, token: str) -> bool:
        ent = self._by_token.get(token)
        if ent is None:
            return False
        ent.revoked = True
        return True

    def authorize(self, token: str | None,
                  now: float | None = None) -> tuple[bool, str, Entitlement | None]:
        current = time.time() if now is None else now
        if not token:
            return False, "invalid_token", None
        ent = self._by_token.get(token)
        if ent is None:
            return False, "invalid_token", None
        if ent.revoked:
            return False, "entitlement_revoked", ent
        if ent.expires_at is not None:
            now_dt = datetime.fromtimestamp(current, tz=timezone.utc)
            if now_dt > ent.expires_at:
                return False, "entitlement_expired", ent
        month_key = datetime.fromtimestamp(
            current, tz=timezone.utc).strftime("%Y-%m")
        if ent.month_key != month_key:
            ent.month_key = month_key
            ent.month_requests = 0
        if ent.month_requests >= ent.monthly_limit:
            return False, "quota_exceeded", ent
        if current - ent.window_started >= 60:
            ent.window_started = current
            ent.window_requests = 0
        if ent.window_requests >= ent.rate_limit_per_minute:
            return False, "rate_limited", ent
        return True, "ok", ent

    def record_request(self, ent: Entitlement,
                        now: float | None = None) -> None:
        current = time.time() if now is None else now
        ent.window_requests += 1
        ent.month_requests += 1

    @classmethod
    def from_env(cls, env_name: str = "BUNDLEBOUND_API_TOKENS") -> "EntitlementStore":
        store = cls()
        raw = os.environ.get(env_name, "").strip()
        if not raw:
            return store
        try:
            entries = json.loads(raw)
        except json.JSONDecodeError:
            return store
        if not isinstance(entries, list):
            return store
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("token"):
                continue
            store.add(
                str(entry["token"]),
                tenant=entry.get("tenant"),
                plan=str(entry.get("plan", "paid")),
                expires_at=entry.get("expires_at"),
                monthly_limit=int(entry.get("monthly_limit", 1000)),
                rate_limit_per_minute=int(entry.get("rate_limit_per_minute", 20)))
        return store
