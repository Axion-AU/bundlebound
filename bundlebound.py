#!/usr/bin/env python3
"""Bundlebound: deterministic agent-output checks against supplied sources.

Stdlib only, offline.

Checks a Markdown document against supplied local sources. It is NOT a
truth oracle: it only reports exact, mechanically checkable mismatches —
quotes not in sources, numbers/dates/percentages not in sources, broken
or changed links (relative files, or a supplied link-status fixture),
table arithmetic, missing citations on numeric claims, and simple
JSON-schema violations. Anything it cannot check offline is reported as
unchecked, never guessed.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

ERROR, WARNING, INFO = "error", "warning", "info"
SEV = {ERROR: 0, WARNING: 1, INFO: 2}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}
for _m in list(MONTHS):
    MONTHS[_m[:3]] = MONTHS[_m]


def finding(sev, check, claim, expected, line, message):
    return {"severity": sev, "check": check, "claim": claim,
            "expected_in_source": expected, "line": line, "message": message}


def normalise_text(s):
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[*_`#>]", "", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def strip_code(text):
    """Blank fenced code and inline code, preserving line numbers."""
    out, in_fence = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            out.append("")
        elif in_fence:
            out.append("")
        else:
            out.append(re.sub(r"`[^`]*`", "", line))
    return out


# ---------- numbers / dates ----------

DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), lambda m: (int(m[1]), int(m[2]), int(m[3]))),
    (re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})\b"),
     lambda m: (int(m[3]), MONTHS.get(m[2].lower(), 0), int(m[1]))),
    (re.compile(r"\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b"),
     lambda m: (int(m[3]), MONTHS.get(m[1].lower(), 0), int(m[2]))),
    # AU day/month/year
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), lambda m: (int(m[3]), int(m[2]), int(m[1]))),
]
NUMBER_RE = re.compile(r"(?<![\w./-])(\$|A\$|US\$)?\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(%|percent|per cent)?(?![\w/-])")


def extract_dates(text):
    found = []  # (iso, raw, span)
    for rx, conv in DATE_PATTERNS:
        for m in rx.finditer(text):
            try:
                y, mo, d = conv(m)
                found.append((date(y, mo, d).isoformat(), m.group(0), m.span()))
            except (ValueError, KeyError):
                pass
    return found


def canon_number(raw):
    v = float(raw.replace(",", ""))
    return str(int(v)) if v == int(v) else str(v)


def extract_numbers(text):
    """Return list of dicts; dates are masked out first so their parts aren't numbers."""
    masked = list(text)
    dates = extract_dates(text)
    for _, _, (a, b) in dates:
        masked[a:b] = " " * (b - a)
    out = []
    for m in NUMBER_RE.finditer("".join(masked)):
        currency, raw, pct = m.group(1), m.group(2), m.group(3)
        out.append({"value": canon_number(raw), "raw": m.group(0).strip(),
                    "kind": "percentage" if pct else ("currency" if currency else "number")})
    return out, dates


# ---------- individual checks ----------

def check_quotes(lines, source_norm):
    out = []
    for i, line in enumerate(lines, 1):
        candidates = []
        if line.strip().startswith(">"):
            candidates.append((line.strip().lstrip(">").strip().strip('"'), ERROR))
        # Inline quotes are often scare quotes / coined phrases, not attributed
        # quotations, so they warn rather than error.
        candidates += [(q, WARNING) for q in re.findall(r'"([^"]{20,})"', line)]
        for q, sev in candidates:
            if q and normalise_text(q) not in source_norm:
                out.append(finding(sev, "quote_not_in_source", q, "verbatim quote in a supplied source",
                                   i, "Quoted text does not appear verbatim in any supplied source."))
    return out


def check_numbers(lines, source_text, exempt_values):
    src_numbers, src_dates = extract_numbers(source_text)
    src_vals = {n["value"] for n in src_numbers}
    src_date_vals = {d[0] for d in src_dates}
    out = []
    for i, line in enumerate(lines, 1):
        if line.strip().startswith("|"):
            continue  # tables handled by arithmetic check; totals are derived
        text = re.sub(r"\[[^\]]*\]\([^)]*\)", "", line)  # drop link text+url
        text = re.sub(r"https?://\S+", "", text)
        numbers, dates = extract_numbers(text)
        for iso, raw, _ in dates:
            if iso not in src_date_vals:
                out.append(finding(ERROR, "date_not_in_source", raw, iso, i,
                                   f"Date {raw} ({iso}) does not appear in any supplied source."))
        for n in numbers:
            if n["value"] in src_vals or n["value"] in exempt_values:
                continue
            if n["kind"] == "number" and "." not in n["value"] and int(n["value"]) <= 10:
                continue  # small counts / list-like numbers: too noisy to flag
            sev = ERROR if n["kind"] in ("percentage", "currency") else WARNING
            out.append(finding(sev, f"{n['kind']}_not_in_source", n["raw"], n["value"], i,
                               f"{n['kind'].capitalize()} {n['raw']} does not appear in any supplied source."))
    return out


