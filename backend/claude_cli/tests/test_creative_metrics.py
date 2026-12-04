"""Creative metrics from ad exports (claude_cli/creative_metrics.py): per-platform columns, hook rate, thumbstop, hold
rate, CTR, CPC, CPA, empty (never zero) metrics, the fatigue trend test, ads-import, the CLI and the tools."""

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
import creative_metrics as cm  # noqa: E402
import market_cli  # noqa: E402

ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))
FIX = os.path.join(HERE, "fixtures", "creative_metrics")


def by_name(out):
    return {c["creative"]: c for c in out["creatives"]}


class Platforms(unittest.TestCase):
    def test_meta(self):
        out = cm.analyze([os.path.join(FIX, "meta.csv")])
        self.assertEqual(out["sources"][0]["platform"], "meta")
        a = by_name(out)["Hook A"]
        # 7 days of 10,000 impressions; 3-second plays 3000 - 100i, ThruPlays 900 - 40i
        plays = sum(3000 - 100 * i for i in range(7))
        thru = sum(900 - 40 * i for i in range(7))
        clicks = sum(int(10000 * (2.0 - 0.15 * i) / 100) for i in range(7))
        conv = sum(3 + (i % 2) for i in range(7))
        self.assertAlmostEqual(a["hook_rate"], round(100 * plays / 70000, 2))
        self.assertEqual(a["thumbstop"], a["hook_rate"])
        self.assertAlmostEqual(a["hold_rate"], round(100 * thru / plays, 2))
        self.assertAlmostEqual(a["ctr"], round(100 * clicks / 70000, 3))
        self.assertAlmostEqual(a["cpc"], round(840 / clicks, 3))
        self.assertAlmostEqual(a["cpa"], round(840 / conv, 2))
        self.assertIn("ThruPlays", a["bases"]["hold_rate"])
        self.assertEqual(a["not_on_platform"], ["view_rate"])
        b = by_name(out)["Static B"]                      # image ad: empty video cells stay empty, not 0
        self.assertIsNone(b["hook_rate"])
        self.assertIsNone(b["hold_rate"])
        self.assertEqual(b["empty"], ["hook_rate", "thumbstop", "hold_rate"])
        self.assertEqual(out["evidence"], "real")

    def test_tiktok(self):
        out = cm.analyze([os.path.join(FIX, "tiktok.csv")])
        self.assertEqual(out["sources"][0]["platform"], "tiktok")
        c = by_name(out)["Dance C"]
        self.assertIsNone(c["hook_rate"])                 # no 3-second plays on TikTok
        self.assertIn("hook_rate", c["not_on_platform"])
        self.assertEqual(c["thumbstop"], 30.0)            # 2-second views 6000 / 20000
        self.assertEqual(c["hold_rate"], 40.0)            # 6-second 2400 / 2-second 6000
        self.assertIn("2-second", c["bases"]["thumbstop"])
        self.assertIn("destination", c["bases"]["ctr"])
        d = by_name(out)["Demo D"]
        self.assertIsNone(d["cpa"])                       # no conversions: CPA empty, not 0
        self.assertIn("cpa", d["empty"])

    def test_google(self):
        out = cm.analyze([os.path.join(FIX, "google.csv")])
        self.assertEqual(out["sources"][0]["platform"], "google")
        names = by_name(out)
        self.assertEqual(set(names), {"YouTube E", "Search F"})   # title lines and the Total row skipped
        e = names["YouTube E"]
        self.assertEqual((e["impressions"], e["view_rate"], e["ctr"], e["cpa"]), (25000.0, 30.0, 1.2, 20.0))
        self.assertIsNone(e["thumbstop"])
        self.assertEqual(e["currency"], "USD")
        f = names["Search F"]
        self.assertIsNone(f["view_rate"])                 # "--" views stay empty
        self.assertIn("view_rate", f["empty"])

    def test_missing_columns_stay_empty(self):
        out = cm.analyze([os.path.join(FIX, "meta_no_video.csv")], platform="meta")
        g = by_name(out)["Plain G"]
        self.assertEqual((g["ctr"], g["cpc"]), (1.0, 0.5))
        for k in ("hook_rate", "thumbstop", "hold_rate", "cpa"):
            self.assertIsNone(g[k], k)
        h = by_name(out)["Zero H"]
        self.assertIsNone(h["ctr"])                        # zero impressions: no CTR rather than 0
        self.assertEqual(g["fatigue"]["status"], "no dates")
        self.assertTrue(any("conversions" in n for n in out["notes"]))

    def test_unknown_export(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "x.csv")
        with open(p, "w") as f:
            f.write("name,value\na,1\n")
        with self.assertRaises(ValueError):
            cm.analyze([p])


