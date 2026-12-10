"""MarketMirror-Bench with fake models: the Upworthy loader (clear winners only), Twin-2K-500 items and the
retest ceiling, metrics, dry runs that spend nothing, and the CLI."""

import contextlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import bench  # noqa: E402
import mirofish  # noqa: E402

CSV = os.path.join(HERE, "fixtures", "bench", "upworthy_mini.csv")
WINNERS = {"This Dad Did Something Simple", "Why Cats Purr"}


def fake(answer):
    calls = []

    def complete(system, user):
        calls.append((system, user))
        return answer(system, user), {"input_tokens": 100, "output_tokens": 10}
    complete.calls = calls
    return complete


def reader(system, user):
    if system == bench.GENERIC_SYSTEM:
        lines = [l for l in user.splitlines() if l[:1].isdigit()]
        return json.dumps({"scores": [90 if any(w in l for w in WINNERS) else 10 for l in lines]})
    lines = [l for l in user.splitlines() if l[:1].isdigit()]
    pick = next((i + 1 for i, l in enumerate(lines) if any(w in l for w in WINNERS)), 0)
    return json.dumps({"click": pick})


def twin_row(pid, buys):
    def block(answers):
        return json.dumps([
            {"BlockName": "Product Preferences - Pricing", "Questions": [
                {"QuestionID": f"Q{k}", "QuestionType": "MC", "QuestionText": f"Buy item {k} at $5?",
                 "Options": ["Yes, I would purchase the product", "No, I would not purchase the product"],
                 "Answers": {"SelectedByPosition": a}} for k, a in enumerate(answers)]},
            {"BlockName": "False consensus", "Questions": [
                {"QuestionID": "M1", "QuestionType": "Matrix", "QuestionText": "Support?", "Rows": ["Tax", "Leave"],
                 "Columns": ["Oppose", "Neutral", "Support"], "Answers": {"SelectedByPosition": [1, 3]}}]}])
    return {"pid": pid, "wave1_3_persona_text": f"Person {pid} is frugal." * 3,
            "wave4_Q_wave4_A": block(buys), "wave4_Q_wave1_3_A": block([buys[0], 2, 2])}


def with_demographics(row, region):
    """A Twin row with the waves 1-3 Demographics block; the region answer marks whose demographics a prompt carries."""
    row = dict(row)
    row["wave1_3_persona_json"] = json.dumps([
        {"BlockName": "Demographics", "Questions": [
            {"QuestionID": "QID11", "QuestionType": "MC", "QuestionText": "Which part of the United States do you live in?",
             "Answers": {"SelectedByPosition": 2, "SelectedText": region}},
            {"QuestionID": "QID13", "QuestionType": "MC", "QuestionText": "How old are you?",
             "Answers": {"SelectedByPosition": 3, "SelectedText": "50-64"}},
            {"QuestionID": "QID99", "QuestionType": "TE", "QuestionText": "Anything else?", "Answers": {}}]},
        {"BlockName": "Personality", "Questions": [
            {"QuestionID": "QID30", "QuestionType": "MC", "QuestionText": "I am outgoing.",
             "Answers": {"SelectedByPosition": 1, "SelectedText": "Agree"}}]}])
    return row


class Upworthy(unittest.TestCase):
    def test_loader_keeps_clear_winners_and_pools_images(self):
        tests = {t["id"]: t for t in bench.load_upworthy(CSV)}
        self.assertEqual(set(tests), {"t1", "t5"})            # t2 no clear winner, t3 too small, t4 one headline
        self.assertEqual(tests["t1"]["arms"][0]["headline"], "This Dad Did Something Simple")
        self.assertEqual(len(tests["t5"]["arms"]), 3)

    def test_dry_run_spends_nothing(self):
        res = bench.run_upworthy(CSV, 10, None, ["generic_reader"])
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["estimate"]["calls"], 2)
        self.assertAlmostEqual(res["methods"]["chance"]["top_choice_accuracy"], round((1 / 2 + 1 / 3) / 2, 3))

    def test_methods_score_against_the_real_winner(self):
        c = fake(reader)
        people = [{"persona": "A busy dad"}, {"persona": "A cat lover"}]
        res = bench.run_upworthy(CSV, 10, c, ["generic_reader", "persona_panel"], people, approve_spend=True)
        g, p = res["methods"]["generic_reader"], res["methods"]["persona_panel"]
        self.assertEqual(g["top_choice_accuracy"], 1.0)
        self.assertEqual(p["top_choice_accuracy"], 1.0)
        self.assertEqual(g["calls"], 2)
        self.assertEqual(p["calls"], 4)
        self.assertGreater(g["spearman"], 0.5)

    def test_panel_without_people_is_skipped(self):
        res = bench.run_upworthy(CSV, 10, fake(reader), ["persona_panel"], [], approve_spend=True)
        self.assertIn("skipped", res["methods"]["persona_panel"])