def check_links(lines, doc_path, link_fixture):
    out = []
    for i, line in enumerate(lines, 1):
        for text, url in re.findall(r"\[([^\]]*)\]\(([^)\s]+)[^)]*\)", line):
            if url.startswith("#") or url.startswith("mailto:"):
                continue
            if re.match(r"https?://", url):
                info = (link_fixture or {}).get(url)
                if info is None:
                    out.append(finding(INFO, "link_unchecked_offline", url, None, i,
                                       "External link not checked (offline; no fixture entry)."))
                elif int(info.get("status", 200)) >= 400:
                    out.append(finding(ERROR, "link_broken", url, f"HTTP {info['status']}", i,
                                       f"Link '{text}' is broken per fixture (HTTP {info['status']})."))
                elif info.get("final_url") and info["final_url"] != url:
                    out.append(finding(WARNING, "link_changed", url, info["final_url"], i,
                                       f"Link '{text}' now resolves to {info['final_url']} per fixture."))
            else:
                target = (doc_path.parent / url.split("#")[0]).resolve()
                if url.split("#")[0] and not target.exists():
                    out.append(finding(ERROR, "link_broken", url, str(target), i,
                                       f"Relative link '{text}' points to a missing file."))
    return out


def parse_cell(s):
    s = s.strip().replace("$", "").replace(",", "").replace("%", "").replace("*", "")
    try:
        return float(s)
    except ValueError:
        return None


def check_tables(lines):
    out, i = [], 0
    while i < len(lines):
        if lines[i].strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            start = i
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append((i + 1, [c.strip() for c in lines[i].strip().strip("|").split("|")]))
                i += 1
            header, body = rows[0][1], rows[2:]
            if not body:
                continue
            # Column totals: last row labelled Total
            if body[-1][1] and re.search(r"\btotal\b", body[-1][1][0], re.I):
                total_line, total_row = body[-1]
                for col in range(1, len(header)):
                    vals = [parse_cell(r[1][col]) for r in body[:-1] if col < len(r[1])]
                    claimed = parse_cell(total_row[col]) if col < len(total_row) else None
                    if claimed is not None and vals and all(v is not None for v in vals):
                        if abs(sum(vals) - claimed) > 0.011:
                            out.append(finding(ERROR, "table_arithmetic",
                                               f"{header[col]} total = {total_row[col]}",
                                               f"{sum(vals):g}", total_line,
                                               f"Column '{header[col]}' sums to {sum(vals):g}, not {claimed:g}."))
            # Row totals: last column headed Total
            if header and re.search(r"\btotal\b", header[-1], re.I):
                for line_no, row in body:
                    vals = [parse_cell(c) for c in row[1:-1]]
                    claimed = parse_cell(row[-1]) if row else None
                    if claimed is not None and vals and all(v is not None for v in vals):
                        if abs(sum(vals) - claimed) > 0.011:
                            out.append(finding(ERROR, "table_arithmetic",
                                               f"{row[0]} total = {row[-1]}", f"{sum(vals):g}", line_no,
                                               f"Row '{row[0]}' sums to {sum(vals):g}, not {claimed:g}."))
        else:
            i += 1
    return out


CITATION_RE = re.compile(r"(\[[^\]]+\]\([^)]+\)|\[\d+\]|\(source[:\s]|https?://)", re.I)


def check_citations(lines):
    out = []
    for i, line in enumerate(lines, 1):
        if line.strip().startswith(("#", "|", ">", "-", "*")) or not line.strip():
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            numbers, dates = extract_numbers(re.sub(r"\[[^\]]*\]\([^)]*\)", "", sentence))
            strong = [n for n in numbers if n["kind"] in ("percentage", "currency")] or dates
            if strong and not CITATION_RE.search(sentence):
                out.append(finding(WARNING, "citation_missing", sentence.strip()[:160], None, i,
                                   "Numeric/date claim has no citation link or marker in the same sentence."))
    return out


def check_json_schema(data, schema, path="$"):
    """Deliberately tiny JSON-Schema subset: type, required, properties, items, enum."""
    out = []
    t = schema.get("type")
    type_ok = {"object": dict, "array": list, "string": str, "boolean": bool,
               "number": (int, float), "integer": int}.get(t)
    if t and type_ok and not isinstance(data, type_ok) or (t in ("number", "integer") and isinstance(data, bool)):
        return [finding(ERROR, "json_schema", path, t, None,
                        f"{path} should be {t}, got {type(data).__name__}.")]
    if "enum" in schema and data not in schema["enum"]:
        out.append(finding(ERROR, "json_schema", f"{path}={data!r}", str(schema["enum"]), None,
                           f"{path} is not one of {schema['enum']}."))
    if t == "object" and isinstance(data, dict):
        for req in schema.get("required") or []:
            if req not in data:
                out.append(finding(ERROR, "json_schema", f"{path}.{req}", "required", None,
                                   f"Missing required property {path}.{req}."))
        for k, sub in (schema.get("properties") or {}).items():
            if k in data:
                out += check_json_schema(data[k], sub, f"{path}.{k}")
    if t == "array" and isinstance(data, list) and isinstance(schema.get("items"), dict):
        for idx, item in enumerate(data):
            out += check_json_schema(item, schema["items"], f"{path}[{idx}]")
    return out


