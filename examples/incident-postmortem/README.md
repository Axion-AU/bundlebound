# Incident postmortem

The restoration date matches the incident log. The draft transposes two digits in the affected message count, reporting 1,420 instead of 1,240. All data in this example is fictional.

From the repository root, check the draft first.

```sh
python3 bundlebound.py --bundle examples/incident-postmortem/bundle.json
```

Expect exit 2 and a policy failure. One claim lacks evidence in [the notes](sources/notes.md), and its error severity fails the check even though coverage meets the 80% minimum. Compare [the draft](before.md) with [the correction](after.md), then run the corrected bundle.

```sh
python3 bundlebound.py --bundle examples/incident-postmortem/bundle-after.json
```

Expect exit 0 and a policy pass. Only the reported value changes. Both runs use the same local evidence and policy, with semantic checks disabled.
