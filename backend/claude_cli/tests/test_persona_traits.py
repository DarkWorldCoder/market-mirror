"""Psychometric persona targets (#924): seeded sampling, rank correlation, the realised check and spread compare.
persona_traits.py is stdlib only, so it is loaded by path without the backend's packages."""

import importlib.util
import os
import random
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(os.path.dirname(os.path.dirname(HERE)), "app", "services", "persona_traits.py")
_spec = importlib.util.spec_from_file_location("mm_persona_traits", PATH)
pt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pt)

TARGETS = pt.parse_targets({"Openness": {"mean": 3.4, "sd": 0.8}, "extraversion": {"mean": 3.0, "sd": 1.0},
                            "risk taking": {"shares": {"low": 30, "medium": 50, "high": 20}}})


def spearman(a, b):
    ra, rb = pt._ranks(a), pt._ranks(b)
    n = len(a)
    return 1 - 6 * sum((x - y) ** 2 for x, y in zip(ra, rb)) / (n * (n * n - 1))


class SampleTests(unittest.TestCase):
    def test_parse_normalises_names_and_shares(self):
        self.assertEqual(set(TARGETS), {"openness", "extraversion", "risk_taking"})
        self.assertEqual(TARGETS["risk_taking"]["shares"], {"low": 0.3, "medium": 0.5, "high": 0.2})
        for bad in ({"openness": {"mean": 0.5, "sd": 1}}, {"openness": {"mean": 3, "sd": -1}},
                    {"openness": {"shares": {}}}, {"openness": 3}, ["openness"]):
            with self.assertRaises(ValueError):
                pt.parse_targets(bad)
        self.assertEqual(pt.parse_targets(None), {})

    def test_seeded_and_close_to_target(self):
        a, info = pt.sample(40, TARGETS, 11)
        b, _ = pt.sample(40, TARGETS, 11)
        c, _ = pt.sample(40, TARGETS, 12)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertEqual(info["correlation"], "off")
        o = [p["openness"] for p in a]
        self.assertTrue(all(1.0 <= x <= 5.0 for x in o))
        m, sd = pt._mean_sd(o)
        self.assertAlmostEqual(m, 3.4, delta=0.1)
        self.assertAlmostEqual(sd, 0.8, delta=0.12)
        self.assertEqual(sum(1 for p in a if p["risk_taking"] == "low"), 12)
        self.assertEqual(pt.check(a, TARGETS)["verdict"], "matches")

    def test_clipping_keeps_the_scale(self):
        vals, _ = pt.sample(30, pt.parse_targets({"neuroticism": {"mean": 4.8, "sd": 1.5}}), 3)
        self.assertTrue(all(1.0 <= p["neuroticism"] <= 5.0 for p in vals))

    def test_rank_correlation_is_optional(self):
        corr = pt.parse_correlations({"openness~extraversion": 0.7}, TARGETS)
        on, info = pt.sample(200, TARGETS, 5, corr)
        off, _ = pt.sample(200, TARGETS, 5)
        r_on = spearman([p["openness"] for p in on], [p["extraversion"] for p in on])
        r_off = spearman([p["openness"] for p in off], [p["extraversion"] for p in off])
        self.assertGreater(r_on, 0.5)
        self.assertLess(abs(r_off), 0.25)
        self.assertEqual(info["correlation"], {"extraversion~openness": 0.7})
        # the marginals do not change when the order does
        self.assertEqual(sorted(p["openness"] for p in on), sorted(p["openness"] for p in off))
        with self.assertRaises(ValueError):
            pt.parse_correlations({"openness~risk_taking": 0.2}, TARGETS)

    def test_prompt_phrase(self):
        self.assertEqual(pt.prompt_phrase({}), "")
        phrase = pt.prompt_phrase({"openness": 4.2, "risk_taking": "low"})
        self.assertIn("openness 4.2/5 (high)", phrase)
        self.assertIn("risk taking: low", phrase)