def check_embedded_json(text, schema):
    out = []
    for block in re.findall(r"```json\s*\n(.*?)```", text, re.S):
        try:
            data = json.loads(block)
        except json.JSONDecodeError as e:
            out.append(finding(ERROR, "json_invalid", block.strip()[:120], None, None,
                               f"Embedded JSON block does not parse: {e}"))
            continue
        if schema:
            out += check_json_schema(data, schema)
    return out


# ---------- allowlist (auditable suppression) ----------
# Many currency/date/number "errors" in real documents are own pricing,
# derived figures, illustrative examples and spec values — not factual
# errors. The fix is an explicit,
# scoped, reasoned allowlist. Suppressed findings are never silent: they
# are reported in the report's "allowlisted" list with their entry.

ALLOWLIST_CATEGORIES = {"own_pricing", "derived", "illustrative", "spec",
                        "cited_external", "other"}
ALLOWLIST_KINDS = {"currency", "percentage", "number", "date", "quote"}
ALLOWLIST_KEYS = {"value", "kind", "category", "reason", "scope", "expires",
                  "expiry", "review_date", "added_by", "approved_by", "notes"}


class BundleError(ValueError):
    """Manifest/allowlist configuration error with user-facing guidance."""


def _parse_iso_date(raw, what):
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        raise BundleError(f"{what} must be an ISO date (YYYY-MM-DD), got {raw!r}.")


def parse_allowlist(entries, origin="allowlist"):
    """Validate raw allowlist entries; return parsed entries or raise BundleError."""
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise BundleError(f"{origin}: allowlist must be a JSON list of entries.")
    parsed, seen = [], {}
    for i, e in enumerate(entries):
        where = f"{origin} entry {i + 1}"
        if not isinstance(e, dict):
            raise BundleError(f"{where}: each entry must be an object with "
                              "value, category and reason.")
        unknown = set(e) - ALLOWLIST_KEYS
        if unknown:
            raise BundleError(f"{where}: unknown key(s) {sorted(unknown)}; "
                              f"allowed keys are {sorted(ALLOWLIST_KEYS)}.")
        value = e.get("value")
        if value is None or str(value).strip() == "":
            raise BundleError(f"{where}: 'value' is required (the exact value "
                              "to allow, e.g. \"$490\", \"18%\", \"2027-07-01\").")
        value = str(value).strip()
        if "*" in value or "?" in value:
            raise BundleError(f"{where}: wildcards are not allowed in 'value' "
                              f"({value!r}); allow exact values only, so every "
                              "suppression stays auditable.")
        category = e.get("category")
        if category not in ALLOWLIST_CATEGORIES:
            raise BundleError(f"{where}: 'category' must be one of "
                              f"{sorted(ALLOWLIST_CATEGORIES)}, got {category!r}.")
        reason = e.get("reason")
        if not reason or not str(reason).strip():
            raise BundleError(f"{where}: 'reason' is required — say why this "
                              "value is legitimately not in the sources "
                              "(own pricing, derived figure, example, spec…).")
        kind = e.get("kind")
        if kind is not None and kind not in ALLOWLIST_KINDS:
            raise BundleError(f"{where}: 'kind' must be one of "
                              f"{sorted(ALLOWLIST_KINDS)}, got {kind!r}.")
        # Canonicalise the value and infer kind when not declared.
        dates = extract_dates(value)
        numbers, _ = extract_numbers(value)
        if kind == "date" or (kind is None and dates and dates[0][1] == value):
            if not dates:
                raise BundleError(f"{where}: value {value!r} is not a recognisable date.")
            kind, canonical = "date", dates[0][0]
        elif kind == "quote" or (kind is None and not numbers):
            kind, canonical = "quote", normalise_text(value)
        else:
            if not numbers:
                raise BundleError(f"{where}: value {value!r} has no number to allow.")
            inferred = numbers[0]["kind"]
            if kind is None:
                kind = inferred
            elif kind != inferred and not (kind == "number" and inferred == "number"):
                raise BundleError(f"{where}: kind {kind!r} does not match value "
                                  f"{value!r} (looks like {inferred!r}); write the "
                                  "value with its $/% sign or fix the kind.")
            canonical = numbers[0]["value"]
        scope = e.get("scope") or {}
        if not isinstance(scope, dict) or set(scope) - {"documents", "line_contains"}:
            raise BundleError(f"{where}: 'scope' may only contain 'documents' "
                              "(list of filename globs) and/or 'line_contains' (text).")
        scope_docs = scope.get("documents") or []
        if not isinstance(scope_docs, list) or not all(isinstance(d, str) for d in scope_docs):
            raise BundleError(f"{where}: scope.documents must be a list of filename globs.")
        expires_raw = e.get("expires", e.get("expiry"))
        entry = {
            "index": i, "origin": origin, "value": value, "kind": kind,
            "canonical": canonical, "category": category,
            "reason": str(reason).strip(),
            "scope_documents": scope_docs,
            "scope_line_contains": scope.get("line_contains"),
            "expires": _parse_iso_date(expires_raw, f"{where} 'expires'") if expires_raw else None,
            "review_date": _parse_iso_date(e["review_date"], f"{where} 'review_date'")
                           if e.get("review_date") else None,
            "added_by": e.get("added_by"), "approved_by": e.get("approved_by"),
        }
        key = (kind, canonical, tuple(scope_docs), entry["scope_line_contains"])
        if key in seen:
            raise BundleError(f"{where}: duplicate of entry {seen[key] + 1} "
                              f"({kind} {value!r} with the same scope); remove one.")
        seen[key] = i
        parsed.append(entry)
    return parsed


