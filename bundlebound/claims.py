"""Structured claim extraction.

A claim is one checkable proposition with its location, context, entities,
quantities, dates, citations and table relationships.  The unit of verification
is the claim — not a bare number floating in a bag of source strings.
"""
from __future__ import annotations

import re
from typing import Any

from .documents import Block, Document
from .models import (Claim, ClaimKind, Citation, Entity, Location, Span)
from .util import (entity_spans, parse_dates, parse_quantity_text,
                   sentence_split, sha256_text)

_CITATION_MARKER_RE = re.compile(
    r"(?P<raw>\[\^?\d+(?:[,\s-]+\d+)*\]|\(\s*source\s*:\s*[^)]*\)|"
    r"\b(?:according to|per|see|cited in)\s+[A-Z][\w&'’.-]*(?:\s+[A-Z][\w&'’.-]*){0,3})",
    re.I)
_DERIVE_RE = re.compile(r"<!--\s*bb:derive\s+(.+?)\s*-->", re.I)
_EXEMPT_RE = re.compile(r"<!--\s*bb:exempt\s+(.+?)\s*-->", re.I)
_ILLUSTRATIVE_RE = re.compile(r"\b(?:example|illustrative|hypothetical|proposed|"
                              r"for instance|modelled|scenario)\b", re.I)


def _in_span(span: Span, start: int, end: int) -> bool:
    return span.start >= start and span.start < end


def _make_claim(doc: Document, block: Block, text: str, kind: ClaimKind,
                span: Span, row: int | None = None, cell: int | None = None,
                **kw) -> Claim:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip() or text
    loc = doc.location(block, span, row=row, cell=cell)
    cid = sha256_text(f"{doc.id}|{loc.line}|{span.start}|{text}")[:16]
    temporals = parse_dates(text, span.start)
    quantities = [q for q in parse_quantity_text(text, span.start)
                  if not any(t.span and q.span and q.span.overlaps(t.span)
                             for t in temporals)]
    entities = [Entity(t, k, Span(span.start + s.start, span.start + s.end))
                for t, k, s in entity_spans(text)]
    cites: list[Citation] = []
    for link in block.links:
        if _in_span(link.span, span.start, span.end):
            cites.append(Citation(raw=link.target, target=link.target,
                                  marker=link.text, span=link.span,
                                  quote=link.text if len(link.text) > 8 else None))
    for m in _CITATION_MARKER_RE.finditer(text):
        cites.append(Citation(raw=m.group(0), marker=m.group(0),
                              span=Span(span.start + m.start(), span.start + m.end())))
    quotes = [q for q in block.quotes if normalise_equal(q, text)]
    if block.kind == "heading" and not quantities and not temporals and not quotes:
        kw["tags"] = {**(kw.get("tags") or {}), "non_factual": "heading"}
    claim = Claim(id=cid, text=text, kind=kind, location=loc,
                  context=block.text[:600], headings=block.headings,
                  entities=entities, quantities=quantities, temporals=temporals,
                  citations=cites, quotes=quotes, **kw)
    claim.hash = sha256_text(f"{text}|{loc.line}|{loc.column or 0}|{loc.row or 0}|{loc.cell or 0}")
    dm = _DERIVE_RE.search(block.raw)
    if dm:
        claim.derived_expression = dm.group(1).strip()
    em = _EXEMPT_RE.search(block.raw)
    if em:
        claim.exempt_reason = em.group(1).strip()
    if claim.kind != ClaimKind.EXEMPT and _ILLUSTRATIVE_RE.search(text):
        claim.tags["illustrative"] = "true"
    return claim


def normalise_equal(a: str, b: str) -> bool:
    from .util import normalise_text
    na, nb = normalise_text(a, aggressive=True), normalise_text(b, aggressive=True)
    return na and (na in nb or nb in na)


def extract_claims(doc: Document) -> list[Claim]:
    claims: list[Claim] = []
    for block in doc.blocks:
        if block.kind == "code" or block.exempt_reason:
            claims.append(_make_claim(
                doc, block, block.text[:200] or "[code block]", ClaimKind.EXEMPT,
                block.span, exempt_reason=block.exempt_reason or "non-factual content"))
            continue
        if block.kind == "table" and block.table:
            claims.extend(_extract_table_claims(doc, block))
            continue
        if block.kind == "structured":
            value = block.tags.get("json_value", "")
            claims.append(_make_claim(
                doc, block, f"{block.path}: {value}", ClaimKind.STRUCTURED,
                block.span, tags={"json_path": block.path or ""}))
            continue
        kind = (ClaimKind.QUOTE if block.kind == "blockquote" else ClaimKind.ASSERTION)
        if block.quotes and block.kind == "blockquote":
            text = block.text
            claims.append(_make_claim(doc, block, text, kind, block.span))
            continue
        for sentence, s, e in sentence_split(block.text):
            if not sentence:
                continue
            span = Span(block.span.start + s, block.span.start + e)
            skind = kind
            temporals = parse_dates(sentence, span.start)
            quantities = [q for q in parse_quantity_text(sentence, span.start)
                          if not any(t.span and q.span and q.span.overlaps(t.span)
                                     for t in temporals)]
            if skind == ClaimKind.ASSERTION and quantities and not temporals:
                skind = ClaimKind.NUMERIC
            elif skind == ClaimKind.ASSERTION and temporals and not quantities:
                skind = ClaimKind.TEMPORAL
            claims.append(_make_claim(doc, block, sentence, skind, span))
        for link in block.links:
            claims.append(_make_claim(
                doc, block, f"link: {link.text} -> {link.target}", ClaimKind.LINK,
                link.span, tags={"link_target": link.target, "link_text": link.text}))
    return sorted(claims, key=lambda c: (c.location.line or 0,
                                         c.location.span.start if c.location.span else 0))


def _extract_table_claims(doc: Document, block: Block) -> list[Claim]:
    td = block.table
    assert td is not None
    out: list[Claim] = []
    header = td.header[-1] if td.header else []
    for line_no, row in td.rows:
        row_label = row[0] if row else ""
        for col, value in enumerate(row[1:], 1):
            if not value.strip():
                continue
            col_name = header[col] if col < len(header) else f"col {col}"
            text = f"{row_label} | {col_name}: {value}"
            claim = _make_claim(doc, block, text, ClaimKind.TABLE_CELL,
                                block.span, row=line_no, cell=col,
                                table={"header": col_name, "row_label": row_label,
                                       "value": value, "unit_hint": _unit_from(col_name)})
            out.append(claim)
    return out


def _unit_from(name: str) -> str | None:
    for unit in ("%", "$", "kg", "km", "hours", "days", "years", "reports",
                 "statements", "people"):
        if unit in name.lower():
            return unit
    return None
