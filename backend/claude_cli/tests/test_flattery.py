"""Flattery and wording controls (#923): hypothesis blinding, wording variants and the answer flags."""

import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import flattery  # noqa: E402
import marketing as mk  # noqa: E402

BRIEF = """# Fitloop launch brief

Fitloop is a 15-minute home workout app for busy parents. It costs $6 a month.
We believe parents will love the short sessions. The first week is free.
- Price: $6 a month after the trial.
- Our hypothesis is that price is not a barrier.
The test should show that customers prefer Fitloop over gym apps.

How will parents in Pune react to the launch?"""


def rows(convert, verdicts=None, wordings=None):
    out = []
    for i, c in enumerate(convert):
        r = {"would_convert": c, "texts": {"purchase": (verdicts[i] if verdicts else "Maybe") + ": because"}}
        if wordings:
            r["wording"] = wordings[i]
        out.append(r)
    return out


class BlindingTests(unittest.TestCase):
    def test_removes_hypothesis_sentences_and_keeps_facts(self):
        clean, removed = flattery.blind_text(BRIEF, "brief.md")
        self.assertIn("It costs $6 a month.", clean)
        self.assertIn("The first week is free.", clean)
        self.assertIn("- Price: $6 a month after the trial.", clean)
        self.assertIn("How will parents in Pune react to the launch?", clean)
        self.assertNotIn("love", clean)
        self.assertNotIn("hypothesis", clean)
        self.assertNotIn("should show", clean)
        self.assertEqual(len(removed), 3)
        self.assertTrue(all(r["source"] == "brief.md" for r in removed))
        self.assertIn("# Fitloop launch brief", clean)        # headings and blank lines stay

    def test_plain_question_is_untouched(self):
        q = "If Fitloop launches at $6, how will parents react over the next 3 days? Will customers love it?"
        clean, removed = flattery.blind_text(q)
        self.assertEqual(clean, q)
        self.assertEqual(removed, [])

    def test_word_list_examples(self):
        for s in ("We believe this is the best app.", "Prove that buyers want it.", "Show that customers love the price.",
                  "The desired answer is yes.", "We predict a 20% uptake.",
                  "We want to prove customers love the short sessions.", "The survey should confirm demand.",
                  "We expect parents to choose the annual plan.", "Our hypothesis is that price is no barrier.",
                  "The test should show that customers prefer us."):
            self.assertTrue(flattery.hypothesis_sentence(s), s)
        for s in ("Customers can cancel at any time.", "The app shows that you finished a workout today.",
                  "Parents told us the sessions are short.", "Customers will love it."):
            self.assertFalse(flattery.hypothesis_sentence(s), s)

    def test_product_copy_and_facts_are_kept(self):
        """Review of #947: buyer-facing copy and facts inside a brief must survive blinding."""
        for s in ("Parents love that kids train with them.", "You must confirm that you are 18+.",
                  "We know your mornings are busy.", "Validate that your card is active before checkout."):
            self.assertFalse(flattery.hypothesis_sentence(s), s)
            clean, removed = flattery.blind_text(s)
            self.assertEqual((clean, removed), (s, []))

    def test_blind_files_copies_only_changed_text_files(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        brief, plain, pdf = (os.path.join(tmp, n) for n in ("brief.md", "notes.txt", "deck.pdf"))
        for p, t in ((brief, BRIEF), (plain, "Sessions are 15 minutes."), (pdf, "%PDF")):
            with open(p, "w", encoding="utf-8") as f:
                f.write(t)
        out_dir = os.path.join(tmp, "run")
        paths, removed = flattery.blind_files([brief, plain, pdf], out_dir)
        self.assertEqual(paths[1:], [plain, pdf])
        self.assertEqual(paths[0], os.path.join(out_dir, "blinded_seeds", "brief.md"))
        with open(paths[0], encoding="utf-8") as f:
            self.assertNotIn("We believe", f.read())
        rec = flattery.blinding_record(removed)
        self.assertEqual(rec["removed_count"], 3)
        self.assertEqual(rec["by_source"], {"brief.md": 3})


class WordingTests(unittest.TestCase):
    def test_two_wordings_for_click_and_convert(self):
        p0 = mk.survey_prompt("Fitloop", "sign up", variant=0)
        p2 = mk.survey_prompt("Fitloop", "sign up", variant=2)
        self.assertIn('"would_convert": "yes|maybe|no"', p0)
        self.assertIn(mk.VERDICT_WORDINGS["convert"][1], p2)
        self.assertNotIn(mk.VERDICT_WORDINGS["convert"][1], p0)
        # the convert wording does not move together with the verdict order
        combos = {(mk.wording_for(v)["convert"], mk.wording_for(v)["verdict_order"]) for v in range(8)}
        self.assertEqual(len(combos), 4)

    def test_parse_answer_ignores_the_wording_hint(self):
        ans = mk.parse_answer('{"would_convert": "maybe", "would_click": "yes", "interest": 6}')
        self.assertEqual(ans["would_convert"], "maybe")

    def test_second_wording_is_in_the_text_and_the_value_stays_plain(self):
        p2 = mk.survey_prompt("Fitloop", "sign up", variant=2)
        self.assertIn('"would_convert": "yes|maybe|no", ', p2)
        self.assertIn('"would_click": "yes|maybe|no", ', p2)
        self.assertIn('For "would_convert" the question is: ' + mk.VERDICT_WORDINGS["convert"][1], p2)
        self.assertNotIn('For "would_convert"', mk.survey_prompt("Fitloop", "sign up", variant=0))

    def test_leading_verdict_decides(self):
        for raw, want in (("yes: but only after payday", "yes"), ("No - too expensive", "no"),
                          ("maybe, if a friend tried it", "maybe"), ("Probably not: no time", "no"),
                          ("not sure, maybe", "maybe"), ("yes|maybe|no", None), ("yes|maybe|no: being realistic", None)):
            self.assertEqual(mk._ynm(raw), want, raw)
        ans = mk.parse_answer('{"would_convert": "yes: being realistic, I would", "interest": 6}')
        self.assertEqual(ans["would_convert"], "yes")

    def test_wording_sensitivity_flags_a_big_shift(self):
        conv = ["yes"] * 12 + ["no"] * 12
        w = [{"convert": 0}] * 12 + [{"convert": 1}] * 12
        out = flattery.wording_sensitivity(rows(conv, wordings=w), points=15, min_n=10)
        self.assertTrue(out["flag"])
        self.assertEqual(out["questions"]["would_convert"]["shift_points"], 100.0)
        self.assertIn("depends on wording", out["reading"])

    def test_wording_sensitivity_quiet_when_stable(self):
        conv = (["yes", "no"] * 6) * 2
        w = [{"convert": 0, "purchase": 0}] * 12 + [{"convert": 1, "purchase": 1}] * 12
        out = flattery.wording_sensitivity(rows(conv, wordings=w))
        self.assertTrue(out["judged"])
        self.assertFalse(out["flag"])

    def test_too_few_per_wording_is_not_judged(self):
        out = flattery.wording_sensitivity(rows(["yes"] * 6, wordings=[{"convert": i % 2} for i in range(6)]))
        self.assertFalse(out["judged"])
        self.assertFalse(out["flag"])


class FlagTests(unittest.TestCase):
    def test_verdict_parse(self):
        self.assertEqual(flattery.verdict_of("Yes, definitely: great"), 5)
        self.assertEqual(flattery.verdict_of("Probably not - too dear"), 2)
        self.assertEqual(flattery.verdict_of("maybe. not sure"), 3)
        self.assertIsNone(flattery.verdict_of("I would think about it"))

    def test_positivity_lean_needs_a_benchmark(self):
        r = rows(["yes"] * 15 + ["maybe"] * 3 + ["no"] * 2)
        self.assertFalse(flattery.positivity_lean(r)["judged"])
        lean = flattery.positivity_lean(r, {"yes_maybe": 0.35, "source": "last spring's panel"})
        self.assertTrue(lean["flag"])
        self.assertEqual(lean["benchmark_pct"], 35.0)
        self.assertEqual(lean["gap_points"], 55.0)
        self.assertIn("last spring's panel", lean["reading"])
        self.assertFalse(flattery.positivity_lean(r, 80)["flag"])

    def test_near_uniform(self):
        same = rows(["yes"] * 19 + ["no"], ["Yes, definitely"] * 20)
        out = flattery.near_uniform(same)
        self.assertTrue(out["flag"])
        self.assertEqual(out["checks"][0]["top_share_pct"], 95.0)
        spread = rows(["yes", "maybe", "no"] * 5, ["No", "Maybe", "Yes, definitely", "Probably not", "Probably yes"] * 3)
        self.assertFalse(flattery.near_uniform(spread)["flag"])

    def test_entropy(self):
        self.assertEqual(flattery.norm_entropy({"a": 5}, 3), 0.0)
        self.assertEqual(flattery.norm_entropy({"a": 1, "b": 1, "c": 1}, 3), 1.0)

    def test_answer_flags_lines_and_insight(self):
        conv = ["yes"] * 18 + ["maybe"] * 2
        w = [{"convert": i % 2, "purchase": i % 3, "verdict_order": "no_first"} for i in range(20)]
        flags = flattery.answer_flags(rows(conv, ["Yes, definitely"] * 20, w), {"yes_maybe": 30}, {"min_n": 5})
        self.assertEqual(set(flags["flagged"]), {"positivity_lean", "near_uniform"})
        self.assertEqual(len(flags["lines"]), 2)
        self.assertTrue(flags["lines"][0].startswith("Positivity lean:"))
        self.assertIn("positivity lean", flattery.insight_suffix(flags))
        self.assertEqual(flattery.insight_suffix(None), "")

    def test_analyze_attaches_flags_and_falls_back_to_agent_wording(self):
        index = [{"agent_id": i, "name": f"P{i}", "kind": "persona", "segment": "S", "country": "US"} for i in range(12)]
        responses = [{"agent_id": i, "answer": {"would_convert": "yes", "would_click": "yes", "interest": 8.0,
                                               "texts": {"purchase": "Yes, definitely: good"}}} for i in range(12)]
        a = mk.analyze({"config": {"persona_index": index},
                        "survey": {"responses": responses, "benchmark": 40, "flags": {"min_n": 5}}})
        flags = a["answer_flags"]
        self.assertIn("near_uniform", flags["flagged"])
        self.assertIn("positivity_lean", flags["flagged"])
        self.assertIn("answer_flags", mk.summary_block(a))



class MarketTestBlindingTests(unittest.TestCase):
    """market-test blinds the requirement and the text seeds before upload and records it in run_manifest.json.
    The survey offer and goal are copy under test and reach the survey unchanged."""

    def test_requirement_and_seeds_are_blinded_and_recorded(self):
        import json
        from types import SimpleNamespace
        import mirofish
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(tmp, "brief.md"), "w", encoding="utf-8") as f:
            f.write(BRIEF)
        cfg = {"name": "blind", "out": os.path.join(tmp, "run"), "seeds": ["brief.md"], "understand": False,
               "requirement": "We believe parents will love it. How will parents react to Fitloop at $6?"}
        path = os.path.join(tmp, "market_test.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        seen = {}

        def upload(c, seeds, requirement, name, ctx):
            seen["seeds"], seen["requirement"] = seeds, requirement
            return {"project_id": "proj_1"}

        class Client:
            def data(self, *a, **k):
                return {}
        patches = {"step_upload": upload, "step_build_graph": lambda c, p: {"graph_id": "g"},
                   "step_create_sim": lambda *a, **k: {"simulation_id": "sim_1"}, "step_prepare": lambda *a, **k: {},
                   "collect": lambda *a, **k: {}, "do_export": lambda *a, **k: {}, "record_provenance": lambda *a, **k: None,
                   "progress_to": lambda *a, **k: None}
        old = {k: getattr(mirofish, k) for k in patches}
        for k, v in patches.items():
            setattr(mirofish, k, v)
        try:
            res = mirofish._market_test(Client(), SimpleNamespace(config=path), [])
        finally:
            for k, v in old.items():
                setattr(mirofish, k, v)
        self.assertEqual(res["stage"], "personas_ready")
        self.assertEqual(seen["requirement"], "How will parents react to Fitloop at $6?")
        self.assertTrue(seen["seeds"][0].endswith(os.path.join("blinded_seeds", "brief.md")))
        with open(os.path.join(tmp, "run", "run_manifest.json"), encoding="utf-8") as f:
            blinding = json.load(f)["blinding"]
        self.assertTrue(blinding["enabled"])
        self.assertEqual(blinding["removed_count"], 4)
        self.assertEqual(blinding["by_source"], {"requirement": 1, "brief.md": 3})

    def test_blinding_can_be_turned_off(self):
        rec = flattery.blinding_record([], enabled=False)
        self.assertFalse(rec["enabled"])
        self.assertIn("blind_hypothesis: false", rec["note"])


class CopyUnderTestTests(unittest.TestCase):
    def test_survey_offer_and_goal_reach_the_survey_unchanged(self):
        import json
        from types import SimpleNamespace
        import mirofish
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        offer = "We believe parents will love it. Parents love that kids train with them."
        goal = "start the free week; you must confirm that you are 18+"
        cfg = {"name": "copy", "out": os.path.join(tmp, "run"), "simulation_id": "sim_1", "approve_spend": True,
               "report": False, "survey": {"offer": offer, "goal": goal}}
        path = os.path.join(tmp, "market_test.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        seen = {}

        def survey(c, sid, out_dir, o, g, *a, **k):
            seen["offer"], seen["goal"] = o, g
            return {}

        class Client:
            def data(self, *a, **k):
                return {}
        patches = {"step_survey": survey, "step_start": lambda *a, **k: {"runner_status": "completed"},
                   "collect": lambda *a, **k: {}, "record_provenance": lambda *a, **k: None,
                   "progress_to": lambda *a, **k: None,
                   "do_export": lambda *a, **k: {"html": "x", "summary_json": os.path.join(tmp, "none.json")}}
        old = {k: getattr(mirofish, k) for k in patches}
        for k, v in patches.items():
            setattr(mirofish, k, v)
        try:
            mirofish._market_test(Client(), SimpleNamespace(config=path), [])
        finally:
            for k, v in old.items():
                setattr(mirofish, k, v)
        self.assertEqual(seen, {"offer": offer, "goal": goal})


class ReviewFixTests(unittest.TestCase):
    """CodeRabbit review of #947."""

    def test_seeds_with_the_same_name_get_distinct_blinded_copies(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        paths = []
        for sub, extra in (("a", "Sessions are 15 minutes."), ("b", "Sessions are 20 minutes.")):
            os.makedirs(os.path.join(tmp, sub))
            p = os.path.join(tmp, sub, "brief.md")
            with open(p, "w", encoding="utf-8") as f:
                f.write(f"We believe parents will love it. {extra}")
            paths.append(p)
        out, removed = flattery.blind_files(paths, os.path.join(tmp, "run"))
        self.assertEqual(len(set(out)), 2)
        self.assertEqual([os.path.basename(p) for p in out], ["brief.md", "brief_1.md"])
        texts = []
        for p in out:
            with open(p, encoding="utf-8") as f:
                texts.append(f.read())
        self.assertEqual(texts, ["Sessions are 15 minutes.", "Sessions are 20 minutes."])
        self.assertEqual(len(removed), 2)

    def test_native_script_verdicts_use_the_ssr_rating_or_are_noted(self):
        hindi = [{"would_convert": ["yes", "maybe", "no"][i % 3],
                  "texts": {"purchase": "\u0928\u0939\u0940\u0902: \u0915\u0940\u092e\u0924 \u092c\u0939\u0941\u0924 \u0905\u0927\u093f\u0915 \u0939\u0948"},
                  "ssr": {"purchase": {"mean": 1.2}}} for i in range(30)]
        out = flattery.near_uniform(hindi)
        self.assertTrue(out["flag"])                       # 30 identical "No" answers are flagged as in English
        self.assertEqual(out["purchase_verdicts"]["from_ssr"], 30)
        self.assertIn("read from their SSR rating", out["reading"])
        no_ssr = [{k: v for k, v in r.items() if k != "ssr"} for r in hindi]
        out = flattery.near_uniform(no_ssr)
        self.assertEqual(out["purchase_verdicts"]["unread"], 30)
        self.assertIn("could not be read", out["reading"])

    def test_explicit_percent_keeps_its_units(self):
        r = rows(["yes"] * 4 + ["no"] * 6)
        self.assertEqual(flattery.positivity_lean(r, {"yes_maybe_pct": 0.5}, min_n=5)["gap_points"], 39.5)
        self.assertEqual(flattery.positivity_lean(r, {"rate": 0.35}, min_n=5)["benchmark_pct"], 35.0)
        self.assertEqual(flattery.positivity_lean(r, {"yes_maybe_pct": 35}, min_n=5)["benchmark_pct"], 35.0)

    def test_click_wording_is_checked_too(self):
        r = rows(["yes", "no"] * 12, wordings=[{"convert": i // 12} for i in range(24)])
        for i, x in enumerate(r):
            x["would_click"] = "yes" if i < 12 else "no"
        out = flattery.wording_sensitivity(r)
        self.assertTrue(out["flag"])
        self.assertEqual(out["worst"], "would_click")
        self.assertFalse(out["questions"]["would_convert"]["flag"])
        self.assertIn("would-click", out["reading"])


if __name__ == "__main__":
    unittest.main()
