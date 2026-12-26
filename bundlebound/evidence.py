"""Evidence ingestion, indexing, retrieval and provenance.

Application-neutral: Signal supplies its own authority labels, branch scope and
editorial policy through ``tags``/``metadata``; this module never makes
editorial or political judgements.  Versions are immutable and content-addressed
so verification can be incremental when sources change.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .documents import (detect_format, load_document, parse_document_text,
                        parse_markdown, parse_text)
from .models import (Authority, BundleboundError, EvidenceRef, Quantity,
                     Span, Temporal)
from .util import (decode_bytes, normalise_text, parse_quantity_text,
                   read_bytes_limited, sha256_bytes, sha256_text)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.\-'][a-z0-9]+)*")
_MAX_PASSAGE_CHARS = 2400
_MAX_SOURCE_CHARS = 4_000_000


@dataclass
class Passage:
    id: str
    source_id: str
    source_version: str
    text: str
    start: int
    end: int
    section: str = ""
    hash: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def ref(self, quote: str | None = None, score: float = 0.0,
            relationship: str = "supports", source: "Source | None" = None,
            spans: tuple[Span, ...] = ()) -> EvidenceRef:
        q = quote if quote is not None else self.text[:400]
        return EvidenceRef(
            passage_id=self.id, source_id=self.source_id,
            source_version=self.source_version, quote=q, score=score,
            hash=self.hash, retrieved_at=source.retrieved_at if source else None,
            url=source.url if source else None,
            locator=(f"{self.source_id}:{self.start}-{self.end}"
                     + (f" · {self.section}" if self.section else "")),
            relationship=relationship, spans=spans)


@dataclass
class Source:
    id: str
    text: str
    hash: str
    version: str
    format: str = "text"
    url: str | None = None
    title: str | None = None
    retrieved_at: str | None = None
    authority: Authority = Authority.UNKNOWN
    tags: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    passages: list[Passage] = field(default_factory=list)
    path: str | None = None

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "version": self.version, "hash": self.hash,
                "format": self.format, "url": self.url, "title": self.title,
                "retrieved_at": self.retrieved_at, "authority": self.authority.value,
                "tags": self.tags, "passages": len(self.passages),
                "path": self.path}


def _make_passages(source_id: str, version: str, text: str, fmt: str) -> list[Passage]:
    """Section-aware paragraph chunking with stable offsets and ids."""
    doc = parse_document_text(text, source_id, fmt)
    raw = text
    pieces: list[tuple[int, int, str]] = []
    if doc.blocks:
        for blk in doc.blocks:
            if not blk.text.strip():
                continue
            if len(blk.text) <= _MAX_PASSAGE_CHARS:
                pieces.append((blk.span.start, blk.span.end, blk.text))
            else:
                # Long block: split on sentence boundaries, preserving offsets.
                cursor = blk.span.start
                buf: list[str] = []
                size = 0
                for m in re.finditer(r"[^.!?\n]+[.!?]*\s*", blk.text):
                    seg = m.group(0)
                    if size + len(seg) > _MAX_PASSAGE_CHARS and buf:
                        pieces.append((cursor, cursor + size, " ".join(buf)))
                        cursor += size + 1
                        buf, size = [], 0
                    buf.append(seg.strip()); size += len(seg) + 1
                if buf:
                    pieces.append((cursor, min(len(raw), cursor + size), " ".join(buf)))
    else:
        pieces = [(0, len(raw), raw)]
    out: list[Passage] = []
    for start, end, body in pieces:
        if not body.strip():
            continue
        pid = "ev_" + sha256_text(f"{source_id}|{version}|{start}|{end}")[:16]
        out.append(Passage(id=pid, source_id=source_id, source_version=version,
                           text=body, start=start, end=end,
                           hash=sha256_text(body)))
    return out


class EvidenceStore:
    """In-memory, content-addressed evidence store with a lexical index.

    It is deliberately database-free: callers can persist ``Source.public()``
    and ``fingerprint()`` themselves.  All retrieval is deterministic and
    auditable — every result carries a ``Passage`` id and content hash.
    """

    def __init__(self, max_source_chars: int = _MAX_SOURCE_CHARS):
        self.max_source_chars = max_source_chars
        self.sources: dict[str, Source] = {}
        self.versions: dict[str, list[Source]] = defaultdict(list)
        self.passages: dict[str, Passage] = {}
        self._df: Counter[str] = Counter()
        self._index: dict[str, Counter[str]] = {}
        self._dirty = True

    # -- ingestion ---------------------------------------------------------
    def add(self, *, id: str | None = None, path: str | Path | None = None,
            text: str | None = None, data: bytes | None = None,
            fmt: str | None = None, url: str | None = None,
            title: str | None = None, retrieved_at: str | None = None,
            authority: str | Authority = Authority.UNKNOWN,
            tags: dict[str, str] | None = None,
            metadata: dict[str, Any] | None = None) -> tuple[Source, bool]:
        """Ingest one source. Returns ``(source, changed)``.

        Re-adding identical content is a no-op (``changed=False``).  Changed
        content creates a new immutable version; older versions remain indexed
        so previously issued reports stay explainable.
        """
        if path is not None and data is None:
            data = read_bytes_limited(path)
            fmt = fmt or detect_format(path, data)
        if data is not None:
            if text is None:
                text = decode_bytes(data, str(path or ""))
            digest = sha256_bytes(data)
        elif text is not None:
            if len(text) > self.max_source_chars:
                raise BundleboundError(
                    f"source {id or path} exceeds {self.max_source_chars} characters")
            digest = sha256_text(text)
        else:
            raise BundleboundError("add() needs one of path=, text= or data=")
        if not isinstance(authority, Authority):
            try:
                authority = Authority(str(authority))
            except ValueError:
                authority = Authority.UNKNOWN
        sid = id or (Path(path).name if path else "source-" + digest[:12])
        version = digest[:16]
        existing = self.sources.get(sid)
        if existing and existing.hash == digest:
            return existing, False
        fmt = fmt or (detect_format(path) if path else "text")
        source = Source(id=sid, text=text, hash=digest, version=version,
                        format=fmt, url=url, title=title,
                        retrieved_at=retrieved_at, authority=authority,
                        tags=dict(tags or {}), metadata=dict(metadata or {}),
                        path=str(path) if path else None)
        source.passages = _make_passages(sid, version, text, fmt)
        for passage in source.passages:
            self.passages[passage.id] = passage
        self.versions[sid].append(source)
        self.sources[sid] = source
        self._dirty = True
        return source, True

    def add_many(self, items: Iterable[dict[str, Any]]) -> list[tuple[Source, bool]]:
        return [self.add(**dict(item)) for item in items]

    def remove(self, source_id: str) -> None:
        source = self.sources.pop(source_id, None)
        if source:
            for passage in source.passages:
                self.passages.pop(passage.id, None)
        self._dirty = True

    def version_history(self, source_id: str) -> list[dict[str, Any]]:
        return [s.public() for s in self.versions.get(source_id, [])]

    def fingerprint(self) -> str:
        parts = sorted((s.id, s.version, p.hash, p.id)
                       for s in self.sources.values() for p in s.passages)
        return sha256_text("|".join(":".join(p) for p in parts))

    def public_sources(self) -> list[dict[str, Any]]:
        return [s.public() for s in sorted(self.sources.values(), key=lambda s: s.id)]

    # -- index / retrieval -------------------------------------------------
    def _build_index(self) -> None:
        if not self._dirty:
            return
        self._index = {}
        self._df = Counter()
        for p in self.passages.values():
            toks = _TOKEN_RE.findall(normalise_text(p.text, aggressive=True))
            self._index[p.id] = Counter(toks)
            for t in set(toks):
                self._df[t] += 1
        self._dirty = False

    def all_passages(self) -> dict[str, Passage]:
        return dict(self.passages)

    def retrieve(self, query: str, limit: int = 8, max_chars: int = 8000,
                 source_ids: list[str] | None = None) -> list[tuple[Passage, float]]:
        """Deterministic BM25-style retrieval over passages with provenance."""
        self._build_index()
        qtok = _TOKEN_RE.findall(normalise_text(query, aggressive=True))
        if not qtok:
            return []
        N = max(1, len(self._index))
        scores: dict[str, float] = defaultdict(float)
        for pid, tf in self._index.items():
            p = self.passages[pid]
            if source_ids and p.source_id not in source_ids:
                continue
            score = 0.0
            for term in qtok:
                f = tf.get(term, 0)
                if not f:
                    continue
                idf = math.log(1 + (N - self._df[term] + 0.5) / (self._df[term] + 0.5))
                score += idf * (f * 2.2) / (f + 1.2)
            if score:
                scores[pid] = score
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        out: list[tuple[Passage, float]] = []
        seen_sources: Counter[str] = Counter()
        used = 0
        for pid, score in ranked:
            p = self.passages[pid]
            if seen_sources[p.source_id] >= 2:  # source diversity
                continue
            seen_sources[p.source_id] += 1
            if used + len(p.text) > max_chars and out:
                continue
            out.append((p, score))
            used += len(p.text)
            if len(out) >= limit:
                break
        return out

    def build_context(self, queries: list[str], limit: int = 6,
                      max_chars: int = 8000,
                      source_ids: list[str] | None = None) -> dict[str, Any]:
        """Pre-generation grounding context with stable evidence ids."""
        ranked: dict[str, tuple[Passage, float]] = {}
        for q in queries:
            for p, score in self.retrieve(q, limit=limit, max_chars=max_chars,
                                          source_ids=source_ids):
                if p.id not in ranked or ranked[p.id][1] < score:
                    ranked[p.id] = (p, score)
        passages = sorted(ranked.values(), key=lambda x: (-x[1], x[0].id))[:limit]
        return {
            "fingerprint": self.fingerprint(),
            "passages": [{
                "id": p.id, "source_id": p.source_id, "version": p.source_version,
                "text": p.text, "hash": p.hash, "score": round(score, 4),
                "retrieved_at": self.sources[p.source_id].retrieved_at,
                "url": self.sources[p.source_id].url,
                "authority": self.sources[p.source_id].authority.value,
            } for p, score in passages],
        }

    def resolve_citation(self, target: str) -> tuple[Source | None, Passage | None]:
        """Resolve a citation target (url, source id or passage id) to evidence."""
        if not target:
            return None, None
        t = target.strip()
        if t in self.passages:
            p = self.passages[t]
            return self.sources.get(p.source_id), p
        if t in self.sources:
            s = self.sources[t]
            return s, (s.passages[0] if s.passages else None)
        for s in sorted(self.sources.values(), key=lambda s: s.id):
            if s.url and (t == s.url or t.rstrip("/") == s.url.rstrip("/")):
                return s, (s.passages[0] if s.passages else None)
            if s.title and normalise_text(t) == normalise_text(s.title):
                return s, (s.passages[0] if s.passages else None)
            for p in s.passages:
                if t == p.id:
                    return s, p
        return None, None

    # -- precise, typed matching ------------------------------------------
    def find_quantity(self, q: Quantity, limit: int = 6) -> list[tuple[Passage, Quantity, str]]:
        """Return (passage, matched quantity, match_class).

        match_class is ``exact`` (value + type + unit + sign + magnitude),
        ``value_only`` (same number, different value type), or ``near``
        (same number with different magnitude).  Callers must not treat
        ``value_only`` as support.
        """
        out: list[tuple[Passage, Quantity, str]] = []
        target = q.signature()
        for p in self.passages.values():
            for found in parse_quantity_text(p.text, 0):
                sig = found.signature()
                if sig == target:
                    cls = "exact"
                elif sig[0] == target[0] and sig[1:] != target[1:]:
                    cls = "value_only"
                else:
                    # Compare raw numeric value ignoring scale (e.g. 1.25bn vs
                    # 1250m), but only within the same value type: a sign or
                    # currency change is a value-type mismatch, not a magnitude.
                    same_type = (found.sign == q.sign
                                  and found.currency == q.currency
                                  and found.unit == q.unit
                                  and found.percent == q.percent)
                    if same_type and found.value == q.value and found.scale != q.scale:
                        cls = "near"
                    elif same_type and found.value * found.scale == q.value * q.scale:
                        cls = "near"
                    else:
                        continue
                out.append((p, found, cls))
        out.sort(key=lambda x: ({"exact": 0, "near": 1, "value_only": 2}[x[2]],
                                x[0].id))
        return out[:limit]

    def find_date(self, t: Temporal, limit: int = 6) -> list[tuple[Passage, str]]:
        keys = [k for k in (t.iso, t.period, t.raw) if k]
        out: list[tuple[Passage, str]] = []
        for p in self.passages.values():
            for key in keys:
                if normalise_text(key, aggressive=True) in normalise_text(p.text, aggressive=True):
                    out.append((p, key)); break
        return out[:limit]

    def find_quote(self, quote: str, limit: int = 6) -> list[tuple[Passage, str, float]]:
        """Exact (normalised) quote hits; fuzzy hits are returned with score."""
        needle = normalise_text(quote, aggressive=True)
        if len(needle) < 3:
            return []
        exact: list[tuple[Passage, str, float]] = []
        fuzzy: list[tuple[Passage, str, float]] = []
        qtok = set(_TOKEN_RE.findall(needle))
        for p in self.passages.values():
            hay = normalise_text(p.text, aggressive=True)
            if needle in hay:
                idx = hay.find(needle)
                exact.append((p, p.text[max(0, idx):idx + len(quote) + 40], 1.0))
                continue
            ptok = set(_TOKEN_RE.findall(hay))
            if qtok and ptok:
                overlap = len(qtok & ptok) / len(qtok)
                if overlap >= 0.55:
                    fuzzy.append((p, p.text[:300], round(overlap, 3)))
        exact.sort(key=lambda x: x[0].id)
        fuzzy.sort(key=lambda x: -x[2])
        return (exact + fuzzy)[:limit]

    def find_term(self, term: str, limit: int = 6) -> list[Passage]:
        needle = normalise_text(term, aggressive=True)
        return [p for p in self.passages.values()
                if needle and needle in normalise_text(p.text, aggressive=True)][:limit]

    def passages_for_claim(self, claim_text: str, limit: int = 8) -> list[tuple[Passage, float]]:
        return self.retrieve(claim_text, limit=limit)