class Fatigue(unittest.TestCase):
    def test_mann_kendall(self):
        up = cm.mann_kendall([1, 2, 3, 4, 5, 6, 7])
        self.assertEqual((up["S"], up["tau"]), (21, 1.0))
        self.assertLess(up["p_rising"], 0.01)
        flat = cm.mann_kendall([2, 2, 2, 2, 2])
        self.assertEqual(flat["S"], 0)
        self.assertEqual(flat["p_falling"], 0.5)

    def test_flags(self):
        out = cm.analyze([os.path.join(FIX, "meta.csv"), os.path.join(FIX, "tiktok.csv")])
        a = by_name(out)["Hook A"]["fatigue"]
        self.assertEqual(a["status"], "fatigue")
        self.assertTrue(a["fatigued"])
        self.assertLess(a["ctr_change_pct"], -20)
        self.assertLess(a["ctr_trend"]["p_falling"], 0.05)
        self.assertLess(a["frequency_trend"]["p_rising"], 0.05)
        self.assertEqual(by_name(out)["Static B"]["fatigue"]["status"], "ok")
        self.assertEqual(by_name(out)["Dance C"]["fatigue"]["status"], "ok")
        self.assertEqual(out["fatigued"], ["Hook A"])

    def test_falling_ctr_without_rising_frequency(self):
        rows = [{"creative": "X", "date": f"2026-11-0{i + 1}", "impressions": 1000.0, "link_clicks": 30.0 - 3 * i,
                 "frequency": 1.2} for i in range(6)]
        res = cm.fatigue(rows, {"date": "Day", "frequency": "Frequency"})
        self.assertEqual(res["status"], "CTR falling")
        res = cm.fatigue(rows[:3], {"date": "Day"})
        self.assertEqual(res["status"], "too few days")


class ReviewFixes(unittest.TestCase):
    """CodeRabbit review of #937: one date convention per column, real total rows only, no summed reach."""

    def meta_rows(self, dates, names=None, reach=None):
        names = names or ["Hook A"] * len(dates)
        return [{"Day": d, "Ad name": n, "Impressions": "1000", "Reach": str((reach or [800] * len(dates))[i]),
                 "Link clicks": "20", "Amount spent (USD)": "10"} for i, (d, n) in enumerate(zip(dates, names))]

    def test_one_date_convention_per_column(self):
        us = ["11/28/2026", "11/29/2026", "11/30/2026", "12/01/2026", "12/02/2026", "12/03/2026", "12/04/2026"]
        rows, info = cm.canonical_rows(self.meta_rows(us), "meta")
        self.assertEqual(info["date_format"], "%m/%d/%Y")
        self.assertEqual([r["date"] for r in rows][2:4], ["2026-11-30", "2026-12-01"])   # not January
        self.assertEqual([r["date"] for r in rows], sorted(r["date"] for r in rows))
        ambiguous = ["03/04/2026", "04/04/2026", "05/04/2026"]
        with self.assertRaises(ValueError) as ctx:
            cm.canonical_rows(self.meta_rows(ambiguous), "meta")
        self.assertIn("--date-order", str(ctx.exception))
        rows, _ = cm.canonical_rows(self.meta_rows(ambiguous), "meta", "dmy")
        self.assertEqual(rows[0]["date"], "2026-04-03")
        rows, _ = cm.canonical_rows(self.meta_rows(ambiguous), "meta", "mdy")
        self.assertEqual(rows[0]["date"], "2026-03-04")
        rows, info = cm.canonical_rows(self.meta_rows(["2026-11-02", "2026-11-03"]), "meta")
        self.assertEqual((rows[1]["date"], info["date_format"]), ("2026-11-03", "%Y-%m-%d"))

    def test_only_real_total_rows_are_dropped(self):
        rows, _ = cm.canonical_rows(self.meta_rows(["2026-11-02"] * 3, ["Total Fitness", "Total: Account", "Totals"]),
                                    "meta")
        self.assertEqual([r["creative"] for r in rows], ["Total Fitness"])

    def test_overlapping_rows_give_no_frequency(self):
        days = [f"2026-11-0{i}" for i in range(1, 6)]
        raw = []
        for i, d in enumerate(days):               # two placements a day: reach falls, unique reach does not
            raw += self.meta_rows([d, d], ["Hook A", "Hook A"], [1000 - 100 * i, 1000 - 100 * i])
        rows, info = cm.canonical_rows(raw, "meta")
        res = cm.fatigue(rows, info["columns"])
        self.assertTrue(all(p["frequency"] is None for p in res["series"]))
        self.assertNotIn("frequency_trend", res)


