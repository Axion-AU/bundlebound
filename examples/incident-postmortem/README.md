# Incident post-mortem example

A synthetic post-mortem. Every number, date and name is fictional.

The report repeats the timeline in `sources/incident-timeline.md`, except one
time: writes came back at 09:49 UTC, and `report.md` says 10:41 UTC.

```bash
python3 -m bundlebound --bundle bundle.json            # exit 2: one contradicted claim
python3 -m bundlebound --bundle bundle-fixed.json      # exit 0: report-fixed.md says 09:49
```

`bundle.json` and `bundle-fixed.json` differ only in the document they point
at, so the two runs show the same evidence with a corrected report.
