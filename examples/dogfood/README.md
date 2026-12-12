# End-to-end dogfood workflow

A synthetic Axion-style assessment, an immutable evidence note, and the same
document after remediation. No confidential material is included.

## 1. Agent produces a document from supplied evidence

`sources/pilot-notes.md` is the evidence. `before.md` is the draft with planted
deficiencies: a fabricated statistic, a value attributed to the wrong entity,
a currency substitution, a wrong date, a modified quotation and an incorrect
derived percentage.

## 2. Bundlebound identifies deficiencies

```bash
python3 ../../bundlebound.py --bundle bundle-before.json --out before-report.md
echo $?   # 2 — policy fail
```

The report records 4 contradicted claims, 3 unsupported claims, 81% mechanical
coverage, exact line locations, the closest source excerpts and a fix for each
finding. The JSON form (`--format json`) adds one assessment per claim and a
remediation array an agent can apply programmatically.

## 3. Correct the document

`after.md` restores the sourced values, the verbatim quotation and a correct
derived percentage (20% from 800 → 960 cases).

## 4. Reassess

```bash
python3 ../../bundlebound.py --bundle bundle-after.json --out after-report.md
echo $?   # 0 — policy pass
```

## 5. What was actually verified

`after-report.md` states: 100% mechanical coverage, 12 supported claims and one
`verified_derived_calculation`. The derivation is recomputed with Decimal
arithmetic from source-backed inputs, not allowlisted. The remaining warnings
are citation-presence advisories on a table cell and a blockquote, where an
inline marker is not syntactically available. The report also states its
limitations: no claim is verified against the truth of the source, external
URLs are not fetched and no semantic model was used.
