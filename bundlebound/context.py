"""Evidence-backed contextual findings (omissions, qualifications, selective quotes).

These findings are independent of the factual verdict: a claim can be
literally supported and still omit a qualification or a scope limit stated in
the same evidence sentence.  The checks are deliberately conservative and
only report what the supplied evidence itself says; they never judge political
or editorial acceptability and never infer a speaker's intent.
"""
from __future__ import annotations

import re
from typing import Any

from .models import Claim, Finding, Severity
from .semantic import content_tokens
from .util import normalise_text, sentence_split

_CONJUNCTION_RE = re.compile(
    r"(?:,\s*|;\s*|\s+)(but|however|although|though|except|unless|whereas|while|yet)\b",
    re.I)
_QUALIFIER_RE = re.compile(
    r"\b(?:but|however|although|though|except|unless|only|despite|whereas|"
    r"while|yet|subject to|provided that|at most|up to|limited to|not|no)\b",
    re.I)
_SCOPE_LIMIT_RE = re.compile(
    r"\b(?:among|some|a subset|one of|two of|three of|four of|five of|"
    r"in mice|in rats|in vitro|in one|a few|several|preliminary)\b", re.I)
_UNIVERSAL_RE = re.compile(r"\b(?:all|every|always|none|never)\b", re.I)
_CAUSAL_RE = re.compile(
    r"\b(?:causes?|caused|causing|leads? to|led to|results? in|resulted in|"
    r"because of|due to)\b", re.I)
_ASSOCIATION_RE = re.compile(
    r"\b(?:associated with|correlat\w* with|linked to|related to)\b", re.I)


def _clauses(sentence: str) -> list[str]:
    """Split a sentence into the main clause and qualifying clauses."""
    pieces: list[str] = []
    last = 0
    for m in _CONJUNCTION_RE.finditer(sentence):
        pieces.append(sentence[last:m.start()].strip(" ,;"))
        last = m.start(1)
    pieces.append(sentence[last:].strip(" ,;"))
    return [p for p in pieces if p]


def _finding(claim: Claim, passage, sentence: str, score: float,
              code: str, message: str, missing: str,
              why: str, remediation: str, severity: Severity,
              source=None) -> Finding:
    ref = passage.ref(sentence, round(score, 4), "context", source)
    return Finding(
        code=code,
        message=message,
        severity=severity,
        claim_id=claim.id,
        claim_text=claim.text,
        location=claim.location,
        evidence=[ref],
        remediation=remediation,
        meta={
            "contextual": True,
            "kind": code,
            "omitted_context": missing,
            "why_it_matters": why,
            "evidence_sentence": sentence,
        },
    )


