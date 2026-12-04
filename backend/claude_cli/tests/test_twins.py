"""Twin mode of intake: question columns and types, the held-out split, twins grounded only in kept answers (held
answers never sent), answer parsing, per-person and overall scoring with intervals and misses, the plain-persona
comparison, the CLI path with a fake backend, the MCP tool and the chat agent's cost class. Stdlib only."""

import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(CLI_DIR))
FIX = os.path.join(HERE, "fixtures", "twins")
SURVEY = os.path.join(FIX, "survey.csv")
sys.path.insert(0, CLI_DIR)

import market_cli  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tw = load("mm_twins_t", os.path.join(ROOT, "backend", "app", "services", "twins.py"))
intake = load("mm_intake_t", os.path.join(ROOT, "backend", "app", "services", "intake.py"))
ROWS = intake.read_sources([SURVEY])
Q1, Q2 = "Q1 How often do you work out?", "Q2 What is your main goal?"
Q3, Q4 = "Q3 How likely are you to recommend the app? [0-10]", "Q4 Is the price fair? [1-5]"


def fake_twin(system, user):
    """A fake model: a twin answers from its own kept answers; plain personas always say the same thing."""
    ids = re.findall(r"^(q\d+)\. (.*)$", user, re.M)
    freq = re.search(r"work out\?: (\w+)", system)
    out = {}
    for qid, text in ids:
        if "recommend" in text:
            out[qid] = {"Daily": 9, "Weekly": 7, "Rarely": 3}.get(freq.group(1), 5) if freq else 6
        elif "goal" in text:
            out[qid] = "Lose weight" if freq else "Get stronger"
        elif "price" in text:
            out[qid] = "eleven"                                   # unparseable: left missing
        else:
            out[qid] = "Daily"
    return json.dumps({"answers": out}), {"input_tokens": 30, "output_tokens": 5}


class Questions(unittest.TestCase):
    def test_columns_and_types(self):
        cols = tw.question_columns(ROWS)
        self.assertEqual(cols, [Q1, Q2, Q3, Q4, "Q5 Anything else?"])          # ids, contact, demographics left out
        types = {c: tw.infer_type(c, [r.get(c) for r in ROWS]) for c in cols}
        self.assertEqual(types[Q1]["type"], "choice")
        self.assertEqual(set(types[Q1]["options"]), {"Daily", "Weekly", "Rarely"})
        self.assertEqual((types[Q3]["type"], types[Q3]["min"], types[Q3]["max"], types[Q3]["range_from"]), ("scale", 0, 10, "header"))
        self.assertEqual(types["Q5 Anything else?"]["type"], "open")
        self.assertEqual(tw.infer_type("score", ["1", "4", "2"])["range_from"], "data")
        self.assertEqual(tw.label(Q3), "Q3 How likely are you to recommend the app?")

    def test_split(self):
        cols = tw.question_columns(ROWS)
        types = {c: tw.infer_type(c, [r.get(c) for r in ROWS]) for c in cols}
        held, kept = tw.choose_split(cols, types, ["Q3", "q2"])
        self.assertEqual((held, kept), ([Q3, Q2], [Q1, Q4, "Q5 Anything else?"]))
        h1, _ = tw.choose_split(cols, types, holdout=0.5, seed=3)
        h2, _ = tw.choose_split(cols, types, holdout=0.5, seed=3)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 2)
        self.assertNotIn("Q5 Anything else?", h1)                                # open text is never held out
        for bad in ((["Q9"], None), (["Q"], None), (["Q5"], None), (None, 1.5), (None, None)):
            with self.assertRaises(ValueError, msg=bad):
                tw.choose_split(cols, types, *bad)
        with self.assertRaises(ValueError):
            tw.choose_split([Q1], {Q1: types[Q1]}, [Q1])                         # nothing left to ground on


