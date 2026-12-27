"""Tests for the live hosted dogfood result parser."""
from __future__ import annotations

import unittest

from benchmark.live_dogfood import DEFAULT_BASE_URL, parse_result_html


class LiveDogfoodParserTests(unittest.TestCase):
    def test_default_url_is_live_hosted_assessment(self):
        self.assertEqual(DEFAULT_BASE_URL,
                         "https://bundlebound.axionventures.com.au")

    def test_parses_article_verdict_claim_and_error_codes(self):
        page = (
            '<article class="claim"><p><span class="verdict v-contradicted">'
            'contradicted</span></p><p><strong>Revenue was US$4,200.</strong></p>'
            '<h3>Findings</h3><ul><li><strong>error</strong> '
            '<code>value_type_mismatch</code>: currency differs</li>'
            '<li><strong>warning</strong> <code>citation_missing</code>: x</li>'
            "</ul></article>"
        )
        rows = parse_result_html(page)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["verdict"], "contradicted")
        self.assertEqual(rows[0]["claim"], "Revenue was US$4,200.")
        self.assertEqual(rows[0]["error_codes"], ["value_type_mismatch"])


if __name__ == "__main__":
    unittest.main()
