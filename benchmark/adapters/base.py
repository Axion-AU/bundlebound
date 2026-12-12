"""Dataset adapters.

Each adapter converts a *pinned, publicly licensed* dataset into the same
labelled case format used by the adversarial harness.  Data is never
redistributed by Bundlebound: adapters download on demand and cache locally.
Official splits are preserved; no train data is used for reported evaluation.
"""
from __future__ import annotations

import hashlib
import json
import tarfile
import urllib.request
from pathlib import Path
from typing import Any, Iterable

CACHE = Path(__file__).resolve().parents[1] / "data_cache"


def fetch(url: str, dest: Path, sha256: str | None = None, timeout: int = 120) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        return dest
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        data = resp.read()
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"checksum mismatch for {url} (dataset version changed)")
    dest.write_bytes(data)
    return dest


def write_cases(path: Path, cases: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "cases": cases}, indent=1) + "\n")
    return path


def case(cid: str, category: str, document: str, sources: list[dict[str, str]],
         labels: list[dict[str, str]]) -> dict[str, Any]:
    return {"id": cid, "category": category, "title": cid,
            "document": document, "sources": sources, "labels": labels}
