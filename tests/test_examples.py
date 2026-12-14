"""The two synthetic examples run as their READMEs say: exit 2, then exit 0."""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ("incident-postmortem", "grant-budget")


class ExampleBundleTest(unittest.TestCase):
    def run_bundle(self, name, manifest):
        return subprocess.run(
            [sys.executable, "-m", "bundlebound", "--bundle", str(Path("examples", name, manifest))],
            cwd=ROOT, capture_output=True, text=True, timeout=120,
        )

    def test_each_example_fails_before_the_fix_and_passes_after(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                before = self.run_bundle(name, "bundle.json")
                self.assertEqual(2, before.returncode, before.stdout + before.stderr)
                self.assertIn("Policy: FAIL", before.stdout)

                after = self.run_bundle(name, "bundle-fixed.json")
                self.assertEqual(0, after.returncode, after.stdout + after.stderr)
                self.assertIn("Policy: PASS", after.stdout)


if __name__ == "__main__":
    unittest.main()
