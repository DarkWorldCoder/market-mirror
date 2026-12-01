"""Bass diffusion launch curve (claude_cli/bass.py): recovering known p and q, counting simulated adoption from a run,
the bootstrap band, the simulated labels, locking into the forecast ledger and scoring, the CLI and the tools."""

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
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import bass  # noqa: E402
import forecast_ledger  # noqa: E402
import scorecard  # noqa: E402

ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def persona(i):
    return {"agent_id": i, "kind": "persona", "name": f"P{i}", "segment": "S", "country": "India"}


def make_run(runs, name="launch", shift=0):
    """Brand is agent 0. Adopters: 1 posts positively in round 1; 2 and 3 comment positively in round 2 (3 also in
    round 4); 4 likes a brand post in round 2; 5 reposts it in round 3; 6 posts negatively (not an adopter); 7 likes
    a persona's post (not an adopter). The timeline has rounds 0 to 6. shift moves every round by that much."""
    d = os.path.join(runs, name)
    r0, r1, r2, r3, r4 = (r + shift for r in range(5))
    brand = {"agent_id": 0, "kind": "graph", "name": "Fitloop"}
    posts = [
        {"author": brand, "is_brand": True, "round": r0, "sentiment": "neu", "comments": [
            {"author": persona(2), "round": r2, "sentiment": "pos"},
            {"author": persona(3), "round": r4, "sentiment": "pos"}]},
        {"author": persona(1), "round": r1, "sentiment": "pos", "comments": [
            {"author": persona(3), "round": r2, "sentiment": "pos"}]},
        {"author": persona(6), "round": r1, "sentiment": "neg", "comments": []}]
    people = {str(i): persona(i) for i in range(1, 9)}
    people["0"] = brand
    write(os.path.join(d, "feed_story.json"), {"platforms": {"reddit": {"posts": posts}}, "people": people,
                                               "brand_posts": [posts[0]]})
    write(os.path.join(d, "actions.json"), [
        {"agent_id": 4, "action_type": "LIKE_POST", "round_num": r2, "action_args": {"post_author_name": "Fitloop"}},
        {"agent_id": 5, "action_type": "REPOST", "round_num": r3, "action_args": {"original_author_name": "Fitloop"}},
        {"agent_id": 7, "action_type": "LIKE_POST", "round_num": r3, "action_args": {"post_author_name": "P1"}},
        {"agent_id": 0, "action_type": "LIKE_POST", "round_num": r3, "action_args": {"post_author_name": "Fitloop"}}])
    write(os.path.join(d, "timeline.json"), [{"round_num": r + shift} for r in range(7)])
    write(os.path.join(d, "summary.json"), {"agents": 8})
    return d


class Recovery(unittest.TestCase):
    def test_closed_forms(self):
        p, q = 0.03, 0.38
        t = 5.0
        e = math.exp(-(p + q) * t)
        self.assertAlmostEqual(bass.bass_F(t, p, q), (1 - e) / (1 + (q / p) * e), places=12)
        self.assertAlmostEqual(bass.peak(p, q), math.log(q / p) / (p + q), places=12)    # 6.19 periods
        self.assertIsNone(bass.peak(0.3, 0.1))
        self.assertAlmostEqual(sum(bass.new_adopters(p, q, 1000, 400)), 1000, places=6)

    def test_recovers_known_p_and_q_without_noise(self):
        for p, q, m, T in ((0.03, 0.38, 1000, 30), (0.01, 0.5, 250, 25), (0.1, 0.2, 5000, 20)):
            f = bass.fit(bass.new_adopters(p, q, m, T))
            self.assertAlmostEqual(f["p"] / p, 1, delta=1e-3, msg=(p, q))
            self.assertAlmostEqual(f["q"] / q, 1, delta=1e-3, msg=(p, q))
            self.assertAlmostEqual(f["m"] / m, 1, delta=1e-3, msg=(p, q))

    def test_recovers_known_p_and_q_with_noise(self):
        rng = random.Random(1)
        y = [max(0.0, v + rng.gauss(0, v ** 0.5)) for v in bass.new_adopters(0.03, 0.38, 1000, 30)]
        f = bass.fit(y)
        self.assertAlmostEqual(f["p"], 0.03, delta=0.01)
        self.assertAlmostEqual(f["q"], 0.38, delta=0.06)
        self.assertAlmostEqual(f["m"], 1000, delta=60)
        res = bass.analyze(series=y, reps=200)
        lo, hi = res["fit"]["q_95"]
        self.assertLess(lo, res["fit"]["q"])
        self.assertGreater(hi, res["fit"]["q"])

    def test_bootstrap_interval_coverage(self):
        # over 10 seeded noisy datasets the 95% intervals hold the true p and q in most of them (about 88-90% over 40
        # datasets: the percentile bootstrap with few rounds runs a little short of 95%)
        hit_p = hit_q = 0
        for s in range(10):
            rng = random.Random(100 + s)
            y = [max(0.0, v + rng.gauss(0, v ** 0.5)) for v in bass.new_adopters(0.03, 0.38, 1000, 30)]
            f = bass.analyze(series=y, reps=60, seed=s)["fit"]
            hit_p += f["p_95"][0] <= 0.03 <= f["p_95"][1]
            hit_q += f["q_95"][0] <= 0.38 <= f["q_95"][1]
        self.assertGreaterEqual(hit_p, 7)
        self.assertGreaterEqual(hit_q, 7)

    def test_cap_at_the_panel(self):
        y = bass.new_adopters(0.05, 0.6, 30, 6)           # truncated early: m is not identified without a cap
        f = bass.fit(y, cap=40)
        self.assertLessEqual(f["m"], 40 + 1e-9)
        self.assertGreaterEqual(f["m"], sum(y) - 1e-9)


