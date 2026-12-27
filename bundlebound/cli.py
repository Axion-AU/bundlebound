"""Command-line interface.  Thin wrapper over :mod:`bundlebound.api`."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .api import (build_context, discover_evidence_files, ingest_document,
                  ingest_sources, load_bundle, report_json, report_markdown,
                  retrieve, verify_bundle, verify_document)
from .models import (BundleboundError, Finding, PolicyDecision, Severity,
                     VerificationNotRun)
from .report import evaluate_policy, merge_policy
from .sarif import report_sarif
from .semantic import ExternalModelProvider, LexicalEntailmentProvider, NullProvider
from .util import load_json_file
from .legacy import parse_list_input


def _policy_from_args(args: argparse.Namespace) -> dict[str, Any]:
    p: dict[str, Any] = {}
    if args.policy:
        loaded = load_json_file(args.policy)
        if not isinstance(loaded, dict):
            raise BundleboundError("--policy must be a JSON object")
        p.update(loaded)
    if args.fail_on == "error":
        p["fail_on_severities"] = ["error"]
    elif args.fail_on == "warning":
        p["fail_on_severities"] = ["error", "warning"]
    elif args.fail_on == "never":
        p["fail_on_severities"] = []
    if args.min_coverage is not None:
        p["min_coverage"] = float(args.min_coverage)
    if args.max_contradictions is not None:
        p["max_contradictions"] = int(args.max_contradictions)
    if args.fail_on_outcomes:
        p["fail_on_outcomes"] = [x.strip() for x in args.fail_on_outcomes.split(",") if x.strip()]
    if args.no_sources_required:
        p["require_sources"] = False
    return p


def _semantic_provider(args: argparse.Namespace):
    # Default is the deterministic, offline lexical provider: it is not an
    # LLM, needs no key or network and is adopted in single-document mode
    # unless --no-adopt-semantic is given.  Explicit "none" disables it.
    if args.semantic == "none":
        return NullProvider()
    if args.semantic in (None, "lexical-local"):
        return LexicalEntailmentProvider()
    if args.semantic == "external":
        return ExternalModelProvider(
            allow_external_transmission=bool(args.allow_external),
            api_key=None, model=args.model or "gpt-4o-mini")
    raise BundleboundError(f"unknown semantic provider: {args.semantic}")


def _init_bundle(path: str, docs: list[str], sources: list[str]) -> int:
    p = Path(path)
    if p.exists():
        raise BundleboundError(f"refusing to overwrite existing file: {path}")
    template = {
        "version": 2,
        "name": "my-evidence-bundle",
        "description": "Documents verified against the evidence they were written from.",
        "documents": docs or ["report.md"],
        "sources": sources or [
            {"path": "sources/notes.md", "role": "primary evidence notes"},
            {"url": "https://example.com/source-page",
             "title": "Cited page (recorded, not fetched)",
             "retrieved_at": "2026-01-15T00:00:00Z", "authority": "secondary"},
        ],
        "policy": {"require_sources": True, "min_coverage": 0.75,
                   "fail_on_outcomes": ["contradicted"],
                   "fail_on_severities": ["error"]},
        "config": {"numeric_tolerance": 0.005},
        "semantic": {"provider": "none", "adopt": False},
        "notes": ("Paths are relative to this file. URL entries are citations only and "
                  "are never fetched. Add reviewer-supplied evidence, then run "
                  "bundlebound.py --bundle bundle.json."),
    }
    p.write_text(json.dumps(template, indent=2) + "\n")
    print(f"Wrote starter bundle manifest to {p}. Edit it, then run: "
          f"bundlebound.py --bundle {p}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="bundlebound",
        description="Production-grade evidence integrity verification.")
    ap.add_argument("--version", action="version", version=f"bundlebound {__version__}")
    ap.add_argument("--doc", help="document to verify (or use --bundle)")
    ap.add_argument("--bundle", help="bundle manifest declaring documents, sources and policy")
    ap.add_argument("--init-bundle", metavar="PATH", help="write a starter bundle manifest")
    ap.add_argument("--source", action="append", default=[],
                    help="local evidence source (repeatable)")
    ap.add_argument("--sources-dir", action="append", default=[],
                    help="evidence folder: every supported file under it is ingested "
                         "recursively in sorted order; hidden files skipped (repeatable)")
    ap.add_argument("--sources-input", default="", help="sources as newline- or space-separated paths")
    ap.add_argument("--source-id", help="explicit id for a single --source/--text input")
    ap.add_argument("--text", help="inline document text instead of --doc")
    formats = {"md": report_markdown, "json": report_json, "sarif": report_sarif}
    ap.add_argument("--format", choices=tuple(formats), default="md")
    ap.add_argument("--out", help="write the report to this file instead of stdout")
    ap.add_argument("--fail-on", choices=("error", "warning", "never"), default="error")
    ap.add_argument("--policy", help="JSON file overriding verification policy")
    ap.add_argument("--min-coverage", type=float, help="minimum mechanical coverage (0-1)")
    ap.add_argument("--max-contradictions", type=int)
    ap.add_argument("--fail-on-outcomes", help="comma-separated outcomes that fail CI")
    ap.add_argument("--no-sources-required", action="store_true",
                    help="allow a run with no evidence (all claims become unchecked)")
    ap.add_argument("--semantic", choices=("none", "lexical-local", "external"),
                    default=None,
                    help="evidence entailment provider (default: lexical-local, "
                         "deterministic and offline; use none for deterministic-only)")
    ap.add_argument("--adopt-semantic", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="adopt evidence-grounded lexical-local judgements into "
                         "single-document claim outcomes (default: true)")
    ap.add_argument("--allow-external", action="store_true",
                    help="explicit opt-in: permit sending document text to a model provider")
    ap.add_argument("--model", help="model name for the external provider")
    ap.add_argument("--links", help="JSON fixture mapping URL to {status, final_url}")
    ap.add_argument("--schema", help="legacy JSON-schema subset (single-document mode)")
    ap.add_argument("--allowlist", help="legacy allowance file (converted to explicit exemptions)")
    ap.add_argument("--json-file", help="legacy standalone JSON file to validate")
    ap.add_argument("--propose-corrections", metavar="PATH",
                    help="write reviewable correction proposals (diff + manual review) to PATH")
    ap.add_argument("--apply-corrections", metavar="PATH",
                    help="apply selected safe corrections from a proposal JSON after explicit opt-in; "
                         "requires --doc and --corrected-out, re-verifies the corrected document")
    ap.add_argument("--corrected-out", metavar="PATH",
                    help="output path for the corrected document (original is never overwritten)")
    ap.add_argument("--select-corrections",
                    help="comma-separated correction ids to apply (default: all safe proposals)")
    ap.add_argument("--retrieve", action="append", default=[],
                    help="pre-generation: retrieve evidence passages for this query")
    ap.add_argument("--context-limit", type=int, default=6)
    ap.add_argument("--max-chars", type=int, default=8000)
    ap.add_argument("--max-bytes", type=int, default=12 * 1024 * 1024)
    ap.add_argument("--fmt", help="document format override (markdown/text/html/csv/json/pdf/docx)")
    args = ap.parse_args(argv)

    try:
        sources = list(args.source) + parse_list_input(args.sources_input)
        if args.init_bundle:
            if args.bundle:
                raise BundleboundError("--init-bundle cannot be combined with --bundle")
            return _init_bundle(args.init_bundle,
                                [args.doc] if args.doc else [],
                                sources)
        if not args.retrieve and bool(args.doc or args.text) == bool(args.bundle):
            raise BundleboundError("give exactly one of --doc/--text or --bundle")
        policy = _policy_from_args(args)
        semantic = _semantic_provider(args)
        link_fixture = load_json_file(args.links) if args.links else {}
        schema = load_json_file(args.schema) if args.schema else None
        exemptions: list[dict[str, Any]] = []
        if args.allowlist:
            raw = load_json_file(args.allowlist)
            if isinstance(raw, dict):
                raw = raw.get("allowlist") or raw.get("entries") or []
            exemptions = [e for e in raw if isinstance(e, dict) and e.get("value")]
        for directory in args.sources_dir:
            root = Path(directory).resolve()
            for path in discover_evidence_files(directory):
                rel = path.resolve().relative_to(root).as_posix()
                sources.append({"path": str(path), "id": rel, "title": rel})

        if args.bundle:
            if args.retrieve:
                bundle = load_bundle(args.bundle)
                from .evidence import EvidenceStore
                store = EvidenceStore()
                raw_sources = []
                for item in bundle["documents"][0]["sources"]:
                    if isinstance(item, str) or (isinstance(item, dict) and item.get("path")):
                        sp = Path(item if isinstance(item, str) else item["path"])
                        if not sp.is_absolute():
                            sp = bundle["base"] / sp
                        entry = dict(item) if isinstance(item, dict) else {}
                        entry["path"] = str(sp)
                        raw_sources.append(entry)
                    else:
                        raw_sources.append(item)
                ingest_sources(store, raw_sources)
                payload: Any = build_context(store, args.retrieve, args.context_limit,
                                             args.max_chars)
            else:
                # Let a bundle's own semantic config decide unless the caller
                # explicitly chose a provider on the command line.
                payload = verify_bundle(
                    args.bundle,
                    semantic=semantic if args.semantic is not None else None)
            findings = ([f for r in payload.reports for f in r.findings]
                        if hasattr(payload, "reports") else [])
            passed = payload.passed if hasattr(payload, "passed") else True
            text_out = (json.dumps(payload, indent=2) + "\n"
                        if not hasattr(payload, "public")
                        else formats[args.format](payload))
        else:
            if args.retrieve:
                from .evidence import EvidenceStore
                store = EvidenceStore()
                ingest_sources(store, sources)
                payload = build_context(store, args.retrieve, args.context_limit,
                                        args.max_chars)
                text_out = json.dumps(payload, indent=2) + "\n"
                findings, passed = [], True
            else:
                if args.text is not None:
                    from .documents import parse_document_text
                    document = parse_document_text(args.text, args.doc or "stdin.md",
                                                   args.fmt or "markdown")
                else:
                    if not Path(args.doc).is_file():
                        raise BundleboundError(f"document not found: {args.doc}")
                    document = ingest_document(args.doc, fmt=args.fmt)
                config = {"exemptions": exemptions,
                          "semantic": {"adopt": bool(args.adopt_semantic)}}
                report = verify_document(
                    document, sources,
                    config=config,
                    policy=policy, semantic=semantic, link_fixture=link_fixture)
                if args.propose_corrections:
                    from .corrections import propose_corrections
                    proposal = propose_corrections(report, document)
                    pp = Path(args.propose_corrections)
                    pp.parent.mkdir(parents=True, exist_ok=True)
                    pp.write_text(json.dumps(proposal, indent=2) + "\n")
                    print(f"wrote correction proposals to {pp} "
                          f"(auto-correctable {proposal['summary']['auto_correctable']}, "
                          f"manual review {proposal['summary']['manual_review']})",
                          file=sys.stderr)
                if args.apply_corrections:
                    if args.text is not None or not args.doc:
                        raise BundleboundError(
                            "--apply-corrections requires --doc (not --text)")
                    if not args.corrected_out:
                        raise BundleboundError(
                            "--apply-corrections requires --corrected-out")
                    from .corrections import apply_corrections
                    proposal = load_json_file(args.apply_corrections)
                    selected = None
                    if args.select_corrections:
                        selected = [x.strip() for x in
                                    args.select_corrections.split(",") if x.strip()]
                    applied = apply_corrections(
                        args.doc, report, proposal, selected_ids=selected,
                        out_path=args.corrected_out, allow_apply=True)
                    print(f"applied {len(applied['applied'])} correction(s) to "
                          f"{applied['out_path']} (original preserved: "
                          f"{applied['original_preserved']})", file=sys.stderr)
                    document = ingest_document(applied["out_path"])
                    report = verify_document(
                        document, sources, config=config,
                        policy=policy, semantic=semantic,
                        link_fixture=link_fixture)
                if args.json_file:
                    if not schema:
                        raise BundleboundError("--json-file needs --schema")
                    from .legacy import check_json_schema
                    data = load_json_file(args.json_file)
                    for vf in check_json_schema(data, schema):
                        report.findings.append(Finding(
                            code="json_schema", message=vf["message"],
                            severity=Severity.ERROR, claim_text=vf["claim"]))
                    report.policy = evaluate_policy(report, policy)
                payload = report
                findings = report.findings
                passed = report.policy.passed
                text_out = formats[args.format](report)
        if args.out:
            Path(args.out).write_text(text_out)
        else:
            sys.stdout.write(text_out)
        if not sources and not args.retrieve and not args.bundle and policy.get("require_sources", True):
            return 3  # verification did not run — never a successful CI exit
        return 0 if passed else 2
    except (BundleboundError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