def context_findings(claim: Claim, passages, *, severity: Severity = Severity.WARNING,
                      sources: dict[str, Any] | None = None) -> list[Finding]:
    """Return evidence-backed contextual findings for one claim.

    ``passages`` should be the passages already linked to this claim's
    supporting evidence (or a bounded retrieval set).
    """
    out: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    claim_content = content_tokens(claim.text)
    if not claim_content:
        return out
    claim_normalised = normalise_text(claim.text, aggressive=True)
    quote_norm = (normalise_text(claim.quotes[0], aggressive=True)
                   if claim.quotes else "")
    sources = sources or {}

    for p in passages:
        source = sources.get(p.source_id)
        for sentence, _start, _end in sentence_split(p.text):
            sent_content = content_tokens(sentence)
            if not sent_content:
                continue
            shared = claim_content & sent_content
            coverage = len(shared) / max(1, len(claim_content))
            if coverage < 0.75:
                continue
            sent_norm = normalise_text(sentence, aggressive=True)

            # 1. Selective quotation: a quoted fragment is verbatim but the
            # same sentence carries a qualifier/negation outside the quote.
            if quote_norm and quote_norm in sent_norm and claim.quotes:
                residual = re.sub(re.escape(claim.quotes[0]), " ", sentence,
                                   flags=re.I)
                if (_QUALIFIER_RE.search(residual)
                        and content_tokens(residual) - claim_content):
                    qm = (_CONJUNCTION_RE.search(residual)
                          or _QUALIFIER_RE.search(residual))
                    missing = (residual[qm.start():] if qm else residual)
                    missing = missing.strip(' ,;"\'')
                    key = ("selective_quotation", sentence)
                    if key not in seen:
                        seen.add(key)
                        out.append(_finding(
                            claim, p, sentence, coverage,
                            "selective_quotation",
                            "The quoted words appear verbatim, but the source "
                            "sentence contains additional qualifying material "
                            f"that the claim omits: \"{missing}\".",
                            missing,
                            "The omitted qualifier can change what the quotation "
                            "implies.",
                            "Quote the full sentence or include the omitted "
                            "qualification beside the quote.",
                            severity, source))

            # 2. Omitted qualification/contrast in a supporting sentence.
            clauses = _clauses(sentence)
            for clause in clauses[1:]:
                clause_content = content_tokens(clause)
                if (clause_content and not (clause_content & claim_content)
                        and (_QUALIFIER_RE.search(clause)
                             or len(clause_content) >= 2)):
                    key = ("qualification_omitted", clause)
                    if key not in seen:
                        seen.add(key)
                        out.append(_finding(
                            claim, p, sentence, coverage,
                            "qualification_omitted",
                            f"The evidence sentence states a qualification or "
                            f"contrast that the claim omits: \"{clause}\".",
                            clause,
                            "Omitting the qualification can make a true figure "
                            "or statement misleading.",
                            f"Include the omitted context from the source: "
                            f"\"{clause}\".",
                            severity, source))
                    break

            # 3. Scope/quantifier mismatch: claim says all/every, evidence
            # limits the finding to a subset.
            if (_UNIVERSAL_RE.search(claim.text)
                    and not _UNIVERSAL_RE.search(sentence)
                    and _SCOPE_LIMIT_RE.search(sentence)):
                missing = " ".join(sorted(
                    set(_SCOPE_LIMIT_RE.findall(sentence))))
                key = ("scope_mismatch", sentence)
                if key not in seen:
                    seen.add(key)
                    out.append(_finding(
                        claim, p, sentence, coverage,
                        "scope_mismatch",
                        "The claim states an unqualified universal result, but "
                        "the evidence limits it to a subset or condition.",
                        sentence,
                        "A universal conclusion is broader than the evidence.",
                        "Restate the claim with the scope and population in the "
                        "source sentence.",
                        severity, source))

            # 4. Unsupported causal inference: claim says causes/leads to,
            # evidence only reports association.
            if (_CAUSAL_RE.search(claim.text)
                    and _ASSOCIATION_RE.search(sentence)
                    and not _CAUSAL_RE.search(sentence)):
                key = ("unsupported_causal_inference", sentence)
                if key not in seen:
                    seen.add(key)
                    out.append(_finding(
                        claim, p, sentence, coverage,
                        "unsupported_causal_inference",
                        "The claim states a causal relationship, but the "
                        "evidence only reports an association.",
                        sentence,
                        "Correlation does not establish causation; the claim "
                        "goes beyond the evidence.",
                        "Use association wording (for example \"is associated "
                        "with\") or supply causal evidence.",
                        Severity.WARNING if severity == Severity.INFO else severity,
                        source))

            # 5. Material omission: the source sentence carries a temporal,
            # forecast or scope qualifier that the claim drops (for example a
            # forecast year or "subject to" condition).  These are reported
            # independently of the factual verdict and never infer intent.
            qualifier_tokens: list[str] = []
            for m in re.finditer(
                    r"\b(?:forecast|projected|expected|estimated|anticipated|"
                    r"preliminary|subject to|as of)\b", sentence, re.I):
                w = m.group(0)
                if normalise_text(w, aggressive=True) not in claim_normalised:
                    qualifier_tokens.append(w)
            for m in re.finditer(r"\b(?:by|in|for|as of) \d{4}\b", sentence, re.I):
                phrase = m.group(0)
                if normalise_text(phrase, aggressive=True) not in claim_normalised:
                    qualifier_tokens.append(phrase)
            uniq_q: list[str] = []
            seen_q: set[str] = set()
            for q in qualifier_tokens:
                nq = normalise_text(q, aggressive=True)
                if nq not in seen_q:
                    seen_q.add(nq)
                    uniq_q.append(q)
            if uniq_q:
                missing_q = ", ".join(uniq_q)
                key = ("material_omission", sentence)
                if key not in seen:
                    seen.add(key)
                    out.append(_finding(
                        claim, p, sentence, coverage,
                        "material_omission",
                        "The evidence sentence contains contextual qualifiers "
                        f"the claim omits: {missing_q}.",
                        missing_q,
                        "Omitting these qualifiers can change the meaning, "
                        "timing or applicability of the claim.",
                        "Include the omitted qualifiers from the source.",
                        severity, source))

            # 6. Unsupported generalisation: the claim generalises ("generally",
            # "typically", ...) while the evidence is a specific instance.
            _GEN_WORDS = re.compile(
                r"\b(?:generally|typically|usually|tends to|on average|"
                r"in general|broadly|mostly)\b", re.I)
            gen_in_claim = _GEN_WORDS.findall(claim.text)
            if gen_in_claim and not _GEN_WORDS.search(sentence):
                gen_missing = ", ".join(sorted(set(gen_in_claim)))
                key = ("unsupported_generalisation", sentence)
                if key not in seen:
                    seen.add(key)
                    out.append(_finding(
                        claim, p, sentence, coverage,
                        "unsupported_generalisation",
                        "The claim generalises, but the evidence describes a "
                        "specific instance.",
                        sentence,
                        "A general conclusion is broader than the evidence.",
                        "Restate the claim with the scope and population in "
                        "the source sentence.",
                        severity, source))
    return out