def feel_reader(system, user):
    """reader, plus feelings when asked: the winning headline feels a bit unpleasant (the negativity effect)."""
    if system == bench.PANEL_SYSTEM and '"feel"' in user:
        lines = [l for l in user.splitlines() if l[:1].isdigit()]
        pick = next((i + 1 for i, l in enumerate(lines) if any(w in l for w in WINNERS)), 0)
        feel = [{"emotion": "irritation", "pleasant": -0.5, "relevant": 0.7, "words": "ugh"} if any(w in l for w in WINNERS)
                else {"emotion": "neutral", "pleasant": 0.0, "relevant": 0.1, "words": "meh"} for l in lines]
        return json.dumps({"click": pick, "feel": feel})
    return reader(system, user)


class EmotionAblation(unittest.TestCase):
    def test_feel_and_mood_panels_with_paired_intervals_and_checks(self):
        c = fake(feel_reader)
        people = [{"persona": "A busy dad", "name": "Ravi"}, {"persona": "A cat lover", "name": "Mei"}]
        res = bench.run_upworthy(CSV, 10, c, ["generic_reader", "persona_panel", "persona_panel_feel", "persona_panel_mood"],
                                 people, approve_spend=True)
        m = res["methods"]
        self.assertEqual(m["persona_panel_feel"]["top_choice_accuracy"], 1.0)
        self.assertEqual(m["persona_panel_feel"]["vs_persona_panel"]["diff"], 0.0)
        self.assertEqual(m["persona_panel_mood"]["vs_generic_reader"]["n"], 2)
        self.assertEqual(m["persona_panel"]["unanimity"], 1.0)        # everyone picked the same: herding proxy
        f = m["persona_panel_feel"]["feelings"]
        self.assertTrue(f["negativity_sign_matches"])
        self.assertLess(f["valence_ctr_spearman"], 0)
        self.assertGreater(f["quality"]["n"], 0)
        self.assertEqual(sorted(m["persona_panel"]["per_test"]), ["t1", "t5"])
        self.assertNotIn("per_test", bench.render_markdown(res))     # per-unit detail stays in the JSON
        dry = bench.run_upworthy(CSV, 10, None, ["persona_panel_feel"], people)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["estimate"]["calls"], 4)

    def test_mood_line_is_seeded_and_mild(self):
        p = {"name": "Asha Rao", "persona": "x"}
        self.assertEqual(bench.mood_line(p), bench.mood_line(p))
        lines = [bench.mood_line({"name": f"P{i}"}) for i in range(30)]
        self.assertTrue(any(lines) and not all(lines))               # some people feel nothing much
        self.assertFalse(any("very" in l.lower() or "extremely" in l.lower() for l in lines))

    def test_twin_affect_and_gate(self):
        rows = [twin_row(p, [1, 2, 2]) for p in range(4)]

        def answer(system, user):
            if system == bench.SUMMARY_SYSTEM:
                return "Frugal shopper."
            n = user.count("Buy item")
            return json.dumps({"feel": [0.0] * n, "answers": [1, 2, 2][:n]})
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        twin = bench.run_twin(rows, 4, fake(answer), ["twin", "twin_affect"], items_per_person=3, approve_spend=True, cache_dir=d)
        self.assertEqual(twin["methods"]["twin_affect"]["vs_twin"]["diff"], 0.0)
        self.assertEqual(twin["methods"]["twin"]["ci95"], [1.0, 1.0])
        up = bench.run_upworthy(CSV, 10, fake(feel_reader), ["generic_reader", "persona_panel", "persona_panel_feel"],
                                [{"persona": "A busy dad", "name": "Ravi"}, {"persona": "A cat lover", "name": "Mei"}],
                                approve_spend=True)
        g = bench.flip_gate(up, twin)
        names = {c["check"]: c["pass"] for c in g["checks"]}
        self.assertTrue(names["feelings panel >= persona_panel (Upworthy)"])
        self.assertTrue(names["twin_affect >= twin (Twin-2K-500)"])
        self.assertTrue(names["negativity sign matches"])
        self.assertIn("Result:", bench.render_gate(g))
        none = bench.flip_gate(None, None)
        self.assertFalse(none["pass"])
        self.assertEqual(none["eligible_default"], "observe")
        self.assertIn("stays **observe**", bench.render_gate(none))
        # a feelings panel that skipped tests, or a missing Brier score, does not pass
        thin = json.loads(json.dumps(up))
        thin["methods"]["persona_panel_feel"]["n"] = 1
        self.assertFalse(bench.flip_gate(thin, twin)["checks"][0]["pass"])
        no_brier = json.loads(json.dumps(twin))
        no_brier["methods"]["twin_affect"]["brier_purchase"] = None
        self.assertFalse(next(c for c in bench.flip_gate(up, no_brier)["checks"] if "Twin" in c["check"])["pass"])
        self.assertTrue(all(c["detail"] == "not run" for c in none["checks"]))

    def test_bootstrap_is_reproducible(self):
        xs = [1, 0, 1, 1, 0, 1, 0, 1]
        self.assertEqual(bench.bootstrap_ci(xs), bench.bootstrap_ci(xs))
        lo, hi = bench.bootstrap_ci(xs)
        self.assertTrue(0 <= lo <= 0.625 <= hi <= 1)
        self.assertIsNone(bench.bootstrap_ci([1]))
        self.assertEqual(bench.paired_diff({"a": 1, "b": 0}, {"a": 0, "b": 0})["diff"], 0.5)


