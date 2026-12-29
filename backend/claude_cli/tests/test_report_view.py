"""Regression tests for report heading anchors and table-of-contents links."""

import re
import unittest

from claude_cli.exporter import markdown_to_html
from claude_cli.report_view import enhance_report, report_section


class ReportHeadingTests(unittest.TestCase):
    def test_repeated_headings_link_to_different_sections(self):
        markdown = "## Next steps\n\nFirst.\n\n## Results\n\n## Next steps\n\nSecond."

        _, _, html = report_section({"markdown": markdown}, {}, markdown_to_html)

        ids = re.findall(r'<h2 id="(rp-[^"]+)">', html)
        hrefs = re.findall(r'<a href="#(rp-[^"]+)">', html)
        self.assertEqual(ids, ["rp-next-steps", "rp-results", "rp-next-steps-2"])
        self.assertEqual(hrefs, ids)
        self.assertIn('<h2 id="rp-next-steps">Next steps</h2>\n<p>First.</p>', html)
        self.assertIn('<h2 id="rp-next-steps-2">Next steps</h2>\n<p>Second.</p>', html)

    def test_generated_suffix_does_not_reuse_existing_heading_id(self):
        _, toc = enhance_report(
            "<h2>Next steps</h2><h2>Next steps 2</h2>"
            "<h2>Next steps</h2><h2>Next steps</h2>"
        )

        self.assertEqual(
            [rid for rid, _ in toc],
            ["rp-next-steps", "rp-next-steps-2", "rp-next-steps-3", "rp-next-steps-4"],
        )

    def test_later_heading_keeps_its_unsuffixed_id(self):
        markdown = "## Next steps\n\nFirst.\n\n## Next steps\n\nSecond.\n\n## Next steps 2\n\nThird."

        _, _, html = report_section({"markdown": markdown}, {}, markdown_to_html)

        ids = re.findall(r'<h2 id="(rp-[^"]+)">', html)
        hrefs = re.findall(r'<a href="#(rp-[^"]+)">', html)
        self.assertEqual(ids, ["rp-next-steps", "rp-next-steps-3", "rp-next-steps-2"])
        self.assertEqual(hrefs, ids)
        self.assertIn('<h2 id="rp-next-steps-2">Next steps 2</h2>\n<p>Third.</p>', html)
