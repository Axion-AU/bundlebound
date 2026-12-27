# DESIGN.md — Bundlebound hosted assessment

## Register and scene
Product UI (a free web assessment). A person opens the page in a browser at
their desk, under normal office light, with one draft and a folder of evidence
open. They need to see, quickly and without reading documentation, whether the
tool can help and what it will show them.

## Visual direction
- **Strategy:** Restrained. Neutral near-white surfaces, near-black ink, one
  cobalt action colour and a vermilion attention accent. Identity follows the
  existing Axion/Bundlebound public surface (axionventures.com.au/bundlebound):
  chalk, obsidian, cobalt and orange, with Archivo-like humanist sans and a
  monospace detail voice.
- **Mood phrase:** "A clean desk with a red pencil and the source page open
  beside the draft."
- **Body background:** `#ffffff` (pure white) with a cool neutral surface
  `#f4f4f0`; no cream/sand wash.
- **Ink:** `#111315`; secondary `#424952`; muted `#5d6470` (all contrast-checked
  on their surfaces).
- **Primary/accent:** cobalt `#1a4bff` for actions and focus; deep cobalt
  `#1035c2` hover. Attention/contradiction: `#b82807` with a soft `#fff1ec`
  tint; supported: `#0e5a3a` with `#e8f5ee` tint; unresolved: `#4b5563` on
  `#eef0f2`.
- **Border/rule:** `rgba(17,19,21,0.14)`, stronger `rgba(17,19,21,0.32)`.
- **Radii:** 4px default (matches the website's `--radius-card: 4px`); 8px only
  for the main example panel.
- **Scale:** fixed rem type scale; h1 `clamp(2.25rem, 4.5vw, 3.75rem)` capped
  below 6rem; body 16px; small 13-14px; monospace for file names, evidence
  references and counts.

## Typography
- One sans stack: `"Archivo Variable", "Archivo", "Inter", ui-sans-serif,
  system-ui, -apple-system, "Segoe UI", sans-serif`.
- Monospace: `"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace`.
- No web-font network requests from the hosted service; system fallbacks keep
  privacy and offline operation.
- Display headings use `text-wrap: balance`; paragraphs `text-wrap: pretty`;
  prose max-width 68ch.

## Layout
- Max content width 1120px; page padding 20px mobile / 32px desktop.
- Sticky-free top bar: wordmark + two text links ("Check a document", "What it
  checks"); no `/health` link.
- Hero: 2-column grid >= 900px (copy 55% / before-after demonstration 45%),
  single column below.
- Form: two-column field grid >= 760px; document and evidence groups have
  visible labels, helper text and an inline validation area.
- Result page: summary strip, then a single-column claim list with comfortable
  vertical rhythm; evidence quotes full-width; no nested cards.

## Motion
- 160ms ease-out on hover/focus transitions; no entrance choreography. All
  transitions disabled under `prefers-reduced-motion: reduce`.

## Components and states
- Primary button, secondary button, text link, file input, textarea, inline
  error notice, verdict badge (supported / needs attention / unresolved /
  conflicting), evidence excerpt block, delete button.
- Hover, focus-visible, active and disabled states are defined; loading state
  is the native form submit.
- Every verdict is a word plus colour; never colour alone.

## Copy rules
Customer copy must never mention internal governance terms such as "value
gate", "SciFact", "no paid hosted option", "ablation", "pre-registration" or
engine identifiers. State the deterministic scope in plain product language:
"Bundlebound checks what can be verified mechanically against your evidence:
numbers, dates, quotations, tables and links." It does not judge whether a
conclusion is wise, and it is not a general-purpose truth oracle.
