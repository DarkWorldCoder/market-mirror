"""The standalone disclosure should explain its evidence grades."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import disclosure


class EvidenceDisclosureLinkTest(unittest.TestCase):
    def test_link_is_available_even_for_an_empty_run(self):
        self.assertIn(
            "[how the evidence grade is computed](https://github.com/DarkWorldCoder/market-mirror/blob/main/docs/EVIDENCE_GRADE.md)",
            disclosure.markdown({}),
        )
        self.assertTrue((Path(__file__).resolve().parents[3] / "docs/EVIDENCE_GRADE.md").is_file())
