"""FinQA adapter (MIT; derived from CDLA-Permissive FinTabNet).

Converts public `dev` questions into derived-calculation claims with an
explicit `bb:derive` annotation produced from the gold program, so the engine
verifies the calculation against the gold evidence rather than guessing it.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from .base import CACHE, case, fetch, write_cases

DEV_URL = "https://raw.githubusercontent.com/czyssrs/FinQA/main/dataset/dev.json"


def _program_value(program: str, row: dict[str, Any]) -> Decimal | None:
    """Evaluate the small FinQA program language with Decimal arithmetic."""
    def numeric(token: str) -> Decimal | None:
        token = token.strip().strip("'\"")
        if token.startswith("#"):
            idx = int(token[1:])
            return results[idx] if idx < len(results) else None
        token = token.replace("$", "").replace(",", "").replace("%", "").strip()
        try:
            return Decimal(token)
        except Exception:
            return None

    results: list[Decimal] = []
    for m in re.finditer(r"(\w+)\(([^()]*)\)", program):
        op, args = m.group(1).lower(), [a.strip() for a in m.group(2).split(",") if a.strip()]
        vals = [numeric(a) for a in args]
        try:
            if op == "add":
                v = vals[0] + vals[1]
            elif op == "subtract":
                v = vals[0] - vals[1]
            elif op == "multiply":
                v = vals[0] * vals[1]
            elif op == "divide":
                v = vals[0] / vals[1]
            elif op == "exp":
                v = vals[0] ** vals[1]
            else:
                continue
        except (TypeError, IndexError, ZeroDivisionError, ArithmeticError):
            continue
        results.append(v)
    return results[-1] if results else None


def load(limit: int | None = None) -> list[dict[str, Any]]:
    path = fetch(DEV_URL, CACHE / "finqa" / "dev.json")
    rows = json.loads(path.read_text())
    cases = []
    for i, row in enumerate(rows):
        if limit and i >= limit:
            break
        qa = row.get("qa", {})
        program = qa.get("program_re") or qa.get("program") or ""
        answer = qa.get("exe_ans")
        if answer is None or not program:
            continue
        value = _program_value(program, row)
        if value is None:
            continue
        evidence = list(qa.get("gold_inds", {}).values())
        evidence += row.get("pre_text", []) + row.get("post_text", [])
        text = " ".join(str(x) for x in evidence)[:12000]
        ans = str(value.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)).rstrip("0").rstrip(".")
        expr = str(value.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP))
        document = (f"The calculated result is {ans} "
                    f"<!-- bb:derive {expr} -->.")
        cases.append(case(
            f"finqa_dev_{i}", "finqa_derived", document,
            [{"id": "report", "text": text}],
            [{"match": f"The calculated result is {ans}", "expected": "valid",
              "category": "derived_program"}]))
    return cases


def prepare(out: Path | None = None, limit: int = 100) -> Path:
    return write_cases(out or CACHE / "finqa_dev.json", load(limit))
