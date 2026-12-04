"""Category norms (claude_cli/norms.py): simulated norms by category, platform and market, the minimum of 5 runs,
leaving the run itself out, real norms kept apart, percentiles, the dashboard badges, the CLI and the tools."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import norms  # noqa: E402

ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))
SAMPLE_RUN = os.path.join(HERE, "fixtures", "sample_run")


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def make_run(runs, name, ctr_ig, buy, intent=3.0, category="Fitness app", country="India", landing=None, tiktok=None):
    d = os.path.join(runs, name)
    write(os.path.join(d, "product_profile.json"), {"name": name, "category": category})
    write(os.path.join(d, "summary.json"), {"marketing": {
        "overall": {"n": 30, "convert_yes": buy, "ssr": {"purchase": {"mean": intent}}},
        "by_country": [{"key": country, "n": 20}, {"key": "Kenya", "n": 10}]}})
    creatives = [{"id": "ig1", "platform": "instagram"}, {"id": "ig2", "platform": "instagram"}]
    per = {"ig1": {"expected_ctr": ctr_ig - 0.5, "landing": {"clicks": 4, "conversion_after_click": landing}
                   if landing is not None else {}},
           "ig2": {"expected_ctr": ctr_ig + 0.5}}
    if tiktok is not None:
        creatives.append({"id": "tt1", "platform": "tiktok"})
        per["tt1"] = {"expected_ctr": tiktok}
    write(os.path.join(d, "feed_test.json"), {"creatives": creatives, "summary": {"per_creative": per}})
    return d


class Norms(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.runs = os.path.join(self.d, "runs")
        # six fitness runs in India: instagram CTR 1..6, would-buy 10..60
        for i in range(1, 7):
            make_run(self.runs, f"fit_{i}", ctr_ig=float(i), buy=10.0 * i, intent=2.0 + 0.4 * i, landing=5.0 * i)
        make_run(self.runs, "coffee", ctr_ig=9.0, buy=90.0, category="Coffee subscription", country="Kenya", tiktok=4.0)

    def row(self, pos, metric, platform="*"):
        return next(r for r in pos["rows"] if r["metric"] == metric and r["platform"] == platform)

    def test_percentile_known_answer(self):
        self.assertEqual(norms.percentile(3.0, [1.0, 2.0, 4.0, 5.0]), 50.0)
        self.assertEqual(norms.percentile(3.0, [1.0, 3.0, 5.0, 7.0]), 37.5)       # a tie counts half
        self.assertEqual(norms.percentile(9.0, [1.0, 2.0]), 100.0)

    def test_most_specific_group_with_five_runs_and_the_run_left_out(self):
        store = norms.build(self.runs)
        pos = norms.show(store, os.path.join(self.runs, "fit_4"))
        ig = self.row(pos, "ctr", "instagram")
        self.assertTrue(ig["shown"])
        self.assertEqual(ig["n"], 5)                            # fit_1..6 minus itself; coffee is another category
        self.assertEqual(ig["group"], "same category, platform and market")
        self.assertEqual(ig["percentile"], 60.0)                 # 4 is above 1, 2, 3 of {1, 2, 3, 5, 6}
        self.assertEqual(ig["evidence"], "simulated")
        buy = self.row(pos, "would_buy")
        self.assertEqual((buy["percentile"], buy["n"]), (60.0, 5))
        self.assertEqual(self.row(pos, "intent_mean")["n"], 5)
        self.assertEqual(self.row(pos, "landing_conversion", "instagram")["n"], 5)

    def test_no_norm_under_five_runs(self):
        shutil.rmtree(os.path.join(self.runs, "fit_6"))
        store = norms.build(self.runs)
        pos = norms.show(store, os.path.join(self.runs, "fit_4"))
        ig = self.row(pos, "ctr", "instagram")
        # 4 other fitness runs: the category group is too small; the platform-wide group has 5 (with coffee)
        self.assertEqual(ig["n"], 5)
        self.assertEqual(ig["group"], "same platform")
        tt = norms.show(store, os.path.join(self.runs, "coffee"))
        tiktok = self.row(tt, "ctr", "tiktok")
        self.assertFalse(tiktok["shown"])
        self.assertIsNone(tiktok["percentile"])
        self.assertIn("5 needed", tiktok["note"])
        md = norms.position_markdown(tt)
        self.assertIn("No norm yet", md)

    def test_real_norms_are_kept_apart(self):
        # real CTRs far above every simulated one: the simulated percentile must not move, and the real norm shows
        # only as a reference with its own n
        before = self.row(norms.show(norms.build(self.runs), os.path.join(self.runs, "fit_4")), "ctr", "instagram")
        for i in range(1, 6):
            write(os.path.join(self.runs, f"fit_{i}", "backtest.json"),
                  {"pairs": [{"creative": "ig1", "real_ctr": 50.0 + i}, {"creative": "ig2", "real_ctr": 60.0 + i}]})
        store = norms.build(self.runs)
        self.assertEqual(store["n_real_sources"], 5)
        pos = norms.show(store, os.path.join(self.runs, "fit_4"))
        ig = self.row(pos, "ctr", "instagram")
        self.assertEqual(ig["percentile"], before["percentile"])
        self.assertEqual(ig["real_norm"]["n"], 5)
        self.assertEqual(ig["real_norm"]["evidence"], "real")
        self.assertGreater(ig["real_norm"]["median"], 50)
        self.assertNotIn("backtest.json", json.dumps(store["simulated"]))
        # four real sources are too few for a real norm
        os.remove(os.path.join(self.runs, "fit_5", "backtest.json"))
        self.assertIsNone(self.row(norms.show(norms.build(self.runs), os.path.join(self.runs, "fit_4")),
                                   "ctr", "instagram")["real_norm"])

    def test_real_sources_read(self):
        write(os.path.join(self.runs, "past_ads.json"), {"total": {}, "benchmarks": {
            "default": {"ctr": 1.2, "conv_rate": 3.0}, "instagram": {"ctr": 0.9, "conv_rate": 2.5}}})
        write(os.path.join(self.runs, "fit_1", "abtest.json"), {
            "evidence": "real", "control": "A", "input": {"kind": "aggregate"}, "verdict": {"decision": "ship"},
            "arms": [{"variant": "A", "pct": 3.1, "n": 1000}, {"variant": "B", "pct": 3.9, "n": 1000}]})
        write(os.path.join(self.runs, "ads.normalized.json"), {"source_type": "ads", "observations": [
            {"impressions": 1000, "clicks": 20, "platform": "tiktok"}, {"impressions": 1000, "clicks": 10, "platform": "tiktok"}]})
        store = norms.build(self.runs)
        self.assertEqual(store["n_real_sources"], 3)
        real = store["real"]
        self.assertEqual(real["ctr|unknown|instagram|unknown"]["values"], {"past_ads.json": 0.9})
        self.assertEqual(real["ctr|unknown|tiktok|unknown"]["values"], {"ads.normalized.json": 1.5})
        self.assertEqual(real["ab_conversion|fitness app|*|india"]["values"], {os.path.join("fit_1", "abtest.json"): 3.1})
        self.assertFalse(real["ab_conversion|*|*|*"]["shown"])

    def test_dashboard_badges(self):
        run = os.path.join(self.d, "dash")
        shutil.copytree(SAMPLE_RUN, run)
        pos = norms.show(norms.build(self.runs), os.path.join(self.runs, "fit_4"))
        norms.write(pos, os.path.join(run, "norms_position.json"), norms.position_markdown(pos))
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "export", "--run-dir", run, "--out",
                            os.path.join(run, "dashboard.html")], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(run, "dashboard.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("Category norms</h2>", page)
        self.assertIn("60th percentile", page)
        self.assertIn("n=5", page)

    def test_cli(self):
        def run(*args):
            p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "norms", *args],
                               capture_output=True, text=True, timeout=120)
            return p.returncode, json.loads(p.stdout)
        code, out = run("build", "--runs", self.runs)
        self.assertEqual((code, out["runs"]), (0, 7))
        self.assertTrue(os.path.isfile(os.path.join(self.runs, "norms.md")))
        code, out = run("show", "--run-dir", os.path.join(self.runs, "fit_4"))
        self.assertEqual(code, 0)
        self.assertTrue(out["simulated"])
        self.assertTrue(os.path.isfile(os.path.join(self.runs, "fit_4", "norms_position.json")))
        with open(os.path.join(self.runs, "fit_4", "norms_position.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertIn("60th percentile (n=5)", md)
        self.assertNotIn("—", md)
        code, out = run("show", "--runs", self.runs)
        self.assertEqual(code, 1)


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_norms", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "a_run"))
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
        self.assertIn("norms", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("norms", {"action": "show", "run": "a_run", "platform": "instagram"})
        args = self.calls[-1]
        self.assertEqual(args[:3], ["cli", "norms", "show"])
        self.assertEqual(args[args.index("--run-dir") + 1], os.path.realpath(os.path.join(self.d, "mirofish_runs", "a_run")))
        n = len(self.calls)
        self.assertIn("error", self.mcp.call("norms", {"action": "show", "run": "../x"}))
        self.assertIn("error", self.mcp.call("norms", {"action": "nope"}))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_norms", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("norms", t.MCP_TOOLS)
        self.assertEqual(t.classify("norms", {"action": "show"})["cost"], t.FREE)
        self.assertIn("norms", t.phase_tools("review"))
        self.assertIn("norms", t.LABELS)


if __name__ == "__main__":
    unittest.main()
