# Contributing

- The engine is application-agnostic: do not add Signal-, product- or
  political-specific policy. Such data belongs in consumer metadata/tags.
- Prefer precision over breadth. An unresolved claim is reported as
  insufficient/unchecked; it is never silently promoted to supported.
- Core stays standard-library-only. PDF/DOCX support is an optional extra.
- Add a fixture and a test for each behaviour change. Add labelled cases to
  the development set; keep the held-out set untouched for independent
  evaluation. Never commit real or confidential documents.
- Run before opening a PR:

  ```bash
  python3 -m unittest discover -s tests -v
  python3 -m benchmark.harness --engine both --out benchmark/results
  python3 bundlebound.py --bundle examples/dogfood/bundle-before.json; test $? -eq 2
  python3 bundlebound.py --bundle examples/dogfood/bundle-after.json
  ```

- For bugs, include a minimal document/source pair and the expected outcome.

## AI-assisted contributions

Using AI coding assistants is welcome — contributions are judged on the
resulting engineering, not on how the code was authored. The standard is the
same either way: correctness against the linked issue, fixture-plus-test for
every behaviour change, scoped changes, and strictly synthetic documents.
Passing CI is necessary but not sufficient; maintainers review independently
and run the suite themselves, so please run the checks above locally first
and note what you ran in your pull request. Participation is voluntary and
governed by the repository licence; see the organisation contribution
guidelines (Axion-AU/.github) for the full statement.
