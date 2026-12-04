"""Real A/B test analysis (app/services/abtest.py): known textbook answers, corrections, the Bayesian view, SRM,
mSPRT, CUPED, ratio metrics, planning from a simulated run, scoring, and the CLI end to end. Stdlib only."""

import csv
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.dirname(HERE)
sys.path.insert(0, CLI)
import market_cli  # noqa: E402

ab = market_cli.load_service("abtest")


def agg(*arms):
    return [{"variant": v, "visitors": n, "conversions": k} for v, n, k in arms]


class KnownAnswers(unittest.TestCase):
    def test_two_proportion_z(self):
        # 200/1000 vs 240/1000, pooled two-proportion z: z = 2.159, two-sided p = 0.0308 (the unpooled z gives 0.0306)
        z, p = ab.two_prop_z(200, 1000, 240, 1000)
        self.assertAlmostEqual(z, 2.1592, places=3)
        self.assertAlmostEqual(p, 0.0308, places=4)

    def test_sample_size(self):
        # baseline 10%, 2 points absolute, alpha 0.05 two-sided, power 0.8 -> 3,841 per arm (Fleiss formula)
        self.assertAlmostEqual(ab.n_per_arm(0.10, 0.12), 3840.85, places=1)
        p = ab.plan(0.10, mde_abs=0.02)
        self.assertEqual(p["n_per_arm"], 3841)
        self.assertEqual(p["total"], 7682)
        self.assertEqual(ab.plan(10, mde_abs=0.02)["n_per_arm"], 3841)      # 10 means 10%

    def test_mde_inverts_sample_size(self):
        m = ab.mde_for_n(0.10, 3841)
        self.assertAlmostEqual(m, 0.02, places=4)
        p = ab.plan(0.03, mde_rel=0.1, daily_traffic=2000)
        self.assertEqual(p["days"], -(-p["total"] // 2000))
        self.assertEqual([d["days"] for d in p["mde_by_duration"]], [7, 14, 28])

    def test_srm(self):
        # 5,000 vs 5,300 on a 50/50 split: chi-square 8.738, p = 0.0031. Flagged (warning, p < 0.01); not below the
        # 0.001 "can't trust" line. 5,000 vs 5,500 is (p ~ 1e-6).
        s = ab.srm({"A": 5000, "B": 5300})
        self.assertAlmostEqual(s["chi_square"], 8.7379, places=3)
        self.assertAlmostEqual(s["p_value"], 0.00312, places=4)
        self.assertTrue(s["flagged"])
        self.assertEqual(s["status"], "warning")
        self.assertTrue(s["trusted"])
        bad = ab.srm({"A": 5000, "B": 5500})
        self.assertEqual(bad["status"], "fail")
        self.assertFalse(bad["trusted"])
        res = ab.analyze(agg(("A", 5000, 200), ("B", 5500, 300)))
        self.assertEqual(res["verdict"]["decision"], "untrusted")
        self.assertIn("can't trust", res["verdict"]["headline"].lower())
        self.assertEqual(ab.srm({"A": 6000, "B": 4000}, [60, 40])["status"], "ok")

    def test_distributions(self):
        self.assertAlmostEqual(ab.chi2_sf(3.841458820694124, 1), 0.05, places=6)
        self.assertAlmostEqual(ab.chi2_sf(7.814727903251178, 3), 0.05, places=6)
        self.assertAlmostEqual(ab.t_two_sided_p(2.0, 10), 0.0734, places=4)
        self.assertAlmostEqual(ab.t_ppf(0.975, 10), 2.2281, places=3)

    def test_newcombe(self):
        # Newcombe (1998) worked example: 56/70 vs 48/80, difference 0.2000, hybrid score 95% CI 0.0524 to 0.3339
        d, lo, hi = ab.newcombe(48, 80, 56, 70)
        self.assertAlmostEqual(d, 0.2, places=6)
        self.assertAlmostEqual(lo, 0.0524, places=4)
        self.assertAlmostEqual(hi, 0.3339, places=4)

    def test_relative_lift_delta(self):
        rel, lo, hi = ab.relative_lift(200, 1000, 240, 1000)
        self.assertAlmostEqual(rel, 0.2, places=9)
        se = ((0.24 * 0.76 / 1000) / 0.04 + 0.0576 * (0.2 * 0.8 / 1000) / 0.0016) ** 0.5
        self.assertAlmostEqual(hi - rel, 1.96 * se, places=9)


class Corrections(unittest.TestCase):
    P = [0.01, 0.04, 0.03, 0.005]

    def test_holm(self):
        self.assertEqual([round(x, 6) for x in ab.holm(self.P)], [0.03, 0.06, 0.06, 0.02])

    def test_bh(self):
        self.assertEqual([round(x, 6) for x in ab.bh(self.P)], [0.02, 0.04, 0.04, 0.02])

    def test_holm_ordering_in_analysis(self):
        res = ab.analyze(agg(("A", 5000, 200), ("B", 5000, 215), ("C", 5000, 260), ("D", 5000, 240)))
        comps = sorted(res["comparisons"], key=lambda c: c["p_value"])
        for c in comps:
            self.assertGreaterEqual(c["p_adjusted"], c["p_value"])
        adj = [c["p_adjusted"] for c in comps]
        self.assertEqual(adj, sorted(adj))                          # step-down keeps the order of the raw p-values
        self.assertEqual(comps[0]["p_adjusted"], round(min(1, 3 * comps[0]["p_value"]), 6))
        self.assertTrue(res["correction"].startswith("Holm"))
        bh = ab.analyze(agg(("A", 5000, 200), ("B", 5000, 215), ("C", 5000, 260), ("D", 5000, 240)), correction="bh")
        self.assertTrue(bh["correction"].startswith("Benjamini"))
        for h, b in zip(res["comparisons"], bh["comparisons"]):
            self.assertLessEqual(b["p_adjusted"], h["p_adjusted"])  # BH is never stricter than Holm
        with self.assertRaises(ValueError):
            ab.analyze(agg(("A", 10, 1), ("B", 10, 2)), correction="bonferroni")

    def test_two_arms_not_adjusted(self):
        res = ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)))
        self.assertEqual(res["comparisons"][0]["p_adjusted"], res["comparisons"][0]["p_value"])

    def test_segments_are_exploratory_and_jointly_corrected(self):
        rows = [{"variant": v, "segment": s, "visitors": 2000, "conversions": k}
                for s, ka, kb in (("mobile", 80, 130), ("desktop", 100, 104), ("tablet", 50, 55)) for v, k in (("A", ka), ("B", kb))]
        res = ab.analyze(rows, correction="bh")
        seg = res["segments"]
        self.assertTrue(seg["exploratory"])
        self.assertEqual(seg["comparisons_corrected"], 3)
        expected = ab.bh([r["p_value"] for r in seg["rows"]])
        self.assertEqual([r["p_adjusted"] for r in seg["rows"]], [round(x, 6) for x in expected])
        self.assertTrue(next(r for r in seg["rows"] if r["segment"] == "mobile")["significant"])
        self.assertIn("exploratory", ab.render_markdown(res).lower())


