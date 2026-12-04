"""Ad wear-out and Weibull dwell times (#925). exposure_effects.py is stdlib only, so it is loaded by path."""

import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(os.path.dirname(os.path.dirname(HERE)), "app", "services", "exposure_effects.py")
_spec = importlib.util.spec_from_file_location("mm_exposure_effects", PATH)
ee = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ee)
sys.path.insert(0, os.path.dirname(HERE))


class WearoutTests(unittest.TestCase):
    def test_off_unless_asked(self):
        for raw in (None, False, "off"):
            self.assertIsNone(ee.parse_wearout(raw))
        self.assertEqual(ee.parse_wearout(True), ee.WEAROUT_DEFAULTS)
        self.assertEqual(ee.parse_wearout({"decay": 0.5})["decay"], 0.5)
        self.assertIsNone(ee.parse_wearout({"enabled": False}))
        for bad in ({"decay": -1}, {"peak": 9}, {"gap_days": "soon"}, "maybe"):
            with self.assertRaises(ValueError):
                ee.parse_wearout(bad)

    def test_build_up_then_decline_fixture(self):
        """The fixture the issue asks for: response falls with exposures after the peak."""
        p = ee.parse_wearout(True)
        m = [ee.wearout_multiplier(k, p) for k in range(1, 7)]
        self.assertEqual(m[0], 1.0)                       # the first exposure is never changed
        self.assertGreater(m[1], 1.0)                     # build-up to the peak at exposure 2
        self.assertTrue(all(a > b for a, b in zip(m[1:], m[2:])))   # then a steady decline
        self.assertLess(m[5], 0.6)

    def test_no_gap_means_plain_counting(self):
        p = ee.parse_wearout({"gap_days": 0, "build_up": 0, "peak": 1, "decay": 0.5})
        self.assertAlmostEqual(ee.effective_exposures(4, p), 4.0)
        self.assertAlmostEqual(ee.wearout_multiplier(3, p), 2.718281828 ** -1.0, places=6)

    def test_a_pause_restores_the_response(self):
        steady = ee.parse_wearout({"gap_days": 1})
        paused = ee.parse_wearout({"gap_days": [1, 1, 21]})          # three weeks off before exposure 4
        self.assertGreater(ee.wearout_multiplier(4, paused), ee.wearout_multiplier(4, steady))
        self.assertLess(ee.effective_exposures(4, paused), ee.effective_exposures(4, steady))

    def test_per_creative_override(self):
        base = ee.parse_wearout(True)
        fast = ee.creative_params(base, {"id": "v1", "wearout": {"decay": 0.9}})
        self.assertEqual(fast["decay"], 0.9)
        self.assertEqual(fast["build_up"], base["build_up"])
        self.assertIs(ee.creative_params(base, {"id": "a"}), base)
        self.assertIsNone(ee.creative_params(base, {"id": "b", "wearout": {"enabled": False}}))
        self.assertEqual(ee.creative_params(None, {"id": "c", "wearout": {"decay": 0.2}})["decay"], 0.2)

    def test_curve_rows(self):
        rows = ee.curve(ee.parse_wearout(True), 3)
        self.assertEqual([r["exposure"] for r in rows], [1, 2, 3])
        self.assertEqual(ee.curve(None, 3)[2]["multiplier"], 0.64)

    def test_response_index(self):
        rows = [{"exposure": 1, "expected_ctr": 2.0}, {"exposure": 2, "expected_ctr": 1.5}, {"exposure": 3, "expected_ctr": None}]
        ee.response_index(rows)
        self.assertEqual([r["response_index"] for r in rows], [1.0, 0.75, None])


