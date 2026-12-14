# Grant budget example

A synthetic grant budget. The reference, the amounts and the period are
fictional; the award letter is `sources/award-letter.md`.

Three of the four budget lines repeat the letter. The travel line does not:
the letter has 12,000.00 AUD and `budget.md` has 14,000.00 AUD.

```bash
python3 -m bundlebound --bundle bundle.json            # exit 2: one contradicted claim
python3 -m bundlebound --bundle bundle-fixed.json      # exit 0: budget-fixed.md has 12,000.00
```

The two manifests differ only in the document they point at.