def _entry_scope_matches(entry, doc_path, line_text):
    if entry["scope_documents"]:
        names = [Path(doc_path).name, str(doc_path)]
        if not any(fnmatch.fnmatch(n, pat) for pat in entry["scope_documents"] for n in names):
            return False
    if entry["scope_line_contains"]:
        if entry["scope_line_contains"].lower() not in (line_text or "").lower():
            return False
    return True


def _finding_kind_canonical(f):
    check = f["check"]
    for kind in ("currency", "percentage", "number", "date"):
        if check == f"{kind}_not_in_source":
            return kind, f["expected_in_source"]
    if check == "quote_not_in_source":
        return "quote", normalise_text(f["claim"] or "")
    return None, None


def _entry_public(entry):
    return {"value": entry["value"], "kind": entry["kind"],
            "category": entry["category"], "reason": entry["reason"],
            "scope_documents": entry["scope_documents"],
            "scope_line_contains": entry["scope_line_contains"],
            "expires": entry["expires"].isoformat() if entry["expires"] else None,
            "review_date": entry["review_date"].isoformat() if entry["review_date"] else None,
            "added_by": entry["added_by"], "approved_by": entry["approved_by"]}


def apply_allowlist(findings, entries, doc_path, lines, today=None):
    """Partition findings into (kept, allowlisted, extra_audit_findings).

    A finding is suppressed only by an explicit, in-scope, unexpired entry,
    and every suppression is returned in `allowlisted` — never silent.
    Expired entries do not suppress; overdue reviews and unused entries
    are reported so the allowlist cannot quietly rot or grow too broad.
    """
    today = today or date.today()
    if not entries:
        return findings, [], []
    kept, allowlisted, used, expired_hit, review_hit = [], [], set(), set(), set()

    def match(kind, canonical, line_text):
        """Return (valid_entry, expired_entry) matching kind/value/scope."""
        valid = expired = None
        for entry in entries:
            if entry["kind"] != kind or entry["canonical"] != canonical:
                continue
            if not _entry_scope_matches(entry, doc_path, line_text):
                continue
            if entry["expires"] and entry["expires"] < today:
                expired = expired or entry
            else:
                valid = valid or entry
        return valid, expired

    for f in findings:
        line_text = lines[f["line"] - 1] if f.get("line") and f["line"] <= len(lines) else ""
        if f["check"] == "citation_missing":
            # Suppress only when every strong value in the sentence is
            # explicitly allowlisted (e.g. own pricing needs no citation).
            numbers, dates = extract_numbers(re.sub(r"\[[^\]]*\]\([^)]*\)", "", f["claim"] or ""))
            strong = [(n["kind"], n["value"]) for n in numbers
                      if n["kind"] in ("percentage", "currency")]
            strong += [("date", iso) for iso, _, _ in dates]
            matched = [match(k, v, line_text) for k, v in strong]
            if strong and all(valid for valid, _ in matched):
                used.update(valid["index"] for valid, _ in matched)
                review_hit.update(valid["index"] for valid, _ in matched
                                  if valid["review_date"] and valid["review_date"] < today)
                allowlisted.append({**f, "allowlist": [_entry_public(v) for v, _ in matched]})
            else:
                expired_hit.update(exp["index"] for _, exp in matched if exp)
                kept.append(f)
            continue
        kind, canonical = _finding_kind_canonical(f)
        if kind is None:
            kept.append(f)
            continue
        valid, expired = match(kind, canonical, line_text)
        if valid:
            used.add(valid["index"])
            if valid["review_date"] and valid["review_date"] < today:
                review_hit.add(valid["index"])
            allowlisted.append({**f, "allowlist": _entry_public(valid)})
        else:
            if expired:
                expired_hit.add(expired["index"])
            kept.append(f)

    extra = []
    for entry in entries:
        if not _entry_scope_matches(entry, doc_path, entry["scope_line_contains"] or ""):
            continue  # scoped to other documents: not this report's business
        if entry["expires"] and entry["expires"] < today:
            extra.append(finding(WARNING, "allowlist_expired", entry["value"],
                                 entry["expires"].isoformat(), None,
                                 f"Allowlist entry {entry['value']!r} ({entry['category']}) "
                                 f"expired on {entry['expires'].isoformat()} and no longer "
                                 "suppresses findings; renew it with a fresh reason or remove it."))
        elif entry["index"] in review_hit:
            extra.append(finding(WARNING, "allowlist_review_overdue", entry["value"],
                                 entry["review_date"].isoformat(), None,
                                 f"Allowlist entry {entry['value']!r} ({entry['category']}) was "
                                 f"due for review on {entry['review_date'].isoformat()}; it still "
                                 "suppresses findings, but should be re-checked."))
        elif entry["index"] not in used and entry["index"] not in expired_hit:
            extra.append(finding(INFO, "allowlist_unused", entry["value"], None, None,
                                 f"Allowlist entry {entry['value']!r} ({entry['category']}: "
                                 f"{entry['reason']}) matched nothing in this document; "
                                 "scope it to the documents that need it or remove it."))
    return kept, allowlisted, extra


