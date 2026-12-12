"""RAGTruth adapter (MIT; upstream corpora may impose separate terms).

Converts `test`, quality=good responses.  Hallucinated character spans are
mapped to the sentence containing them; an equal number of non-hallucinated
sentences are sampled as valid labels.  This is an approximate response-level
mapping and is reported as such.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .base import CACHE, case, fetch, write_cases

RESPONSE_URL = "https://raw.githubusercontent.com/ParticleMedia/RAGTruth/main/dataset/response.jsonl"
SOURCE_URL = "https://raw.githubusercontent.com/ParticleMedia/RAGTruth/main/dataset/source_info.jsonl"


def load(limit: int | None = None) -> list[dict[str, Any]]:
    rp = fetch(RESPONSE_URL, CACHE / "ragtruth" / "response.jsonl")
    sp = fetch(SOURCE_URL, CACHE / "ragtruth" / "source_info.jsonl")
    sources = {}
    for line in sp.read_text().splitlines():
        row = json.loads(line)
        info = row.get("source_info")
        text = info if isinstance(info, str) else json.dumps(info)
        sources[row["source_id"]] = (row.get("source") or "") + "\n" + (text or "")
    cases = []
    n = 0
    for line in rp.read_text().splitlines():
        row = json.loads(line)
        if row.get("split") != "test" or row.get("quality") != "good":
            continue
        response = row.get("response", "")
        if not response:
            continue
        bad_spans = [lbl for lbl in row.get("labels", [])
                     if lbl.get("label_type") and "true" not in str(lbl.get("implicit_true"))]
        if not bad_spans:
            continue
        sentences = [(s.strip(), off) for s, off in _sentences(response)]
        labels = []
        for lbl in bad_spans[:3]:
            match = next((s for s, off in sentences
                          if off <= lbl.get("start", -1) < off + len(s)), None)
            if match:
                labels.append({"match": match[:120], "expected": "invalid",
                               "category": lbl.get("label_type", "hallucination")})
        good = [s for s, off in sentences
                if not any(a <= off < b for a, b in ((l.get("start", -1), l.get("end", -1))
                                                     for l in bad_spans))]
        for s in good[:len(labels)]:
            labels.append({"match": s[:120], "expected": "valid", "category": "faithful"})
        if labels:
            cases.append(case(
                f"ragtruth_{row['id']}", "ragtruth_hallucination",
                response, [{"id": "source", "text": sources.get(row["source_id"], "")[:12000]}],
                labels))
            n += 1
            if limit and n >= limit:
                break
    return cases


def _sentences(text: str):
    import re
    out, pos = [], 0
    for m in re.finditer(r"[^.!?\n]+[.!?]*\s*", text):
        seg = m.group(0).strip()
        if seg:
            out.append((seg, m.start()))
        pos = m.end()
    return out


def prepare(out: Path | None = None, limit: int = 100) -> Path:
    return write_cases(out or CACHE / "ragtruth_test.json", load(limit))