class BayesAndVerdict(unittest.TestCase):
    def test_reproducible_with_seed(self):
        rows = agg(("A", 1000, 200), ("B", 1000, 240))
        a, b = ab.analyze(rows, seed=7), ab.analyze(rows, seed=7)
        self.assertEqual(a["comparisons"][0]["bayes"], b["comparisons"][0]["bayes"])
        self.assertEqual(a["bayes"]["p_best"], b["bayes"]["p_best"])
        c = ab.analyze(rows, seed=8)
        self.assertNotEqual(a["comparisons"][0]["bayes"], c["comparisons"][0]["bayes"])
        p = a["comparisons"][0]["bayes"]["p_beats_control"]
        self.assertTrue(0.97 < p < 0.995, p)                        # one-sided z-test analogue is ~0.985
        self.assertEqual(a["bayes"]["draws"], 20000)

    def test_ship(self):
        res = ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)))
        self.assertEqual(res["verdict"]["headline"], "Ship B")
        self.assertEqual(res["evidence"], "real")
        self.assertTrue(res["does_not_show"])

    def test_keep_running(self):
        res = ab.analyze(agg(("A", 5000, 200), ("B", 5000, 215)))
        v = res["verdict"]
        self.assertEqual(v["decision"], "keep_running")
        self.assertGreater(v["need_more_per_arm"], 10000)
        self.assertIn(f"{v['need_more_per_arm']:,}", v["headline"])

    def test_no_difference(self):
        res = ab.analyze(agg(("A", 200000, 8000), ("B", 200000, 8010)))
        self.assertEqual(res["verdict"]["headline"], "No real difference")

    def test_guardrail_blocks_ship(self):
        rows = [{"variant": "A", "visitors": 5000, "conversions": 400, "refunds": 20},
                {"variant": "B", "visitors": 5000, "conversions": 500, "refunds": 60}]
        res = ab.analyze(rows, guardrails=["refunds"])
        self.assertEqual(res["verdict"]["decision"], "hold")
        self.assertTrue(res["guardrails"][0]["harmed"])
        self.assertTrue(res["guardrails"][0]["lower_is_better"])
        ok = ab.analyze(rows, guardrails=["refunds:higher"])      # declared: more refunds is fine here
        self.assertEqual(ok["verdict"]["decision"], "ship")

    def test_control_by_name_and_errors(self):
        res = ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)), control="b")
        self.assertEqual(res["control"], "B")
        with self.assertRaises(ValueError):
            ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)), control="Z")
        with self.assertRaises(ValueError):
            ab.analyze(agg(("A", 100, 200), ("B", 1000, 240)))     # more conversions than visitors


class Sequential(unittest.TestCase):
    def null_rows(self, seed=11, days=14, per_day=400, rate=0.05):
        rng = random.Random(seed)
        rows = []
        for d in range(days):
            for v in ("A", "B"):
                k = sum(rng.random() < rate for _ in range(per_day))
                rows.append({"variant": v, "date": f"2026-11-{d + 1:02d}", "visitors": per_day, "conversions": k})
        return rows

    def test_always_valid_p_on_null(self):
        for seed in (11, 12, 13):
            res = ab.analyze(self.null_rows(seed), sequential=True)
            c = res["comparisons"][0]
            seq = res["sequential"]["comparisons"]["B"]["p_values"]
            self.assertEqual(len(seq), 14)
            self.assertTrue(all(b <= a for a, b in zip(seq, seq[1:])), seq)   # monotone non-increasing
            self.assertGreaterEqual(c["sequential_p"], c["p_value"])          # never below the fixed-horizon p
            self.assertNotEqual(res["verdict"]["decision"], "ship")

    def test_lambda_formula(self):
        # Johari et al. 2017 with V = 2 sigma^2 / n: Lambda = sqrt(V/(V+tau2)) exp(tau2 theta^2 / (2V(V+tau2)))
        v, tau2, theta = 0.0001, 0.0004, 0.02
        lam = ab.msprt_lambda(theta, v, tau2)
        self.assertAlmostEqual(lam, (v / (v + tau2)) ** 0.5 * 2.718281828459045 ** (tau2 * theta ** 2 / (2 * v * (v + tau2))),
                               places=9)
        self.assertEqual(ab.msprt_lambda(0.1, 0.0, 0.01), 1.0)


class RevenueAndRatio(unittest.TestCase):
    def test_cuped_reduces_variance(self):
        rng = random.Random(5)
        rows = []
        for i in range(2000):
            v = "A" if i % 2 else "B"
            pre = rng.gauss(10, 3)
            rows.append({"variant": v, "converted": int(rng.random() < 0.1), "pre_value": round(pre, 3),
                         "value": round(pre + rng.gauss(0, 1) + (0.3 if v == "B" else 0), 3)})
        res = ab.analyze(rows, control="A")
        rev = res["revenue"]
        self.assertTrue(rev["cuped"]["applied"])
        self.assertGreater(rev["cuped"]["variance_reduction"], 0.8)        # rho ~ 0.95, so ~ 1 - 1/10
        self.assertAlmostEqual(rev["cuped"]["theta"], 1.0, delta=0.1)
        row = rev["comparisons"]["B"]
        self.assertLess(row["cuped"]["se"], row["raw"]["se"] / 2)
        self.assertLess(row["cuped"]["p_value"], row["raw"]["p_value"])
        self.assertTrue(row["significant"])

    def test_welch_without_pre_value(self):
        rows = [{"variant": "A", "converted": 1, "value": x} for x in (10, 12, 9, 11, 13)] + \
               [{"variant": "B", "converted": 1, "value": x} for x in (14, 15, 13, 16, 12)]
        w = ab.analyze(rows)["revenue"]["comparisons"]["B"]["raw"]
        self.assertAlmostEqual(w["t"], 3.0, places=3)                      # means 11 vs 14, both variances 2.5
        self.assertAlmostEqual(w["df"], 8.0, places=3)
        self.assertAlmostEqual(w["p_value"], 0.01707, places=4)

    def test_ratio_delta_known_answer(self):
        # users (num, den): (1,2) (0,1) (3,4) (1,3): R = 0.5, residual variance 0.5, n mean(x)^2 = 25 -> Var 0.02
        s = ab.ratio_stats([1, 0, 3, 1], [2, 1, 4, 3])
        self.assertAlmostEqual(s["ratio"], 0.5)
        self.assertAlmostEqual(s["var"], 0.02, places=12)

    def test_ratio_rows_cluster_by_user(self):
        rows = []
        for v, users in (("A", [(1, 2), (0, 1), (3, 4), (1, 3)]), ("B", [(2, 3), (1, 1), (4, 5), (2, 4)])):
            for i, (y, x) in enumerate(users):
                rows.append({"variant": v, "user_id": f"{v}{i}", "clicks": y, "impressions": x})
        res = ab.analyze(rows)
        self.assertEqual(res["input"]["kind"], "ratio")
        self.assertEqual(res["arms"][0]["n"], 4)
        self.assertAlmostEqual(res["arms"][0]["rate"], 0.5)
        # the same clicks split over two rows per user give the same answer: rows are summed per user
        split = []
        for r in rows:
            split.append({**r, "clicks": r["clicks"] / 2, "impressions": r["impressions"] / 2})
            split.append({**r, "clicks": r["clicks"] / 2, "impressions": r["impressions"] / 2})
        again = ab.analyze(split)
        self.assertEqual(again["arms"][0]["n"], 4)
        self.assertEqual(again["comparisons"][0]["p_value"], res["comparisons"][0]["p_value"])
        # numerator / denominator columns take the same path
        nd = [{"variant": r["variant"], "numerator": r["clicks"], "denominator": r["impressions"]} for r in rows]
        self.assertEqual(ab.analyze(nd)["comparisons"][0]["p_value"], res["comparisons"][0]["p_value"])

    def test_ratio_wider_than_naive_when_users_differ(self):
        rng = random.Random(9)
        rows = []
        for i in range(400):
            v = "A" if i % 2 else "B"
            imp = rng.choice([1, 2, 50])                               # a few heavy users
            p = rng.choice([0.01, 0.2])
            rows.append({"variant": v, "user_id": i, "impressions": imp, "clicks": sum(rng.random() < p for _ in range(imp))})
        res = ab.analyze(rows)
        a = next(x for x in res["arms"] if x["variant"] == "A")
        p = a["rate"]
        naive_half = 100 * 1.96 * (p * (1 - p) / a["denominator"]) ** 0.5
        self.assertGreater((a["hi"] - a["lo"]) / 2, naive_half)



