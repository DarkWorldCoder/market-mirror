"""mmm_bridge.py: known Hill values, LogNormal fits that reproduce the interval, a real lift test exported as a
Meridian ROI prior (and the refusals), curve import from JSON and CSV, a hand-checked budget split, the CLI and the
tools."""

import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from statistics import NormalDist
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import mmm_bridge as mb  # noqa: E402

ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))


def load_abtest():
    path = os.path.join(ROOT, "backend", "app", "services", "abtest.py")
    spec = importlib.util.spec_from_file_location("mm_test_mmm_abtest", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


AB = load_abtest()


def lift_test(kc=200, kv=260, n=10000):
    """Holdout (control, no ads) against exposed (ads on): a clear real lift."""
    return AB.analyze([{"variant": "holdout", "visitors": n, "conversions": kc},
                       {"variant": "exposed", "visitors": n, "conversions": kv}])


class Curves(unittest.TestCase):
    def test_hill_known_values(self):
        self.assertEqual(mb.hill(0, 1000, 1.5), 0.0)
        self.assertAlmostEqual(mb.hill(1000, 1000, 1.5), 0.5, places=12)    # half saturation at ec
        self.assertAlmostEqual(mb.hill(2000, 1000, 2), 0.8, places=12)      # 4 / (4 + 1)
        self.assertAlmostEqual(mb.hill(500, 1000, 1), 1 / 3, places=12)
        self.assertAlmostEqual(mb.hill(1e9, 1000, 1), 1.0, places=5)

    def test_response_with_adstock(self):
        c = mb.parse_curves({"channels": {"tv": {"ec": 1000, "slope": 1, "max_response": 300, "decay": 0.5}}})["tv"]
        self.assertAlmostEqual(mb.response(c, 1000), 150.0)                  # normalised (Meridian): same spend
        c["adstock_normalized"] = False
        self.assertAlmostEqual(mb.response(c, 500), 150.0)                   # 500 / (1 - 0.5) = 1000
        with self.assertRaises(ValueError):
            mb.parse_curves({"channels": {"tv": {"ec": 1000, "slope": 1, "decay": 1.2}}})

    def test_points_and_csv(self):
        csv_rows = mb.read_curves_file(self._csv("channel,spend,response\nsearch,1000,500\nsearch,2000,700\n"
                                                 "social,0,0\nsocial,1000,300\nsocial,2000,550\n"))
        chans = mb.parse_curves(csv_rows)
        self.assertEqual(chans["search"]["points"][0], [0.0, 0.0])          # zero point assumed and noted
        self.assertIsNotNone(chans["search"]["note"])
        self.assertAlmostEqual(mb.response(chans["search"], 1500), 600.0)
        self.assertAlmostEqual(mb.response(chans["search"], 5000), 700.0)  # held flat past the table
        hill_rows = mb.read_curves_file(self._csv("channel,ec,slope,max_response,decay\nmeta,1000,1,200,0.3\n"))
        self.assertEqual(mb.parse_curves(hill_rows)["meta"]["type"], "hill")

    def _csv(self, text):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "c.csv")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p


class Budget(unittest.TestCase):
    def test_hand_checked_hill_split(self):
        # r_A = 200 x / (x + 1000), r_B = 100 x / (x + 1000); equal marginal returns give
        # (x_A + 1000) = sqrt(2) (x_B + 1000); with x_A + x_B = 3000: x_B = 5000 / (1 + sqrt 2) - 1000 = 1071.07
        doc = {"source": "hand check", "channels": mb.parse_curves({"channels": {
            "A": {"ec": 1000, "slope": 1, "max_response": 200}, "B": {"ec": 1000, "slope": 1, "max_response": 100}}})}
        b = mb.budget(doc, 3000, step=1)
        got = {r["channel"]: r["spend"] for r in b["allocation"]}
        xb = 5000 / (1 + math.sqrt(2)) - 1000
        self.assertAlmostEqual(got["B"], xb, delta=1.0)
        self.assertAlmostEqual(got["A"], 3000 - xb, delta=1.0)
        self.assertAlmostEqual(sum(got.values()), 3000, places=6)
        self.assertIn("not simulated", b["notes"][0])
        self.assertIn("hand check", b["notes"][0])
        self.assertGreater(b["total_response"], b["equal_split_response"])

    def test_hand_checked_table_split(self):
        # step 1000: first step A (0.5 per unit) beats B (0.3); second step B (0.25) beats A (0.2)
        doc = {"channels": mb.parse_curves({"channels": {
            "A": {"points": [[0, 0], [1000, 500], [2000, 700]]},
            "B": {"points": [[0, 0], [1000, 300], [2000, 550]]}}})}
        b = mb.budget(doc, 2000, step=1000)
        self.assertEqual({r["channel"]: r["spend"] for r in b["allocation"]}, {"A": 1000, "B": 1000})
        self.assertEqual(b["total_response"], 800)


