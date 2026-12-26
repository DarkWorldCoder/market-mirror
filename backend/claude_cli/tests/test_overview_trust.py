"""The one-page brief shows the same trust number as the At a glance tile (#668): SSR mean on 1-5 when saved."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import overview  # noqa: E402


class BriefTrustSourceTests(unittest.TestCase):
    def _mk(self, overall):
        return {"has_survey": True, "answered": 40, "people": 40, "goal": "buy", "overall": overall}

    def test_brief_prefers_ssr_trust_over_stated(self):
        mk = self._mk({"convert_yes": 30.0, "convert_maybe": 10.0, "trust": 3.4,
                       "ssr": {"trust": {"mean": 2.7, "sd": 0.9}}})
        html = overview.brief_card({}, mk, None)
        self.assertIn("2.7/5", html)
        self.assertNotIn("3.4/10", html)

    def test_brief_falls_back_to_stated_without_ssr(self):
        mk = self._mk({"convert_yes": 30.0, "convert_maybe": 10.0, "trust": 3.4})
        html = overview.brief_card({}, mk, None)
        self.assertIn("3.4/10", html)


if __name__ == "__main__":
    unittest.main()
