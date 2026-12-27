"""Pure helpers: bounded I/O, hashing, decimal parsing, normalisation."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import BundleboundError, Quantity, Span, Temporal

DEFAULT_MAX_BYTES = 12 * 1024 * 1024
MAX_LINES = 200_000
MAX_BLOCKS = 100_000
MAX_CELLS = 50_000

# Unicode dashes, minus signs and quote characters are folded before matching.
_DASHES = {"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
           "\u2014": "-", "\u2015": "-", "\u2212": "-", "\u2019": "'",
           "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u00a0": " ",
           "\u202f": " ", "\u200b": ""}

_SCALES = {
    "k": 1_000, "thousand": 1_000,
    "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000, "millions": 1_000_000,
    "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000,
    "billions": 1_000_000_000, "t": 1_000_000_000_000, "trillion": 1_000_000_000_000,
}

_CURRENCY_SYMBOLS = {"A$": "AUD", "US$": "USD", "$": "USD", "€": "EUR",
                     "£": "GBP", "¥": "JPY", "₹": "INR"}
_CURRENCY_CODES = {"USD", "AUD", "EUR", "GBP", "JPY", "INR", "CAD", "NZD",
                   "CHF", "CNY", "HKD", "SGD"}

_UNITS = ("kilometres", "kilometers", "kilometre", "kilometer", "km",
          "metres", "meters", "metre", "meter", "m", "miles", "mi",
          "kilograms", "kilogram", "kg", "grams", "gram", "g", "tonnes",
          "tons", "t", "litres", "liters", "l", "hours", "hour", "h",
          "days", "day", "weeks", "week", "months", "month", "years", "year",
          "people", "users", "records", "documents", "documents", "widgets",
          "statements", "reports", "cases", "bvs", "bps", "fte")

MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}
for _m in list(MONTHS):
    MONTHS[_m[:3]] = MONTHS[_m]
MONTHS["sept"] = 9


def fold(text: str) -> str:
    """Deterministic character fold used for all verbatim comparisons."""
    out = []
    for ch in text:
        if ch in _DASHES:
            out.append(_DASHES[ch])
        else:
            out.append(ch)
    return "".join(out)


def normalise_text(text: str, *, aggressive: bool = False) -> str:
    """Normalise for comparison without destroying meaningful characters.

    Unlike the original implementation this does not strip ``#`` or ``_``
    (which are meaningful in "C#", "foo_bar", etc.).  Inline Markdown emphasis
    markers are removed only in aggressive mode.
    """
    text = unicodedata.normalize("NFKC", fold(text or ""))
    if aggressive:
        text = re.sub(r"[*_`~]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_bytes_limited(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES) -> bytes:
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise BundleboundError(f"cannot stat {p}: {exc}") from exc
    if size > max_bytes:
        raise BundleboundError(
            f"{p} is {size} bytes, above the {max_bytes}-byte limit; "
            "raise --max-bytes deliberately if this file is trusted.")
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise BundleboundError(f"cannot read {p}: {exc}") from exc
    if len(data) > max_bytes:
        raise BundleboundError(f"{p} exceeded the {max_bytes}-byte read limit.")
    return data


def decode_bytes(data: bytes, path: str = "") -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return data.decode("utf-8", "replace")


def read_text_limited(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES) -> str:
    return decode_bytes(read_bytes_limited(path, max_bytes), str(path))


def load_json_file(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES):
    try:
        data = json.loads(read_text_limited(path, max_bytes))
    except json.JSONDecodeError as exc:
        raise BundleboundError(f"{path} is not valid JSON: {exc}") from exc
    return data


_NUM_RE = re.compile(
    r"(?P<prefix>(?:A\$|US\$|\$|€|£|¥|₹|USD\s|AUD\s|EUR\s|GBP\s)?)\s*"
    r"(?P<sign>[-−]?)"
    r"(?P<num>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
    r"(?P<pct>\s*%(?!\w)|\s*percent\b|\s*per\s+cent)?"
    r"(?P<scale>\s*(?:thousand|million|millions|billion|billions|trillion|bn)|\s?[kmbt](?![A-Za-z]))?"
    r"(?P<unit>\s*(?:kilometres|kilometers|kilometre|kilometer|kg|km|kgs|miles|"
    r"kilograms|kilogram|grams|tonnes|tons|litres|liters|hours|days|weeks|months|"
    r"years|people|users|records|statements|widgets|reports|bps|bvs|fte))?")


def parse_quantity_text(text: str, start: int = 0) -> list[Quantity]:
    """Extract typed quantities from a string, preserving units/currency/sign."""
    out: list[Quantity] = []
    text = fold(text)
    for m in _NUM_RE.finditer(text):
        raw_num = m.group("num")
        raw = text[m.start():m.end()].strip()
        if not raw_num:
            continue
        # Avoid matching a digit that is part of a date/identifier/word,
        # a clock time (09:12) or a dotted release/version number (2026.10.3).
        # Lead whitespace is part of the regex match, so check against the
        # first non-space character (the prefix/sign/number).
        raw_match = m.group(0)
        core_offset = len(raw_match) - len(raw_match.lstrip())
        core_start = m.start() + core_offset
        before = text[core_start - 1] if core_start > 0 else ""
        after = text[m.end()] if m.end() < len(text) else ""
        if (before and before in "./_") or (after and after in "_/"):
            continue
        if before and (before.isalpha() or before.isdigit()):
            # Part of a word/identifier/gene name (Th2, p53, APOE4, CX3CR1).
            continue
        if after == ":" and text[m.end() + 1:m.end() + 3].isdigit():
            continue
        if (before == ":" and m.start() >= 3
                and text[m.start() - 3:m.start() - 1].isdigit()):
            continue
        if raw_num.startswith(".") and before.isdigit():
            continue
        if after == "." and m.end() + 1 < len(text) and text[m.end() + 1].isdigit():
            continue
        try:
            value = Decimal(raw_num.replace(",", ""))
        except InvalidOperation:
            continue
        prefix = m.group("prefix").strip()
        currency = None
        for sym in sorted(_CURRENCY_SYMBOLS, key=len, reverse=True):
            code = _CURRENCY_SYMBOLS[sym]
            if prefix.endswith(sym):
                currency = code
                break
        if currency is None:
            up = prefix.strip().upper()
            if up in _CURRENCY_CODES:
                currency = up
        scale_word = (m.group("scale") or "").strip().lower()
        scale = _SCALES.get(scale_word, 1)
        unit = (m.group("unit") or "").strip().lower() or None
        if unit in ("kgs",):
            unit = "kg"
        sign = -1 if m.group("sign") in ("-", "\u2212") else 1
        # Accounting notation "(1,234)" is handled by the caller passing text
        # without the parens; detect here when both are adjacent.
        if m.start() >= 1 and text[m.start() - 1] == "(" and after == ")":
            sign = -1
        out.append(Quantity(
            value=value, raw=raw, currency=currency, unit=unit, sign=sign,
            scale=scale, percent=bool(m.group("pct")),
            span=Span(start + m.start(), start + m.end())))
    for m in _WORD_NUMBER_RE.finditer(text):
        phrase = m.group(0)
        if any(q.span and q.span.start < m.end() and m.start() < q.span.end
               for q in out):
            continue
        value = _parse_word_number(phrase)
        if value is None:
            continue
        leading = text[:m.start()].rstrip()
        prev_words = re.findall(r"[a-z]+", leading[-40:].lower())
        previous = prev_words[-1] if prev_words else ""
        if (value <= 20 and previous in {
                "round", "phase", "stage", "step", "section", "part", "chapter",
                "level", "tier", "version", "number", "no"}):
            continue
        tail = text[m.end():]
        unit_match = re.match(r"\s+([A-Za-z]+)", tail)
        unit = unit_match.group(1).lower() if unit_match else None
        if unit not in _UNITS:
            unit = None
        pct_match = re.match(r"\s*(?:%|percent\b|per\s+cent\b)", tail, re.I)
        out.append(Quantity(
            value=Decimal(value), raw=phrase, unit=unit,
            percent=bool(pct_match),
            span=Span(start + m.start(), start + m.end())))
    out.sort(key=lambda q: q.span.start if q.span else 0)
    return out


_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                 "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                 "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
                 "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
                 "nineteen": 19, "twenty": 20}
_WORD_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
               "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_WORD_NUMBER_RE = re.compile(
    r"\b(?:(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"
    r"(?:[\s-]+(?:and[\s-]+)?(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|million|billion|trillion))*)\b", re.I)


def _parse_word_number(phrase: str) -> int | None:
    """Parse a compound English number phrase such as 'four thousand'."""
    total = 0
    current = 0
    saw_token = False
    for token in re.split(r"[\s-]+", phrase.lower()):
        if not token or token == "and":
            continue
        saw_token = True
        if token in _NUMBER_WORDS:
            current += _NUMBER_WORDS[token]
        elif token in _WORD_TENS:
            current += _WORD_TENS[token]
        elif token == "hundred":
            current = (current or 1) * 100
        elif token in ("thousand", "million", "billion", "trillion"):
            total += (current or 1) * _SCALES[token]
            current = 0
        else:
            return None
    return total + current if saw_token else None


_NUMBER_RE = re.compile(r"(?<![\w./-])\d{4}(?![\w./-])")


def parse_dates(text: str, start: int = 0) -> list[Temporal]:
    """Extract dates and reporting periods with stable ISO canonical form."""
    text = fold(text)
    found: list[Temporal] = []

    def add(raw: str, y: int, mo: int, d: int, gran: str, idx: int,
            period: str | None = None):
        try:
            import datetime
            canonical = datetime.date(y, mo, d).isoformat() if gran == "day" else (
                f"{y:04d}-{mo:02d}" if gran == "month" else f"{y:04d}")
        except ValueError:
            return
        found.append(Temporal(raw=raw, iso=canonical, year=y, month=mo, day=d,
                              granularity=gran, period=period,
                              span=Span(start + idx, start + idx + len(raw))))

    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        add(m.group(0), int(m[1]), int(m[2]), int(m[3]), "day", m.start())
    for m in re.finditer(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})\b", text):
        mo = MONTHS.get(m[2].lower());
        if mo:
            add(m.group(0), int(m[3]), mo, int(m[1]), "day", m.start())
    for m in re.finditer(r"\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b", text):
        mo = MONTHS.get(m[1].lower());
        if mo:
            add(m.group(0), int(m[3]), mo, int(m[2]), "day", m.start())
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        first, second = int(m[1]), int(m[2])
        # Day first by default; when only the second number can be a day,
        # read US-style month/day so 12/25/2024 is not silently dropped.
        day, month = (second, first) if second > 12 >= first else (first, second)
        add(m.group(0), int(m[3]), month, day, "day", m.start())
    for m in re.finditer(r"\b([A-Za-z]{3,9})\s+(\d{4})\b", text):
        mo = MONTHS.get(m[1].lower())
        span = Span(start + m.start(), start + m.end())
        covered = any(t.span.start <= span.start and span.end <= t.span.end for t in found)
        if mo and not covered:
            found.append(Temporal(raw=m.group(0), iso=f"{int(m[2]):04d}-{mo:02d}",
                                  year=int(m[2]), month=mo, granularity="month",
                                  span=span))
    # A two-year financial year ("FY2025-26") is one period, not "FY2025".
    fy_ranges: list[tuple[int, int]] = []
    for m in re.finditer(r"\bFY\s*(20\d{2})\s*[-/]\s*(\d{2})\b", text, re.I):
        first = int(m[1])
        second = first // 100 * 100 + int(m[2])
        fy_ranges.append((start + m.start(), start + m.end()))
        found.append(Temporal(raw=m.group(0), year=first, granularity="period",
                              period=f"FY{first}-{second % 100:02d}",
                              span=Span(start + m.start(), start + m.end())))
    for m in re.finditer(r"\b(20\d{2})[- ]?(Q[1-4]|H[12]|FY)\b", text, re.I):
        period = f"{m[1]} {m[2].upper()}"
        found.append(Temporal(raw=m.group(0), year=int(m[1]),
                              granularity="period", period=period,
                              span=Span(start + m.start(), start + m.end())))
    for m in re.finditer(r"\b(FY|Q[1-4]|H[12])\s*(20\d{2})\b", text, re.I):
        if any(a <= start + m.start() and start + m.end() <= b for a, b in fy_ranges):
            continue
        period = f"{m[2]} {m[1].upper()}"
        found.append(Temporal(raw=m.group(0), year=int(m[2]),
                              granularity="period", period=period,
                              span=Span(start + m.start(), start + m.end())))
    for m in re.finditer(r"\b(?:calendar|financial|fiscal|reporting)\s+year\s+(20\d{2})\b",
                         text, re.I):
        y = int(m[1]);
        period = f"FY{y}"
        found.append(Temporal(raw=m.group(0), year=y, granularity="period",
                              period=period,
                              span=Span(start + m.start(), start + m.end())))
    # "year ended 31 December 2025"
    for m in re.finditer(r"\byear\s+ended\s+(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", text, re.I):
        for t in parse_dates(m.group(1), 0):
            found.append(Temporal(raw=m.group(0), iso=t.iso, year=t.year,
                                  month=t.month, day=t.day, granularity="day",
                                  period=f"year ended {t.iso}",
                                  span=Span(start + m.start(), start + m.end())))
    # A bare year after a preposition ("in 2028", "by 2029") is a period.
    for m in re.finditer(
            r"\b(?:in|by|since|during|until|before|after|from)\s+(20\d{2})\b",
            text, re.I):
        span = Span(start + m.start(), start + m.end())
        if any(t.span and t.span.start <= span.start and span.end <= t.span.end
               for t in found):
            continue
        found.append(Temporal(raw=m.group(0), year=int(m[1]),
                              granularity="year", period=m[1], span=span))
    # Clock times ("09:14 UTC", "9:14") are checkable temporal claims.
    for m in re.finditer(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)", text):
        hour, minute = int(m[1]), int(m[2])
        second = int(m[3]) if m[3] else None
        if hour > 23 or minute > 59 or (second is not None and second > 59):
            continue
        canonical = f"{hour:02d}:{minute:02d}" + (
            f":{second:02d}" if second is not None else "")
        found.append(Temporal(raw=m.group(0), granularity="time",
                              period=canonical,
                              span=Span(start + m.start(), start + m.end())))
    # De-duplicate identical spans.
    unique: dict[tuple, Temporal] = {}
    for t in found:
        key = (t.span.start, t.span.end, t.canonical)
        unique.setdefault(key, t)
    return sorted(unique.values(), key=lambda t: t.span.start)


def sentence_split(text: str) -> list[tuple[str, int, int]]:
    """Split into sentences without breaking decimals or common abbreviations."""
    protected = re.sub(r"\b(e\.g|i\.e|vs|etc|Dr|Mr|Ms|Prof|No|Fig|approx)\.",
                       lambda m: m.group(0).replace(".", "\u0001"), text)
    starts = [0]
    for i, ch in enumerate(protected):
        if ch in ".!?" and (i + 1 == len(protected) or protected[i + 1].isspace()):
            j = i + 1
            while j < len(protected) and protected[j].isspace():
                j += 1
            if j < len(protected):
                starts.append(j)
    out = []
    for a, b in zip(starts, starts[1:] + [len(protected)]):
        seg = protected[a:b].replace("\u0001", ".").strip()
        if seg:
            # Convert protected-index offsets back to original offsets.
            lead = len(protected[a:b]) - len(protected[a:b].lstrip())
            trail = len(protected[a:b]) - len(protected[a:b].rstrip())
            out.append((seg, a + lead, b - trail))
    return out


def entity_spans(text: str) -> list[tuple[str, str, Span]]:
    """Conservative proper-noun / organisation extraction (no ML dependency)."""
    out: list[tuple[str, str, Span]] = []
    for m in re.finditer(
        r"\b([A-Z][A-Za-z0-9&'-]*(?:\s+[A-Z][A-Za-z0-9&'-]*){0,3})"
        r"(?=\s+(?:said|reported|announced|published|according to|was|were|is|has|had|plans|"
        r"estimates|expects|recorded|generated|converted|saved|revenue|report|of\b))",
            text):
        out.append((m.group(1), "organisation", Span(m.start(), m.end())))
    for m in re.finditer(r"\b(?:[A-Z][A-Za-z]+\s+){1,3}(?:Act|Authority|Commission|Council|"
                         r"Treasury|Bank|Department|Office|Institute|Government|Ministry)\b",
                         text):
        out.append((m.group(0), "institution", Span(m.start(), m.end())))
    return out


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def safe_relative_path(base: Path, candidate: str) -> Path | None:
    """Resolve a relative link confined to ``base``; None when it escapes."""
    if not candidate or candidate.startswith(("#", "mailto:", "data:")):
        return None
    path_part = candidate.split("#", 1)[0].split("?", 1)[0]
    if not path_part:
        return None
    try:
        target = (base / path_part).resolve()
        base_resolved = base.resolve()
        target.relative_to(base_resolved)
    except (ValueError, OSError):
        return None
    return target
