"""Reviewable correction proposals and opt-in application.

Corrections are previewable diffs against the verified input.  Applying them
requires an explicit opt-in, checks the document hash recorded in the report,
refuses to overwrite the original, and produces a new document the caller can
re-verify against the same evidence versions.

Only deterministic, unambiguous value corrections are marked
``safe_to_apply``.  Semantic contradictions, missing evidence, entity swaps
and modified quotations remain manual review items: the engine never invents
a rewrite it cannot ground in evidence.
"""
from __future__ import annotations

import difflib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .documents import Document
from .models import BundleboundError, ClaimAssessment, Report, Severity
from .semantic import (non_date_quantities, quantity_comparable,
                       quantity_signature)
from .util import sha256_text

AUTO_CORRECTABLE_CODES = {
    "value_type_mismatch", "magnitude_mismatch", "contradicted_by_evidence",
}


def _claim_span(document_text: str, assessment: ClaimAssessment) -> tuple[int, int] | None:
    claim = assessment.claim
    span = claim.location.span
    if (span is not None and 0 <= span.start < span.end <= len(document_text)
            and document_text[span.start:span.end].strip() == claim.text.strip()):
        return span.start, span.end
    index = document_text.find(claim.text)
    if index >= 0 and document_text.find(claim.text, index + 1) == -1:
        return index, index + len(claim.text)
    return None


def _source_quantities(finding) -> list:
    out = []
    for ref in finding.evidence or []:
        out.extend(non_date_quantities(ref.quote))
    return out


def _find_source_quantity(code: str, claimed, candidates: list):
    claimed_sig = quantity_signature(claimed)
    claimed_value = claimed.value * claimed.scale
    # Prefer same numerical value for magnitude/value-type swaps.
    if code in ("magnitude_mismatch", "value_type_mismatch"):
        for q in candidates:
            if (q.value * q.scale == claimed_value
                    and quantity_signature(q) != claimed_sig):
                return q
            if (q.value == claimed.value and q.sign == claimed.sign
                    and quantity_signature(q) != claimed_sig):
                return q
    # Otherwise pick a comparable quantity with a different signature.
    for q in candidates:
        if (quantity_signature(q) != claimed_sig
                and quantity_comparable(claimed_sig, quantity_signature(q))):
            return q
    for q in candidates:
        if quantity_signature(q) != claimed_sig:
            return q
    return None


def _auto_correction(document_text: str, assessment: ClaimAssessment,
                      finding) -> dict[str, Any] | None:
    if finding.code not in AUTO_CORRECTABLE_CODES:
        return None
    claimed_quantities = non_date_quantities(assessment.claim.text)
    if not claimed_quantities:
        return None
    candidates = _source_quantities(finding)
    if not candidates:
        return None
    chosen = None
    claimed = None
    for q in claimed_quantities:
        chosen = _find_source_quantity(finding.code, q, candidates)
        if chosen is not None and chosen.raw.strip() != q.raw.strip():
            claimed = q
            break
    if chosen is None or claimed is None:
        return None
    span = _claim_span(document_text, assessment)
    if span is None:
        return None
    start, end = span
    old_slice = document_text[start:end]
    if claimed.raw not in old_slice:
        return None
    new_slice = old_slice.replace(claimed.raw, chosen.raw.strip(), 1)
    if new_slice == old_slice:
        return None
    new_text = document_text[:start] + new_slice + document_text[end:]
    diff = "".join(difflib.unified_diff(
        document_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{assessment.claim.location.document}",
        tofile=f"b/{assessment.claim.location.document}"))
    correction_id = sha256_text(
        f"{assessment.claim.id}|{old_slice}|{new_slice}")[:16]
    return {
        "id": correction_id,
        "kind": "replacement",
        "safe_to_apply": True,
        "claim_id": assessment.claim.id,
        "code": finding.code,
        "location": {
            "document": assessment.claim.location.document,
            "line": assessment.claim.location.line,
            "span": [start, end],
        },
        "original_text": old_slice,
        "replacement_text": new_slice,
        "problem": finding.message,
        "reason": finding.remediation,
        "evidence": [e.public() for e in (finding.evidence or [])[:3]],
        "diff": diff,
        "engine_basis": assessment.basis,
    }