def load_allowlist_file(path):
    p = Path(path)
    if not p.exists():
        raise BundleError(f"allowlist file not found: {path}. Create it as a JSON "
                          "list of {value, category, reason} entries, or remove "
                          "the --allowlist flag.")
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError as e:
        raise BundleError(f"allowlist file {path} is not valid JSON: {e}")
    if isinstance(data, dict):
        data = data.get("allowlist", data.get("entries"))
    return parse_allowlist(data, origin=str(path))


# ---------- source bundles (manifest onboarding) ----------
# A bundle declares, in one auditable file, which documents to check,
# which local source files they are checked against, which external
# sources are cited by URL (recorded as citations only — never fetched),
# and the allowlist. Missing files are a clear, collected error, because
# a wrong/empty bundle is the main source of false signal.

BUNDLE_KEYS = {"version", "name", "description", "owner", "created", "notes",
               "documents", "sources", "links", "schema", "allowlist",
               "allowlist_file", "allow_no_sources"}
SOURCE_KEYS = {"path", "url", "title", "role", "accessed", "notes"}
DOCUMENT_KEYS = {"path", "id", "sources", "allowlist"}


def _parse_source_entries(raw, base_dir, where, missing):
    """Return (file_paths, external_sources); append problems to `missing`."""
    files, external = [], []
    if not isinstance(raw, list):
        raise BundleError(f"{where}: 'sources' must be a list of file paths and/or "
                          "{\"url\": …} citation entries.")
    for i, entry in enumerate(raw):
        if isinstance(entry, str):
            entry = {"path": entry}
        if not isinstance(entry, dict) or set(entry) - SOURCE_KEYS:
            raise BundleError(f"{where} source {i + 1}: use a path string or an object "
                              f"with keys from {sorted(SOURCE_KEYS)}.")
        has_path, has_url = bool(entry.get("path")), bool(entry.get("url"))
        if has_path == has_url:
            raise BundleError(f"{where} source {i + 1}: give exactly one of 'path' "
                              "(local file, checked) or 'url' (citation only, never fetched).")
        if has_url:
            url = str(entry["url"])
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise BundleError(f"{where} source {i + 1}: url {url!r} is not an http(s) URL.")
            external.append({"url": url, "title": entry.get("title"),
                             "role": entry.get("role"), "accessed": entry.get("accessed"),
                             "fetched": False})
        else:
            p = (base_dir / entry["path"]).resolve() if not Path(entry["path"]).is_absolute() \
                else Path(entry["path"])
            if not p.is_file():
                missing.append(f"source file not found: {entry['path']} "
                               f"(looked for {p}) — add the file, fix the path, "
                               "or remove the entry; claims citing it are unchecked")
            else:
                files.append(p)
    return files, external


