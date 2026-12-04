"""Geo-holdout designer (claude_cli/geo.py): reading history, the synthetic-control solver, recovering a known injected
lift inside the interval, power rising with lift, a seeded plan that repeats, the simulated planning lift, the CLI and
the tools."""

import csv
import importlib.util
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import geo  # noqa: E402

ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))
START = date(2025, 11, 3)


def make_history(path, markets=16, weeks=52, lift=0.0, treated=(), start=40, seed=1, noise=0.02, daily=False):
    """Markets share a seasonal, drifting factor with their own loading and level, plus noise. `lift` is multiplied
    into the treated markets from week `start` on. Returns the test's first date."""
    rng = random.Random(seed)
    base = {f"M{i:02d}": rng.uniform(80, 400) for i in range(markets)}
    load = {m: rng.uniform(0.8, 1.2) for m in base}
    f, lvl = [], 1.0
    for t in range(weeks):
        lvl *= math.exp(rng.gauss(0, 0.03))
        f.append(lvl * (1 + 0.15 * math.sin(2 * math.pi * t / 52)))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "market", "sales"])
        for t in range(weeks):
            for m, b in base.items():
                y = b * (1 + load[m] * (f[t] - 1)) * (1 + rng.gauss(0, noise))
                if m in treated and t >= start:
                    y *= 1 + lift
                if daily:
                    for k in range(7):
                        w.writerow([(START + timedelta(weeks=t, days=k)).isoformat(), m, round(y / 7, 4)])
                else:
                    w.writerow([(START + timedelta(weeks=t)).isoformat(), m, round(y, 4)])
    return (START + timedelta(weeks=start)).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.path = os.path.join(self.d, "markets.csv")


class Solver(unittest.TestCase):
    def test_recovers_known_weights_and_stays_on_the_simplex(self):
        rng = random.Random(3)
        cols = [[1 + 0.3 * math.sin(t / (k + 2)) + rng.gauss(0, 0.05) for t in range(40)] for k in range(6)]
        true = [0.5, 0.3, 0.2, 0, 0, 0]
        target = [sum(w * c[t] for w, c in zip(true, cols)) for t in range(40)]
        w = geo.simplex_lsq(cols, target)
        for a, b in zip(w, true):
            self.assertAlmostEqual(a, b, places=6)
        noisy = [x + rng.gauss(0, 0.05) for x in target]
        w = geo.simplex_lsq(cols, noisy)
        self.assertAlmostEqual(sum(w), 1.0, places=9)
        self.assertTrue(all(x >= 0 for x in w))

        def sse(v):
            return sum((a - sum(x * c[t] for x, c in zip(v, cols))) ** 2 for t, a in enumerate(noisy))
        for _ in range(300):                                     # no feasible point does better
            r = [rng.random() for _ in cols]
            self.assertLessEqual(sse(w), sse([x / sum(r) for x in r]) + 1e-12)

    def test_linear_solver(self):
        self.assertEqual([round(x, 9) for x in geo.solve([[2, 1], [1, 3]], [3, 5])], [0.8, 1.4])
        self.assertIsNone(geo.solve([[1, 2], [2, 4]], [1, 2]))


