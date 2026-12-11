# Worked example

A synthetic source bundle you can copy: a sourced report (`good.md`), an
own-pricing page (`pricing.md`), the local source they were written from
(`source.md`), one URL citation that is recorded but never fetched, and an
auditable allowlist (`allowlist.json`) for the proposed prices.

```bash
python3 ../bundlebound.py --bundle bundle.json
```

Expected result: no errors or warnings, the URL citation reported as
unchecked info, and the two proposed prices listed as allowlisted with their
reasons — never silently dropped.
