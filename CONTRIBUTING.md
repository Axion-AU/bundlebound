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
