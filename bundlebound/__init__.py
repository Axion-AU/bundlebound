"""Bundlebound — production-grade evidence integrity verification.

Core concepts:
  * Sources are ingested as immutable, content-addressed versions.
  * Evidence is indexed as stable, citable passages with provenance.
  * Documents are parsed structurally into claims with precise locations.
  * Claims are verified against evidence and given explicit outcomes; absence
    of a finding is never reported as successful verification.
  * Semantic providers are optional and always advisory.

The CLI and GitHub Action consume :mod:`bundlebound.api`, the same public API
available to application code.
"""
from __future__ import annotations

__version__ = "0.2.1"

from .claims import extract_claims
from .api import (build_context, create_store, discover_evidence_files,
                  generate_citations, ground, ingest_directory, ingest_document,
                  ingest_sources, load_bundle as load_bundle_v2, map_claims,
                  report_json, report_markdown, resolve_citation, retrieve,
                  verify_bundle as verify_bundle_v2, verify_document, verify_incremental)
from .corrections import apply_corrections, propose_corrections
from .evidence import EvidenceStore, Passage, Source
from .models import (Authority, BundleReport, BundleboundError, Claim,
                     ClaimAssessment, ClaimKind, Coverage, EvidenceRef, Finding,
                     Location, Outcome, PolicyDecision, Quantity, Report,
                     SemanticJudgement, Severity, Span, Temporal,
                     VerificationNotRun)
from .report import DEFAULT_POLICY, evaluate_policy, merge_policy
from .semantic import (ExternalModelProvider, LexicalEntailmentProvider,
                       NullProvider, SemanticProvider)
from .verification import Verifier

# --- Backwards compatibility with v0.1.x ---------------------------------
# The original stdlib-only checker is preserved verbatim so existing callers
# and pinned integrations continue to work.  New code should prefer the
# structured API above.
from .util import normalise_text
from .legacy import (BundleError, ERROR, INFO, MONTHS, SEV, WARNING,
                     apply_allowlist, canon_number, check_citations,
                     check_embedded_json, check_json_schema, check_links,
                     check_numbers, check_quotes, check_tables, extract_dates,
                     extract_numbers, finding, init_bundle, load_allowlist_file,
                     parse_allowlist, parse_cell, parse_list_input, strip_code,
                     normalise_text as legacy_normalise_text,
                     render_markdown as legacy_render_markdown,
                     render_bundle_markdown as legacy_render_bundle_markdown,
                     verify as legacy_verify,
                     load_bundle as legacy_load_bundle,
                     verify_bundle as legacy_verify_bundle)
verify = legacy_verify  # legacy signature; use verify_document for v2
load_bundle = legacy_load_bundle  # legacy manifest loader; use api.load_bundle_v2 for v2
verify_bundle = legacy_verify_bundle  # legacy signature; use verify_bundle_v2 for v2
render_markdown = legacy_render_markdown
render_bundle_markdown = legacy_render_bundle_markdown

from .cli import main

__all__ = [
    "__version__", "extract_claims", "create_store", "ingest_sources", "ingest_document",
    "ingest_directory", "discover_evidence_files",
    "propose_corrections", "apply_corrections",
    "retrieve", "build_context", "ground", "resolve_citation",
    "generate_citations", "map_claims", "verify_document", "verify_bundle",
    "verify_incremental", "report_json", "report_markdown", "load_bundle_v2", "verify_bundle_v2",
    "EvidenceStore", "Source", "Passage", "Claim", "ClaimAssessment",
    "ClaimKind", "Quantity", "Temporal", "EvidenceRef", "Finding", "Location",
    "Outcome", "Severity", "Coverage", "Report", "BundleReport",
    "PolicyDecision", "SemanticJudgement", "Authority", "BundleboundError",
    "VerificationNotRun", "Verifier", "SemanticProvider", "NullProvider",
    "LexicalEntailmentProvider", "ExternalModelProvider", "DEFAULT_POLICY",
    "evaluate_policy", "merge_policy", "main",
    # compatibility
    "verify", "legacy_verify", "legacy_verify_bundle", "load_bundle", "BundleError",
    "render_markdown", "render_bundle_markdown",
    "parse_allowlist", "check_numbers", "check_quotes", "check_links",
    "check_tables", "check_citations", "check_json_schema",
    "check_embedded_json", "extract_dates", "extract_numbers", "normalise_text",
    "parse_list_input", "legacy_render_markdown", "legacy_render_bundle_markdown",
]