class Priors(unittest.TestCase):
    def test_lognormal_range_reproduces_interval(self):
        f = mb.lognormal_from_range(0.5, 2.0)
        z = NormalDist().inv_cdf(0.975)
        self.assertAlmostEqual(math.exp(f["mu"] - z * f["sigma"]), 0.5, places=9)
        self.assertAlmostEqual(math.exp(f["mu"] + z * f["sigma"]), 2.0, places=9)
        self.assertAlmostEqual(f["mu"], 0.0, places=12)
        g = mb.lognormal_from_mean_std(1.0, 0.3)                            # Meridian's doc example values
        self.assertAlmostEqual(g["mean"], 1.0, places=9)
        self.assertAlmostEqual(g["std"], 0.3, places=9)

    def test_export_real_lift(self):
        res = lift_test()
        e = mb.export_priors(res, "meta", 5000, value_per_conversion=40)
        d = next(c for c in res["comparisons"] if c["variant"] == "exposed")["diff_points"]
        self.assertAlmostEqual(e["incremental_conversions"]["value"], d["value"] / 100 * 10000, places=2)
        self.assertAlmostEqual(e["roi"]["value"], e["incremental_conversions"]["value"] * 40 / 5000, places=5)
        lo, hi = e["roi"]["lo"], e["roi"]["hi"]
        z = NormalDist().inv_cdf(0.975)
        self.assertAlmostEqual(math.exp(e["prior"]["mu"] - z * e["prior"]["sigma"]), lo, places=4)
        self.assertAlmostEqual(math.exp(e["prior"]["mu"] + z * e["prior"]["sigma"]), hi, places=4)
        self.assertIn("lognormal_dist_from_range", e["prior"]["meridian"])
        self.assertIn("real", e["evidence"])
        doc = mb.merge_priors(None, e)
        doc = mb.merge_priors(doc, mb.export_priors(lift_test(100, 150), "search", 2000))
        self.assertEqual(doc["channel_order"], ["meta", "search"])
        self.assertIn("LogNormal([", doc["meridian_code"])
        self.assertIn("name=constants.ROI_M", doc["meridian_code"])

    def test_refusals(self):
        null = lift_test(200, 205)
        with self.assertRaises(ValueError) as cm:
            mb.export_priors(null, "meta", 5000)
        self.assertIn("--allow-null", str(cm.exception))
        e = mb.export_priors(null, "meta", 5000, allow_null=True)
        self.assertFalse(e["significant"])
        self.assertIn("lognormal_dist_from_mean_std", e["prior"]["meridian"])
        srm = AB.analyze([{"variant": "holdout", "visitors": 10000, "conversions": 200},
                          {"variant": "exposed", "visitors": 8000, "conversions": 260}])
        with self.assertRaises(ValueError):
            mb.export_priors(srm, "meta", 5000, allow_null=True)          # untrusted is never exported
        with self.assertRaises(ValueError):
            mb.export_priors({**lift_test(), "evidence": "simulated"}, "meta", 5000)
        with self.assertRaises(ValueError):
            mb.export_priors(lift_test(260, 200), "meta", 5000, allow_null=True)   # negative lift


class ReviewFixes(unittest.TestCase):
    def test_calibration_inputs_are_per_unit_of_spend(self):
        res = lift_test()                                   # 60 incremental conversions among 10,000 exposed
        e = mb.export_priors(res, "meta", 5000)
        cb = e["calibration_builder_inputs"]
        self.assertAlmostEqual(e["incremental_conversions"]["value"], 60, places=6)
        self.assertAlmostEqual(cb["point_estimate"], 0.012, places=6)
        self.assertAlmostEqual(cb["standard_error"], e["incremental_conversions"]["standard_error"] / 5000, places=6)
        self.assertEqual(cb["kpi_type"], "non_revenue")
        r = mb.export_priors(res, "meta", 5000, value_per_conversion=40)["calibration_builder_inputs"]
        self.assertAlmostEqual(r["point_estimate"], 0.48, places=6)
        self.assertEqual(r["kpi_type"], "revenue")

    def test_ratio_metric_is_refused(self):
        rows = []
        for arm, clicks in (("holdout", 2), ("exposed", 3)):
            for u in range(300):
                rows.append({"variant": arm, "user_id": f"{arm}{u}", "clicks": clicks + u % 3, "impressions": 100})
        res = AB.analyze(rows)
        self.assertEqual(res["input"]["kind"], "ratio")
        with self.assertRaises(ValueError) as cm:
            mb.export_priors(res, "meta", 5000, allow_null=True)
        self.assertIn("ratio", str(cm.exception))

    def test_step_too_small_is_refused(self):
        curves = {"a": {"type": "hill", "ec": 100, "slope": 1, "max_response": 1}}
        with self.assertRaises(ValueError) as cm:
            mb.allocate(curves, 1000000, 1e-12)
        self.assertIn("too small", str(cm.exception))