def load_bundle(bundle_path):
    """Load and validate a bundle manifest. Raises BundleError with guidance."""
    bp = Path(bundle_path)
    if not bp.is_file():
        raise BundleError(f"bundle manifest not found: {bundle_path}. Create one with "
                          "--init-bundle, or check the path.")
    try:
        data = json.loads(bp.read_text())
    except json.JSONDecodeError as e:
        raise BundleError(f"bundle manifest {bundle_path} is not valid JSON: {e}")
    if not isinstance(data, dict):
        raise BundleError(f"bundle manifest {bundle_path} must be a JSON object.")
    unknown = set(data) - BUNDLE_KEYS
    if unknown:
        raise BundleError(f"bundle manifest: unknown key(s) {sorted(unknown)}; "
                          f"allowed keys are {sorted(BUNDLE_KEYS)}.")
    if data.get("version", 1) != 1:
        raise BundleError(f"bundle manifest: unsupported version {data.get('version')!r} (expected 1).")
    base = bp.resolve().parent
    missing = []

    _raw_docs_peek = data.get("documents")
    _all_docs_have_sources = (
        isinstance(_raw_docs_peek, list) and bool(_raw_docs_peek) and
        all(isinstance(d, dict) and "sources" in d for d in _raw_docs_peek))
    if "sources" not in data and _all_docs_have_sources:
        data = {**data, "sources": []}  # per-document sources carry the bundle
    if "sources" not in data:
        raise BundleError("bundle manifest: 'sources' is required. List the local source "
                          "files the documents should be checked against (and/or {\"url\": …} "
                          "citations, which are recorded but never fetched). Without sources, "
                          "quote/number/date claims are unchecked — set \"allow_no_sources\": true "
                          "with \"sources\": [] only if that is deliberate.")
    bundle_files, bundle_external = _parse_source_entries(data["sources"], base, "bundle", missing)
    if not data["sources"] and not data.get("allow_no_sources") and not _all_docs_have_sources:
        raise BundleError("bundle manifest: 'sources' is empty, so quote/number/date claims "
                          "would be unchecked. Add source files, or set \"allow_no_sources\": true "
                          "to acknowledge that deliberately.")

    # Bundle-level allowlist (inline and/or file).
    allowlist_raw = list(data.get("allowlist") or [])
    if data.get("allowlist_file"):
        af = base / data["allowlist_file"]
        if not af.is_file():
            missing.append(f"allowlist file not found: {data['allowlist_file']} "
                           f"(looked for {af.resolve()})")
        else:
            # Read raw entries so bundle + file entries validate together.
            raw_file = json.loads(af.read_text())
            if isinstance(raw_file, dict):
                raw_file = raw_file.get("allowlist", raw_file.get("entries"))
            if not isinstance(raw_file, list):
                raise BundleError(f"allowlist file {data['allowlist_file']} must contain a JSON list.")
            allowlist_raw += raw_file
    bundle_allowlist = parse_allowlist(allowlist_raw, origin=f"{bp.name} allowlist")

    link_fixture = schema = None
    for key in ("links", "schema"):
        if data.get(key):
            p = base / data[key]
            if not p.is_file():
                missing.append(f"{key} file not found: {data[key]} (looked for {p.resolve()})")
            elif key == "links":
                link_fixture = json.loads(p.read_text())
            else:
                schema = json.loads(p.read_text())

    raw_docs = data.get("documents")
    if not isinstance(raw_docs, list) or not raw_docs:
        raise BundleError("bundle manifest: 'documents' must be a non-empty list of "
                          "Markdown files to check.")
    documents = []
    for i, entry in enumerate(raw_docs):
        if isinstance(entry, str):
            entry = {"path": entry}
        if not isinstance(entry, dict) or set(entry) - DOCUMENT_KEYS or not entry.get("path"):
            raise BundleError(f"bundle document {i + 1}: use a path string or an object "
                              f"with 'path' and optional {sorted(DOCUMENT_KEYS - {'path'})}.")
        doc_path = (base / entry["path"]).resolve() if not Path(entry["path"]).is_absolute() \
            else Path(entry["path"])
        if not doc_path.is_file():
            missing.append(f"document not found: {entry['path']} (looked for {doc_path})")
        if "sources" in entry:
            files, external = _parse_source_entries(entry["sources"], base,
                                                    f"document {entry['path']}", missing)
            if not entry["sources"] and not data.get("allow_no_sources"):
                raise BundleError(f"document {entry['path']}: 'sources' is empty; add sources "
                                  "or set \"allow_no_sources\": true in the bundle.")
        else:
            files, external = bundle_files, bundle_external
        doc_allowlist = bundle_allowlist + parse_allowlist(
            entry.get("allowlist"), origin=f"{entry['path']} allowlist")
        # Re-index the combined list and reject cross-level duplicates.
        combined_keys = set()
        for idx, e in enumerate(doc_allowlist):
            e = dict(e, index=idx)
            doc_allowlist[idx] = e
            key = (e["kind"], e["canonical"], tuple(e["scope_documents"]),
                   e["scope_line_contains"])
            if key in combined_keys:
                raise BundleError(f"allowlist: duplicate entry for {e['kind']} "
                                  f"{e['value']!r} with the same scope across bundle "
                                  f"and document {entry['path']} entries; remove one.")
            combined_keys.add(key)
        documents.append({"path": doc_path, "id": entry.get("id"),
                          "source_paths": files, "external_sources": external,
                          "allowlist": doc_allowlist})

    if missing:
        raise BundleError("bundle is incomplete — fix these before trusting any result:\n- "
                          + "\n- ".join(missing))
    meta = {k: data.get(k) for k in ("name", "description", "owner", "created", "notes")
            if data.get(k) is not None}
    meta["manifest"] = str(bp)
    return {"meta": meta, "documents": documents,
            "link_fixture": link_fixture, "schema": schema}


def verify_bundle(bundle_path):
    bundle = load_bundle(bundle_path)
    reports = [verify(d["path"], d["source_paths"], bundle["link_fixture"],
                      bundle["schema"], allowlist=d["allowlist"],
                      external_sources=d["external_sources"],
                      bundle_meta=bundle["meta"])
               for d in bundle["documents"]]
    counts = {s: sum(r["counts"][s] for r in reports) for s in (*SEV, "allowlisted")}
    return {"bundle": bundle["meta"], "counts": counts, "reports": reports,
            "note": "Deterministic checks only; not a truth oracle. External URL "
                    "sources are citations only and were not fetched."}