class FromARun(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.runs = os.path.join(self.d, "runs")
        self.run = make_run(self.runs)

    def test_adoption_counting(self):
        a = bass.adoption(self.run)
        self.assertEqual(a["rounds"], [0, 1, 2, 3, 4, 5, 6])
        self.assertEqual(a["series"], [0, 1, 3, 1, 0, 0, 0])            # 1 | 2, 3, 4 | 5
        self.assertEqual(a["people"], 5)
        self.assertEqual(a["panel"], 8)
        self.assertEqual(a["how"], {"positive post": 1, "positive comment": 2, "liked or reposted a brand post": 2})

    def test_rounds_that_start_at_1_add_no_phantom_period(self):
        # the same run with every round moved up by 1 (rounds 1 to 7) or by 5: same series, same fit
        base = bass.adoption(self.run)
        fit0 = bass.analyze(self.run, periods=8, reps=40)["fit"]
        for shift in (1, 5):
            run = make_run(self.runs, f"shift_{shift}", shift=shift)
            a = bass.adoption(run)
            self.assertEqual(a["rounds"], [r + shift for r in base["rounds"]])
            self.assertEqual(a["series"], base["series"])
            fit = bass.analyze(run, periods=8, reps=40)["fit"]
            for k in ("p", "q", "m", "r2", "p_95", "q_95"):
                self.assertEqual(fit[k], fit0[k], (shift, k))

    def test_analysis_is_labelled_simulated_and_scaled(self):
        res = bass.analyze(self.run, market_size=10000, periods=12, reps=60)
        self.assertEqual(res["evidence"], "simulated")
        self.assertIn("not a sales forecast", res["label"])
        self.assertTrue(res["projection"]["round_is_one_period"])
        self.assertEqual(res["projection"]["unit"], "people in the market")
        share = res["fit"]["adoption_share"]
        self.assertLessEqual(share, 1.0)
        self.assertAlmostEqual(res["projection"]["ultimate_adopters"], 10000 * share, delta=1)
        self.assertEqual(len(res["projection"]["curve"]), 12)
        md = bass.markdown(res)
        self.assertIn("(simulated)", md)
        self.assertNotIn("—", md)

    def test_own_series_and_too_little_data(self):
        write(os.path.join(self.run, "adoption.json"), {"new_adopters": [1, 4, 9, 7, 3, 1]})
        self.assertEqual(bass.adoption(self.run)["series"], [1, 4, 9, 7, 3, 1])
        with self.assertRaises(ValueError):
            bass.analyze(series=[1, 2, 1])
        with self.assertRaises(ValueError):
            bass.analyze(series=[0, 1, 0, 0, 0])
        empty = os.path.join(self.runs, "empty")
        os.makedirs(empty)
        with self.assertRaises(ValueError):
            bass.adoption(empty)

    def test_lock_once_then_score(self):
        ledger = os.path.join(self.runs, "forecast_ledger.jsonl")
        res = bass.analyze(series=bass.new_adopters(0.03, 0.38, 100, 12), panel=200, market_size=1000, periods=10, reps=40)
        entry = bass.lock(res, self.run, ledger, note="launch week")
        self.assertEqual(entry["kind"], "bass_lock")
        rows = forecast_ledger.read_ledger(ledger)
        self.assertEqual([r["kind"] for r in rows], ["bass_lock"])
        with open(os.path.join(self.run, "bass_lock.json"), encoding="utf-8") as f:
            locked = json.load(f)
        digest = locked.pop("sha256")
        self.assertEqual(forecast_ledger.sha(locked), digest)
        with self.assertRaises(ValueError):
            bass.lock(res, self.run, ledger)
        # the scorecard reads the ledger without complaining and counts the lock as pending
        sc = scorecard.build(self.runs)
        self.assertFalse(any("bass" in n for n in sc["notes"]))
        self.assertEqual(sc["pending_forecasts"], 1)
        real = [c * 0.9 for c in locked["prediction"]["cumulative"][:6]]
        out = bass.score(self.run, {"cumulative": real}, ledger, "Shopify orders")
        self.assertEqual(out["result"]["periods"], 6)
        self.assertAlmostEqual(out["result"]["mape_cumulative"], 100 * 0.1 / 0.9, delta=0.05)
        self.assertEqual(out["evidence"]["actual"], "real")
        self.assertEqual(scorecard.build(self.runs)["pending_forecasts"], 0)
        locked["prediction"]["p"] = 0.5                               # tampering breaks the hash
        write(os.path.join(self.run, "bass_lock.json"), {**locked, "sha256": digest})
        with self.assertRaises(ValueError):
            bass.score(self.run, {"per_period": [1, 2]}, ledger)

    def test_lock_stores_the_unit_and_a_simulated_people_lock_is_not_scored(self):
        ledger = os.path.join(self.runs, "forecast_ledger.jsonl")
        res = bass.analyze(series=bass.new_adopters(0.03, 0.38, 100, 12), panel=200, periods=10, reps=40)
        self.assertEqual(res["projection"]["unit"], "simulated people")
        entry = bass.lock(res, self.run, ledger)
        self.assertEqual(entry["prediction"]["unit"], "simulated people")
        with open(os.path.join(self.run, "bass_lock.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["prediction"]["unit"], "simulated people")
        with self.assertRaises(ValueError) as e:
            bass.score(self.run, {"per_period": [100, 200, 300]}, ledger, "Shopify orders")
        self.assertIn("simulated people", str(e.exception))
        self.assertEqual([r["kind"] for r in forecast_ledger.read_ledger(ledger)], ["bass_lock"])   # nothing scored
        # an older lock with no unit and no market size is read as simulated people too
        with open(os.path.join(self.run, "bass_lock.json"), encoding="utf-8") as f:
            old = json.load(f)
        old.pop("sha256")
        old["prediction"].pop("unit")
        write(os.path.join(self.run, "bass_lock.json"), {**old, "sha256": forecast_ledger.sha(old)})
        with self.assertRaises(ValueError):
            bass.score(self.run, {"per_period": [100, 200, 300]}, ledger)

    def test_cli_locks_only_with_a_market_size_or_lock(self):
        def run(*args):
            p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "bass", "--run-dir", self.run,
                                "--bootstrap", "40", "--periods", "8", *args], capture_output=True, text=True,
                               timeout=180)
            return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr
        lock_file = os.path.join(self.run, "bass_lock.json")
        code, out, _ = run()
        self.assertEqual(code, 0)
        self.assertIsNone(out["lock"])
        self.assertIn("not locked", out["lock_note"])
        self.assertFalse(os.path.exists(lock_file))
        code, out, _ = run("--lock")
        self.assertEqual(code, 0)
        self.assertEqual(out["lock"]["prediction"]["unit"], "simulated people")
        real = os.path.join(self.d, "real.json")
        write(real, {"per_period": [10, 20, 30]})
        code, out, err = run("--score", real)
        self.assertEqual(code, 1)
        self.assertIn("simulated people", err)

    def test_cli(self):
        def run(*args):
            p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "bass", "--run-dir", self.run,
                                *args], capture_output=True, text=True, timeout=180)
            return p.returncode, json.loads(p.stdout)
        code, out = run("--market-size", "5000", "--periods", "8", "--bootstrap", "40")
        self.assertEqual(code, 0)
        self.assertEqual(out["evidence"], "simulated")
        self.assertEqual(out["lock"]["kind"], "bass_lock")
        self.assertTrue(os.path.isfile(os.path.join(self.run, "bass.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.runs, "forecast_ledger.jsonl")))
        code, out = run("--bootstrap", "40")
        self.assertEqual(code, 0)
        self.assertIn("already locked", out["lock_note"])
        real = os.path.join(self.d, "real.json")
        write(real, {"per_period": [10, 20, 30]})
        code, out = run("--score", real)
        self.assertEqual((code, out["kind"]), (0, "bass_score"))
        code, out = run("--series", "1,2")
        self.assertEqual(code, 1)


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_bass", path)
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

    def test_mcp_tool_does_not_lock_unless_asked(self):
        self.assertIn("bass", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("bass", {"run": "a_run", "market_size": 1000, "periods": 26})
        self.assertIn("--no-lock", self.calls[-1])
        self.mcp.call("bass", {"run": "a_run", "lock": True})
        self.assertNotIn("--no-lock", self.calls[-1])
        self.assertIn("--lock", self.calls[-1])
        n = len(self.calls)
        self.assertIn("error", self.mcp.call("bass", {"run": "../x"}))
        self.assertIn("error", self.mcp.call("bass", {"run": "a_run", "score": self.d}))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_bass", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("bass", t.MCP_TOOLS)
        self.assertEqual(t.classify("bass", {"run": "x"})["cost"], t.FREE)
        self.assertIn("bass", t.SIMULATED)
        self.assertTrue(any("bass" in t.phase_tools(p) for p in t.PHASES))
        for name in t.all_tools():                           # every chat tool still has a class and a phase
            self.assertTrue(any(name in t.phase_tools(p) for p in t.PHASES), name)


if __name__ == "__main__":
    unittest.main()