class Twin(unittest.TestCase):
    def test_items_and_retest(self):
        items = bench.twin_items(twin_row(1, [1, 2, 2]))
        self.assertEqual([i["id"] for i in items], ["Q0", "Q1", "Q2"])
        self.assertEqual([i["retest"] for i in items], [1, 2, 2])
        self.assertEqual(len(bench.twin_items(twin_row(1, [1, 2, 2]), "all")), 5)

    def test_run_scores_methods_and_caches_summaries(self):
        rows = [twin_row(p, [1, 2, 2]) for p in range(4)]

        def answer(system, user):
            if system == bench.SUMMARY_SYSTEM:
                return "Frugal shopper."
            n = user.count("Buy item")
            return json.dumps({"answers": [1, 2, 2][:n]} if "Frugal" in user else {"answers": [2] * n})
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        c = fake(answer)
        res = bench.run_twin(rows, 4, c, ["no_persona", "twin"], items_per_person=3, approve_spend=True, cache_dir=d)
        tw, nop, maj = res["methods"]["twin"], res["methods"]["no_persona"], res["methods"]["majority"]
        self.assertEqual(tw["accuracy"], 1.0)
        self.assertEqual(tw["test_retest"], 1.0)
        self.assertEqual(tw["normalized_accuracy"], 1.0)
        self.assertAlmostEqual(nop["accuracy"], round(2 / 3, 3))
        self.assertEqual(tw["real_purchase_share"], round(1 / 3, 3))
        self.assertEqual(maj["accuracy"], 1.0)
        self.assertEqual(tw["calls"], 8)
        bench.run_twin(rows, 4, c, ["twin"], items_per_person=3, approve_spend=True, cache_dir=d)
        self.assertEqual(sum(1 for s, _ in c.calls if s == bench.SUMMARY_SYSTEM), 4)   # summaries cached
        self.assertTrue(bench.run_twin(rows, 4, None, ["twin"])["dry_run"])

    def test_rank_correlation_and_sd_ratio_across_people(self):
        opts = ["Yes, I would purchase the product", "No, I would not purchase the product"]
        people = [{"pid": p, "items": [{"id": "Q0", "options": opts, "answer": a0, "retest": None},
                                       {"id": "Q1", "options": opts, "answer": a1, "retest": None},
                                       {"id": "Q2", "options": opts, "answer": 1, "retest": None}]}
                  for p, (a0, a1) in enumerate([(1, 1), (1, 2), (2, 1), (2, 2)])]
        real = {(p["pid"], it["id"]): it["answer"] for p in people for it in p["items"]}
        exact = bench.score_twin(people, real)
        # Q2 has one real answer for everyone, so only Q0 and Q1 count.
        self.assertEqual(exact["rank_correlation"], 1.0)
        self.assertEqual(exact["sd_ratio"], 1.0)
        # Everyone predicted to buy: right on half the answers, but no one told apart and no spread at all.
        flat = bench.score_twin(people, {k: 1 for k in real})
        self.assertIsNone(flat["rank_correlation"])
        self.assertEqual(flat["sd_ratio"], 0.0)
        # Q0 ranked right with less spread (1,1,1,2 against 1,1,2,2); Q1 ranked backwards (2,1,2,1 against 1,2,1,2).
        mixed = {**real, (2, "Q0"): 1, (0, "Q1"): 2, (1, "Q1"): 1, (2, "Q1"): 2, (3, "Q1"): 1}
        got = bench.score_twin(people, mixed)
        rho_q0 = bench.spearman([1, 1, 1, 2], [1, 1, 2, 2])
        self.assertEqual(got["rank_correlation"], round((rho_q0 - 1.0) / 2, 3))
        self.assertEqual(got["sd_ratio"], round((math.sqrt(3) / 2 + 1.0) / 2, 3))
        # An option number the question doesn't have (0, 3) is left out, not read as a wide spread.
        bad = bench.score_twin(people, {**real, (0, "Q0"): 0, (3, "Q0"): 3})
        self.assertEqual(bad["rank_correlation"], 1.0)
        self.assertEqual(bad["sd_ratio"], 1.0)
        # Questions answered by one person only can't rank anyone.
        self.assertIsNone(bench.score_twin(people[:1], real)["rank_correlation"])
        self.assertIsNone(bench.score_twin(people[:1], real)["sd_ratio"])

    def test_demographics_text_reads_only_the_demographics_block(self):
        row = with_demographics(twin_row(1, [1, 2, 2]), "Midwest")
        self.assertEqual(bench.twin_demographics(row),
                         "- Which part of the United States do you live in? Midwest\n- How old are you? 50-64")
        self.assertEqual(bench.twin_demographics(twin_row(1, [1, 2, 2])), "")             # no block on file
        self.assertEqual(bench.twin_demographics({"wave1_3_persona_json": "not json"}), "")

    def test_demographics_only_arm_and_persona_ladder(self):
        buys = {0: [1, 2, 2], 1: [2, 1, 2], 2: [1, 1, 1], 3: [2, 2, 1], 4: [1, 2, 1]}
        # people 0-3 have demographics on file; person 4 does not and must be left out of that arm, not guessed
        rows = [with_demographics(twin_row(p, b), f"Region R{p}") if p < 4 else twin_row(p, b) for p, b in buys.items()]

        def answer(system, user):
            if system == bench.SUMMARY_SYSTEM:
                return "Summary of P" + user.split("Person ")[1].split(" ")[0]
            if "Summary of P" in user:                       # the full twin knows each answer
                return json.dumps({"answers": buys[int(user.split("Summary of P")[1][0])]})
            if "Region R" in user:                           # demographics alone get the first question right
                return json.dumps({"answers": [buys[int(user.split("Region R")[1][0])][0], 2, 2]})
            return json.dumps({"answers": [2, 2, 2]})        # a typical adult: never buys
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        c = fake(answer)
        res = bench.run_twin(rows, 5, c, ["no_persona", "demographics_only", "twin"], items_per_person=3,
                             approve_spend=True, cache_dir=d)
        nop, demo, tw = (res["methods"][m] for m in ("no_persona", "demographics_only", "twin"))
        self.assertEqual(demo["no_demographics"], 1)
        self.assertEqual(demo["calls"], 4)                   # no call for the person without demographics
        self.assertTrue(all("Personality" not in u and "outgoing" not in u for s, u in c.calls if "Region R" in u))
        self.assertEqual(tw["accuracy"], 1.0)
        self.assertAlmostEqual(demo["accuracy"], round(8 / 12, 3))
        # the ladder: nothing -> demographics -> full twin, each step on the people both arms scored
        ladder = res["persona_ladder"]
        self.assertEqual([(s["from"], s["to"]) for s in ladder],
                         [("no_persona", "demographics_only"), ("demographics_only", "twin")])
        first, second = ladder
        self.assertEqual(first["accuracy"], [nop["accuracy"], demo["accuracy"]])
        self.assertEqual(first["accuracy_gain"]["n"], 4)
        self.assertEqual(second["accuracy_gain"]["n"], 4)
        self.assertEqual(second["accuracy_gain"]["diff"], round(1 - 8 / 12, 3))
        self.assertIs(demo["vs_no_persona"], first["accuracy_gain"])
        self.assertIs(tw["vs_demographics_only"], second["accuracy_gain"])
        # demographics tell people apart on the one question they get right; the twin on all three
        self.assertEqual([demo["rank_correlation"], tw["rank_correlation"]], [1.0, 1.0])
        self.assertIsNone(first["rank_correlation_gain"])    # "never buys" ranks no one
        self.assertEqual(second["rank_correlation_gain"], 0.0)
        self.assertEqual(second["sd_ratio"], [demo["sd_ratio"], 1.0])
        md = bench.render_markdown(res)
        self.assertIn("## What each persona layer adds", md)
        self.assertIn("| demographics_only -> twin | 0.667 -> 1.0 | +0.333 [", md)
        self.assertIn("cannot tell the two apart", md)
        self.assertNotIn("vs_", md.split("## What each")[0])

    def test_group_gaps_measure_how_much_wider_simulated_gaps_are(self):
        # 10 people in two regions: real buy shares 0.6 (North) and 0.4 (South); the simulation says 1.0 and 0.0
        people, preds = [], {}
        for i in range(10):
            region = "North" if i < 5 else "South"
            real_yes = (i % 5) < (3 if region == "North" else 2)
            row = with_demographics(twin_row(i, [1 if real_yes else 2]), f"{region} (states)")
            it = {"id": "Q0", "options": ["Yes, buy", "No"], "answer": 1 if real_yes else 2}
            people.append({"pid": i, "items": [it], "row": row})
            preds[(i, "Q0")] = 1 if region == "North" else 2
        gg = bench.group_gaps(people, preds)
        r = gg["region"]
        self.assertEqual([g["group"] for g in r["groups"]], ["North", "South"])     # "(states)" is dropped
        self.assertEqual((r["simulated_range"], r["real_range"], r["inflation"]), (1.0, 0.2, 5.0))
        self.assertTrue(r["top_group_hit"])
        self.assertNotIn("age", gg)                                                # one age group only
        self.assertEqual(gg["_summary"]["median_inflation"], 5.0)
        res = {"suite": "twin2k", "methods": {"demographics_only": {"accuracy": 0.6, "group_gaps": gg}}}
        md = bench.render_markdown(res)
        self.assertIn("## Gaps between demographic groups", md)
        self.assertIn("| demographics_only | region | 100.0 | 20.0 | 5.0 | yes |", md)
        small = bench.group_gaps(people[:4] + people[5:9], preds)                  # 4 per region: below the minimum
        self.assertEqual(small, {})

    def test_ladder_steps_over_arms_that_did_not_run(self):
        methods = {"majority": {"per_person": {1: 1.0, 2: 0.0}, "accuracy": 0.5},
                   "no_persona": {"per_person": {1: 0.5, 2: 0.5}, "accuracy": 0.5, "rank_correlation": None, "sd_ratio": 0.0},
                   "twin": {"per_person": {1: 1.0, 2: 0.5}, "accuracy": 0.75, "rank_correlation": 0.4, "sd_ratio": 0.8},
                   "twin_affect": {"per_person": {1: 0.0, 2: 0.0}, "accuracy": 0.0}}
        steps = bench.persona_ladder(methods)
        self.assertEqual([(s["from"], s["to"]) for s in steps], [("no_persona", "twin")])
        self.assertEqual(methods["twin"]["vs_no_persona"]["diff"], 0.25)
        self.assertEqual(bench.persona_ladder({"twin": methods["twin"]}), [])
        rows = [with_demographics(twin_row(p, [1, 2, 2]), f"R{p}") for p in range(5)]
        dry = bench.run_twin(rows, 5, None, ["no_persona", "demographics_only", "twin"], items_per_person=3)
        self.assertTrue(dry["dry_run"])
        self.assertNotIn("persona_ladder", dry)
        self.assertEqual(dry["estimate"]["calls"], 5 + 5 + 10)
        self.assertEqual(dry["estimate"]["usd"], bench.cost(5 * (1500 * 3 + 30000), 5 * (300 * 3 + 1200)))

    def test_spearman_and_pick(self):
        self.assertEqual(bench.spearman([1, 2, 3], [10, 20, 30]), 1.0)
        self.assertEqual(bench.spearman([1, 2, 3], [3, 2, 1]), -1.0)
        self.assertIsNone(bench.spearman([1], [1]))
        self.assertEqual(bench.pick(list(range(50)), 5), bench.pick(list(range(50)), 5))


