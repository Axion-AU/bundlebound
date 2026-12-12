# Worked example

A synthetic evidence bundle you can copy: a verifiable report
(`verifiable.md`), an own-pricing page (`pricing.md`), the local evidence they
were written from (`source.md`), a URL citation recorded but never fetched,
and an auditable allowance file (`allowlist.json`) for the proposed prices.

```bash
python3 ../bundlebound.py --bundle bundle.json
```

Expected: policy PASS, the URL citation reported as unchecked info, and the
two proposed prices listed as allowlisted with their reasons — never silent.

The old synthetic `good.md` fixture intentionally contains table values that
are not present in the source; v0.2 correctly reports them as unsupported.