class CLI(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.runs = os.path.join(self.d, "runs")

    def run_cli(self, *args):
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "mmm", *args],
                           capture_output=True, text=True, timeout=120, cwd=self.d)
        return p.returncode, json.loads(p.stdout)

    def test_round_trip(self):
        ab = os.path.join(self.d, "abtest.json")
        AB.save(lift_test(), ab)
        code, out = self.run_cli("export-priors", "--abtest", ab, "--channel", "meta", "--spend", "5000",
                                 "--out", os.path.join(self.d, "priors.json"))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["channels"], ["meta"])
        curves = os.path.join(self.d, "curves.json")
        with open(curves, "w", encoding="utf-8") as f:
            json.dump({"channels": {"meta": {"ec": 1000, "slope": 1, "max_response": 200},
                                    "tv": {"hill": {"ec": 1000, "slope": 1}, "max_response": 100,
                                           "adstock": {"decay": 0.4}}}}, f)
        code, out = self.run_cli("import-curves", "--file", curves, "--source", "Meridian test fit", "--runs", self.runs)
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(os.path.join(self.runs, "mmm_curves.json")))
        code, out = self.run_cli("budget", "--total", "3000", "--step", "1", "--runs", self.runs)
        self.assertEqual(code, 0, out)
        self.assertIn("Meridian test fit", out["notes"][0])
        self.assertTrue(os.path.isfile(os.path.join(self.runs, "mmm_budget.md")))
        code, out = self.run_cli("budget", "--total", "100", "--runs", os.path.join(self.d, "empty"))
        self.assertEqual(code, 1)


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_mmm", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "a_run"))
        self.ab = os.path.join(self.d, "mirofish_runs", "a_run", "abtest.json")
        AB.save(lift_test(), self.ab)
        self.calls = []

        def fake_sh(args, timeout=120):
            if args == ["home"]:
                return {"ok": True, "stdout": self.d + "\n", "stderr": ""}
            self.calls.append(args)
            return {"ok": True, "stdout": json.dumps({"ok": True}), "stderr": ""}
        p = mock.patch.object(self.mcp, "sh", fake_sh)
        p.start()
        self.addCleanup(p.stop)

    def test_mcp_tool(self):
        self.assertIn("mmm", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("mmm", {"action": "export_priors", "abtest": self.ab, "spend": 5000, "channel": "meta"})
        args = self.calls[-1]
        self.assertEqual(args[:3], ["cli", "mmm", "export-priors"])
        out = args[args.index("--out") + 1]
        self.assertEqual(out, os.path.join(os.path.realpath(os.path.dirname(self.ab)), "priors.json"))
        self.mcp.call("mmm", {"action": "budget", "total": 1000})
        self.assertIn("--total", self.calls[-1])
        n = len(self.calls)
        for bad in ({"action": "export_priors", "abtest": "abtest.json", "spend": 1},
                    {"action": "export_priors", "abtest": self.ab},
                    {"action": "import_curves", "file": self.d},
                    {"action": "budget"}, {"action": "drop"}):
            self.assertIn("error", self.mcp.call("mmm", bad))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_mmm", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("mmm", t.MCP_TOOLS)
        self.assertEqual(t.classify("mmm", {"action": "budget"})["cost"], t.FREE)
        self.assertEqual(t.classify("cli", {"args": ["mmm", "budget"]})["cost"], t.FREE)
        self.assertNotIn("mmm", t.SIMULATED)
        for name in t.all_tools():
            self.assertTrue(any(name in t.phase_tools(p) for p in t.PHASES), name)


if __name__ == "__main__":
    unittest.main()
