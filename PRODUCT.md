# Product

## Register

product

## Users
People who must send a document that has to agree with its evidence: business
analysts and report authors, policy and grant writers, researchers, and the
reviewers who check their work. They arrive with a draft (Markdown, text,
HTML, CSV, JSON, or optionally PDF/DOCX) and the source files they were asked
to rely on. They need to know what, exactly, does not match before they send.

## Product Purpose
Bundlebound is an evidence-assurance tool. It checks a supplied document
against supplied evidence and returns claim-level verdicts, exact evidence
excerpts and concrete fixes for deterministic facts: numbers, currency, units,
signs and magnitudes; dates and reporting periods; verbatim quotations;
attribution; table totals and reproducible calculations; relative links and
JSON structure. It is not a truth oracle and does not verify general prose,
scientific entailment or editorial judgement. Success is a stranger being able
to upload a document plus a folder of evidence, see a concrete mismatch and
what to change, and fix their document with confidence.

## Brand Personality
Clear, exact, calm. The product should feel like a careful editor with a ruler,
not a compliance disclaimer or a research dashboard. It speaks in plain
English, shows the evidence beside the claim, and states limits once in normal
copy.

## Anti-references
- Internal engineering dashboards and test harnesses: raw endpoint links in
  navigation, governance jargon, benchmark names, status-code dumps.
- Amber warning banners dominating above the fold, apologetic disclaimers, and
  "no paid option" internal notes in customer copy.
- Generic SaaS landing pages built from identical card grids, gradient text,
  tiny uppercase eyebrows and decoration without evidence.
- Anything that implies Bundlebound can decide political, editorial or
  scientific truth, or that it has verified claims without showing the source.

## Design Principles
1. Show the catch before asking for a file: a concrete before/after example
   with the evidence that changes the verdict sits above the fold.
2. Evidence beside every verdict: each claim shows its source file, quoted span
   and the plain reason, with a fix or an explicit request for evidence.
3. Plain product copy, not internal governance: no endpoint lists, benchmark
   names, gate statuses or internal IDs in customer-facing navigation or
   banners. Limits are stated once, naturally.
4. One clear task per screen: home + example + upload form; results to review
   and act on. Native, accessible controls; no decorative dashboard clutter.
5. Fail honestly: unsupported and unresolved claims are shown as unresolved,
   never folded into "clean"; deterministic checks are distinguished from local
   evidence matching.

## Accessibility & Inclusion
WCAG 2.2 AA intent: semantic landmarks and headings, visible focus states,
4.5:1 body contrast, labelled form controls, error text associated with
controls, responsive 390px mobile layout, no reliance on colour alone for
verdicts (text labels accompany badges), and reduced-motion handling for all
transitions.