def init_bundle(path, documents=None, sources=None):
    """Write a starter manifest; refuse to overwrite an existing file."""
    p = Path(path)
    if p.exists():
        raise BundleError(f"refusing to overwrite existing file: {path}. "
                          "Edit it directly or choose another path.")
    template = {
        "version": 1,
        "name": "my-source-bundle",
        "description": "Documents checked against the sources they were written from.",
        "notes": ("Paths are relative to this file. 'sources' files are checked locally; "
                  "{\"url\": …} entries are citations only and are never fetched. "
                  "Allowlist entries look like {\"value\": \"$490\", \"category\": \"own_pricing\", "
                  "\"reason\": \"our proposed price, not a sourced claim\", "
                  "\"scope\": {\"documents\": [\"pricing.md\"]}, \"review_date\": \"2027-01-31\"} — "
                  "reason is required, scope and expiry/review_date are optional, and every "
                  "suppressed finding is reported as allowlisted, never silently dropped."),
        "documents": documents or ["report.md"],
        "sources": sources or [
            {"path": "sources/notes.md", "role": "primary source notes"},
            {"url": "https://example.com/source-page", "title": "Cited page (not fetched)"},
        ],
        "allowlist": [],
    }
    p.write_text(json.dumps(template, indent=2) + "\n")
    return p


def verify(doc_path: Path, source_paths, link_fixture=None, schema=None,
           allowlist=None, external_sources=None, bundle_meta=None):
    text = doc_path.read_text()
    lines = strip_code(text)
    source_text = "\n".join(Path(p).read_text() for p in source_paths)
    # Table totals that check out are derived values, exempt from source matching.
    table_findings = check_tables(lines)
    findings = []
    findings += check_links(lines, doc_path, link_fixture)
    findings += table_findings
    findings += check_embedded_json(text, schema)
    findings += check_citations(lines)  # needs no sources; never skip silently
    if source_paths:
        findings += check_quotes(lines, normalise_text(source_text))
        findings += check_numbers(lines, source_text, exempt_values=set())
    else:
        findings.append(finding(INFO, "sources_not_supplied", None, None, None,
                                "No sources supplied: quote and number/date/currency "
                                "checks were not run and those claims are unchecked."))
    for ext in external_sources or []:
        findings.append(finding(INFO, "external_source_not_fetched", ext["url"], None, None,
                                "External source cited by URL only; it was not fetched "
                                "(offline by design), so claims sourced from it are "
                                "unchecked unless allowlisted with a reason."))
    # Allowlist: raw entries are validated here; bundle loading passes
    # already-parsed entries (recognisable by their canonical value).
    if allowlist and isinstance(allowlist[0], dict) and "canonical" in allowlist[0]:
        entries = allowlist
    else:
        entries = parse_allowlist(allowlist)
    findings, allowlisted, audit = apply_allowlist(findings, entries, doc_path, lines)
    findings += audit

    def dedupe(items):
        deduped, seen = [], {}
        for f in items:
            key = (f["check"], f["severity"], f["claim"])
            if f["claim"] and key in seen:
                seen[key]["occurrences"] = seen[key].get("occurrences", 1) + 1
            else:
                seen[key] = f
                deduped.append(f)
        return deduped

    findings = dedupe(findings)
    allowlisted = dedupe(allowlisted)
    findings.sort(key=lambda f: (SEV[f["severity"]], f["line"] or 0, f["check"]))
    allowlisted.sort(key=lambda f: (SEV[f["severity"]], f["line"] or 0, f["check"]))
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in SEV}
    counts["allowlisted"] = len(allowlisted)
    report = {"document": str(doc_path), "sources": [str(p) for p in source_paths],
              "external_sources": external_sources or [],
              "counts": counts, "findings": findings, "allowlisted": allowlisted,
              "note": "Deterministic checks only; not a truth oracle. Unchecked items "
                      "are labelled info. Allowlisted findings were suppressed only by "
                      "explicit, reasoned entries and are listed, never silent."}
    if bundle_meta:
        report["bundle"] = bundle_meta
    return report


def render_markdown(report):
    c = report["counts"]
    lines = ["# Bundlebound report", "",
             f"**{c[ERROR]} errors · {c[WARNING]} warnings · {c[INFO]} info · "
             f"{c.get('allowlisted', 0)} allowlisted**", "",
             f"Document: `{report['document']}`", "",
             f"_{report['note']}_", ""]
    if not report["findings"]:
        lines.append("No findings.")
    for f in report["findings"]:
        loc = f"line {f['line']}" if f["line"] else "document"
        occ = f" (×{f['occurrences']})" if f.get("occurrences") else ""
        lines.append(f"- **{f['severity']}** ({f['check']}, {loc}){occ}: {f['message']} Claim: `{f['claim']}`")
    if report.get("allowlisted"):
        lines += ["", "## Allowlisted (suppressed by explicit entry, shown for audit)", ""]
        for f in report["allowlisted"]:
            loc = f"line {f['line']}" if f["line"] else "document"
            occ = f" (×{f['occurrences']})" if f.get("occurrences") else ""
            entries = f["allowlist"] if isinstance(f["allowlist"], list) else [f["allowlist"]]
            why = "; ".join(f"{e['category']}: {e['reason']}"
                            + (f" (expires {e['expires']})" if e.get("expires") else "")
                            + (f" (review {e['review_date']})" if e.get("review_date") else "")
                            for e in entries)
            lines.append(f"- ~~{f['severity']}~~ ({f['check']}, {loc}){occ}: "
                         f"Claim: `{f['claim']}` — allowlisted because {why}")
    return "\n".join(lines) + "\n"