class ReviewFixes(unittest.TestCase):
    def test_value_only_rows_get_a_value_verdict(self):
        # per-user rows with a value column and no converted column: conversions are not measured, so the verdict
        # must come from the value test (B earns clearly more per user), never "No real difference"
        rng = random.Random(3)
        rows = [{"variant": v, "value": round(rng.gauss(10 if v == "A" else 13, 2), 2)}
                for i in range(400) for v in ("A" if i % 2 else "B",)]
        res = ab.analyze(rows, control="A")
        self.assertTrue(res["revenue"]["comparisons"]["B"]["significant"])
        self.assertEqual(res["verdict"]["decision"], "ship")
        self.assertIn("per user", res["verdict"]["headline"])
        self.assertNotEqual(res["verdict"]["headline"], "No real difference")
        self.assertIsNone(res["input"]["conversion_column"])
        flat = [{"variant": v, "value": 10.0 + (i % 3)} for i in range(60) for v in ("A", "B")]
        res = ab.analyze(flat, control="A")
        self.assertEqual(res["verdict"]["decision"], "keep_running")
        self.assertIn("no conversion verdict", " ".join(res["verdict"]["reasons"]))

    def test_google_ads_customer_id_is_not_a_user_id(self):
        # a Google Ads export: one account id on every row, campaign arms, impressions and clicks per row
        rows = [{"Customer ID": "123-456-7890", "Campaign": "x", "Variant": v, "Date": f"2026-11-{d:02d}",
                 "Impressions": 5000, "Clicks": c} for d in range(1, 8) for v, c in (("A", 100), ("B", 125))]
        res = ab.analyze(rows)
        self.assertEqual(res["input"]["kind"], "aggregate")
        self.assertEqual(res["arms"][0]["n"], 35000)
        self.assertEqual(res["verdict"]["decision"], "ship")
        # ids that vary inside an arm are real per-user rows
        users = [{"variant": v, "user_id": f"{v}{i}", "clicks": i % 3, "impressions": 3 + i % 4}
                 for i in range(50) for v in ("A", "B")]
        self.assertEqual(ab.analyze(users)["input"]["kind"], "ratio")
        # the caller can ask for per-user mode
        one = [{"variant": "A", "user_id": "u1", "clicks": 3, "impressions": 10},
               {"variant": "B", "user_id": "u2", "clicks": 4, "impressions": 10},
               {"variant": "A", "user_id": "u1", "clicks": 2, "impressions": 10},
               {"variant": "B", "user_id": "u2", "clicks": 1, "impressions": 10}]
        self.assertEqual(ab.analyze(one)["input"]["kind"], "aggregate")
        with self.assertRaises(ValueError):          # one user per arm has no spread for a clustered variance
            ab.analyze(one, per_user=True)

    def test_plan_says_not_detectable(self):
        p = ab.plan(0.5, n=3, daily_traffic=1)
        self.assertIsNone(p["at_n"]["mde_abs"])
        md = ab.render_plan_markdown(p)
        self.assertIn("no lift is detectable", md)
        self.assertNotIn(" 0 points", md)

    def test_msprt_does_not_overflow_at_huge_n(self):
        # 1M per arm, 10% vs 11.6%: z is about 37, which overflowed math.exp
        res = ab.analyze(agg(("A", 1000000, 100000), ("B", 1000000, 116000)), sequential=True)
        c = res["comparisons"][0]
        self.assertGreater(abs(c["z"]), 36)
        self.assertEqual(c["sequential_p"], 0.0)
        self.assertEqual(res["verdict"]["decision"], "ship")
        self.assertEqual(ab.msprt_lambda(0.016, 1e-7, 1e-4), float("inf"))
        self.assertGreater(ab.msprt_log_lambda(0.016, 1e-7, 1e-4), 1000)

    def test_guardrail_amounts_are_skipped(self):
        rows = [{"variant": "A", "visitors": 1000, "conversions": 200, "revenue_refunded": 5400.0},
                {"variant": "B", "visitors": 1000, "conversions": 240, "revenue_refunded": 6100.0}]
        res = ab.analyze(rows, guardrails=["revenue_refunded:lower"])
        g = res["guardrails"][0]
        self.assertTrue(g["skipped"])
        self.assertFalse(g["harmed"])
        self.assertIn("per-user rows", g["note"])
        self.assertEqual(res["verdict"]["decision"], "ship")
        self.assertIn("per-user rows", ab.render_markdown(res))

    def test_ship_does_not_claim_matching_arms_after_an_srm_warning(self):
        res = ab.analyze(agg(("A", 5000, 400), ("B", 5300, 600)))
        self.assertEqual(res["srm"]["status"], "warning")
        self.assertEqual(res["verdict"]["decision"], "ship")
        text = " ".join(res["verdict"]["reasons"])
        self.assertNotIn("match the planned split", text)
        ok = ab.analyze(agg(("A", 5000, 400), ("B", 5000, 600)))
        self.assertIn("match the planned split", " ".join(ok["verdict"]["reasons"]))

    def test_explicit_ledger_is_created_where_asked(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        run = os.path.join(d, "runs", "sim_run")
        os.makedirs(run)
        with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"marketing": {"split_test": True, "messages_ranked": [
                {"key": "A", "votes": 40, "convert_yes": 40.0, "convert_yes_shrunk": 38.0},
                {"key": "B", "votes": 40, "convert_yes": 50.0, "convert_yes_shrunk": 43.5}]}}, f)
        real = ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)))
        ledger = os.path.join(d, "elsewhere", "my_ledger.jsonl")
        out = ab.score_simulation(run, real, ledger=ledger)
        self.assertEqual(out["ledger"], os.path.abspath(ledger))
        self.assertTrue(os.path.isfile(ledger))
        self.assertFalse(os.path.exists(os.path.join(d, "elsewhere", "abtest_scores.jsonl")))

def _sim_run(root, name, msgs):
    run = os.path.join(root, name)
    os.makedirs(run)
    with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"marketing": {"split_test": True, "messages_ranked": msgs}}, f)
    return run


def _days(*days):
    """Aggregate dated rows: each day is ((A visitors, A conversions), (B visitors, B conversions))."""
    rows = []
    for i, ((na, ka), (nb, kb)) in enumerate(days, 1):
        rows += [{"variant": "A", "date": f"2026-11-{i:02d}", "visitors": na, "conversions": ka},
                 {"variant": "B", "date": f"2026-11-{i:02d}", "visitors": nb, "conversions": kb}]
    return rows


