"""SciFact adapter (CC BY 4.0 claims / ODC-By 1.0 corpus / Apache-2.0 code).

Official `dev` split (300 claims) only.  Evidence sentences come from the
published evidence annotations, so no train/test leakage is introduced.
"""
from __future__ import annotations

import json
import tarfile
from pathlib import Path
from typing import Any

from .base import CACHE, case, fetch, write_cases

DATA_URL = "https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz"


def load(data_dir: Path | None = None) -> list[dict[str, Any]]:
    if data_dir is None:
        archive = fetch(DATA_URL, CACHE / "scifact" / "data.tar.gz")
        data_dir = CACHE / "scifact" / "data"
        if not (data_dir / "claims_dev.jsonl").exists():
            with tarfile.open(archive) as tf:
                tf.extractall(CACHE / "scifact")
    corpus = {}
    for line in (data_dir / "corpus.jsonl").read_text().splitlines():
        row = json.loads(line)
        corpus[str(row["doc_id"])] = row["abstract"]
    cases = []
    for line in (data_dir / "claims_dev.jsonl").read_text().splitlines():
        row = json.loads(line)
        evidence_map = row.get("evidence") or {}
        text = row["claim"]
        sources, evidence_text = [], []
        for doc_id, entries in evidence_map.items():
            abstract = corpus.get(str(doc_id), [])
            for ent in entries:
                for idx in ent.get("sentences", []):
                    if 0 <= idx < len(abstract):
                        evidence_text.append(abstract[idx])
            evidence_sentences = []
            for ent in entries:
                for idx in ent.get("sentences", []):
                    if 0 <= idx < len(abstract):
                        evidence_sentences.append(abstract[idx])
            sources.append({"id": f"doc{doc_id}",
                            "text": " ".join(evidence_sentences or abstract[:8])})
        if not sources:
            for doc_id in row.get("cited_doc_ids", [])[:2]:
                sources.append({"id": f"doc{doc_id}",
                                "text": " ".join(corpus.get(str(doc_id), []))})
        support = any(e.get("label") == "SUPPORT" for es in evidence_map.values() for e in es)
        contradict = any(e.get("label") == "CONTRADICT" for es in evidence_map.values() for e in es)
        expected = "valid" if support and not contradict else "invalid"
        label = "support" if expected == "valid" else ("contradict" if contradict else "noinfo")
        cases.append(case(
            f"scifact_dev_{row['id']}", f"scifact_{label}", text, sources,
            [{"match": text[:120], "expected": expected, "category": label}]))
    return cases


def prepare(out: Path | None = None, data_dir: Path | None = None,
            limit: int | None = None) -> Path:
    cases = load(data_dir)
    if limit:
        cases = cases[:limit]
    return write_cases(out or CACHE / "scifact_dev.json", cases)
