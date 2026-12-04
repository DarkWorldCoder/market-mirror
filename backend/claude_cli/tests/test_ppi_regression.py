"""PPI++ for regression (app/services/ppi_regression.py): the known answer against the PPI++ mean, perfect and useless
predictions, coverage, the conjoint part-worths and price sensitivity, reading real choices, the CLI, the dashboard
card and the tools."""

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
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
BACKEND = os.path.dirname(CLI_DIR)
ROOT = os.path.dirname(BACKEND)
sys.path.insert(0, CLI_DIR)


def load(name):
    spec = importlib.util.spec_from_file_location(f"t_{name}", os.path.join(BACKEND, "app", "services", f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pr = load("ppi_regression")
cal = load("calibration")


def sig(v):
    return 1 / (1 + math.exp(-v))


def logit_obs(x, y):
    return ([x, [0.0] * len(x)], [y, 1 - y])


BETA = [-0.5, 1.0, -0.8]


def draw(rng):
    x = [1.0, rng.gauss(0, 1), 1.0 if rng.random() < 0.4 else 0.0]
    return x, (1.0 if rng.random() < sig(sum(b * v for b, v in zip(BETA, x))) else 0.0)


class KnownAnswer(unittest.TestCase):
    def test_intercept_only_matches_ppi_mean(self):
        """An intercept-only logistic PPI++ fit is the PPI++ mean on the logit scale: expit(theta) equals
        calibration.ppi_mean at the same lambda, and the delta-method standard error equals its standard error."""
        rng = random.Random(1)
        real = []
        for _ in range(80):
            f = rng.uniform(0.2, 0.8)
            real.append({"y": 1.0 if rng.random() < f else 0.0, "f": f})
        syn = [{"y": 0.0, "f": rng.uniform(0.2, 0.8)} for _ in range(400)]
        D = pr.Data([logit_obs([1.0], r["y"]) for r in real], [[r["f"], 1 - r["f"]] for r in real],
                    [logit_obs([1.0], r["f"]) for r in syn])
        for lam in (0.0, 0.35, 0.6, 1.0):
            res = pr.ppi(D, lam)
            pm = cal.ppi_mean(real, syn, lam=lam, predictor=lambda r: r["f"])
            p = sig(res["theta"][0])
            self.assertAlmostEqual(p, pm["estimate"], places=4)
            self.assertAlmostEqual(p * (1 - p) * res["se"][0], pm["se"], places=4)

    def test_linear_algebra(self):
        inv = pr.inverse([[4.0, 7.0], [2.0, 6.0]])
        self.assertEqual([[round(x, 9) for x in r] for r in inv], [[0.6, -0.7], [-0.2, 0.4]])
        self.assertIsNone(pr.inverse([[1.0, 2.0], [2.0, 4.0]]))
        C = pr.wcov([[1.0, 2.0], [3.0, 1.0], [5.0, 6.0]])
        self.assertAlmostEqual(C[0][0], 4.0)
        self.assertAlmostEqual(C[0][1], 4.0)
        Cw = pr.wcov([[1.0, 2.0], [3.0, 1.0]], [2, 1])        # frequency weights = repeated rows
        Cr = pr.wcov([[1.0, 2.0], [1.0, 2.0], [3.0, 1.0]])
        self.assertAlmostEqual(Cw[0][1], Cr[0][1])


class Logistic(unittest.TestCase):
    def setUp(self):
        rng = random.Random(2)
        self.lab = [draw(rng) for _ in range(150)]
        self.unl = [draw(rng) for _ in range(600)]
        self.rng = rng

    def test_perfect_predictions_reach_the_full_data_estimate_and_width(self):
        n, N = len(self.lab), len(self.unl)
        D = pr.Data([logit_obs(x, y) for x, y in self.lab], [[y, 1 - y] for _, y in self.lab],
                    [logit_obs(x, y) for x, y in self.unl])
        pooled = pr.classical([logit_obs(x, y) for x, y in self.lab + self.unl])
        exact = pr.ppi(D, N / (n + N))
        for k in range(3):
            self.assertAlmostEqual(exact["theta"][k], pooled["theta"][k], places=6)
            self.assertLess(abs(exact["se"][k] / pooled["se"][k] - 1), 0.05)
        auto = pr.ppi(D)
        real_only = pr.classical([logit_obs(x, y) for x, y in self.lab])
        self.assertGreater(auto["lambda"], 0.6)
        for k in range(3):
            self.assertLess(abs(auto["theta"][k] - pooled["theta"][k]), 0.25 * pooled["se"][k])
            self.assertLess(auto["se"][k], 0.6 * real_only["se"][k])

    def test_useless_predictions_fall_back_to_the_real_answers(self):
        rng = random.Random(9)
        lab = [draw(rng) for _ in range(400)]
        D = pr.Data([logit_obs(x, y) for x, y in lab], [[f, 1 - f] for f in (rng.random() for _ in lab)],
                    [logit_obs(x, f) for (x, _), f in zip(self.unl, (rng.random() for _ in self.unl))])
        res = pr.ppi(D)
        cl = pr.classical([logit_obs(x, y) for x, y in lab])
        self.assertLess(res["lambda"], 0.15)
        for k in range(3):
            self.assertLess(abs(res["theta"][k] - cl["theta"][k]), 0.3 * cl["se"][k])
        zero = pr.ppi(D, 0.0)
        for k in range(3):
            self.assertAlmostEqual(zero["theta"][k], cl["theta"][k], places=6)

    def test_coverage_with_a_biased_panel(self):
        """The panel's predictions are biased (the slope is doubled); intervals still cover the true slope."""
        cover = 0
        reps = 30
        for rep in range(reps):
            rng = random.Random(100 + rep)
            lab = [draw(rng) for _ in range(120)]
            unl = [draw(rng) for _ in range(300)]

            def f(x):
                return sig(-0.3 + 2.0 * x[1] - 0.8 * x[2])
            D = pr.Data([logit_obs(x, y) for x, y in lab], [[f(x), 1 - f(x)] for x, _ in lab],
                        [logit_obs(x, f(x)) for x, _ in unl])
            res = pr.ppi(D)
            lo, hi = res["ci"][1]
            cover += lo <= BETA[1] <= hi
        self.assertGreaterEqual(cover, 25)

    def test_survey_wrapper(self):
        rng = random.Random(4)
        rates = {"Students": 0.3, "Parents": 0.6, "Teachers": 0.45}
        real, syn = [], []
        for seg, p in rates.items():
            real += [{"segment": seg, "y": 1.0 if rng.random() < p else 0.0} for _ in range(40)]
            syn += [{"segment": seg, "y": 1.0 if rng.random() < min(0.95, p + 0.1) else 0.0, "weight": 1.0} for _ in range(60)]
        real.append({"segment": "Rare", "y": 1.0})
        out = pr.logistic(real, syn, cal.panel_predictor(syn), by=["segment"])
        names = [r["name"] for r in out["coefficients"]]
        self.assertEqual(names[0], "intercept")
        self.assertEqual(len(names), 3)                     # two segments against the reference; Rare is too thin
        self.assertEqual(out["dropped_real"], 1)
        self.assertTrue(0 <= out["lambda"] <= 1)
        self.assertIn("real", out["label"])
        self.assertIn("Students", " ".join(out["rates_calibrated"]))
        self.assertIn("PPI++", pr.markdown(out))


ATTRS = {"Price": ["$10", "$15", "$20"], "Brand": ["A", "B"], "Size": ["S", "M", "L"]}
TRUE = {"Price=$15": -0.6, "Price=$20": -1.4, "Brand=B": 0.5, "Size=M": 0.3, "Size=L": 0.6, "none": -0.5}


def theta_of(d):
    names = [f"{a}={lv}" for a, levels in ATTRS.items() for lv in levels[1:]] + ["none"]
    return [d[n] for n in names]


def simulated_choice(design, answered=50):
    """A run's choice_conjoint.json: the simulated model overrates Brand B and is too price-insensitive."""
    sim = dict(TRUE, **{"Brand=B": 1.2, "Price=$20": -0.7})
    pw = {a: {levels[0]: 0.0, **{lv: sim[f"{a}={lv}"] for lv in levels[1:]}} for a, levels in ATTRS.items()}
    return {"kind": "conjoint", "answered": answered, "design": design, "price_attribute": "Price",
            "fit": {"part_worths": pw, "none": sim["none"], "observations": answered * len(design)},
            "wtp": {"utility_per_unit": -0.07}}


def real_tasks(design, people, seed):
    rng = random.Random(seed)
    th = theta_of(TRUE)
    out = []
    for _ in range(people):
        for task in design:
            p = pr._probs(pr._alts(task, ATTRS), th)
            u, acc, pick = rng.random(), 0.0, len(p) - 1
            for j, pj in enumerate(p):
                acc += pj
                if u < acc:
                    pick = j
                    break
            out.append((task, None if pick == len(task) else pick))
    return out


def make_design(seed=7, tasks=8):
    choice_methods = load("choice_methods")
    return choice_methods.cbc_design(ATTRS, tasks=tasks, alts=3, seed=seed)


class Conjoint(unittest.TestCase):
    def test_calibrated_part_worths_cover_the_truth_and_fix_the_bias(self):
        design = make_design()
        choice = simulated_choice(design)
        out = pr.conjoint(choice, real_tasks(design, 60, seed=3))
        covered = sum(1 for r in out["coefficients"] if r["ci"][0] <= TRUE[r["name"]] <= r["ci"][1])
        self.assertGreaterEqual(covered, len(out["coefficients"]) - 1)
        b = next(r for r in out["coefficients"] if r["name"] == "Brand=B")
        self.assertLess(abs(b["estimate"] - TRUE["Brand=B"]), abs(b["simulated"] - TRUE["Brand=B"]))
        self.assertEqual(out["part_worths"]["Price"]["$10"]["estimate"], 0.0)
        self.assertEqual(set(out["importance"]), set(ATTRS))
        price = out["price"]
        self.assertEqual(price["attribute"], "Price")
        self.assertTrue(price["sign_ok"])
        self.assertLess(price["ci"][0], price["utility_per_unit"])
        # the slope is the least-squares slope of the calibrated price part-worths on the prices
        pts = [(10, 0.0), (15, out["part_worths"]["Price"]["$15"]["estimate"]), (20, out["part_worths"]["Price"]["$20"]["estimate"])]
        mp, mu = sum(p for p, _ in pts) / 3, sum(u for _, u in pts) / 3
        slope = sum((p - mp) * (u - mu) for p, u in pts) / sum((p - mp) ** 2 for p, _ in pts)
        self.assertAlmostEqual(price["utility_per_unit"], slope, places=3)
        self.assertIn("Brand", price["wtp_direction"])
        self.assertIn("calibrated", price["note"])

    def test_too_few_or_mismatched_real_tasks(self):
        design = make_design()
        choice = simulated_choice(design)
        with self.assertRaises(ValueError):
            pr.conjoint(choice, real_tasks(design, 1, seed=1))
        odd = [([{"Price": "$99", "Brand": "A", "Size": "S"}] * 2, 0)] * 20
        with self.assertRaises(ValueError):
            pr.conjoint(choice, odd)

    def test_reading_both_csv_shapes(self):
        design = make_design(tasks=3)
        choice = simulated_choice(design)
        rows = [{"respondent": "r1", "task": "1", "choice": "2"}, {"respondent": "r1", "task": "2", "choice": "0"},
                {"respondent": "r1", "task": "9", "choice": "1"}]
        tasks, info = pr.real_conjoint_tasks(rows, choice)
        self.assertEqual([t[1] for t in tasks], [1, None])
        self.assertEqual((info["shape"], info["unreadable_rows"]), ("design-indexed", 1))
        long_rows = []
        for j, prof in enumerate(design[0]):
            long_rows.append({"respondent": "r1", "task": "1", **prof, "chosen": "1" if j == 2 else "0"})
        for prof in design[1]:
            long_rows.append({"respondent": "r1", "task": "2", **prof, "chosen": "0"})
        tasks, info = pr.real_conjoint_tasks(long_rows, choice)
        self.assertEqual(info["shape"], "long")
        self.assertEqual([(t[0], t[1]) for t in tasks], [(design[0], 2), (design[1], None)])


class ReviewFixes(unittest.TestCase):
    """CodeRabbit review of #937: identification, the inference Hessian, design alignment, respondent clustering,
    reading choices, price labels, the simulated slope, the pooled level and a non-converged pilot."""

    def test_lambda_zero_uses_the_real_hessian(self):
        # unequal segment shares between the real (50:50) and simulated (90:10) sides
        rng = random.Random(11)
        lab = [([1.0, float(i % 2)], 1.0 if rng.random() < (0.6 if i % 2 else 0.3) else 0.0) for i in range(40)]
        unl = [([1.0, 1.0 if j % 10 == 0 else 0.0], rng.random()) for j in range(400)]
        D = pr.Data([logit_obs(x, y) for x, y in lab], [[0.5, 0.5] for _ in lab], [logit_obs(x, f) for x, f in unl])
        zero, cl = pr.ppi(D, 0.0), pr.classical([logit_obs(x, y) for x, y in lab])
        for k in range(2):
            self.assertAlmostEqual(zero["theta"][k], cl["theta"][k], places=6)
            self.assertAlmostEqual(zero["se"][k], cl["se"][k], places=6)

    def test_unidentified_coefficients_get_no_interval(self):
        design = make_design()
        choice = simulated_choice(design)
        real = [([{**p, "Brand": "A"} for p in task], c) for task, c in real_tasks(design, 30, seed=3)]
        out = pr.conjoint(choice, real)
        b = next(r for r in out["coefficients"] if r["name"] == "Brand=B")
        self.assertFalse(b["identified"])
        self.assertIsNone(b["ci"])
        self.assertIsNone(b["real_only"]["ci"])
        self.assertEqual(out["unidentified"], ["Brand=B"])
        self.assertIsNone(out["part_worths"]["Brand"]["B"]["ci"])
        self.assertNotIn("Brand", out["importance"])
        self.assertIn("not identified", pr.markdown(out))
        self.assertIn("never vary", out["reading"])

    def test_real_tasks_outside_the_design_fall_back_to_real_only(self):
        design = make_design()
        choice = simulated_choice(design)
        other = make_design(seed=99)
        out = pr.conjoint(choice, real_tasks(other, 40, seed=4))
        self.assertFalse(out["alignment"]["aligned"])
        self.assertEqual(out["lambda"], 0.0)
        self.assertIn("real-only", pr.markdown(out))
        # tasks of the design, half of them only: the simulated side keeps those tasks
        half = pr.conjoint(choice, real_tasks(design[:4], 40, seed=4))
        self.assertTrue(half["alignment"]["aligned"])
        keys = {pr._task_key(t) for t in design[:4]}
        self.assertEqual(half["alignment"]["design_tasks_used"], sum(pr._task_key(t) in keys for t in design))
        self.assertLess(half["alignment"]["design_tasks_used"], len(design))

    def test_respondent_clustering(self):
        design = make_design()
        choice = simulated_choice(design)
        tasks = real_tasks(design, 30, seed=5)
        who = [f"p{i // len(design)}" for i in range(len(tasks))]
        flat = pr.conjoint(choice, tasks)
        clus = pr.conjoint(choice, tasks, respondents=who)
        self.assertEqual(flat["clustering"]["by"], "task")
        self.assertIn("task-level", flat["reading"])
        self.assertEqual(clus["clustering"], {**clus["clustering"], "by": "respondent", "respondents": 30})
        self.assertNotEqual([r["se"] for r in flat["coefficients"]], [r["se"] for r in clus["coefficients"]])
        # one task per cluster is the unclustered covariance exactly
        rows = [[1.0, 2.0], [3.0, 1.0], [5.0, 6.0], [2.0, 2.0]]
        self.assertEqual([[round(x, 9) for x in r] for r in pr.ccov(rows, [1, 2, 3, 4])],
                         [[round(x, 9) for x in r] for r in pr.wcov(rows)])

    def test_reading_choices(self):
        design = make_design(tasks=3)
        choice = simulated_choice(design)
        rows = [{"respondent": "r1", "task": "1", "choice": ""}, {"respondent": "r1", "task": "2", "choice": "none"},
                {"respondent": "r2", "task": "3", "choice": "0"}]
        tasks, info = pr.real_conjoint_tasks(rows, choice)
        self.assertEqual([t[1] for t in tasks], [None, None])      # the blank row is not a none
        self.assertEqual(info["unreadable_rows"], 1)
        self.assertEqual(info["respondents"], ["r1", "r2"])
        long_rows = [{"respondent": "r1", "task": "1", **prof, "chosen": "1" if j < 2 else "0"}
                     for j, prof in enumerate(design[0])]
        long_rows += [{"respondent": "r1", "task": "2", **prof, "chosen": "1" if j == 0 else "0"}
                      for j, prof in enumerate(design[1])]
        tasks, info = pr.real_conjoint_tasks(long_rows, choice)
        self.assertEqual([t[1] for t in tasks], [0])                # two picks: the task is out, in any row order
        self.assertEqual(info["invalid_tasks"], 1)
        tasks, info = pr.real_conjoint_tasks(list(reversed(long_rows)), choice)
        self.assertEqual(info["invalid_tasks"], 1)

    def test_price_labels_and_simulated_slope(self):
        self.assertIsNone(pr._price_num("1,50"))
        self.assertEqual(pr._price_num("1,500"), 1500.0)
        self.assertEqual(pr._price_num("$10"), 10.0)
        self.assertEqual(pr._price_num("9.99 USD"), 9.99)
        design = make_design()
        choice = simulated_choice(design)
        choice["wtp"] = {"attribute": "Annual price", "utility_per_unit": -9.0}   # another attribute's slope
        out = pr.conjoint(choice, real_tasks(design, 30, seed=3))
        self.assertAlmostEqual(out["price"]["simulated_utility_per_unit"], -0.07, places=5)
        # decimal commas: no slope, and a note that says why
        attrs = {"Price": ["1,00", "1,50", "2,00"], "Brand": ["A", "B"], "Size": ["S", "M", "L"]}
        ren = {"$10": "1,00", "$15": "1,50", "$20": "2,00"}
        comma = json.loads(json.dumps(choice).replace('"$10"', '"1,00"').replace('"$15"', '"1,50"').replace('"$20"', '"2,00"'))
        tasks = [([{**p, "Price": ren[p["Price"]]} for p in t], c) for t, c in real_tasks(design, 30, seed=3)]
        out = pr.conjoint(comma, tasks)
        self.assertEqual(list(out["attributes"]["Price"]), attrs["Price"])
        self.assertNotIn("price", out)
        self.assertIn("decimal comma", out["price_note"])

    def test_pooled_level_is_not_a_real_other(self):
        rng = random.Random(8)
        real, syn = [], []
        for seg, p, n in (("Students", 0.3, 40), ("other", 0.6, 30), ("A", 0.5, 3), ("B", 0.5, 3)):
            real += [{"segment": seg, "y": 1.0 if rng.random() < p else 0.0} for _ in range(n)]
            syn += [{"segment": seg, "y": 1.0 if rng.random() < p else 0.0, "weight": 1.0} for _ in range(n)]
        out = pr.logistic(real, syn, cal.panel_predictor(syn), by=["segment"])
        names = [r["name"] for r in out["coefficients"]]
        self.assertEqual(names, ["intercept", "segment=other", "segment=other (pooled)"])
        self.assertEqual(set(out["rates_calibrated"]), {"segment=Students", "segment=other", "segment=other (pooled)"})

    def test_non_converged_pilot_is_not_used(self):
        # a level with real answers and no simulated ones has no curvature at lambda 1
        rng = random.Random(3)
        lab = [([1.0, float(i % 2)], 1.0 if rng.random() < (0.7 if i % 2 else 0.3) else 0.0) for i in range(60)]
        yhat = [[0.4, 0.6] for _ in lab]
        unl = [logit_obs([1.0, 0.0], 0.4) for _ in range(200)]
        res = pr.ppi(pr.Data([logit_obs(x, y) for x, y in lab], yhat, unl))
        self.assertIn("real only", res["fit"]["pilot"])
        self.assertTrue(all(math.isfinite(t) and abs(t) < 10 for t in res["theta"]))
        self.assertFalse(pr.fit(pr.Data([logit_obs(x, y) for x, y in lab], yhat, unl), 1.0, max_iter=5)[1]["converged"])
        bad = {"model": "logistic", "reading": "r", "label": "l", "n_real": 1, "n_simulated": 1, "lambda": 0,
               "coefficients": [], "method": "m", "fit": pr.fit(pr.Data([logit_obs(x, y) for x, y in lab], yhat, unl),
                                                              1.0, max_iter=5)[1]}
        self.assertIn("did not converge", pr.markdown(bad))


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


class CLI(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.run_dir = os.path.join(self.d, "mirofish_runs", "r1")
        os.makedirs(self.run_dir)

    def cli(self, *args):
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "calibrate-regression", *args],
                           capture_output=True, text=True, timeout=300)
        try:
            return p.returncode, json.loads(p.stdout or "{}")
        except ValueError:
            return p.returncode, {"stdout": p.stdout, "stderr": p.stderr}

    def test_conjoint_and_dashboard(self):
        design = make_design()
        with open(os.path.join(self.run_dir, "choice_conjoint.json"), "w") as f:
            json.dump(simulated_choice(design), f)
        rows = []
        for i, (task, c) in enumerate(real_tasks(design, 40, seed=5)):
            rows.append({"respondent": f"p{i // len(design)}", "task": design.index(task) + 1, "choice": 0 if c is None else c + 1})
        real = os.path.join(self.d, "choices.csv")
        write_csv(real, rows)
        code, out = self.cli("--run-dir", self.run_dir, "--real", real, "--model", "conjoint")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["n_real"], len(rows))
        self.assertIn("Brand=B", out["coefficients"])
        self.assertIsNotNone(out["price"])
        self.assertTrue(os.path.isfile(os.path.join(self.run_dir, "calibration_conjoint.md")))
        import exporter
        import report_view
        bundle = exporter.load_run_dir(self.run_dir)
        html = report_view.choice_section(bundle)[2]
        self.assertIn("Calibrated with", html)
        self.assertIn("95% interval", html)

    def test_outputs_never_overwrite_the_inputs(self):
        design = make_design()
        with open(os.path.join(self.run_dir, "choice_conjoint.json"), "w") as f:
            json.dump(simulated_choice(design), f)
        rows = [{"respondent": f"p{i // len(design)}", "task": design.index(t) + 1, "choice": 0 if c is None else c + 1}
                for i, (t, c) in enumerate(real_tasks(design, 20, seed=5))]
        real = os.path.join(self.d, "answers.csv")
        write_csv(real, rows)
        with open(real, encoding="utf-8") as f:
            before = f.read()
        for out in (real, os.path.join(self.d, "answers.md"), os.path.join(self.run_dir, "choice_conjoint.json"),
                    os.path.join(self.d, "report.md")):
            code, res = self.cli("--run-dir", self.run_dir, "--real", real, "--model", "conjoint", "--out", out)
            self.assertEqual(code, 1, out)
        with open(real, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        code, res = self.cli("--run-dir", self.run_dir, "--real", real, "--model", "logistic", "--out", real)
        self.assertEqual(code, 1)
        code, _ = self.cli("--run-dir", self.run_dir, "--real", real, "--model", "conjoint",
                           "--out", os.path.join(self.d, "cal.json"))
        self.assertEqual(code, 0)

    def test_stale_calibration_is_not_shown_or_kept(self):
        design = make_design()
        choice = simulated_choice(design)
        with open(os.path.join(self.run_dir, "choice_conjoint.json"), "w") as f:
            json.dump(choice, f)
        cal_res = pr.conjoint(choice, real_tasks(design, 20, seed=5))
        self.assertEqual(cal_res["conjoint_fingerprint"], pr.design_fingerprint(choice))
        import exporter
        import market_cli
        import report_view
        self.assertEqual(report_view._conjoint_fingerprint(choice), pr.design_fingerprint(choice))
        with open(os.path.join(self.run_dir, "calibration_conjoint.json"), "w") as f:
            json.dump(cal_res, f)
        self.assertIn("Calibrated with", report_view.choice_section(exporter.load_run_dir(self.run_dir))[2])
        newer = simulated_choice(make_design(seed=12))                 # a rerun with another design
        with open(os.path.join(self.run_dir, "choice_conjoint.json"), "w") as f:
            json.dump(newer, f)
        self.assertNotIn("Calibrated with", report_view.choice_section(exporter.load_run_dir(self.run_dir))[2])
        # and a conjoint rerun through the CLI removes the old calibration files
        open(os.path.join(self.run_dir, "calibration_conjoint.md"), "w").close()

        class C:
            def data(self, method, path, **kw):
                return {"task_id": "t", "people": 1} if method == "POST" else newer
        with mock.patch.object(market_cli, "wait_task"):
            market_cli.choice_test(C(), "sim_x", "conjoint", {}, self.run_dir, lambda *a: None)
        for name in ("calibration_conjoint.json", "calibration_conjoint.md"):
            self.assertFalse(os.path.exists(os.path.join(self.run_dir, name)), name)

    def test_logistic(self):
        rng = random.Random(6)
        segs = ["Students", "Parents"]
        persona_index, responses = [], []
        for i in range(80):
            seg = segs[i % 2]
            persona_index.append({"agent_id": i, "kind": "persona", "segment": seg, "country": "US"})
            yes = rng.random() < (0.5 if seg == "Parents" else 0.3)
            responses.append({"agent_id": i, "answer": {"would_convert": "yes" if yes else "no"}})
        with open(os.path.join(self.run_dir, "config.json"), "w") as f:
            json.dump({"persona_index": persona_index}, f)
        with open(os.path.join(self.run_dir, "survey.json"), "w") as f:
            json.dump({"responses": responses}, f)
        real = os.path.join(self.d, "answers.csv")
        write_csv(real, [{"segment": segs[i % 2], "y": "yes" if rng.random() < (0.45 if i % 2 else 0.25) else "no"}
                         for i in range(60)])
        code, out = self.cli("--run-dir", self.run_dir, "--real", real)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["model"], "logistic")
        self.assertIn("intercept", out["coefficients"])
        self.assertTrue(os.path.isfile(os.path.join(self.run_dir, "calibration_logistic.json")))
        code, _ = self.cli("--run-dir", self.run_dir, "--real", real, "--model", "conjoint")
        self.assertEqual(code, 1)                            # no conjoint in this run


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_ppi", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "a_run"))
        self.real = os.path.join(self.d, "real.csv")
        with open(self.real, "w") as f:
            f.write("segment,y\n")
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
        self.assertIn("calibrate_regression", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("calibrate_regression", {"run": "a_run", "real_csv": self.real, "model": "logistic", "by": ["segment"]})
        args = self.calls[-1]
        self.assertEqual(args[:2], ["cli", "calibrate-regression"])
        self.assertEqual(args[args.index("--out") + 1],
                         os.path.realpath(os.path.join(self.d, "mirofish_runs", "a_run", "calibration_logistic.json")))
        n = len(self.calls)
        self.assertIn("error", self.mcp.call("calibrate_regression", {"run": "../x", "real_csv": self.real, "model": "logistic"}))
        self.assertIn("error", self.mcp.call("calibrate_regression", {"run": "a_run", "real_csv": "x.csv", "model": "logistic"}))
        self.assertIn("error", self.mcp.call("calibrate_regression", {"run": "a_run", "real_csv": self.real, "model": "probit"}))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_ppi", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("calibrate_regression", t.MCP_TOOLS)
        self.assertEqual(t.classify("calibrate_regression", {"run": "x"})["cost"], t.FREE)
        self.assertIn("calibrate_regression", t.LABELS)
        self.assertIn("calibrate-regression", t.FREE_CLI)
        self.assertTrue(any("calibrate_regression" in t.phase_tools(p) for p in t.PHASES))


if __name__ == "__main__":
    unittest.main()