class CodeRabbitFixes(unittest.TestCase):
    """Second review round on the real A/B analysis: one test per fix."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_too_many_arms_and_monte_carlo_work_are_bounded(self):
        rows = agg(*[(f"v{i}", 1000, 100 + i) for i in range(ab.MAX_ARMS + 1)])
        with self.assertRaises(ValueError):
            ab.analyze(rows)
        ok = ab.analyze(agg(*[(f"v{i}", 1000, 100 + i) for i in range(ab.MAX_ARMS)]))
        self.assertEqual(len(ok["arms"]), ab.MAX_ARMS)
        with self.assertRaises(ValueError):
            ab.bayes([("A", 10, 100), ("B", 12, 100)], "A", draws=ab.MC_WORK)

    def test_split_weights_must_be_finite_and_positive(self):
        rows = agg(("A", 5000, 400), ("B", 9000, 600))
        for bad in ([float("nan"), 1.0], [float("inf"), 1.0], [0, 1], [-1, 2]):
            with self.assertRaises(ValueError, msg=bad):
                ab.analyze(rows, split=bad)
        self.assertEqual(ab.analyze(rows)["verdict"]["decision"], "untrusted")

    def test_sequential_refuses_undated_rows(self):
        rows = _days(((1000, 100), (1000, 120)), ((1000, 100), (1000, 125)))
        rows.append({"variant": "B", "date": "", "visitors": 1000, "conversions": 300})
        with self.assertRaises(ValueError) as e:
            ab.analyze(rows, sequential=True)
        self.assertIn("date on every row", str(e.exception))
        ab.analyze(rows)                                       # fixed-horizon analysis still reads every row
        no_dates = [{k: v for k, v in r.items() if k != "date"} for r in rows]
        self.assertEqual(ab.analyze(no_dates, sequential=True)["sequential"]["comparisons"]["B"]["looks"], 1)

    def test_appending_a_day_does_not_change_earlier_looks(self):
        rng = random.Random(5)
        days = [((800, sum(rng.random() < 0.10 for _ in range(800))), (800, sum(rng.random() < 0.12 for _ in range(800))))
                for _ in range(8)]
        early = ab.analyze(_days(*days[:5]), sequential=True)["sequential"]["comparisons"]["B"]
        later = ab.analyze(_days(*days), sequential=True)["sequential"]["comparisons"]["B"]
        self.assertEqual(later["p_values"][:5], early["p_values"])
        self.assertEqual(later["tau"], early["tau"])
        a1, n1 = days[0][0][1] + days[0][1][1], 1600
        self.assertAlmostEqual(early["tau"], 0.1 * a1 / n1, places=5)   # 10% of the pooled rate at the first look

    def test_early_loss_never_ships_a_later_gain(self):
        # day 1 B is far worse; day 2 B edges ahead overall. The running p keeps day 1's significance, which is
        # evidence that B is worse, so it must not become "Ship B".
        res = ab.analyze(_days(((1000, 300), (1000, 100)), ((1000, 100), (1000, 301))), sequential=True)
        c = res["comparisons"][0]
        self.assertEqual(c["direction"], "better")
        self.assertLess(c["sequential_p"], 0.05)
        self.assertFalse(c["significant"])
        self.assertNotEqual(res["verdict"]["decision"], "ship")
        self.assertIn("Earlier looks showed B significantly worse", " ".join(res["verdict"]["reasons"]))
        steady = ab.analyze(_days(*[((1000, 100), (1000, 140))] * 6), sequential=True)
        self.assertEqual(steady["verdict"]["decision"], "ship")
        self.assertLess(steady["comparisons"][0]["sequential_p_used"], 0.05)

    def test_inconclusive_is_not_no_difference(self):
        res = ab.analyze(agg(("A", 1000, 50), ("B", 1000, 51)))
        v = res["verdict"]
        self.assertEqual(v["decision"], "inconclusive")
        self.assertNotIn("No real difference", v["headline"])
        self.assertIn("more than ten times", v["traffic"])
        self.assertNotIn("Treat the variants as equal", " ".join(v["reasons"]))
        self.assertIn("Traffic:", ab.render_markdown(res))
        zero = ab.analyze(agg(("A", 1000, 0), ("B", 1000, 0)))["verdict"]
        self.assertNotEqual(zero["decision"], "no_difference")
        self.assertEqual(zero["decision"], "keep_running")
        self.assertEqual(ab.analyze(agg(("A", 200000, 8000), ("B", 200000, 8010)))["verdict"]["decision"], "no_difference")

    def test_a_significant_loser_is_never_no_difference(self):
        # B is within +/-5% of A; C is clearly worse. Not "no real difference": keep the control.
        v = ab.analyze(agg(("A", 200000, 8000), ("B", 200000, 8010), ("C", 200000, 6800)))["verdict"]
        self.assertEqual(v["decision"], "keep_control")
        self.assertIn("C did worse", v["headline"])
        self.assertIsNone(v["ship"])

    def test_zero_planning_target_does_not_divide_by_zero(self):
        users = [{"variant": v, "user_id": f"{v}{i}", "clicks": i % 3, "impressions": 3 + i % 4}
                 for i in range(40) for v in ("A", "B")]
        res = ab.analyze(users, min_lift=0.0)                  # identical arms: the observed lift is exactly 0
        self.assertEqual(res["input"]["kind"], "ratio")
        self.assertIsNone(ab._need_more(ab._parse(users, None, None, ()), "A", "B", 0.0, 0.05, 0.8))
        self.assertIn(res["verdict"]["decision"], ("keep_running", "inconclusive", "no_difference"))

    def test_control_prefers_an_exact_name(self):
        rows = agg(("a", 1000, 200), ("A", 1000, 240))
        self.assertEqual(ab.analyze(rows, control="A")["control"], "A")
        self.assertEqual(ab.analyze(rows, control="a")["control"], "a")
        with self.assertRaises(ValueError):
            ab.analyze(agg(("Ss", 1000, 200), ("sS", 1000, 240)), control="ss")

    def test_segment_skips_one_variant_not_the_segment(self):
        rows = []
        for seg in ("north", "south"):
            for i in range(30):
                rows.append({"variant": "A", "segment": seg, "user_id": f"a{seg}{i}", "clicks": i % 3, "impressions": 4})
                rows.append({"variant": "B", "segment": seg, "user_id": f"b{seg}{i}", "clicks": i % 4, "impressions": 4})
        rows.append({"variant": "C", "segment": "north", "user_id": "c1", "clicks": 1, "impressions": 4})
        for i in range(30):
            rows.append({"variant": "C", "segment": "south", "user_id": f"c{i}", "clicks": i % 2, "impressions": 4})
        seg = ab.analyze(rows)["segments"]
        found = {(r["segment"], r["variant"]) for r in seg["rows"]}
        self.assertIn(("north", "B"), found)
        self.assertNotIn(("north", "C"), found)
        self.assertEqual([(s["segment"], s.get("variant")) for s in seg["skipped"]], [("north", "C")])
        self.assertEqual(seg["comparisons_corrected"], 3)

    def test_segment_with_another_schema_is_skipped(self):
        rows = [{"variant": v, "segment": "web", "user_id": f"{v}{i}", "clicks": i % 3, "impressions": 4}
                for i in range(30) for v in ("A", "B")]
        rows += [{"variant": v, "segment": "app", "clicks": 40, "impressions": 400} for v in ("A", "B")]
        res = ab.analyze(rows)
        self.assertEqual(res["input"]["kind"], "ratio")
        skipped = {s["segment"]: s["reason"] for s in res["segments"]["skipped"]}
        self.assertIn("app", skipped)
        self.assertIn("not the full test's", skipped["app"])
        self.assertEqual({r["segment"] for r in res["segments"]["rows"]}, {"web"})

    def test_names_must_match_one_to_one(self):
        run = _sim_run(self.root, "dup", [
            {"key": "#1", "label": "A", "votes": 40, "convert_yes": 40.0, "convert_yes_shrunk": 40.0},
            {"key": "#2", "label": "B", "votes": 40, "convert_yes": 50.0, "convert_yes_shrunk": 45.0}])
        real = ab.analyze(agg(("#1", 1000, 200), ("A", 1000, 240)))
        with self.assertRaises(ValueError) as e:
            ab.score_simulation(run, real, write=False)
        self.assertIn("both match simulated arm #1", str(e.exception))
        out = ab.score_simulation(run, real, write=False, mapping={"#1": "#1", "A": "#2"})
        self.assertEqual(out["result"]["matched_by"], "mapping")
        self.assertEqual(out["result"]["comparisons"][0]["simulated_arm"], "#2")

    def test_position_never_overrides_a_name_match(self):
        msgs = [{"key": f"#{i}", "votes": 40, "convert_yes": 30.0 + 5 * i, "convert_yes_shrunk": 30.0 + 3 * i}
                for i in range(1, 4)]
        run = _sim_run(self.root, "three", msgs)
        real = ab.analyze(agg(("control", 1000, 200), ("#3", 1000, 240)))
        out = ab.score_simulation(run, real, write=False)
        self.assertEqual(out["result"]["comparisons"][0]["simulated_arm"], "#3")
        self.assertEqual(out["result"]["matched_by"], "name and position")
        msgs.append({"key": "#4", "votes": 40, "convert_yes": 55.0, "convert_yes_shrunk": 42.0})
        run4 = _sim_run(self.root, "four", msgs)
        real4 = ab.analyze(agg(("control", 1000, 200), ("X", 1000, 230), ("Y", 1000, 240), ("#4", 1000, 250)))
        with self.assertRaises(ValueError) as e:
            ab.score_simulation(run4, real4, write=False)
        self.assertIn("explicit mapping", str(e.exception))

    def test_undefined_lift_checks_are_not_scorable(self):
        run = _sim_run(self.root, "zero", [
            {"key": "A", "votes": 40, "convert_yes": 40.0, "convert_yes_shrunk": 40.0},
            {"key": "B", "votes": 40, "convert_yes": 50.0, "convert_yes_shrunk": 45.0}])
        real = ab.analyze(agg(("A", 1000, 0), ("B", 1000, 9)))
        self.assertIsNone(real["comparisons"][0]["lift_pct"]["value"])
        r = ab.score_simulation(run, real, write=False)["result"]
        self.assertEqual(r["total"], 1)                          # only the winner check could be scored
        self.assertEqual(r["not_scorable"], 2)
        self.assertEqual([c["hit"] for c in r["checks"][1:]], [None, None])

    def test_score_record_has_paired_arms_and_trust(self):
        run = _sim_run(self.root, "pair", [
            {"key": "A", "votes": 40, "convert_yes": 40.0, "convert_yes_shrunk": 38.0},
            {"key": "B", "votes": 40, "convert_yes": 50.0, "convert_yes_shrunk": 43.5}])
        ledger = os.path.join(self.root, "scores.jsonl")
        ab.score_simulation(run, ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240))), ledger=ledger)
        bad = ab.analyze(agg(("A", 5000, 400), ("B", 6000, 600)))
        self.assertEqual(bad["verdict"]["decision"], "untrusted")
        out = ab.score_simulation(run, bad, ledger=ledger)
        self.assertFalse(out["result"]["trusted"])
        self.assertIn("untrusted", out["reading"])
        with open(ledger, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
        arms = {a["id"]: a for a in rows[0]["result"]["arms"]}
        self.assertEqual(set(arms), {"A", "B"})
        self.assertAlmostEqual(arms["B"]["sim_rate"], 0.5)
        self.assertAlmostEqual(arms["B"]["real_rate"], 0.24)
        self.assertEqual(arms["B"]["unit"], "share")
        self.assertEqual(rows[0]["test_type"], "split")
        self.assertFalse(rows[1]["result"]["trusted"])

    def test_price_runs_record_their_type(self):
        run = os.path.join(self.root, "price_run")
        os.makedirs(run)
        with open(os.path.join(run, "experiment_result.json"), "w", encoding="utf-8") as f:
            json.dump({"type": "price", "variants": [{"id": "v1", "value": 30.0, "n": 50, "unit": "%"},
                                                     {"id": "v2", "value": 20.0, "n": 50, "unit": "%"}]}, f)
        out = ab.score_simulation(run, ab.analyze(agg(("v1", 1000, 240), ("v2", 1000, 200))), write=False)
        self.assertEqual(out["result"]["test_type"], "price")

    def test_save_refuses_an_md_output(self):
        res = ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)))
        with self.assertRaises(ValueError):
            ab.save(res, os.path.join(self.root, "abtest.md"))
        paths = ab.save(res, os.path.join(self.root, "abtest.json"))
        self.assertNotEqual(paths["json"], paths["markdown"])

    def test_registry_example_runs(self):
        spec = importlib.util.spec_from_file_location(
            "registry_only", os.path.join(os.path.dirname(CLI), "app", "api", "registry.py"))
        reg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reg)
        ex = next(e for e in reg.ENDPOINTS if e["path"] == "/api/abtest/analyze")["body"]
        res = ab.analyze(ex["rows"], control=ex["control"], split=ex["split"], guardrails=ex["guardrails"],
                         sequential=ex["sequential"], seed=ex["seed"], correction=ex["correction"])
        self.assertEqual(res["guardrails"][0]["metric"], "refunds")

def cupac_rows(seed, lift=0.0, n=2000, lo=0.02, hi=0.95):
    """Per-user rows where the chance of converting is the covariate itself (a perfect simulated prediction)."""
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        v = "A" if i % 2 else "B"
        x = rng.uniform(lo, hi)
        p = min(1.0, x + (lift if v == "B" else 0.0))
        rows.append({"variant": v, "converted": int(rng.random() < p), "pred_rate": round(x, 4),
                     "segment": "high" if x > 0.5 else "low"})
    return rows


class Cupac(unittest.TestCase):
    def test_unbiased_on_a_null(self):
        # no true difference: across 120 seeded tests the CUPAC difference averages 0 (within 3 standard errors),
        # as the raw difference does, and its spread is smaller
        raw, adj = [], []
        for seed in range(120):
            c = ab.analyze(cupac_rows(seed), control="A", covariate="pred_rate", draws=200)["comparisons"][0]
            raw.append(c["raw"]["diff_points"]["value"])
            adj.append(c["diff_points"]["value"])
        mean = sum(adj) / len(adj)
        sd = (sum((x - mean) ** 2 for x in adj) / (len(adj) - 1)) ** 0.5
        sd_raw = (sum((x - sum(raw) / len(raw)) ** 2 for x in raw) / (len(raw) - 1)) ** 0.5
        self.assertLess(abs(mean), 3 * sd / len(adj) ** 0.5, (mean, sd))
        self.assertLess(sd, sd_raw)

    def test_interval_shrinks_with_a_correlated_covariate(self):
        res = ab.analyze(cupac_rows(11, lift=0.05), control="A", covariate="pred_rate", covariate_run="launch_run")
        c, cov = res["comparisons"][0], res["covariate"]
        self.assertTrue(cov["applied"])
        self.assertGreater(cov["variance_reduction"], 0.25)
        self.assertGreater(c["interval_shrink"], 0.1)
        width = c["diff_points"]["hi"] - c["diff_points"]["lo"]
        raw = c["raw"]["diff_points"]
        self.assertLess(width, raw["hi"] - raw["lo"])
        self.assertEqual(cov["run"], "launch_run")
        self.assertEqual(cov["evidence"], "simulated")
        md = ab.render_markdown(res)
        self.assertIn("CUPAC", md)
        self.assertIn("simulation run launch_run (simulated)", md)

    def test_per_segment_covariate_from_a_run(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        run = os.path.join(d, "sim_run")
        os.makedirs(run)
        with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"marketing": {"by_segment": [{"key": "High", "convert_yes": 72.0}, {"key": "low", "convert_yes": 25.0}]}}, f)
        rows = [{k: v for k, v in r.items() if k != "pred_rate"} for r in cupac_rows(5)]
        res = ab.analyze(rows, control="A", covariate_run=run, segment_field="segment")
        cov = res["covariate"]
        self.assertTrue(cov["applied"])
        self.assertEqual(cov["join"], "by segment")
        self.assertEqual(cov["run"], "sim_run")
        self.assertEqual(cov["missing"], 0)
        self.assertGreater(cov["variance_reduction"], 0.1)
        self.assertAlmostEqual(cov["covariate_mean"], 0.485, delta=0.05)    # shares in % read as 0-1

    def test_count_and_revenue_columns_keep_their_units(self):
        # a per-user covariate above 1 (past orders, past spend) is not a share in %: no division by 100
        rng = random.Random(3)
        rows = []
        for i in range(400):
            orders = rng.randint(0, 40)
            rows.append({"variant": "A" if i % 2 else "B", "converted": int(rng.random() < 0.1 + orders / 100),
                         "past_orders": orders, "past_spend": orders * 25.0})
        mean = sum(r["past_orders"] for r in rows) / len(rows)
        cov = ab.analyze(rows, control="A", covariate="past_orders")["covariate"]
        self.assertTrue(cov["applied"])
        self.assertAlmostEqual(cov["covariate_mean"], mean, delta=1e-3)
        self.assertFalse(cov["percent_to_share"])
        cov = ab.analyze(rows, control="A", covariate="past_spend")["covariate"]
        self.assertAlmostEqual(cov["covariate_mean"], 25 * mean, delta=1e-2)
        # a segment map with a value above 100 is not a % map either
        for r in rows:
            r["segment"] = "big" if r["past_orders"] > 20 else "small"
        cov = ab.analyze(rows, control="A", covariate={"big": 180.0, "small": 40.0})["covariate"]
        self.assertFalse(cov["percent_to_share"])
        self.assertGreater(cov["covariate_mean"], 40)
        cov = ab.analyze(rows, control="A", covariate={"big": 30.0, "small": 10.0})["covariate"]
        self.assertTrue(cov["percent_to_share"])
        self.assertLess(cov["covariate_mean"], 0.31)

    def test_needs_per_user_rows_and_a_real_column(self):
        res = ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)), covariate="pred_rate")
        self.assertFalse(res["covariate"]["applied"])
        self.assertEqual(res["verdict"]["headline"], "Ship B")
        with self.assertRaises(ValueError):
            ab.analyze(cupac_rows(1, n=200), covariate="nope")


class GroupSequential(unittest.TestCase):
    def test_obf_matches_the_published_k4_boundaries(self):
        # O'Brien-Fleming, 4 equally spaced looks, two-sided alpha 0.05: 4.05, 2.86, 2.34, 2.02 (z)
        d = ab.gs_boundaries(4, 0.05, "obf")
        z = [b["z"] for b in d["boundaries"]]
        for got, want in zip(z, (4.05, 2.86, 2.34, 2.02)):
            self.assertAlmostEqual(got, want, delta=0.01)
        self.assertAlmostEqual(d["boundaries"][-1]["alpha_spent"], 0.05, places=5)

    def monte_carlo(self, d, reps=40000, seed=17):
        rng = random.Random(seed)
        ts = [b["fraction"] for b in d["boundaries"]]
        bs = [b["z"] for b in d["boundaries"]]
        hits = 0
        for _ in range(reps):
            s, prev = 0.0, 0.0
            for t, b in zip(ts, bs):
                s += rng.gauss(0, (t - prev) ** 0.5)
                prev = t
                if abs(s / t ** 0.5) >= b:
                    hits += 1
                    break
        return hits / reps

    def test_type_one_error_by_monte_carlo(self):
        # under the null the chance of crossing at any look is alpha (SE of 40,000 draws at 5% is 0.0011)
        for spending, looks, fr in (("obf", 4, None), ("pocock", 4, None), ("ld-obf", 3, (0.3, 0.7, 1.0)),
                                    ("ld-pocock", 5, None)):
            d = ab.gs_boundaries(looks, 0.05, spending, fr)
            self.assertAlmostEqual(self.monte_carlo(d), 0.05, delta=0.0045, msg=spending)

    def test_plan_inflates_the_sample_and_analyze_reads_the_boundary(self):
        p = ab.plan(0.03, mde_rel=0.1, daily_traffic=2000, looks=4)
        gs = p["group_sequential"]
        self.assertGreater(gs["max_n_per_arm"], p["n_per_arm"])
        self.assertLess(gs["inflation"], 1.1)
        self.assertEqual(gs["boundaries"][-1]["n_per_arm"], gs["max_n_per_arm"])
        self.assertIn("mSPRT", ab.render_plan_markdown(p))
        rows = agg(("A", 20000, 800), ("B", 20000, 880))         # z about 2.0: below look 2's 2.86, above the final 2.02
        early = ab.analyze(rows, look=2, looks=4)
        self.assertEqual(early["verdict"]["decision"], "keep_running")
        self.assertIn("look 3 of 4", early["verdict"]["headline"])
        self.assertFalse(early["comparisons"][0]["significant"])
        rows = agg(("A", 20000, 800), ("B", 20000, 882))
        final = ab.analyze(rows, look=4, looks=4)
        self.assertGreater(final["comparisons"][0]["group_sequential"]["abs_z"], 2.024)
        self.assertEqual(final["verdict"]["decision"], "ship")
        self.assertIn("Group sequential read", ab.render_markdown(final))
        with self.assertRaises(ValueError):
            ab.analyze(rows, look=2, looks=4, sequential=True)
        with self.assertRaises(ValueError):
            ab.analyze(rows, look=5, looks=4)


class GroupSequentialSpeed(unittest.TestCase):
    def test_ten_looks_finish_quickly_on_a_cache_miss(self):
        # uneven fractions and an unusual alpha miss the boundary cache, as a fresh API request would
        fr = (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.85, 1.0)
        for spending in ("obf", "pocock", "ld-obf"):
            t0 = time.process_time()   # CPU time: steady when the machine is busy
            d = ab.gs_boundaries(10, 0.0493, spending, fr)
            self.assertLess(time.process_time() - t0, 2.0, spending)
            self.assertAlmostEqual(d["boundaries"][-1]["alpha_spent"], 0.0493, places=5)
        t0 = time.process_time()
        ab.plan(0.03, mde_rel=0.1, looks=10, spending="pocock", fractions=fr, alpha=0.0487)
        self.assertLess(time.process_time() - t0, 2.0)

    def test_more_than_ten_looks_are_refused_on_every_path(self):
        self.assertEqual(ab.MAX_LOOKS, 10)
        rows = agg(("A", 20000, 800), ("B", 20000, 880))
        for call in (lambda: ab.gs_boundaries(11), lambda: ab.sequential_plan(11),
                     lambda: ab.plan(0.03, mde_rel=0.1, looks=11), lambda: ab.analyze(rows, look=1, looks=11)):
            with self.assertRaises(ValueError) as e:
                call()
            self.assertIn("at most 10", str(e.exception))
        self.assertEqual(ab.check_looks(10), 10)


class NonInferiorityGuardrails(unittest.TestCase):
    ROWS = [{"variant": "A", "visitors": 20000, "conversions": 800, "refunds": 100},
            {"variant": "B", "visitors": 20000, "conversions": 950, "refunds": 135}]

    def test_parse(self):
        self.assertEqual(ab.guardrail_parts("refunds:0.5pp:lower")[2]["unit"], "pp")
        name, lower, m = ab.guardrail_parts("retention:-2%:higher")
        self.assertEqual((name, lower, m["unit"], m["value"]), ("retention", False, "relative", 2.0))
        self.assertEqual(ab.guardrail_parts("refunds"), ("refunds", True, None))
        with self.assertRaises(ValueError):
            ab.guardrail_parts("refunds:sideways")

    def test_primary_win_with_a_failed_guardrail_holds(self):
        res = ab.analyze(self.ROWS, guardrails=["refunds:0.1pp:lower"])
        self.assertTrue(res["comparisons"][0]["significant"])
        g = res["guardrails"][0]
        self.assertFalse(g["passed"])
        self.assertGreater(g["non_inferiority"]["bound"], 0.1)
        self.assertEqual(res["verdict"]["decision"], "hold")
        self.assertIn("non-inferiority", res["verdict"]["headline"])
        md = ab.render_markdown(res)
        self.assertIn("## Decision rule", md)
        self.assertIn("| Significant win | Any fails | Hold: fix it or retest |", md)

    def test_wide_margin_passes_and_ships(self):
        res = ab.analyze(self.ROWS, guardrails=["refunds:0.5pp:lower"])
        self.assertTrue(res["guardrails"][0]["passed"])
        self.assertEqual(res["verdict"]["decision"], "ship")
        self.assertIn("non-inferiority margin", " ".join(res["verdict"]["reasons"]))

    def test_relative_margin_on_a_higher_is_better_mean(self):
        rng = random.Random(4)
        rows = [{"variant": v, "converted": int(rng.random() < (0.3 if v == "B" else 0.2)),
                 "minutes": rng.gauss(30 if v == "A" else 29.9, 5)} for i in range(4000) for v in ("A" if i % 2 else "B",)]
        ok = ab.analyze(rows, control="A", guardrails=["minutes:-5%:higher"])
        self.assertTrue(ok["guardrails"][0]["passed"])
        self.assertEqual(ok["verdict"]["decision"], "ship")
        tight = ab.analyze(rows, control="A", guardrails=["minutes:-0.1%:higher"])
        self.assertFalse(tight["guardrails"][0]["passed"])
        self.assertEqual(tight["verdict"]["decision"], "hold")
        with self.assertRaises(ValueError):                    # pp is for shares, not means
            ab.analyze(rows, control="A", guardrails=["minutes:1pp:higher"])

    def test_segments_are_labelled_exploratory(self):
        rows = [{"variant": v, "segment": s, "visitors": 2000, "conversions": k}
                for s, ka, kb in (("mobile", 80, 130), ("desktop", 100, 104)) for v, k in (("A", ka), ("B", kb))]
        res = ab.analyze(rows, correction="bh")
        self.assertTrue(all(r["label"] == "exploratory" for r in res["segments"]["rows"]))
        self.assertEqual(res["verdict"]["decision"], "ship")             # the overall test decides, not a segment

class ThreeArmWording(unittest.TestCase):
    """With three or more arms, the open verdicts name an arm that did significantly worse."""

    def test_keep_running_names_the_worse_arm(self):
        v = ab.analyze(agg(("A", 2000, 200), ("B", 2000, 140), ("C", 2000, 215)))["verdict"]
        self.assertEqual(v["decision"], "keep_running")
        self.assertTrue(v["reasons"][-1].startswith("No variant did better; B did worse."))
        self.assertNotIn("No variant is significant", " ".join(v["reasons"]))

    def test_inconclusive_names_the_worse_arm(self):
        v = ab.analyze(agg(("A", 1000, 100), ("B", 1000, 50), ("C", 1000, 101)))["verdict"]
        self.assertEqual(v["decision"], "inconclusive")
        self.assertIn("no variant did better (B did worse)", v["headline"])
        self.assertTrue(v["reasons"][-1].startswith("No variant did better; B did worse, and"))

    def test_two_worse_arms_are_both_named(self):
        v = ab.analyze(agg(("A", 2000, 200), ("B", 2000, 140), ("C", 2000, 215), ("D", 2000, 130)))["verdict"]
        self.assertIn("No variant did better; B and D did worse", " ".join(v["reasons"]))

    def test_no_loser_keeps_the_old_wording(self):
        v = ab.analyze(agg(("A", 5000, 200), ("B", 5000, 215)))["verdict"]
        self.assertEqual(v["decision"], "keep_running")
        self.assertTrue(v["reasons"][-1].startswith("No variant is significant yet."))


class FromSimulation(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.run = os.path.join(self.root, "sim_run")
        os.makedirs(self.run)
        summary = {"marketing": {"split_test": True, "messages_ranked": [
            {"key": "#2", "label": "#2 Save time", "votes": 40, "convert_yes": 50.0, "convert_yes_shrunk": 43.5},
            {"key": "#1", "label": "#1 Save money", "votes": 40, "convert_yes": 40.0, "convert_yes_shrunk": 38.0}]}}
        with open(os.path.join(self.run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f)

    def test_plan_uses_shrunk_lift_and_halves_it(self):
        p = ab.plan_from_simulation(self.run, baseline=0.05)
        self.assertEqual(p["evidence"], "simulated")
        self.assertIn("planning assumption", p["label"])
        self.assertEqual(p["control"], "#1")                          # arms ordered by key, not by rank
        self.assertAlmostEqual(p["simulated_lift"]["shrunk_relative"], 5.5 / 38, places=4)
        plan_n, cons_n = p["cases"]["planning"]["n_per_arm"], p["cases"]["conservative"]["n_per_arm"]
        self.assertAlmostEqual(p["cases"]["conservative"]["relative_lift"], p["cases"]["planning"]["relative_lift"] / 2, places=3)
        self.assertGreater(cons_n, 3.5 * plan_n)                       # half the effect, about 4x the people
        self.assertIn("real", p["baseline"]["source"])
        no_base = ab.plan_from_simulation(self.run)
        self.assertIn("simulated", no_base["baseline"]["source"])

    def test_plan_from_experiment_result_shrinks_when_missing(self):
        run = os.path.join(self.root, "exp_run")
        os.makedirs(run)
        with open(os.path.join(run, "experiment_result.json"), "w", encoding="utf-8") as f:
            json.dump({"type": "message", "variants": [{"id": "v2", "value": 30.0, "n": 50, "unit": "%"},
                                                       {"id": "v1", "value": 20.0, "n": 50, "unit": "%"}]}, f)
        p = ab.plan_from_simulation(run, baseline=0.04)
        self.assertEqual(p["source"], "experiment_result.json")
        self.assertEqual(p["control"], "v1")
        arms = {a["id"]: a for a in p["arms"]}
        self.assertAlmostEqual(arms["v1"]["shrunk"], 22.2, places=1)   # 25 + 0.55 * (20 - 25)
        self.assertIn("computed here", arms["v1"]["shrunk_source"])

    def test_no_split_test(self):
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        with self.assertRaises(ValueError):
            ab.plan_from_simulation(empty)

    def test_score_appends_to_ledger(self):
        real = ab.analyze(agg(("A", 1000, 200), ("B", 1000, 240)))
        out = ab.score_simulation(self.run, real)
        r = out["result"]
        self.assertEqual(r["matched_by"], "position")
        self.assertTrue(r["winner"]["match"])                          # #2 led in the simulation, B in the real test
        c = r["comparisons"][0]
        self.assertTrue(c["direction_agrees"])
        self.assertTrue(c["inside_real_interval"])                     # 14.5% sits in 0.09% to 39.9%
        self.assertAlmostEqual(c["ratio_simulated_to_real"], 14.47 / 20.0, places=2)
        self.assertTrue(out["ledger"].endswith("abtest_scores.jsonl"))
        ledger = os.path.join(self.root, "forecast_ledger.jsonl")
        with open(ledger, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "lock", "sha256": "x" * 64, "run": "other"}) + "\n")
        out2 = ab.score_simulation(self.run, real, source="Optimizely export")
        self.assertEqual(out2["ledger"], ledger)
        with open(ledger, encoding="utf-8") as f:
            lines = [json.loads(x) for x in f if x.strip()]
        self.assertEqual(lines[-1]["kind"], "abtest_score")
        self.assertEqual(len(lines[-1]["sha256"]), 64)
        self.assertEqual(lines[-1]["actual"]["evidence"], "real")


class McpTool(unittest.TestCase):
    """ab_test builds the right CLI call and refuses relative paths and runs outside mirofish_runs (sh is mocked)."""

    def setUp(self):
        import importlib.util
        from unittest import mock
        path = os.path.abspath(os.path.join(HERE, "..", "..", "..", "plugin", "skills", "market-mirror", "scripts",
                                            "mcp_server.py"))
        spec = importlib.util.spec_from_file_location("mcp_server_abtest", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "sim_run"))
        self.calls = []

        def fake_sh(args, timeout=120):
            if args == ["home"]:
                return {"ok": True, "stdout": self.d + "\n", "stderr": ""}
            self.calls.append(args)
            return {"ok": True, "stdout": json.dumps({"ok": True}), "stderr": ""}
        p = mock.patch.object(self.mcp, "sh", fake_sh)
        p.start()
        self.addCleanup(p.stop)

    def test_listed(self):
        self.assertIn("ab_test", [t["name"] for t in self.mcp.TOOLS])

    def test_calls(self):
        data = os.path.join(self.d, "r.csv")
        with open(data, "w", encoding="utf-8") as f:
            f.write("variant,visitors,conversions\nA,10,1\nB,10,2\n")
        self.mcp.call("ab_test", {"action": "analyze", "data": data, "guardrails": ["refunds"], "correction": "bh",
                                  "sequential": True})
        args = self.calls[-1]
        self.assertEqual(args[:3], ["cli", "abtest", "analyze"])
        self.assertIn("--sequential", args)
        root = os.path.realpath(os.path.join(self.d, "mirofish_runs"))
        # data outside mirofish_runs: the result is written inside it, never next to the data
        self.assertEqual(args[args.index("--out") + 1], os.path.join(root, "abtests", "abtest_r.json"))
        self.mcp.call("ab_test", {"action": "analyze", "data": data, "run": "sim_run"})
        self.assertEqual(self.calls[-1][self.calls[-1].index("--out") + 1], os.path.join(root, "sim_run", "abtest.json"))
        out = os.path.join(root, "sim_run", "mine.json")
        self.mcp.call("ab_test", {"action": "analyze", "data": data, "out": out})
        self.assertEqual(self.calls[-1][self.calls[-1].index("--out") + 1], out)
        self.assertEqual(args[args.index("--correction") + 1], "bh")
        self.mcp.call("ab_test", {"action": "plan", "run": "sim_run"})
        self.assertEqual(self.calls[-1][self.calls[-1].index("--run-dir") + 1],
                         os.path.realpath(os.path.join(self.d, "mirofish_runs", "sim_run")))
        self.mcp.call("ab_test", {"action": "plan", "baseline": 0.03, "mde_rel": 0.1})
        self.assertIn("--mde-rel", self.calls[-1])

    def test_writes_stay_inside_mirofish_runs(self):
        data = os.path.join(self.d, "r.csv")
        with open(data, "w", encoding="utf-8") as f:
            f.write("variant,visitors,conversions\nA,10,1\nB,10,2\n")
        project = os.path.join(self.d, "project")
        os.makedirs(project)
        n = len(self.calls)
        for out in (os.path.join(project, "package.json"), os.path.join(self.d, "mirofish_runs", "..", "x.json"),
                    "/etc/abtest.json", os.path.join(self.d, "mirofish_runs", "sim_run", "abtest.txt")):
            with self.assertRaises(ValueError, msg=out):
                self.mcp.call("ab_test", {"action": "analyze", "data": data, "out": out})
        link = os.path.join(self.d, "mirofish_runs", "escape")
        os.symlink(project, link)
        with self.assertRaises(ValueError):
            self.mcp.call("ab_test", {"action": "analyze", "data": data, "out": os.path.join(link, "abtest.json")})
        target = os.path.join(project, "victim.json")
        open(target, "w").close()
        os.symlink(target, os.path.join(self.d, "mirofish_runs", "sim_run", "abtest.json"))
        with self.assertRaises(ValueError):
            self.mcp.call("ab_test", {"action": "analyze", "data": data, "run": "sim_run"})
        self.assertEqual(len(self.calls), n)

    def test_cupac_and_sequential_options(self):
        data = os.path.join(self.d, "r.csv")
        with open(data, "w", encoding="utf-8") as f:
            f.write("variant,converted,pred_rate\nA,1,0.3\nB,0,0.2\n")
        self.mcp.call("ab_test", {"action": "analyze", "data": data, "covariate": "pred_rate", "covariate_run": "sim_run",
                                  "look": 2, "looks": 4, "spending": "obf"})
        args = self.calls[-1]
        self.assertEqual(args[args.index("--covariate") + 1], "pred_rate")
        self.assertEqual(args[args.index("--covariate-run") + 1],
                         os.path.realpath(os.path.join(self.d, "mirofish_runs", "sim_run")))
        self.assertEqual(args[args.index("--looks") + 1], "4")
        self.mcp.call("ab_test", {"action": "plan", "baseline": 0.03, "mde_rel": 0.1, "looks": 3, "spending": "pocock"})
        self.assertIn("--spending", self.calls[-1])
        n = len(self.calls)
        with self.assertRaises(ValueError):
            self.mcp.call("ab_test", {"action": "analyze", "data": data, "covariate_run": "../outside"})
        with self.assertRaises(ValueError):
            self.mcp.call("ab_test", {"action": "analyze", "data": data, "covariate": self.d})
        for rel in ("../../x.json", "rates.json", "sub/rates", "rates.CSV", "..\\x"):   # path-like: absolute files only
            with self.assertRaises(ValueError, msg=rel):
                self.mcp.call("ab_test", {"action": "analyze", "data": data, "covariate": rel})
        self.assertEqual(len(self.calls), n)
        cov = os.path.join(self.d, "rates.json")
        with open(cov, "w", encoding="utf-8") as f:
            json.dump({"high": 0.6}, f)
        self.mcp.call("ab_test", {"action": "analyze", "data": data, "covariate": cov})
        self.assertEqual(self.calls[-1][self.calls[-1].index("--covariate") + 1], os.path.realpath(cov))

    def test_reads_must_be_regular_files(self):
        n = len(self.calls)
        for bad in (self.d, "/dev/null", os.path.join(self.d, "missing.csv")):
            with self.assertRaises(ValueError, msg=bad):
                self.mcp.call("ab_test", {"action": "analyze", "data": bad})
            with self.assertRaises(ValueError, msg=bad):
                self.mcp.call("ab_test", {"action": "score", "run": "sim_run", "real": bad})
        self.assertEqual(len(self.calls), n)

    def test_refusals(self):
        with self.assertRaises(ValueError):
            self.mcp.call("ab_test", {"action": "analyze", "data": "relative.csv"})
        with self.assertRaises(ValueError):
            self.mcp.call("ab_test", {"action": "score", "run": "../outside", "real": "/tmp/abtest.json"})
        with self.assertRaises(ValueError):
            self.mcp.call("ab_test", {"action": "plan"})


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def cli(self, *args):
        p = subprocess.run([sys.executable, os.path.join(CLI, "mirofish.py"), "abtest", *args],
                           capture_output=True, text=True, timeout=120, cwd=self.d)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_end_to_end(self):
        data = os.path.join(self.d, "results.csv")
        with open(data, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["variant", "visitors", "conversions", "refunds"])
            w.writerow(["A", 1000, 200, 10])
            w.writerow(["B", 1000, 240, 11])
        out = os.path.join(self.d, "out", "abtest.json")
        res = self.cli("analyze", "--data", data, "--guardrail", "refunds", "--split", "50,50", "--seed", "7", "--out", out)
        self.assertEqual(res["verdict"], "Ship B")
        self.assertTrue(os.path.isfile(out) and os.path.isfile(os.path.join(self.d, "out", "abtest.md")))
        with open(os.path.join(self.d, "out", "abtest.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertIn("What this result does not show", md)
        self.assertNotIn("\u2014", md)
        plan = self.cli("plan", "--baseline", "0.03", "--mde-rel", "0.1", "--daily", "2000")
        self.assertEqual(plan["n_per_arm"], 53211)
        self.assertEqual(plan["days"], 54)
        run = os.path.join(self.d, "runs", "sim_run")
        os.makedirs(run)
        with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"marketing": {"split_test": True, "messages_ranked": [
                {"key": "#1", "votes": 40, "convert_yes": 40.0, "convert_yes_shrunk": 38.0},
                {"key": "#2", "votes": 40, "convert_yes": 50.0, "convert_yes_shrunk": 43.5}]}}, f)
        sim = self.cli("plan", "--run-dir", run, "--baseline", "0.2")
        self.assertEqual(sim["evidence"], "simulated")
        score = self.cli("score", "--run-dir", run, "--real", out)
        self.assertTrue(score["result"]["winner"]["match"])
        self.assertTrue(os.path.isfile(os.path.join(self.d, "runs", "abtest_scores.jsonl")))

    def test_analyze_never_overwrites_its_input(self):
        rows = [{"variant": "A", "visitors": 1000, "conversions": 200}, {"variant": "B", "visitors": 1000, "conversions": 240}]
        for name in ("abtest.json", "abtest.md"):
            data = os.path.join(self.d, name)
            with open(data, "w", encoding="utf-8") as f:
                json.dump(rows, f)
            p = subprocess.run([sys.executable, os.path.join(CLI, "mirofish.py"), "abtest", "analyze", "--data", name],
                               capture_output=True, text=True, timeout=60, cwd=self.d)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertIn("is the input data file", json.loads(p.stdout)["error"])
            with open(data, encoding="utf-8") as f:
                self.assertEqual(json.load(f), rows)
            os.remove(data)

    def test_score_takes_an_explicit_map(self):
        run = os.path.join(self.d, "runs", "sim_run")
        os.makedirs(run)
        with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"marketing": {"split_test": True, "messages_ranked": [
                {"key": "#1", "votes": 40, "convert_yes": 40.0, "convert_yes_shrunk": 38.0},
                {"key": "#2", "votes": 40, "convert_yes": 50.0, "convert_yes_shrunk": 43.5}]}}, f)
        real = os.path.join(self.d, "real.json")
        self.cli("analyze", "--data", json.dumps([{"variant": "B", "visitors": 1000, "conversions": 240},
                                                  {"variant": "A", "visitors": 1000, "conversions": 200}]),
                 "--control", "A", "--out", real)
        score = self.cli("score", "--run-dir", run, "--real", real, "--map", "A=#1,B=#2")
        self.assertEqual(score["result"]["matched_by"], "mapping")
        self.assertEqual(score["result"]["comparisons"][0]["simulated_arm"], "#2")

    def test_bad_input_is_a_clean_error(self):
        p = subprocess.run([sys.executable, os.path.join(CLI, "mirofish.py"), "abtest", "analyze", "--data", "nope.csv"],
                           capture_output=True, text=True, timeout=60, cwd=self.d)
        self.assertEqual(p.returncode, 1)
        self.assertIn("not found", json.loads(p.stdout)["error"])


if __name__ == "__main__":
    unittest.main()
