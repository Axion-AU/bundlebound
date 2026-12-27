"""Narrow deterministic evidence-check evaluation (value gate v2).

Generates mechanically seeded errors and matched correct controls from real
open documents (fetched with pinned SHA-256) plus Bundlebound's own MIT docs
and examples.  Labels come from the deterministic mutation programme, not from
a model or from the provider author's expectations.

Checks covered: number/currency, date, quote, attribution, table, link.

Usage:
    python3 -m benchmark.narrow_eval \
        --prereg benchmark/preregistration_v2.json \
        --out benchmark/results/narrow_eval.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import bundlebound as bb
from benchmark.adapters.base import CACHE
from benchmark.evaluate import OUTCOME_TO_VERDICT, check_thresholds, git_commit
from bundlebound.documents import parse_document_text
from bundlebound.models import Severity
from bundlebound.semantic import non_date_quantities, _decisive
from bundlebound.util import normalise_text, parse_dates, sentence_split

REPO_ROOT = Path(__file__).resolve().parents[1]
CORPUS_DIR = CACHE / "narrow"
EXTERNAL_DOCS = [
    ("rfc2616.txt", "https://www.rfc-editor.org/rfc/rfc2616.txt",
     "10211d2885196b97b1c78e1672f3f68ae97c294596ef2b7fd890cbd30a3427bf"),
    ("cpython-README.rst",
     "https://raw.githubusercontent.com/python/cpython/v3.13.0/README.rst",
     "e3f3e53c7690325f86128cdaefca540d1991db6eb77266e05063ac1688fc92a7"),
    ("requests-README.md",
     "https://raw.githubusercontent.com/psf/requests/v2.32.3/README.md",
     "4f7bfa1b3f7c87268767235307d0bcae78997a96ca00a3b31062e5b9a295ed7c"),
]
REPO_DOCS = [
    "README.md", "docs/API.md", "docs/RECONCILIATION.md", "docs/PRODUCT_ACCEPTANCE.md",
    "examples/dogfood/sources/pilot-notes.md",
    "examples/grant-budget/sources/award-letter.md",
    "examples/incident-postmortem/sources/incident-timeline.md",
    "tests/fixtures/source.md", "tests/fixtures/verifiable.md",
]
LIMITS = {"number_currency": 10, "date": 5, "quote": 6,
          "attribution": 2, "table": 2, "link": 4}


def ensure_corpus() -> dict[str, str]:
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    docs: dict[str, str] = {}
    for name, url, expected in EXTERNAL_DOCS:
        path = CORPUS_DIR / name
        if not path.exists():
            import urllib.request
            with urllib.request.urlopen(url, timeout=120) as resp:
                data = resp.read()
            path.write_bytes(data)
        data = path.read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected:
            raise ValueError(
                f"corpus hash mismatch for {name}: {actual} != {expected}")
        docs[name] = data.decode("utf-8", "replace")
    for rel in REPO_DOCS:
        path = REPO_ROOT / rel
        if path.exists():
            docs[rel] = path.read_text(encoding="utf-8", errors="replace")
    return docs


def _clean_sentence(s: str) -> bool:
    s = s.strip()
    if not (45 <= len(s) <= 220):
        return False
    if any(x in s for x in ("`", "|", "```", "http://", "https://", "\n")):
        return False
    if re.search(r"\[\d+\]", s) or re.search(r"\s{3,}", s):
        return False
    if sum(ch.isupper() for ch in s) / max(1, len(s)) > 0.55:
        return False
    if any(x in s for x in ("Request for Comments", "Category:", "[Page",
                             "Network Working Group", "ISSN")):
        return False
    if s.startswith("#") or s.rstrip().endswith(":"):
        return False
    return True


def _doc_sentences(name: str, text: str) -> list[str]:
    fmt = "markdown" if name.endswith((".md", ".rst")) else "text"
    doc = parse_document_text(text, name, fmt)
    out: list[str] = []
    for block in doc.blocks:
        if block.kind not in ("paragraph", "list"):
            continue
        for sentence, _a, _b in sentence_split(block.text):
            sentence = sentence.strip()
            if sentence:
                out.append(sentence)
    return out


def _mutate_number(raw: str) -> str | None:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", raw)
    if not m:
        return None
    num_text = m.group(0)
    try:
        value = Decimal(num_text.replace(",", ""))
    except InvalidOperation:
        return None
    new_value = value + Decimal(1)
    if "." in num_text:
        places = len(num_text.split(".")[1])
        new_num = f"{new_value:.{places}f}"
    elif "," in num_text:
        new_num = f"{int(new_value):,}"
    else:
        new_num = str(int(new_value))
    return raw.replace(num_text, new_num, 1)


def _mutate_year(raw: str) -> str | None:
    m = re.search(r"\b(19|20)\d{2}\b", raw)
    if not m:
        return None
    year = int(m.group(0))
    return raw.replace(m.group(0), str(year + 1), 1)


def _mutate_quote(sentence: str) -> str | None:
    words = list(re.finditer(r"[A-Za-z][A-Za-z'-]*", sentence))
    for m in sorted(words, key=lambda x: -len(x.group(0))):
        word = m.group(0)
        if len(word) >= 4 and word.lower() not in {
                "with", "that", "this", "from", "have", "been", "will",
                "their", "there", "which", "would", "about", "into", "than"}:
            replacement = "Never" if word[0].isupper() else "never"
            return sentence[:m.start()] + replacement + sentence[m.end():]
    return None


def build_cases(docs: dict[str, str]) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    used_sentences: set[str] = set()
    counters = {k: 0 for k in LIMITS}
    repo_docs = [(p, docs[p]) for p in REPO_DOCS if p in docs]
    external_docs = [(n, docs[n]) for n, _, _ in EXTERNAL_DOCS if n in docs]

    def add_pair(check: str, sentence: str, source_id: str,
                 mutated: str, mutation: str, *, match: str | None = None,
                 mutated_match: str | None = None,
                 document: str | None = None,
                 mutated_document: str | None = None) -> None:
        idx = counters[check] + 1
        counters[check] = idx
        control_match = match or sentence
        seed_match = mutated_match or mutated
        cases.append({
            "id": f"{check}_{idx:02d}_control", "check": check,
            "expected_error": False, "match": control_match,
            "document": document if document is not None else sentence + "\n",
            "source_id": source_id, "mutation": None,
        })
        cases.append({
            "id": f"{check}_{idx:02d}_seeded", "check": check,
            "expected_error": True, "match": seed_match,
            "document": (mutated_document if mutated_document is not None
                          else mutated + "\n"),
            "source_id": source_id, "mutation": mutation,
        })

    # 1/3. number/currency and quote from external + repo docs.
    for source_id, text in external_docs + repo_docs:
        for sentence in _doc_sentences(source_id, text):
            key = normalise_text(sentence)
            if not _clean_sentence(sentence) or key in used_sentences:
                continue
            if counters["number_currency"] < LIMITS["number_currency"]:
                dates = parse_dates(sentence, 0)
                quantities = [q for q in non_date_quantities(sentence)
                               if (_decisive(q) or q.currency or q.percent)
                               and re.search(r"\d", q.raw)]
                lower = sentence.lower()
                reference_like = any(
                    word in lower for word in (
                        "section ", "appendix ", "chapter ", "clause ",
                        "page ", "figure ", "table "))
                if (quantities and not dates and not reference_like
                        and '"' not in sentence):
                    q = quantities[0]
                    new_raw = _mutate_number(q.raw)
                    if new_raw and q.raw in sentence:
                        mutated = sentence.replace(q.raw, new_raw, 1)
                        add_pair("number_currency", sentence, source_id,
                                 mutated, f"{q.raw} -> {new_raw}")
                        used_sentences.add(key)
                        continue
            if (counters["date"] < LIMITS["date"]
                    and source_id in {p for p, _ in repo_docs}):
                dates = [t for t in parse_dates(sentence, 0)
                         if t.granularity in ("day", "month", "period")
                         and re.search(r"\b(19|20)\d{2}\b", t.raw)]
                if len(dates) == 1:
                    t = dates[0]
                    new_raw = _mutate_year(t.raw)
                    if new_raw and t.raw in sentence:
                        mutated = sentence.replace(t.raw, new_raw, 1)
                        add_pair("date", sentence, source_id, mutated,
                                 f"{t.raw} -> {new_raw}")
                        used_sentences.add(key)
                        continue
            if counters["quote"] < LIMITS["quote"] and 50 <= len(sentence) <= 170:
                mutated = _mutate_quote(sentence)
                if mutated:
                    add_pair(
                        "quote", sentence, source_id, mutated,
                        "one word replaced in the attributed quotation",
                        document="> " + sentence + "\n",
                        mutated_document="> " + mutated + "\n")
                    used_sentences.add(key)
            if (counters["number_currency"] >= LIMITS["number_currency"]
                    and counters["date"] >= LIMITS["date"]
                    and counters["quote"] >= LIMITS["quote"]):
                break
        if (counters["number_currency"] >= LIMITS["number_currency"]
                and counters["date"] >= LIMITS["date"]
                and counters["quote"] >= LIMITS["quote"]):
            break

    # 2. attribution from real example docs.
    source_id = "examples/dogfood/sources/pilot-notes.md"
    if source_id in docs:
        attribution = [
            ("Revenue was A$4,200 in the Northern trial.",
             "Revenue was A$4,200 in the Southern trial."),
            ("The Board recorded 8,600 applications in the trial.",
             "The committee recorded 8,600 applications in the trial."),
        ]
        for control, seeded in attribution:
            if counters["attribution"] < LIMITS["attribution"]:
                add_pair("attribution", control, source_id, seeded,
                         "entity/role swapped")

    # 4. table from a real example table.
    table_source = "examples/dogfood/sources/pilot-notes.md"
    if table_source in docs:
        table_rows = [
            ("Converted", "1250", "1500"),
            ("Total", "1250", "1500"),
        ]
        for label, value, wrong in table_rows:
            if counters["table"] < LIMITS["table"]:
                header = "| Measure | Statements |\n|---|---|\n"
                add_pair(
                    "table", f"{label} | Statements: {value}", table_source,
                    f"{label} | Statements: {wrong}",
                    f"table cell {value} -> {wrong}",
                    match=f"{label} | Statements: {value}",
                    mutated_match=f"{label} | Statements: {wrong}",
                    document=header + f"| {label} | {value} |\n",
                    mutated_document=header + f"| {label} | {wrong} |\n")

    # 5. links from real repo files.
    link_source = "README.md"
    if link_source in docs:
        links = [
            ("API docs", "docs/API.md"),
            ("evaluation", "docs/EVALUATION.md"),
            ("acceptance", "docs/PRODUCT_ACCEPTANCE.md"),
            ("reconciliation", "docs/RECONCILIATION.md"),
        ]
        for label, target in links:
            if counters["link"] < LIMITS["link"]:
                doc = f"[{label}]({target})\n"
                bad = f"[{label}](docs/MISSING-{Path(target).name})\n"
                add_pair("link", f"link: {label} -> {target}", link_source,
                         f"link: {label} -> docs/MISSING-{Path(target).name}",
                         f"link target {target} -> missing file",
                         match=f"link: {label} -> {target}",
                         mutated_match=f"link: {label} -> docs/MISSING-{Path(target).name}",
                         document=doc, mutated_document=bad)
    return cases


def _run_case(case: dict[str, Any], docs: dict[str, str], engine: str,
               stores: dict[str, Any]) -> dict[str, Any]:
    source_id = case["source_id"]
    if source_id not in stores:
        store = bb.create_store()
        store.add(id=source_id, text=docs[source_id], fmt="text")
        stores[source_id] = store
    store = stores[source_id]
    doc = parse_document_text(case["document"], "report.md", "markdown")
    if engine == "deterministic_only":
        report = bb.verify_document(
            doc, store, config={"semantic": {"adopt": False}})
    else:
        report = bb.verify_document(
            doc, store, semantic=bb.LexicalEntailmentProvider(),
            config={"semantic": {"adopt": True}})
    match = case["match"]
    if case["check"] == "link":
        assessment = next((a for a in report.assessments
                            if a.claim.text.startswith("link: ")
                            and match in a.claim.text), None)
    else:
        assessment = next((a for a in report.assessments
                            if a.claim.kind.value != "link"
                            and match in a.claim.text), None)
    if assessment is None:
        return {"mapped": False, "verdict": "unmapped", "detected": False,
                "false_flag": False, "resolved": False,
                "outcome": None, "explanation": "label did not match claim"}
    verdict = OUTCOME_TO_VERDICT.get(assessment.outcome.value, "insufficient")
    error_findings = [
        f for f in assessment.findings
        if f.severity == Severity.ERROR
        and f.code not in ("citation_missing", "citation_unresolved")]
    if case["expected_error"]:
        detected = (verdict in ("contradicted", "conflicted")
                     or (verdict == "insufficient" and bool(error_findings)))
        false_flag = False
        resolved = False
    else:
        detected = False
        false_flag = (verdict in ("contradicted", "conflicted")
                       or bool(error_findings))
        resolved = verdict == "supported"
    return {
        "mapped": True, "verdict": verdict, "detected": detected,
        "false_flag": false_flag, "resolved": resolved,
        "outcome": assessment.outcome.value,
        "basis": assessment.basis,
        "explanation": assessment.explanation,
        "error_codes": sorted({f.code for f in error_findings}),
    }


def _summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = fp = fn = tn = unresolved = unmapped = resolved = 0
    for row in rows:
        if not row["mapped"]:
            unmapped += 1
            continue
        if row["expected_error"]:
            if row["detected"]:
                tp += 1
            else:
                fn += 1
        else:
            if row["false_flag"]:
                fp += 1
            else:
                tn += 1
            if row["resolved"]:
                resolved += 1
            elif not row["false_flag"]:
                unresolved += 1
    controls = fp + tn
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    fpr = fp / controls if controls else 0.0
    resolution = resolved / controls if controls else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "unmapped": unmapped, "unresolved_controls": unresolved,
        "controls": controls,
        "precision": round(precision, 4),
        "seeded_detection_recall": round(recall, 4),
        "false_flag_rate": round(fpr, 4),
        "supported_resolution_rate": round(resolution, 4),
    }


def run(prereg: Path | None = None,
        evidence_phase: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    docs = ensure_corpus()
    cases = build_cases(docs)
    results: dict[str, dict[str, Any]] = {}
    stores: dict[str, Any] = {}
    for engine in ("deterministic_only", "candidate_lexical_adopted"):
        rows = []
        for case in cases:
            row = {"id": case["id"], "check": case["check"],
                   "expected_error": case["expected_error"],
                   "mutation": case["mutation"],
                   "match": case["match"],
                   "source_id": case["source_id"]}
            row.update(_run_case(case, docs, engine, stores))
            rows.append(row)
        per_check = {}
        for check in LIMITS:
            subset = [r for r in rows if r["check"] == check]
            if subset:
                per_check[check] = _summarise(subset)
        results[engine] = {
            "metrics": _summarise(rows),
            "per_check": per_check,
            "predictions": {r["id"]: {k: r.get(k) for k in (
                "mapped", "verdict", "detected", "false_flag", "resolved",
                "outcome", "basis", "explanation", "error_codes")}
                for r in rows},
            "rows": rows,
        }
    prereg_hash = None
    if prereg is not None:
        prereg_hash = hashlib.sha256(prereg.read_bytes()).hexdigest()
    candidate_metrics = results["candidate_lexical_adopted"]["metrics"]
    threshold = (json.loads(prereg.read_text())["thresholds"]["narrow_eval"]["candidate"]
                 if prereg is not None else None)
    check = check_thresholds(candidate_metrics, threshold)
    return {
        "protocol": "narrow_deterministic_eval_v1",
        "fixture_set": "benchmark/narrow_eval",
        "engine_version": bb.__version__,
        "git_commit": git_commit(),
        "evidence_phase": (evidence_phase
                             or ("pre_registered" if prereg is not None
                                 else "post_hoc")),
        "preregistration_path": str(prereg) if prereg else None,
        "preregistration_sha256": prereg_hash,
        "corpus": [
            {"id": name, "url": url, "sha256": digest}
            for name, url, digest in EXTERNAL_DOCS
        ] + [{"id": rel, "path": str(REPO_ROOT / rel),
               "sha256": hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest()}
             for rel in REPO_DOCS if (REPO_ROOT / rel).exists()],
        "cases": len(cases),
        "controls": sum(1 for c in cases if not c["expected_error"]),
        "seeded_errors": sum(1 for c in cases if c["expected_error"]),
        "per_check_cases": {k: v for k, v in counters_summary(cases).items()},
        "engines": {k: {"metrics": v["metrics"],
                         "per_check": v["per_check"],
                         "predictions": v["predictions"]}
                     for k, v in results.items()},
        "threshold_check": check,
        "runtime_seconds": round(time.perf_counter() - started, 4),
        "external_inference_cost_aud": 0.0,
        "limitations": [
            "Seeded mutations are mechanically labelled and target explicit deterministic facts, so this measures the narrow deterministic job only, not general prose understanding.",
            "Document corpus is small and sentence extraction is deterministic; results are not a population accuracy estimate.",
            "Quote controls are sentences from the real documents used as quotations; this tests verbatim quote checking, not speaker-attribution semantics.",
        ],
    }


def counters_summary(cases: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in cases:
        out[c["check"]] = out.get(c["check"], 0) + 1
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--prereg", type=Path)
    ap.add_argument("--out", type=Path,
                    default=Path("benchmark/results/narrow_eval.json"))
    ap.add_argument("--evidence-phase",
                    choices=("pre_registered", "post_hoc"))
    ap.add_argument("--fail-on-threshold", action="store_true")
    args = ap.parse_args(argv)
    result = run(args.prereg, args.evidence_phase)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    m = result["engines"]["candidate_lexical_adopted"]["metrics"]
    print(f"narrow eval: {result['cases']} cases "
          f"({result['controls']} controls + {result['seeded_errors']} seeded errors)")
    for engine in ("deterministic_only", "candidate_lexical_adopted"):
        em = result["engines"][engine]["metrics"]
        print(f"{engine:32s} P={em['precision']:.3f} "
              f"seeded_recall={em['seeded_detection_recall']:.3f} "
              f"false_flag_rate={em['false_flag_rate']:.3f} "
              f"supported_resolution={em['supported_resolution_rate']:.3f} "
              f"unmapped={em['unmapped']}")
    print(f"pre-registered thresholds passed: {result['threshold_check'].get('passed')}")
    print(f"wrote {args.out}")
    if args.fail_on_threshold and result["threshold_check"].get("passed") is False:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