class CLI(unittest.TestCase):
    def test_dry_run_writes_results_without_a_model(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = mirofish.main(["bench", "--suite", "upworthy", "--data", CSV, "--out", d, "--methods", "generic_reader"])
        self.assertEqual(code, 0, out.getvalue())
        res = json.loads(out.getvalue())
        self.assertTrue(res["dry_run"])
        self.assertIn("Dry run", open(os.path.join(d, "bench_upworthy.md")).read())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mirofish.main(["bench", "--suite", "twin2k", "--cache", os.path.join(d, "none"), "--out", d]), 1)

    def test_twin2k_default_methods_include_the_demographics_baseline(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for p in range(3):
            with open(os.path.join(d, f"twin_{p}.json"), "w") as f:
                json.dump(with_demographics(twin_row(p, [1, 2, 2]), f"R{p}"), f)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = mirofish.main(["bench", "--suite", "twin2k", "--cache", d, "--out", d, "--n", "3", "--items", "3"])
        self.assertEqual(code, 0, out.getvalue())
        res = json.loads(out.getvalue())
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["estimate"]["calls"], 3 + 3 + 6)        # no_persona, demographics_only, twin

    def test_broken_twin_cache_file_names_file_and_suggests_fetch(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "twin_0.json"), "w", encoding="utf-8") as f:
            json.dump(with_demographics(twin_row(0, [1, 2, 2]), "R0"), f)
        with open(os.path.join(d, "twin_1.json"), "w", encoding="utf-8") as f:
            f.write("{truncated")
        with open(os.path.join(d, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("ignored")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = mirofish.main(["bench", "--suite", "twin2k", "--cache", d, "--out", d])
        self.assertEqual(code, 1)
        self.assertIn("twin_1.json", err.getvalue())
        self.assertIn("--fetch", err.getvalue())

    def test_result_records_the_data_hash_and_licence(self):
        import hashlib

        def run_upworthy():
            d = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, d, True)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = mirofish.main(["bench", "--suite", "upworthy", "--data", CSV, "--out", d, "--methods", "generic_reader"])
            self.assertEqual(code, 0)
            with open(os.path.join(d, "bench_upworthy.json"), encoding="utf-8") as f:
                return json.load(f)

        first, second = run_upworthy(), run_upworthy()
        self.assertIn("data", first, "bench result has no data block")
        self.assertEqual(first["data"]["sha256"], hashlib.sha256(open(CSV, "rb").read()).hexdigest())
        self.assertEqual(first["data"]["sha256"], second["data"]["sha256"])
        self.assertEqual(first["data"]["rows"], second["data"]["rows"])
        self.assertGreater(first["data"]["rows"], 0)
        self.assertEqual(first["data"]["licence"], "CC BY 4.0")
        self.assertTrue(first["data"]["source_url"].startswith("https://"))

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for p in range(3):
            with open(os.path.join(d, f"twin_{p}.json"), "w") as f:
                json.dump(with_demographics(twin_row(p, [1, 2, 2]), f"R{p}"), f)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mirofish.main(["bench", "--suite", "twin2k", "--cache", d, "--out", d, "--n", "3", "--items", "3"]), 0)
        with open(os.path.join(d, "bench_twin2k.json"), encoding="utf-8") as f:
            twin = json.load(f)["data"]
        self.assertEqual(twin["rows"], 3)
        self.assertEqual(len(twin["sha256"]), 64)
        self.assertEqual(twin["licence"], "CC BY 4.0")

    def test_panel_without_run_dir_logs_warning(self):
        from unittest import mock

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        out = io.StringIO()
        err = io.StringIO()
        with (
            mock.patch.object(mirofish, "_bench_complete", return_value=fake(reader)),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = mirofish.main([
                "bench", "--suite", "upworthy", "--data", CSV, "--out", d,
                "--methods", "persona_panel", "--approve-spend",
            ])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("--run-dir", err.getvalue())
        res = json.loads(out.getvalue())
        with open(res["bench"], encoding="utf-8") as f:
            saved = json.load(f)
        self.assertIn("skipped", saved["methods"]["persona_panel"])


MIND_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "bench", "mind")