class Paths(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_ads_import_writes_creative_metrics(self):
        res = market_cli.ads_import(os.path.join(FIX, "meta.csv"), os.path.join(self.d, "past_ads.md"))
        self.assertTrue(os.path.isfile(res["creative_metrics"]))
        self.assertEqual(res["fatigued"], ["Hook A"])

    def test_ads_import_metrics_are_named_after_the_seed(self):
        a = market_cli.ads_import(os.path.join(FIX, "meta.csv"), os.path.join(self.d, "meta_ads.md"))
        b = market_cli.ads_import(os.path.join(FIX, "tiktok.csv"), os.path.join(self.d, "tiktok_ads.md"))
        self.assertEqual(a["creative_metrics"], os.path.join(self.d, "meta_ads.creative_metrics.json"))
        self.assertNotEqual(a["creative_metrics"], b["creative_metrics"])
        with open(a["creative_metrics"]) as f:
            self.assertEqual(json.load(f)["sources"][0]["platform"], "meta")      # not overwritten by the second
        # a seed called creative_metrics.md keeps its own Markdown and JSON
        c = market_cli.ads_import(os.path.join(FIX, "meta.csv"), os.path.join(self.d, "creative_metrics.md"))
        for p in (c["seed"], c["json"]):
            self.assertNotIn(p, (c["creative_metrics"], os.path.splitext(c["creative_metrics"])[0] + ".md"))
        with open(c["json"]) as f:
            self.assertIn("benchmarks", json.load(f))

    def test_cli(self):
        out = os.path.join(self.d, "cm.json")
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "creative-metrics", "--ads",
                            os.path.join(FIX, "meta.csv"), os.path.join(FIX, "google.csv"), "--out", out],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual((res["evidence"], res["fatigued"]), ("real", ["Hook A"]))
        self.assertTrue(os.path.isfile(os.path.join(self.d, "cm.md")))
        with open(out) as f:
            self.assertIsNone(by_name(json.load(f))["Search F"]["view_rate"])   # stays null in the JSON
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "creative-metrics", "--ads",
                            os.path.join(self.d, "missing.csv")], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 1)


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_cm", path)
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
        meta = os.path.join(FIX, "meta.csv")
        self.assertIn("creative_metrics", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("creative_metrics", {"ads": [meta], "run": "a_run"})
        args = self.calls[-1]
        self.assertEqual(args[:2], ["cli", "creative-metrics"])
        self.assertEqual(args[args.index("--out") + 1],
                         os.path.realpath(os.path.join(self.d, "mirofish_runs", "a_run", "creative_metrics.json")))
        self.mcp.call("creative_metrics", {"ads": [meta]})
        out = self.calls[-1][self.calls[-1].index("--out") + 1]
        self.assertTrue(out.startswith(os.path.realpath(os.path.join(self.d, "mirofish_runs", "creative_metrics"))))
        n = len(self.calls)
        self.assertIn("error", self.mcp.call("creative_metrics", {"ads": ["meta.csv"]}))
        self.assertIn("error", self.mcp.call("creative_metrics", {"ads": [FIX]}))
        self.assertIn("error", self.mcp.call("creative_metrics", {"ads": []}))
        self.assertIn("error", self.mcp.call("creative_metrics", {"ads": [meta], "out": "/etc/cm.json"}))
        self.assertIn("error", self.mcp.call("creative_metrics", {"ads": [meta], "platform": "snap"}))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_cm", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("creative_metrics", t.MCP_TOOLS)
        self.assertEqual(t.classify("creative_metrics", {"ads": ["/a.csv"]})["cost"], t.FREE)
        self.assertIn("creative_metrics", t.LABELS)
        self.assertIn("creative-metrics", t.FREE_CLI)
        self.assertTrue(any("creative_metrics" in t.phase_tools(p) for p in t.PHASES))
        for name in t.all_tools():
            self.assertTrue(any(name in t.phase_tools(p) for p in t.PHASES), name)


if __name__ == "__main__":
    unittest.main()
