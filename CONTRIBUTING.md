# Contributing

Thanks for your interest in Bundlebound.

- Keep it deterministic, offline, and Python-stdlib-only. No model calls and
  no network access — anything that cannot be checked offline is reported as
  unchecked, never guessed.
- Prefer low false positives over broader coverage. A check that cries wolf
  will be disabled, and then it checks nothing.
- Add a synthetic fixture and a test for every new check or behaviour change.
  Never commit real documents, customer data, or credentials.
- Run the test suite before opening a pull request:

  ```bash
  python3 -m unittest discover -s tests -v
  ```

- For bugs, include a minimal synthetic document/source pair that reproduces
  the finding (or the missing finding).