def render_bundle_markdown(report):
    c = report["counts"]
    name = report["bundle"].get("name") or report["bundle"].get("manifest")
    lines = [f"# Bundlebound report — bundle: {name}", "",
             f"**{c[ERROR]} errors · {c[WARNING]} warnings · {c[INFO]} info · "
             f"{c.get('allowlisted', 0)} allowlisted** across "
             f"{len(report['reports'])} document(s)", "",
             f"_{report['note']}_", ""]
    for r in report["reports"]:
        lines.append(render_markdown(r))
        lines.append("---\n")
    return "\n".join(lines)



def parse_list_input(value):
    """Parse a GitHub Action list input into file paths.

    Accepts either newline-separated entries (one path per line, so paths
    may contain spaces) or space-separated entries on a single line.
    Blank entries are ignored.
    """
    if not value:
        return []
    text = str(value).strip()
    if not text:
        return []
    if "\n" in text:
        return [line.strip() for line in text.splitlines() if line.strip()]
    return text.split()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--doc", help="Markdown document to check (or use --bundle)")
    ap.add_argument("--bundle", help="source-bundle manifest JSON declaring documents, "
                                     "sources (files and/or URL citations), and allowlist")
    ap.add_argument("--init-bundle", metavar="PATH",
                    help="write a starter bundle manifest to PATH (refuses to overwrite); "
                         "--doc/--source values seed its documents/sources")
    ap.add_argument("--source", action="append", default=[], help="local source file (repeatable)")
    ap.add_argument("--sources-input", default="",
                    help="source files as one string: newline-separated (one path per "
                         "line) or space-separated; used by the GitHub Action")
    ap.add_argument("--allowlist", help="JSON allowlist file: [{value, category, reason, "
                                        "scope?, expires?, review_date?}]")
    ap.add_argument("--links", help="JSON fixture mapping URL -> {status, final_url}")
    ap.add_argument("--schema", help="simple JSON schema for embedded ```json blocks")
    ap.add_argument("--json-file", help="also validate this JSON file against --schema")
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--out")
    ap.add_argument("--fail-on", choices=("error", "warning", "never"), default="error")
    args = ap.parse_args(argv)
    args.source = list(args.source) + parse_list_input(args.sources_input)
    try:
        if args.init_bundle:
            if args.bundle:
                raise BundleError("--init-bundle cannot be combined with --bundle.")
            p = init_bundle(args.init_bundle,
                            documents=[args.doc] if args.doc else None,
                            sources=args.source or None)
            print(f"Wrote starter bundle manifest to {p}. Edit its documents/sources, "
                  f"then run: bundlebound.py --bundle {p}")
            return 0
        if bool(args.doc) == bool(args.bundle):
            raise BundleError("give exactly one of --doc (single document) or "
                              "--bundle (manifest declaring documents and sources). "
                              "New here? Start with --init-bundle bundle.json.")
        if args.bundle and (args.source or args.allowlist or args.links or args.schema):
            raise BundleError("with --bundle, declare sources/allowlist/links/schema in the "
                              "manifest instead of passing --source/--allowlist/--links/--schema.")
        if args.bundle:
            report = verify_bundle(args.bundle)
            all_findings = [f for r in report["reports"] for f in r["findings"]]
            text = (json.dumps(report, indent=2) + "\n" if args.format == "json"
                    else render_bundle_markdown(report))
        else:
            for s in args.source:
                if not Path(s).is_file():
                    raise BundleError(f"source file not found: {s}. Add the file, fix the "
                                      "path, or drop the --source flag (claims will then "
                                      "be reported as unchecked, not passed).")
            if not Path(args.doc).is_file():
                raise BundleError(f"document not found: {args.doc}.")
            link_fixture = json.loads(Path(args.links).read_text()) if args.links else None
            schema = json.loads(Path(args.schema).read_text()) if args.schema else None
            allowlist = load_allowlist_file(args.allowlist) if args.allowlist else None
            report = verify(Path(args.doc), args.source, link_fixture, schema,
                            allowlist=allowlist)
            if args.json_file:
                if not schema:
                    raise ValueError("--json-file needs --schema")
                extra = check_json_schema(json.loads(Path(args.json_file).read_text()), schema)
                report["findings"] += extra
                report["findings"].sort(key=lambda f: (SEV[f["severity"]], f["line"] or 0, f["check"]))
                counts = {s: sum(1 for f in report["findings"] if f["severity"] == s) for s in SEV}
                counts["allowlisted"] = len(report["allowlisted"])
                report["counts"] = counts
            all_findings = report["findings"]
            text = (json.dumps(report, indent=2) + "\n" if args.format == "json"
                    else render_markdown(report))
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.out:
        Path(args.out).write_text(text)
    else:
        sys.stdout.write(text)
    threshold = {"error": 0, "warning": 1, "never": 99}[args.fail_on]
    return 2 if any(SEV[f["severity"]] <= threshold for f in all_findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