class Mind(unittest.TestCase):
    def test_loader_parses_mind_tsv(self):
        imps, stats = bench.load_mind(MIND_DIR)
        self.assertEqual(len(imps), 3)
        self.assertEqual(imps[0]["history"], ["Local Bakery Wins National Award", "Ten Quick Weeknight Pasta Recipes"])
        self.assertIn("N5", stats)

    def test_dry_run_spends_nothing(self):
        called = []
        res = bench.run_mind(MIND_DIR, n=3, complete=lambda *_: called.append(1) or ("", 0, 0),
                             methods=["popularity", "no_persona", "history_reader"], approve_spend=False)
        self.assertTrue(res["dry_run"])
        self.assertEqual(called, [])
        self.assertEqual(res["estimate"]["calls"], 6)
        self.assertIn("popularity", res["methods"])

    def test_methods_score_auc_and_top1(self):
        def mind_reader(_system, user):
            # Score the first candidate highest if history is present, else flat
            if "recent click history" in user:
                return json.dumps({"scores": [90, 50, 10]})
            return json.dumps({"scores": [40, 40, 40]})

        res = bench.run_mind(MIND_DIR, n=3, complete=fake(mind_reader),
                             methods=["popularity", "no_persona", "history_reader"], approve_spend=True)
        self.assertFalse(res.get("dry_run"))
        for m in ("popularity", "no_persona", "history_reader"):
            self.assertIn("auc", res["methods"][m])
            self.assertIn("top1_accuracy", res["methods"][m])
            self.assertIsNotNone(res["methods"][m]["auc_ci95"])
            self.assertIsNotNone(res["methods"][m]["top1_ci95"])

    def test_cli_mind_dry_run(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = mirofish.main(["bench", "--suite", "mind", "--data", MIND_DIR, "--out", d, "--n", "3"])
        self.assertEqual(code, 0, out.getvalue())
        res = json.loads(out.getvalue())
        self.assertTrue(res["dry_run"])


class EstimatePrice(unittest.TestCase):
    """The estimate is priced at LLM_MODEL_NAME from the spend cap's price table, Haiku when the model is unknown."""

    def setUp(self):
        self._env = {k: os.environ.pop(k, None) for k in ("LLM_MODEL_NAME", "MM_USD_PER_MTOK")}

    def tearDown(self):
        for k, v in self._env.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def test_sonnet_costs_more_than_haiku_and_override_wins(self):
        os.environ.pop("LLM_MODEL_NAME", None)
        haiku = bench.cost(1e6, 1e6)
        self.assertEqual(haiku, 6.0)   # Haiku 4.5 fallback: $1 in, $5 out per million tokens
        os.environ["LLM_MODEL_NAME"] = "claude-sonnet-4-5"
        self.assertEqual(bench.cost(1e6, 1e6), 18.0)   # spend-cap table: Sonnet $3 in, $15 out
        self.assertGreater(bench.cost(1e6, 1e6), haiku)
        self.assertEqual(bench.usd_fields(1e6, 1e6)["price_source"], "list price (sonnet)")
        os.environ["MM_USD_PER_MTOK"] = "2,10"
        self.assertEqual(bench.cost(1e6, 1e6), 12.0)
        self.assertEqual(bench.usd_fields(1e6, 1e6)["price_source"], "MM_USD_PER_MTOK")

    def test_unknown_model_uses_haiku_fallback_and_says_so(self):
        os.environ.pop("LLM_MODEL_NAME", None)
        self.assertIn("fallback", bench.usd_fields(1e6, 1e6)["price_source"])
        os.environ["LLM_MODEL_NAME"] = "some-unknown-model"
        self.assertEqual(bench.cost(1e6, 1e6), 6.0)   # Haiku 4.5 figure: $1 in, $5 out
        self.assertEqual(bench.usd_fields(1e6, 1e6)["usd"], 6.0)
        self.assertIn("fallback", bench.usd_fields(1e6, 1e6)["price_source"])


if __name__ == "__main__":
    unittest.main()