def propose_corrections(report: Report, document: Document | None = None) -> dict[str, Any]:
    """Return reviewable correction proposals without modifying anything."""
    document_text = document.text if document is not None else ""
    if document is None:
        raise BundleboundError(
            "propose_corrections needs the parsed document so offsets can be "
            "checked against the verified input.")
    corrections: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    for assessment in report.assessments:
        if assessment.claim.kind.value in ("link", "exempt"):
            continue
        auto_added = False
        for finding in assessment.findings:
            if finding.code in ("assertion_unverified",):
                continue
            proposal = _auto_correction(document_text, assessment, finding)
            if proposal is not None:
                corrections.append(proposal)
                auto_added = True
            elif (finding.severity in (Severity.ERROR, Severity.WARNING)
                  and finding.code not in ("citation_missing",)):
                manual.append({
                    "id": sha256_text(
                        f"review|{assessment.claim.id}|{finding.code}")[:16],
                    "kind": "review",
                    "safe_to_apply": False,
                    "claim_id": assessment.claim.id,
                    "code": finding.code,
                    "location": {
                        "document": assessment.claim.location.document,
                        "line": assessment.claim.location.line,
                    },
                    "original_text": assessment.claim.text,
                    "replacement_text": None,
                    "problem": finding.message,
                    "reason": finding.remediation or "Review the evidence and edit manually.",
                    "evidence": [e.public() for e in (finding.evidence or [])[:3]],
                    "diff": None,
                    "engine_basis": assessment.basis,
                })
        if (not auto_added and assessment.outcome.value == "contradicted"
                and not any(m["claim_id"] == assessment.claim.id for m in manual)):
            manual.append({
                "id": sha256_text(
                    f"review|{assessment.claim.id}|contradicted")[:16],
                "kind": "review",
                "safe_to_apply": False,
                "claim_id": assessment.claim.id,
                "code": "contradicted_manual_review",
                "location": {
                    "document": assessment.claim.location.document,
                    "line": assessment.claim.location.line,
                },
                "original_text": assessment.claim.text,
                "replacement_text": None,
                "problem": assessment.explanation or "Claim contradicts evidence.",
                "reason": assessment.remediation or "Review the evidence and edit manually.",
                "evidence": [e.public() for e in assessment.evidence[:3]],
                "diff": None,
                "engine_basis": assessment.basis,
            })
    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "document": report.document,
        "document_hash": report.inputs.get("document_hash"),
        "evidence_fingerprint": report.inputs.get("evidence_fingerprint"),
        "corrections": corrections,
        "manual_review": manual,
        "summary": {"auto_correctable": len(corrections),
                    "manual_review": len(manual)},
        "limitations": [
            "Only unambiguous deterministic value replacements are safe_to_apply.",
            "Manual review items are not rewritten automatically because the "
            "evidence does not determine a single replacement.",
            "Applying a correction writes a new file and never overwrites the "
            "verified original; re-verification is required.",
        ],
    }


def apply_corrections(document_path: str | Path,
                       report: Report,
                       proposal: dict[str, Any],
                       *, selected_ids: list[str] | None = None,
                       out_path: str | Path | None = None,
                       allow_apply: bool = False) -> dict[str, Any]:
    """Apply selected safe corrections to a new file after explicit opt-in."""
    if not allow_apply:
        raise BundleboundError(
            "Refusing to apply corrections without explicit opt-in "
            "(allow_apply=True or --apply-corrections).")
    doc_path = Path(document_path)
    original_text = doc_path.read_text(encoding="utf-8")
    expected_hash = (proposal.get("document_hash")
                      or report.inputs.get("document_hash"))
    if expected_hash and sha256_text(original_text) != expected_hash:
        raise BundleboundError(
            "Document changed since verification (hash mismatch); re-run "
            "verification before applying corrections.")
    if proposal.get("evidence_fingerprint") and (
            proposal["evidence_fingerprint"]
            != report.inputs.get("evidence_fingerprint")):
        raise BundleboundError(
            "Evidence changed since verification (fingerprint mismatch); "
            "re-run verification before applying corrections.")
    corrections = proposal.get("corrections") or []
    selected = set(selected_ids) if selected_ids is not None else None
    chosen = []
    skipped = []
    for item in corrections:
        if selected is not None and item.get("id") not in selected:
            skipped.append({"id": item.get("id"), "reason": "not selected"})
            continue
        if not item.get("safe_to_apply"):
            skipped.append({"id": item.get("id"),
                            "reason": "not safe_to_apply (manual review only)"})
            continue
        chosen.append(item)
    if not chosen:
        raise BundleboundError("No safe corrections selected to apply.")
    if out_path is None:
        out_path = doc_path.with_name(doc_path.stem + ".corrected" + doc_path.suffix)
    out_path = Path(out_path)
    if out_path.resolve() == doc_path.resolve():
        raise BundleboundError(
            "Refusing to overwrite the original document; choose a new output path.")
    new_text = original_text
    applied: list[dict[str, Any]] = []
    # Apply from the end of the document backwards so offsets stay valid.
    for item in sorted(chosen, key=lambda x: -int(x["location"]["span"][0])):
        start, end = item["location"]["span"]
        if new_text[start:end] != item["original_text"]:
            # Text may have shifted after an earlier replacement only if spans
            # overlapped; refuse instead of writing a corrupted result.
            skipped.append({"id": item["id"],
                            "reason": "offset mismatch or overlapping correction"})
            continue
        if item["replacement_text"] == item["original_text"]:
            continue
        new_text = new_text[:start] + item["replacement_text"] + new_text[end:]
        applied.append({"id": item["id"], "claim_id": item["claim_id"],
                         "code": item["code"],
                         "original_text": item["original_text"],
                         "replacement_text": item["replacement_text"]})
    if not applied:
        raise BundleboundError("No corrections could be applied safely.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(new_text, encoding="utf-8")
    return {
        "document": str(doc_path),
        "out_path": str(out_path),
        "original_hash": expected_hash,
        "new_hash": sha256_text(new_text),
        "applied": applied,
        "skipped": skipped,
        "original_preserved": doc_path.read_text(encoding="utf-8") == original_text,
    }