class Twins(unittest.TestCase):
    def setUp(self):
        cols = tw.question_columns(ROWS)
        self.types = {c: tw.infer_type(c, [r.get(c) for r in ROWS]) for c in cols}
        self.held, self.kept = tw.choose_split(cols, self.types, ["Q2", "Q3", "Q4"])
        self.twins, self.counts = tw.build_twins(ROWS, self.held, self.kept, salt="s")
        self.questions = tw.questions_for(self.held, self.types)

    def test_grounded_only_in_kept_answers(self):
        self.assertEqual((len(self.twins), self.counts["twins"]), (12, 12))
        t = self.twins[0]
        text = tw.profile_text(t)
        self.assertIn("Daily", text)
        self.assertIn("country: Kenya", text)
        for c in self.held:
            self.assertNotIn(tw.label(c), text)                                  # held-out questions never shown
        self.assertNotIn("person0@example.com", text)                            # contact details scrubbed
        self.assertNotIn("98765", text)
        self.assertNotIn("R100", json.dumps(t["respondent"]))                    # salted hash, not the id
        self.assertEqual(t["truth"][Q3], "9")
        rec = tw.twin_record(t, self.held)
        self.assertEqual((rec["name"], rec["age"], rec["twin"]["held_out"]), ("Twin 1", 22, self.held))
        self.assertNotIn("Lose weight", json.dumps(rec))

    def test_parse_answers(self):
        got = tw.parse_answers('```json\n{"answers": {"q1": "lose WEIGHT.", "q2": "8 out of 10", "q3": 9}}\n```', self.questions)
        self.assertEqual(got, {"q1": "Lose weight", "q2": 8.0, "q3": None})     # q3 is 1-5: out of range, missing
        self.assertEqual(tw.parse_answers("no json", self.questions), {"q1": None, "q2": None, "q3": None})

    def test_score_and_plain(self):
        answers, usage = tw.answer_all([{"id": t["id"], "profile": tw.profile_text(t)} for t in self.twins],
                                       self.questions, fake_twin)
        self.assertEqual(usage["calls"], 12)
        res = tw.score(self.twins, answers, self.questions)
        agg = res["aggregate"]
        # Q2 truth cycles Lose weight x2, Get stronger x2, Feel less stressed x2; twins always say Lose weight
        self.assertEqual((agg["choice"]["n_answers"], agg["choice"]["accuracy"]), (12, round(4 / 12, 3)))
        self.assertEqual(agg["scale"]["n_answers"], 12)                          # Q3 only: Q4 answers were unparseable
        self.assertEqual(agg["scale"]["mae"], 0.5)                               # odd rows are one point higher
        self.assertEqual(agg["unanswered_items"], 12)
        self.assertEqual(len(agg["choice"]["ci"]), 2)
        self.assertLessEqual(agg["choice"]["ci"][0], agg["choice"]["accuracy"])
        self.assertEqual(len(res["misses"]), 8)                                  # wrong goals; 1-point scale errors are not misses
        self.assertEqual(len(res["per_person"]), 12)
        self.assertEqual(res["per_person"][0]["choice"], {"n": 1, "correct": 1, "accuracy": 1.0})
        self.assertIsNotNone(res["baselines"]["majority_answer_accuracy"])
        plain = [json.loads(fake_twin("Who you are: nobody", tw.ask_prompt(self.questions))[0])["answers"] for _ in range(5)]
        plain = [{q["id"]: tw.normalize_answer(p.get(q["id"]), q) for q in self.questions} for p in plain]
        cmp = tw.compare_plain(self.twins, plain, self.questions, res)
        self.assertEqual(cmp["people"], 5)
        self.assertEqual(cmp["choice_accuracy"], round(4 / 12, 3))
        self.assertGreater(cmp["scale_mae"], agg["scale"]["mae"])
        self.assertIn("twins", cmp["reading"])
        md = tw.render_markdown({"label": tw.LABEL, "counts": self.counts, "questions": self.questions,
                                 "split": tw.split_record(self.held, self.kept, self.types, self.twins, 7, ["Q2"], None),
                                 **res, "plain": cmp})
        self.assertIn("## Misses (8)", md)
        self.assertIn("95% interval", md)


