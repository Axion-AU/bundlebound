"""Document model and format parsers.

Parsers are structural (not regex-only): they preserve blocks, headings,
tables, quote blocks, code spans and character offsets.  Optional PDF/DOCX
support is loaded lazily so the core stays dependency-free.
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .models import BundleboundError, Location, Span
from .util import (MAX_BLOCKS, MAX_CELLS, MAX_LINES, decode_bytes,
                   read_bytes_limited, sha256_bytes, sha256_text)


@dataclass
class Link:
    text: str
    target: str
    span: Span
    kind: str = "inline"  # inline | reference | autolink | bare


@dataclass
class TableData:
    header: list[list[str]] = field(default_factory=list)
    rows: list[tuple[int, list[str]]] = field(default_factory=list)
    caption: str = ""
    has_total_row: bool = False
    has_total_col: bool = False


@dataclass
class Block:
    kind: str  # heading | paragraph | list_item | blockquote | table | code | html
    text: str
    raw: str
    span: Span
    line_start: int
    line_end: int
    headings: tuple[str, ...] = ()
    links: list[Link] = field(default_factory=list)
    quotes: list[str] = field(default_factory=list)
    table: TableData | None = None
    exempt_reason: str | None = None
    path: str | None = None
    page: int | None = None
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def is_text(self) -> bool:
        return self.kind in ("heading", "paragraph", "list_item", "blockquote")


@dataclass
class Document:
    id: str
    text: str
    format: str
    blocks: list[Block] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    hash: str = ""
    path: str | None = None

    def location(self, block: Block, span: Span | None = None,
                 row: int | None = None, cell: int | None = None) -> Location:
        return Location(document=self.id, line=block.line_start,
                        span=span, block=f"{self.id}:{block.line_start}",
                        path=block.path, page=block.page, row=row, cell=cell)


# --------------------------------------------------------------------------
# Inline link scanning (handles nested brackets, titles and reference links)
# --------------------------------------------------------------------------

_LINK_RE = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*(<[^>]*>|\S+?)(?:\s+\"([^\"]*)\")?\s*\)")
_REF_DEF_RE = re.compile(r"^\s{0,3}\[([^\]]+)\]:\s*(\S+)(?:\s+\"([^\"]*)\")?\s*$")
_REF_USE_RE = re.compile(r"\[([^\]]+)\]\[([^\]]*)\]")
_AUTOLINK_RE = re.compile(r"<((?:https?|mailto):[^>]+)>")
_BARE_URL_RE = re.compile(r"(?<![\(<])(https?://[^\s<>)\]]+)")


def scan_links(text: str, base: int = 0, refs: dict[str, str] | None = None) -> list[Link]:
    out: list[Link] = []
    consumed: list[Span] = []
    for m in _LINK_RE.finditer(text):
        target = m.group(2).strip("<>")
        out.append(Link(m.group(1), target, Span(base + m.start(), base + m.end())))
        consumed.append(Span(m.start(), m.end()))
    for m in _REF_USE_RE.finditer(text):
        if any(s.overlaps(Span(m.start(), m.end())) for s in consumed):
            continue
        key = (m.group(2) or m.group(1)).lower()
        if refs and key in refs:
            out.append(Link(m.group(1), refs[key], Span(base + m.start(), base + m.end()),
                            "reference"))
    for m in _AUTOLINK_RE.finditer(text):
        if any(s.overlaps(Span(m.start(), m.end())) for s in consumed):
            continue
        out.append(Link(m.group(1), m.group(1), Span(base + m.start(), base + m.end()),
                        "autolink"))
    for m in _BARE_URL_RE.finditer(text):
        if any(s.overlaps(Span(m.start(), m.end())) for s in consumed):
            continue
        out.append(Link(m.group(0), m.group(0), Span(base + m.start(), base + m.end()),
                        "bare"))
    return sorted(out, key=lambda l: l.span.start)


def _strip_inline(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", text)
    text = re.sub(r"[*_`~]", "", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text)
    return text.strip()


def _split_cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line) and line[i + 1] == "|":
            buf.append("|"); i += 2; continue
        if ch == "`":
            j = line.find("`", i + 1)
            if j > i:
                buf.append(line[i:j + 1]); i = j + 1; continue
        if ch == "|":
            cells.append("".join(buf).strip()); buf = []
        else:
            buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_LIST_RE = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def parse_markdown(text: str, doc_id: str = "document") -> Document:
    lines = text.splitlines(keepends=True)
    if len(lines) > MAX_LINES:
        raise BundleboundError(f"{doc_id} has {len(lines)} lines, above the {MAX_LINES} limit")
    starts: list[int] = []
    pos = 0
    for ln in lines:
        starts.append(pos); pos += len(ln)
    refs: dict[str, str] = {}
    for ln in lines:
        m = _REF_DEF_RE.match(ln.rstrip("\n"))
        if m:
            refs[m.group(1).lower()] = m.group(2)

    doc = Document(id=doc_id, text=text, format="markdown", hash=sha256_text(text))
    blocks: list[Block] = []
    heading_stack: list[str] = []
    i = 0
    fence: str | None = None

    def make(kind: str, a: int, b: int, raw_lines: list[str], **kw) -> Block | None:
        if len(blocks) >= MAX_BLOCKS:
            raise BundleboundError(f"{doc_id} exceeds the {MAX_BLOCKS}-block limit")
        if b <= a:
            return None
        raw = "".join(raw_lines)
        span = Span(starts[a], starts[b - 1] + len(raw_lines[-1]))
        body = "\n".join(x.rstrip("\n") for x in raw_lines)
        links = scan_links(body, starts[a], refs)
        quotes = [m.group(1) for m in re.finditer(r'"([^"\n]{2,})"', body)]
        quotes += [m.group(1) for m in re.finditer("\u201c([^\u201d\n]{2,})\u201d", body)]
        blk = Block(kind=kind, text=_strip_inline(body), raw=raw, span=span,
                    line_start=a + 1, line_end=b, headings=tuple(heading_stack),
                    links=links, quotes=quotes, **kw)
        doc.links.extend(links)
        blocks.append(blk)
        return blk

    while i < len(lines):
        line = lines[i].rstrip("\n")
        stripped = line.strip()
        fm = _FENCE_RE.match(line)
        if fence is not None:
            if fm and fm.group(1)[0] == fence[0] and len(fm.group(1)) >= len(fence):
                make("code", i, i + 1, [lines[i]], exempt_reason="fenced code block")
                fence = None
            else:
                # Accumulate the whole fenced block as one exempt block.
                a = i
                while i < len(lines):
                    cur = lines[i].rstrip("\n")
                    cm = _FENCE_RE.match(cur)
                    i += 1
                    if cm and cm.group(1)[0] == fence[0] and len(cm.group(1)) >= len(fence):
                        break
                make("code", a, i, lines[a:i], exempt_reason="fenced code block")
                fence = None
            continue
        if fm:
            fence = fm.group(1)
            i += 1
            continue
        if _REF_DEF_RE.match(line):
            i += 1; continue
        hm = _HEADING_RE.match(line)
        if hm:
            level = len(hm.group(1))
            title = _strip_inline(hm.group(2))
            heading_stack = heading_stack[:level - 1] + [title]
            make("heading", i, i + 1, [lines[i]])
            i += 1; continue
        if stripped.startswith(">") and stripped != ">":
            a = i
            qlines: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                q = re.sub(r"^\s*>\s?", "", lines[i].rstrip("\n"))
                qlines.append(q); i += 1
            raw = "".join(lines[a:i])
            if len(blocks) < MAX_BLOCKS:
                span = Span(starts[a], starts[i - 1] + len(lines[i - 1]))
                body = "\n".join(qlines)
                links = scan_links(body, starts[a], refs)
                doc.links.extend(links)
                blk = Block(kind="blockquote", text=_strip_inline(body), raw=raw,
                            span=span, line_start=a + 1, line_end=i,
                            headings=tuple(heading_stack), links=links,
                            quotes=[body] if len(body) > 1 else [], tags={"attributed": "true"})
                blocks.append(blk)
            continue
        if (i + 1 < len(lines) and "|" in line
                and _TABLE_SEP_RE.match(lines[i + 1].rstrip("\n"))):
            a = i
            rows: list[tuple[int, list[str]]] = []
            header = _split_cells(line)
            i += 2  # skip separator
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append((i + 1, _split_cells(lines[i].rstrip("\n"))))
                i += 1
                if len(rows) > MAX_CELLS:
                    raise BundleboundError(f"{doc_id} table exceeds {MAX_CELLS} cells")
            span = Span(starts[a], starts[i - 1] + len(lines[i - 1]))
            td = TableData(header=[header], rows=rows,
                           has_total_row=bool(rows) and bool(rows[-1][1])
                           and re.search(r"total", rows[-1][1][0], re.I) is not None,
                           has_total_col=bool(header) and bool(header)
                           and re.search(r"total", header[-1], re.I) is not None)
            raw = "".join(lines[a:i])
            blk = Block(kind="table", text=" ".join(" ".join(r[1]) for r in rows),
                        raw=raw, span=span, line_start=a + 1, line_end=i,
                        headings=tuple(heading_stack), table=td)
            blocks.append(blk)
            continue
        lm = _LIST_RE.match(line)
        if lm:
            a = i
            llines = [lines[i].rstrip("\n")]
            indent = len(lm.group(1))
            i += 1
            while i < len(lines):
                nxt = lines[i].rstrip("\n")
                if not nxt.strip():
                    break
                nm = _LIST_RE.match(nxt)
                if nm and len(nm.group(1)) <= indent:
                    break
                if len(nxt) - len(nxt.lstrip()) <= indent and nm is None:
                    break
                llines.append(nxt); i += 1
            make("list_item", a, i, llines)
            continue
        if not stripped:
            i += 1; continue
        a = i
        plines = [lines[i].rstrip("\n")]
        i += 1
        while i < len(lines):
            nxt = lines[i].rstrip("\n")
            if (not nxt.strip() or _HEADING_RE.match(nxt) or _LIST_RE.match(nxt)
                    or nxt.strip().startswith(">") or _FENCE_RE.match(nxt)
                    or _REF_DEF_RE.match(nxt)):
                break
            if "|" in nxt and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1].rstrip("\n")):
                break
            plines.append(nxt); i += 1
        make("paragraph", a, i, plines)
    doc.blocks = blocks
    return doc


def parse_text(text: str, doc_id: str = "document") -> Document:
    doc = Document(id=doc_id, text=text, format="text", hash=sha256_text(text))
    lines = text.splitlines(keepends=True)
    starts: list[int] = []
    pos = 0
    for ln in lines:
        starts.append(pos); pos += len(ln)
    a = 0
    for i in range(len(lines) + 1):
        if i == len(lines) or not lines[i].strip():
            if i > a:
                raw = "".join(lines[a:i])
                body = " ".join(x.strip() for x in lines[a:i])
                links = scan_links(body, starts[a])
                doc.links.extend(links)
                doc.blocks.append(Block(
                    kind="paragraph", text=_strip_inline(body), raw=raw,
                    span=Span(starts[a], starts[i - 1] + len(lines[i - 1])),
                    line_start=a + 1, line_end=i, links=links,
                    quotes=[m.group(1) for m in re.finditer(r'"([^"\n]{2,})"', body)]))
            a = i + 1
    return doc


class _HTMLTextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "section", "article", "li", "h1", "h2", "h3", "h4",
                  "h5", "h6", "blockquote", "tr", "br", "title", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.headings: list[str] = []
        self._stack: list[str] = []
        self._head = False

    def handle_starttag(self, tag, attrs):
        self._stack.append(tag)
        if tag == "a":
            href = dict(attrs).get("href", "")
            self.links.append(("", href))
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._head = True
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._head = False
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i] == tag:
                del self._stack[i:]
                break

    def handle_data(self, data):
        if not data.strip():
            return
        self.parts.append(data)
        if self.links and self._stack and "a" in self._stack:
            href, text = self.links[-1]
            self.links[-1] = (data.strip(), href)
        if self._head:
            self.headings.append(data.strip())


def parse_html(text: str, doc_id: str = "document") -> Document:
    p = _HTMLTextExtractor()
    p.feed(text)
    normalised = "".join(p.parts)
    doc = parse_text(normalised, doc_id)
    doc.format = "html"
    doc.hash = sha256_text(text)
    # Re-scan links against original HTML with offsets.
    links: list[Link] = []
    for m in re.finditer(r"<a\b[^>]*href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>",
                         text, re.I | re.S):
        label = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        links.append(Link(label, html.unescape(m.group(1)), Span(m.start(), m.end())))
    doc.links = links
    return doc


def parse_csv(text: str, doc_id: str = "document") -> Document:
    reader = csv.reader(io.StringIO(text))
    rows = [[c.strip() for c in row] for row in reader if any(c.strip() for c in row)]
    doc = Document(id=doc_id, text=text, format="csv", hash=sha256_text(text))
    if not rows:
        return doc
    header = rows[0]
    body = [(i + 2, row) for i, row in enumerate(rows[1:])]
    td = TableData(header=[header], rows=body,
                   has_total_row=bool(body) and bool(body[-1][1])
                   and re.search(r"total", body[-1][1][0], re.I) is not None,
                   has_total_col=bool(header) and bool(header)
                   and re.search(r"total", header[-1], re.I) is not None)
    doc.blocks.append(Block(kind="table", text=" ".join(" ".join(r[1]) for r in body),
                            raw=text, span=Span(0, len(text)), line_start=1,
                            line_end=len(rows), table=td))
    return doc


def _json_scalars(value: Any, path: str = "$"):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _json_scalars(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _json_scalars(v, f"{path}[{i}]")
    else:
        yield path, value


def parse_json(text: str, doc_id: str = "document") -> Document:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BundleboundError(f"{doc_id}: invalid JSON: {exc}") from exc
    doc = Document(id=doc_id, text=text, format="json", hash=sha256_text(text))
    for path, value in _json_scalars(data):
        s = str(value)
        idx = text.find(s)
        span = Span(idx, idx + len(s)) if idx >= 0 else Span(0, len(text))
        doc.blocks.append(Block(kind="structured", text=f"{path}: {s}",
                                raw=text, span=span, line_start=1, line_end=1,
                                path=path, tags={"json_path": path, "json_value": s}))
    return doc


def parse_pdf(data: bytes, doc_id: str = "document") -> Document:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise BundleboundError(
            "PDF support needs the optional dependency: pip install 'bundlebound[pdf]'") from exc
    reader = PdfReader(io.BytesIO(data))
    doc = Document(id=doc_id, text="", format="pdf", hash=sha256_bytes(data))
    pos = 0
    for page_no, page in enumerate(reader.pages, 1):
        ptext = page.extract_text() or ""
        d = parse_text(ptext, f"{doc_id}#page-{page_no}")
        doc.text += ptext + "\n"
        for blk in d.blocks:
            blk.page = page_no
            blk.span = Span(pos + blk.span.start, pos + blk.span.end)
            blk.line_start += len(doc.text[:pos].splitlines())
            blk.line_end += len(doc.text[:pos].splitlines())
            doc.blocks.append(blk)
        pos += len(ptext) + 1
    return doc


def parse_docx(data: bytes, doc_id: str = "document") -> Document:
    try:
        from docx import Document as DocxDocument
    except ImportError as exc:
        raise BundleboundError(
            "DOCX support needs the optional dependency: pip install 'bundlebound[docx]'") from exc
    d = DocxDocument(io.BytesIO(data))
    doc = Document(id=doc_id, text="", format="docx", hash=sha256_bytes(data))
    pos = 0
    for para in d.paragraphs:
        t = para.text.strip()
        if not t:
            continue
        blk = Block(kind="paragraph", text=t, raw=t, span=Span(pos, pos + len(t)),
                    line_start=doc.text.count("\n") + 1, line_end=doc.text.count("\n") + 1)
        blk.links = scan_links(t, pos)
        doc.blocks.append(blk)
        doc.links.extend(blk.links)
        doc.text += t + "\n"; pos += len(t) + 1
    for table in d.tables:
        rows = [[c.text.strip() for c in row.cells] for row in table.rows]
        if not rows:
            continue
        td = TableData(header=[rows[0]], rows=[(i + 2, r) for i, r in enumerate(rows[1:])])
        blk = Block(kind="table", text=" ".join(" ".join(r) for r in rows), raw="",
                    span=Span(pos, pos), line_start=doc.text.count("\n") + 1,
                    line_end=doc.text.count("\n") + 1, table=td)
        doc.blocks.append(blk)
    return doc


_PARSERS = {
    "markdown": parse_markdown, "md": parse_markdown, "text": parse_text,
    "txt": parse_text, "html": parse_html, "htm": parse_html,
    "csv": parse_csv, "json": parse_json,
}
_EXT = {".md": "markdown", ".markdown": "markdown", ".txt": "text",
        ".text": "text", ".html": "html", ".htm": "html", ".csv": "csv",
        ".json": "json", ".pdf": "pdf", ".docx": "docx"}


def detect_format(path: str | Path, data: bytes | None = None) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in _EXT:
        return _EXT[suffix]
    if data:
        head = data[:512].lstrip().lower()
        if head.startswith(b"{") or head.startswith(b"["):
            return "json"
        if head.startswith(b"<"):
            return "html"
        if head.startswith(b"%pdf"):
            return "pdf"
    return "text"


def load_document(path: str | Path, doc_id: str | None = None,
                  fmt: str | None = None, max_bytes: int = 12 * 1024 * 1024) -> Document:
    p = Path(path)
    data = read_bytes_limited(p, max_bytes)
    fmt = fmt or detect_format(p, data)
    did = doc_id or p.name
    if fmt in ("pdf", "docx"):
        return parse_pdf(data, did) if fmt == "pdf" else parse_docx(data, did)
    text = decode_bytes(data, str(p))
    parser = _PARSERS.get(fmt, parse_text)
    doc = parser(text, did)
    doc.path = str(p)
    doc.hash = sha256_text(text)
    return doc


def parse_document_text(text: str, doc_id: str = "document",
                        fmt: str = "markdown") -> Document:
    parser = _PARSERS.get(fmt, parse_text)
    doc = parser(text, doc_id)
    doc.hash = sha256_text(text)
    return doc
