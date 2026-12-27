# Hosted assessment design acceptance (27 December 2026)

Surface: `bundlebound/hosted.py` public UI (home, result and error pages).
Design context: `PRODUCT.md` and `DESIGN.md` in the repository root.

## What changed

- Removed `/health` from the navigation (the endpoint remains for monitoring).
- Removed internal governance language and amber disclaimer banner; customer
  copy now states the deterministic scope in ordinary product language.
- Hero leads above the fold with a concrete before/after example (28% error
  rate vs the 3% in `pilot-notes.md`; corrected claim marked Supported) and a
  direct "Run the example" action.
- Rebuilt the form and result pages with the Axion/Bundlebound visual
  vocabulary (chalk/obsidian/cobalt/orange, system sans + monospace), plain
  verdict labels (`Supported`, `Needs attention`, `Conflicting evidence`,
  `Unresolved`), evidence excerpts beside each claim, editable/delete controls
  and responsive mobile layout.
- Kept `/health` working for monitoring: `200 {"ok": true, "service":
  "bundlebound-hosted", "paid_ctas": false}`.
- Kept paid API/MCP out of the customer UI; no paid CTA.

## Scanner results (current rendered HTML)

Commands run against `render_home()`, `render_result(example)` and
`render_error()` saved as `/tmp/bundlebound-ui/{home,result,error}.html`:

- **SlopCheck design-scan** (`node scripts/design-scan.mjs
  /tmp/bundlebound-ui`): `{"tool":"slopcheck-design-scan","findings":[],
  "impeccableStatus":"ok"}`. (Earlier iteration findings `ui-eyebrow-kicker`
  and `low-contrast`/`side-tab` were fixed by renaming/restyling demo labels,
  removing the evidence side stripe and scoping skip-link hover contrast.)
- **Impeccable detect v0.1.46** (`impeccable detect --json` on each page):
  `[]` for home, result and error.
- **Playwright rendering** (Chrome 148, 1440x1000 desktop and 390x844 mobile):
  home and result pages both returned `horizontal_overflow = false`; screenshots
  were attached to the AX-218 Multica report (`home-desktop.png`,
  `home-mobile.png`, `result-desktop.png`, `result-mobile.png`).
- **Unit tests**: `python3 -m unittest discover -s tests` passes all tests,
  including free hosted upload/delete/validation, paid API entitlements and
  MCP adapter tests.
- **Live endpoint check**: `/health` remains 200 with `paid_ctas: false`.

## Known limits

- The hosted UI is the free deterministic assessment. Paid API/MCP is built and
  locally tested but not enabled on the public free service and has no live
  billing.
- The public customer page and `public/llms.txt` live in a separate
  `axion-website` PR (#285); this acceptance covers the hosted service pages.