class FakeBackend:
    def __init__(self):
        self.body = None

    def data(self, method, path, json=None, timeout=None):
        assert path == "/api/simulation/intake" and json["mode"] == "twins"
        self.body = json
        qs = json["questions"]
        answers, usage = tw.answer_all(json["twins"], qs, fake_twin)
        plain = []
        if json.get("plain_people"):
            plain, _ = tw.answer_all([{"id": str(i), "profile": "nobody"} for i in range(json["plain_people"])], qs, fake_twin)
            plain = list(plain.values())
        return {"answers": answers, "plain": plain, "usage": usage, "model": "fake"}


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_intake_twins_writes_everything(self):
        backend = FakeBackend()
        out = os.path.join(self.d, "personas.json")
        res = market_cli.intake_twins(backend, lambda m: None, [SURVEY], out=out, holdout_questions=["Q2", "Q3"],
                                      simulation_id="sim_x", plain_people=4)
        sent = json.dumps(backend.body)
        self.assertNotIn("Feel less stressed", sent.split('"questions"')[0])       # no held-out answer in a profile
        self.assertNotIn("example.com", sent)
        for name in ("twins.json", "twins.md", "twins_split.json", "personas.json"):
            self.assertTrue(os.path.isfile(os.path.join(self.d, name)), name)
        with open(os.path.join(self.d, "twins_split.json"), encoding="utf-8") as f:
            split = json.load(f)
        self.assertEqual(split["held_out"], [Q2, Q3])
        self.assertEqual(len(split["respondents"]), 12)
        with open(out, encoding="utf-8") as f:
            spec = json.load(f)
        self.assertEqual(sum(1 for r in spec["real_profiles"] if r.get("twin")), 12)
        self.assertEqual(res["plain"]["people"], 4)
        self.assertEqual(res["aggregate"]["choice"]["n_answers"], 12)
        with self.assertRaises(ValueError):
            market_cli.intake_twins(None, lambda m: None, [SURVEY], out=out, holdout=0.3)

    def test_cli_flags(self):
        import subprocess
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "intake", "--files", SURVEY, "--twins",
                            "--holdout", "0.3", "--engine", "supplied"], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 1)
        self.assertIn("--engine supplied", p.stdout + p.stderr)


class Tools(unittest.TestCase):
    def setUp(self):
        self.mcp = load("mcp_server_tw", os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py"))
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs"))
        self.jobs = []
        p1 = mock.patch.object(self.mcp, "sh", lambda args, timeout=120: {"ok": True, "stdout": self.d + "\n", "stderr": ""})
        p2 = mock.patch.object(self.mcp, "job", lambda args, label: self.jobs.append(args) or {"job_id": "x", "result_path": "y"})
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def test_mcp_tool(self):
        self.assertIn("twins", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("twins", {"files": [SURVEY], "holdout_questions": ["Q3", "Q7"], "simulation_id": "sim_x", "plain_people": 10})
        args = self.jobs[-1]
        self.assertEqual(args[:3], ["cli", "intake", "--twins"])
        self.assertEqual(args[args.index("--holdout-questions") + 1], "Q3,Q7")
        out = args[args.index("--out") + 1]
        self.assertEqual(out, os.path.join(os.path.realpath(os.path.join(self.d, "mirofish_runs", "twins", "survey")), "personas.json"))
        self.assertEqual(args[args.index("--simulation") + 1], "sim_x")
        n = len(self.jobs)
        for bad in ({"files": [SURVEY]},                                          # no hold-out given
                    {"files": ["survey.csv"], "holdout": 0.3},
                    {"files": [FIX], "holdout": 0.3},
                    {"files": [SURVEY], "holdout": 0.3, "out": "/etc/personas.json"},
                    {"files": [SURVEY], "holdout": 0.3, "base": "rel.json"},
                    {"files": [], "holdout": 0.3}):
            self.assertIn("error", self.mcp.call("twins", bad), bad)
        self.assertEqual(len(self.jobs), n)

    def test_chat_tool(self):
        t = load("chat_tools_tw", os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py"))
        self.assertIn("twins", t.MCP_TOOLS)
        self.assertEqual(t.classify("twins", {"files": ["/a.csv"], "holdout": 0.3})["cost"], t.SPEND)
        self.assertEqual(t.estimate_calls("twins", {"max_people": 40, "simulation_id": "s", "plain_people": 10}, None),
                         {"twins": 40, "plain_personas": 10})
        self.assertIn("twins", t.LABELS)
        self.assertIn("twins", t.phase_tools("audience"))


if __name__ == "__main__":
    unittest.main()