class DwellTests(unittest.TestCase):
    def test_parse(self):
        self.assertIsNone(ee.parse_dwell(None))
        d = ee.parse_dwell({"feed": {"scale": 4}})
        self.assertEqual(d["feed"], {"shape": 0.7, "scale": 4.0})
        self.assertEqual(d["landing"], ee.DWELL_DEFAULTS["landing"])
        with self.assertRaises(ValueError):
            ee.parse_dwell({"feed": {"shape": 0}})

    def test_seeded_and_most_leave_fast(self):
        p = ee.parse_dwell(True)
        cr = {"id": "ig1", "text": "Free practice test for every student this week", "headline": "See your score"}
        a = [ee.feed_dwell(p, cr, 5, aid, 1) for aid in range(400)]
        b = [ee.feed_dwell(p, cr, 5, aid, 1) for aid in range(400)]
        self.assertEqual(a, b)
        self.assertNotEqual(a[:5], [ee.feed_dwell(p, cr, 6, aid, 1) for aid in range(5)])
        ds = sorted(x["dwell_seconds"] for x in a)
        mean = sum(ds) / len(ds)
        self.assertLess(ds[len(ds) // 2], mean)            # shape < 1: the median sits well below the mean
        self.assertGreater(sum(1 for x in ds if x < mean) / len(ds), 0.6)
        self.assertTrue(all(0 <= x["multiplier"] <= 1 for x in a))
        self.assertEqual(a[0]["read_seconds"], 2.75)      # 11 words at 4 per second

    def test_dwell_changes_the_actions_not_just_the_odds(self):
        def act():
            return {"stopped": True, "dwell": 4.0, "click": True, "reaction": "like", "comment": "nice", "share": "send",
                    "save": True, "p_click": 0.6, "p_react": 0.5, "p_comment": 0.2, "p_share": 0.1}
        a = act()
        rec = ee.apply_feed_dwell(a, {"dwell_seconds": 0.3, "read_seconds": 10.0, "multiplier": 0.03}, 5, 1, "ig1", 1)
        self.assertFalse(a["stopped"])
        self.assertEqual(a["dwell"], 0.3)
        self.assertEqual(a["dwell_stated"], 4.0)
        self.assertEqual(a["p_click"], 0.018)
        self.assertTrue(rec["before"]["click"])
        self.assertEqual(rec, ee.apply_feed_dwell(act(), {"dwell_seconds": 0.3, "read_seconds": 10.0, "multiplier": 0.03},
                                                  5, 1, "ig1", 1))
        full = act()
        rec_full = ee.apply_feed_dwell(full, {"dwell_seconds": 12.0, "read_seconds": 10.0, "multiplier": 1.0}, 5, 1, "ig1", 1)
        self.assertEqual(rec_full["changed"], [])           # read it all: every action stays
        self.assertTrue(full["click"] and full["save"] and full["comment"] == "nice")
        # 0.3 s on a 10 s ad: over many people almost every click is lost, and none is ever added
        kept = 0
        for aid in range(300):
            x = act()
            ee.apply_feed_dwell(x, {"dwell_seconds": 0.3, "read_seconds": 10.0, "multiplier": 0.03}, 5, aid, "ig1", 1)
            kept += x["click"]
        self.assertLess(kept, 30)
        none = dict(act(), click=False, reaction="none", comment="", share="none", save=False)
        ee.apply_feed_dwell(none, {"dwell_seconds": 9.0, "read_seconds": 1.0, "multiplier": 1.0}, 5, 1, "ig1", 1)
        self.assertFalse(none["click"])
        self.assertTrue(none["stopped"])

    def test_landing_need_and_survival(self):
        p = ee.parse_dwell(True)
        landing = {"form_fields": ["name", "phone", "email"], "steps": 2}
        self.assertEqual(ee.landing_need_seconds(landing, p), 33.0)
        ld = ee.landing_dwell(p, landing, 5, 3, "ig1", 1)
        self.assertEqual(ld, ee.landing_dwell(p, landing, 5, 3, "ig1", 1))
        self.assertAlmostEqual(ld["finish_multiplier"], ee.survival(33.0, 0.8, 60.0), places=3)
        self.assertGreater(ee.survival(5, 0.8, 60), ee.survival(50, 0.8, 60))

    def test_info(self):
        self.assertIn("Off", ee.info(None, None)["note"])
        on = ee.info(ee.parse_wearout(True), ee.parse_dwell(True))
        self.assertEqual(set(on["sources"]), {"wearout", "dwell"})
        self.assertAlmostEqual(on["dwell_medians_seconds"]["feed"], 1.48, places=2)


class DashboardTests(unittest.TestCase):
    def test_frequency_card(self):
        import feed_view
        fc = {"all": [{"exposure": 1, "impressions": 20, "noticed": 30.0, "thumb_stop": 20.0, "expected_ctr": 2.0,
                       "response_index": 1.0, "notice_multiplier": 1.0},
                      {"exposure": 2, "impressions": 20, "noticed": 25.0, "thumb_stop": 15.0, "expected_ctr": 1.2,
                       "response_index": 0.6, "notice_multiplier": 1.15}],
              "model": "wear-out (build-up, decay, recovery)"}
        html = feed_view._frequency_html(fc, {"realism": {"exposure_effects": {"wearout": {"decay": 0.3}}}})
        self.assertIn("Frequency curve", html)
        self.assertIn("0.60x", html)
        self.assertIn("wear-out on", html)
        self.assertEqual(feed_view._frequency_html({"all": fc["all"][:1]}, {}), "")


class PlumbingTests(unittest.TestCase):
    def test_feedtest_sends_wearout_and_dwell_only_when_on(self):
        import json
        import shutil
        import tempfile
        import market_cli
        import mirofish
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        sent = []

        class Client:
            def data(self, method, path, json=None, **kw):
                if method == "POST":
                    sent.append(json)
                    return {"task_id": "t1"}
                return {}
        old = market_cli.wait_task
        market_cli.wait_task = lambda *a, **k: None
        try:
            spec = json.dumps({"creatives": [{"id": "a", "text": "hi"}], "dwell": True})
            market_cli.feedtest(Client(), "sim_1", spec, tmp, lambda m: None, wearout={"decay": 0.4})
            market_cli.feedtest(Client(), "sim_1", json.dumps([{"id": "a", "text": "hi"}]), tmp, lambda m: None)
        finally:
            market_cli.wait_task = old
        self.assertEqual(sent[0]["wearout"], {"decay": 0.4})
        self.assertIs(sent[0]["dwell"], True)
        self.assertNotIn("wearout", sent[1])
        self.assertNotIn("dwell", sent[1])
        self.assertEqual(mirofish._on_or_json('{"decay": 0.2}'), {"decay": 0.2})
        self.assertEqual(mirofish._on_or_json("on"), "on")


if __name__ == "__main__":
    unittest.main()