class CheckTests(unittest.TestCase):
    def test_off_target_and_too_few(self):
        drifted = [{"openness": 4.6, "extraversion": 3.0, "risk_taking": "high"} for _ in range(20)]
        chk = pt.check(drifted, TARGETS)
        self.assertEqual(chk["verdict"], "off target")
        self.assertIn("openness", chk["off_target"])
        self.assertIn("risk_taking", chk["off_target"])
        few, _ = pt.sample(5, TARGETS, 1)
        self.assertEqual(pt.check(few, TARGETS)["verdict"], "too few to judge")
        self.assertEqual(pt.check([], TARGETS)["verdict"], "off target")      # nobody carries the traits


class SpreadTests(unittest.TestCase):
    def test_fixture_run_spread_verdicts(self):
        """A fixture pair: purchase intent (1-5) without and with trait targets."""
        rng = random.Random(4)
        baseline = [min(5, max(1, round(rng.gauss(3.6, 0.4)))) for _ in range(60)]
        treated = [min(5, max(1, round(rng.gauss(3.2, 1.1)))) for _ in range(60)]
        wider = pt.spread_compare(baseline, treated)
        self.assertEqual(wider["verdict"], "wider")
        self.assertGreater(wider["ratio"], 1.5)
        self.assertEqual(pt.spread_compare(treated, baseline)["verdict"], "narrower")
        self.assertEqual(pt.spread_compare([3, 4], [1, 5])["verdict"], "unclear")
        same = pt.spread_compare(treated, list(treated))
        self.assertEqual(same["ratio"], 1.0)



class ManifestTests(unittest.TestCase):
    """market-test writes the trait check into run_manifest.json once the people are prepared."""

    def test_market_test_records_trait_check(self):
        import json
        import shutil
        import sys
        import tempfile
        from types import SimpleNamespace
        sys.path.insert(0, os.path.dirname(HERE))
        import mirofish
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        traits = {"openness": {"mean": 3.4, "sd": 0.8}}
        people, _ = pt.sample(20, pt.parse_targets(traits), 9)
        index = [{"agent_id": i, "kind": "persona", "name": f"P{i}", "segment": "S", "country": "US",
                  "psych_traits": v} for i, v in enumerate(people)]
        cfg = {"name": "traits", "out": os.path.join(tmp, "run"), "simulation_id": "sim_1",
               "personas": {"segments": [], "traits": traits}}
        path = os.path.join(tmp, "market_test.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)

        class Client:
            def data(self, method, url, **kw):
                return {"persona_index": index} if url.endswith("/config") else {}
        old = {k: getattr(mirofish, k) for k in ("record_provenance", "progress_to")}
        mirofish.record_provenance = lambda *a, **k: None
        mirofish.progress_to = lambda *a, **k: None
        try:
            res = mirofish._market_test(Client(), SimpleNamespace(config=path), [])
        finally:
            for k, v in old.items():
                setattr(mirofish, k, v)
        self.assertEqual(res["trait_check"]["verdict"], "matches")
        with open(os.path.join(tmp, "run", "run_manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
        self.assertEqual(man["trait_check"]["traits"]["openness"]["n"], 20)


class ReviewFixTests(unittest.TestCase):
    """CodeRabbit review of #947."""

    def test_an_impossible_correlation_matrix_is_refused_up_front(self):
        t = pt.parse_targets({k: {"mean": 3, "sd": 1} for k in ("a", "b", "c")})
        with self.assertRaises(ValueError):
            pt.parse_correlations({"a~b": 0.9, "a~c": 0.9, "b~c": -0.9}, t)
        ok = pt.parse_correlations({"a~b": 0.5, "a~c": 0.4, "b~c": 0.3}, t)
        vals, info = pt.sample(100, t, 3, ok)
        self.assertEqual(info["correlation"], {"a~b": 0.5, "a~c": 0.4, "b~c": 0.3})

    def test_target_sd_zero_needs_no_spread(self):
        t = pt.parse_targets({"openness": {"mean": 3, "sd": 0}})
        spread = [{"openness": 2.0 if i % 2 else 4.0} for i in range(20)]
        self.assertEqual(pt.check(spread, t)["verdict"], "off target")
        flat = [{"openness": 3.0} for _ in range(20)]
        self.assertEqual(pt.check(flat, t)["verdict"], "matches")


if __name__ == "__main__":
    unittest.main()
