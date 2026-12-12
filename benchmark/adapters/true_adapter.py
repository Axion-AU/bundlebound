"""TRUE adapter (code Apache-2.0; source datasets keep their own licences).

Expects locally generated standardised CSVs from google-research/true
(`grounding`, `generated_text`, `label`).  No data is redistributed.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .base import case, write_cases


def load(csv_path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    cases = []
    with csv_path.open(newline="", encoding="utf-8") as fh:
        for i, row in enumerate(csv.DictReader(fh)):
            if limit and i >= limit:
                break
            grounding = (row.get("grounding") or "").strip()
            claim = (row.get("generated_text") or "").strip()
            if not grounding or not claim:
                continue
            expected = "valid" if str(row.get("label", "0")).strip() in ("1", "1.0") else "invalid"
            cases.append(case(
                f"true_{csv_path.stem}_{i}", f"true_{csv_path.stem}",
                claim, [{"id": "grounding", "text": grounding}],
                [{"match": claim[:120], "expected": expected,
                  "category": "entailed" if expected == "valid" else "inconsistent"}]))
    return cases


def prepare(csv_path: Path, out: Path | None = None,
            limit: int | None = None) -> Path:
    return write_cases(out or Path(str(csv_path) + ".cases.json"), load(csv_path, limit))