class Reading(Base):
    def test_long_daily_and_wide(self):
        make_history(self.path, markets=5, weeks=20, daily=True)
        h = geo.read_history(self.path)
        self.assertEqual((h["grain"], len(h["dates"]), h["kpi"]), ("day summed to week", 20, "sales"))
        weekly = os.path.join(self.d, "w.csv")
        make_history(weekly, markets=5, weeks=20)
        hw = geo.read_history(weekly)
        self.assertAlmostEqual(h["series"]["M00"][3], hw["series"]["M00"][3], places=2)
        wide = os.path.join(self.d, "wide.csv")
        with open(wide, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["week", "North", "South", "East"])
            for t in range(12):
                w.writerow([(START + timedelta(weeks=t)).isoformat(), 10 + t, 20 + t, 30 + t])
        h = geo.read_history(wide, date_col="week")
        self.assertEqual(h["markets"], ["East", "North", "South"])

    def test_market_with_gaps_is_left_out_and_named(self):
        make_history(self.path, markets=5, weeks=12)
        with open(self.path) as f:
            lines = f.read().splitlines()
        with open(self.path, "w") as f:
            f.write("\n".join(l for l in lines if not ("M04" in l and l.startswith("2025-11-10"))) + "\n")
        h = geo.read_history(self.path)
        self.assertNotIn("M04", h["markets"])
        self.assertTrue(any("M04" in n for n in h["notes"]))


    def test_daily_gap_drops_the_market_not_the_week(self):
        make_history(self.path, markets=5, weeks=20, daily=True)
        with open(self.path) as f:
            lines = f.read().splitlines()
        gap = (START + timedelta(weeks=8, days=3)).isoformat()          # one interior day missing for M04
        with open(self.path, "w") as f:
            f.write("\n".join(l for l in lines if not (l.startswith(gap) and "M04" in l)) + "\n")
        h = geo.read_history(self.path)
        self.assertNotIn("M04", h["markets"])
        self.assertTrue(any("M04" in n and "missing days" in n for n in h["notes"]))
        self.assertEqual(len(h["dates"]), 20)                           # the complete markets keep every week
        steps = {(date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in zip(h["dates"], h["dates"][1:])}
        self.assertEqual(steps, {7})

    def test_a_week_missing_everywhere_is_not_skipped_over(self):
        make_history(self.path, markets=5, weeks=20)
        hole = (START + timedelta(weeks=9)).isoformat()
        with open(self.path) as f:
            lines = f.read().splitlines()
        with open(self.path, "w") as f:
            f.write("\n".join(l for l in lines if not l.startswith(hole)) + "\n")
        with self.assertRaises(ValueError) as ctx:
            geo.read_history(self.path)
        self.assertIn("no data for any market", str(ctx.exception))


class Review(unittest.TestCase):
    def test_placebo_donors_come_from_each_placebos_own_pre_period(self):
        # Y tracks the test market for the first 25 weeks, X only afterwards
        rng = random.Random(5)
        T = 50
        base = [100 * (1 + 0.3 * math.sin(t / 3)) + rng.gauss(0, 2) for t in range(T)]
        other = [100 * (1 + 0.3 * math.cos(t / 2)) + rng.gauss(0, 2) for t in range(T)]
        series = {"TEST": base,
                  "Y": [b if t < 25 else o for t, (b, o) in enumerate(zip(base, other))],
                  "X": [o if t < 25 else b * 1.01 for t, (b, o) in enumerate(zip(base, other))],
                  "Z": [100 + rng.gauss(0, 5) for _ in range(T)]}
        hist = {"dates": [(START + timedelta(weeks=t)).isoformat() for t in range(T)], "markets": sorted(series),
                "series": series, "kpi": "sales", "grain": "week", "notes": []}
        self.assertEqual(geo.rank_pool(hist, ["TEST"], 20, 1)[0][0], "Y")
        designs = geo.prefix_designs(hist, ["TEST"], 1)
        self.assertEqual(designs(20).pool, ["Y"])
        self.assertIs(designs(20), designs(21))                         # same pool, one shared design
        full = geo.Design(hist, ["TEST"], [m for m, _ in geo.rank_pool(hist, ["TEST"], T, 1)])
        tp = geo.time_placebos(full, 2, 24, designs=designs)
        for w in tp:
            r = designs(w["start"]).read(w["start"], w["start"] + 2)
            self.assertAlmostEqual(w["log_error"], math.log(r["ratio"]))
        seen = []
        real = geo.rank_pool
        with mock.patch.object(geo, "rank_pool", side_effect=lambda h, t, end, *a, **k: seen.append(end) or real(h, t, end, *a, **k)):
            geo.analyze(hist, ["TEST"], hist["dates"][40], controls=1)
        self.assertTrue(all(e <= 40 for e in seen))
        self.assertTrue(any(e < 40 for e in seen))                      # placebos ranked on their own weeks

    def test_bad_end_date_is_refused(self):
        hist = {"dates": [(START + timedelta(weeks=t)).isoformat() for t in range(20)], "markets": ["A", "B", "C"],
                "series": {m: [100.0 + t + i for t in range(20)] for i, m in enumerate("ABC")}, "kpi": "k",
                "grain": "week", "notes": []}
        with self.assertRaises(ValueError) as ctx:
            geo.analyze(hist, ["A"], hist["dates"][12], end="2026-06-31")
        self.assertIn("--end", str(ctx.exception))


class Analyze(Base):
    def test_known_lift_is_inside_the_interval(self):
        for seed in (1, 2, 3):
            start = make_history(self.path, lift=0.10, treated=("M01", "M02"), start=44, seed=seed)
            res = geo.analyze(geo.read_history(self.path), ["M01", "M02"], start)
            lo, hi = res["ci"]
            self.assertLessEqual(lo, 0.10, seed)
            self.assertGreaterEqual(hi, 0.10, seed)
            self.assertGreater(lo, 0, seed)                   # a 10% lift with 2% noise is detected
            self.assertTrue(res["significant"])
            self.assertEqual(res["evidence"], "real")
            self.assertAlmostEqual(sum(c["weight"] for c in res["controls"]), 1.0, places=3)
            self.assertIn("Real incrementality", res["reading"])

    def test_no_lift_interval_covers_zero(self):
        start = make_history(self.path, lift=0.0, treated=("M01",), start=44, seed=5)
        res = geo.analyze(geo.read_history(self.path), ["M01"], start)
        self.assertLessEqual(res["ci"][0], 0)
        self.assertGreaterEqual(res["ci"][1], 0)
        self.assertGreater(res["placebo_in_space"]["markets"], 5)

    def test_errors(self):
        start = make_history(self.path, weeks=20)
        h = geo.read_history(self.path)
        with self.assertRaises(ValueError):
            geo.analyze(h, ["Nowhere"], start)
        with self.assertRaises(ValueError):
            geo.analyze(h, ["M01"], (START + timedelta(weeks=3)).isoformat())   # too little pre-period


class Plan(Base):
    def setUp(self):
        super().setUp()
        make_history(self.path, seed=4)
        self.h = geo.read_history(self.path)

    def test_power_rises_with_lift(self):
        res = geo.plan(self.h, treat=3, weeks=4, lift=0.05, sims=400, seed=7)
        powers = [r["power"] for r in res["power_curve"]]
        self.assertEqual(powers, sorted(powers))
        self.assertLess(powers[0], 0.5)
        self.assertEqual(powers[-1], 1.0)
        self.assertIsNotNone(res["mde"])
        ws, d, length, draws = self._windows(res)
        self.assertGreaterEqual(geo.power_at(ws, d, length, 2 * res["mde"], draws), 0.8)
        self.assertEqual(len(res["treated"]), 3)
        self.assertLessEqual(res["test_share_of_kpi"], 0.5)
        self.assertTrue(res["pairs"])
        self.assertEqual(res["evidence"], "real history")

    def _windows(self, res):
        d = geo.Design(self.h, res["treated"], [c["market"] for c in res["controls"]])
        ws = geo._windows(d, res["test_weeks"], len(self.h["dates"]))
        rng = random.Random(1)
        return ws, d, res["test_weeks"], [rng.randrange(len(ws)) for _ in range(300)]

    def test_injection_matches_a_real_reread(self):
        d = geo.Design(self.h, ["M01", "M02"], ["M03", "M04", "M05", "M06"])
        base = d.read(30, 34)
        bumped = d.read(30, 34, lift=0.07)
        self.assertAlmostEqual(bumped["ratio"], base["ratio"] * 1.07, places=9)

    def test_seeded_plan_repeats(self):
        a = geo.plan(self.h, treat=2, weeks=3, lift=0.04, sims=300, seed=11)
        b = geo.plan(self.h, treat=2, weeks=3, lift=0.04, sims=300, seed=11)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_given_markets_and_too_short_history(self):
        res = geo.plan(self.h, treated=["M05"], weeks=2, lift=0.05, sims=100)
        self.assertEqual((res["treated"], res["treated_basis"]), (["M05"], "given"))
        short = os.path.join(self.d, "short.csv")
        make_history(short, weeks=14)
        with self.assertRaises(ValueError):
            geo.plan(geo.read_history(short), weeks=4)

    def test_simulated_planning_lift_is_halved_and_labelled(self):
        run = os.path.join(self.d, "run")
        os.makedirs(run)
        with open(os.path.join(run, "experiment_result.json"), "w") as f:
            json.dump({"type": "ad", "metric": "ctr", "variants": [
                {"id": "A", "value": 2.0, "n": 200, "control": True}, {"id": "B", "value": 3.0, "n": 200}]}, f)
        info = geo.simulated_lift(run)
        self.assertEqual((info["simulated_lift"], info["planning_lift"]), (0.5, 0.25))
        self.assertIn("simulated", info["label"])
        res = geo.plan(self.h, weeks=4, lift=info["planning_lift"], lift_info=info, sims=100)
        self.assertIn("simulated", res["evidence"])
        self.assertIn("simulated, halved", res["reading"])
        self.assertIn("simulated", geo.markdown(res))


class CLI(Base):
    def run_cli(self, *args):
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "geo", *args],
                           capture_output=True, text=True, timeout=300)
        try:
            return p.returncode, json.loads(p.stdout or "{}")
        except ValueError:
            return p.returncode, {"stdout": p.stdout, "stderr": p.stderr}

    def test_plan_and_analyze(self):
        start = make_history(self.path, lift=0.12, treated=("M03",), start=44)
        code, out = self.run_cli("plan", "--history", self.path, "--lift", "0.05", "--sims", "200")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(os.path.join(self.d, "geo_plan.md")))
        code, out = self.run_cli("analyze", "--history", self.path, "--treated", "M03", "--start", start)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["evidence"], "real")
        self.assertTrue(out["ci"][0] <= 0.12 <= out["ci"][1])
        code, _ = self.run_cli("analyze", "--history", self.path)
        self.assertEqual(code, 1)
        code, _ = self.run_cli("plan", "--history", self.path, "--lift", "3")
        self.assertEqual(code, 1)
        code, _ = self.run_cli("plan", "--history", self.path, "--out", self.path)
        self.assertEqual(code, 1)
        report = os.path.join(self.d, "report.md")                    # the Markdown twin would replace the JSON
        code, _ = self.run_cli("plan", "--history", self.path, "--out", report)
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(report))


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_geo", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "a_run"))
        self.hist = os.path.join(self.d, "h.csv")
        with open(self.hist, "w") as f:
            f.write("date,market,sales\n")
        self.calls = []

        def fake_sh(args, timeout=120):
            if args == ["home"]:
                return {"ok": True, "stdout": self.d + "\n", "stderr": ""}
            self.calls.append(args)
            return {"ok": True, "stdout": json.dumps({"ok": True}), "stderr": ""}
        p = mock.patch.object(self.mcp, "sh", fake_sh)
        p.start()
        self.addCleanup(p.stop)

    def test_mcp_tool_paths(self):
        self.assertIn("geo_holdout", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("geo_holdout", {"action": "plan", "history": self.hist, "run": "a_run", "weeks": 3})
        args = self.calls[-1]
        self.assertEqual(args[:3], ["cli", "geo", "plan"])
        self.assertEqual(args[args.index("--out") + 1],
                         os.path.realpath(os.path.join(self.d, "mirofish_runs", "a_run", "geo_plan.json")))
        self.assertIn("--run-dir", args)
        self.mcp.call("geo_holdout", {"action": "analyze", "history": self.hist, "treated": "A,B", "start": "2026-11-01"})
        out = self.calls[-1][self.calls[-1].index("--out") + 1]
        self.assertTrue(out.startswith(os.path.realpath(os.path.join(self.d, "mirofish_runs", "geo"))))
        n = len(self.calls)
        self.assertIn("error", self.mcp.call("geo_holdout", {"action": "plan", "history": "relative.csv"}))
        self.assertIn("error", self.mcp.call("geo_holdout", {"action": "plan", "history": self.d}))
        self.assertIn("error", self.mcp.call("geo_holdout", {"action": "plan", "history": self.hist, "out": "/etc/x.json"}))
        self.assertIn("error", self.mcp.call("geo_holdout", {"action": "plan", "history": self.hist, "run": "../x"}))
        self.assertIn("error", self.mcp.call("geo_holdout", {"action": "analyze", "history": self.hist}))
        self.assertIn("error", self.mcp.call("geo_holdout", {"action": "delete", "history": self.hist}))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_geo", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("geo_holdout", t.MCP_TOOLS)
        self.assertEqual(t.classify("geo_holdout", {"action": "plan"})["cost"], t.FREE)
        self.assertIn("geo_holdout", t.LABELS)
        self.assertIn("geo", t.FREE_CLI)
        self.assertTrue(any("geo_holdout" in t.phase_tools(p) for p in t.PHASES))
        for name in t.all_tools():
            self.assertTrue(any(name in t.phase_tools(p) for p in t.PHASES), name)


if __name__ == "__main__":
    unittest.main()
