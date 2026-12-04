"""panel_bridge.py: the run's real-check questions exported as a Qualtrics Advanced-format TXT and a generic CSV,
answers imported back (Qualtrics export with its extra header rows, choice numbers, previews, unfinished and duplicate
responses, contact details in free text) into the CSV calibrate reads; the CLI, the MCP tool and the chat class."""

import csv
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import panel_bridge as pb  # noqa: E402
import real_check  # noqa: E402

ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))
QUESTIONS = [
    {"column": "y", "question": "Would you start a free trial for Fitloop?", "answers": real_check.ANSWER_SCALE,
     "simulated": "41% of simulated people said yes"},
    {"column": "q_message", "question": 'Which of these makes you more likely to start a free trial? A: "Save time"  '
                                        'B: "Feel stronger"', "answers": "A / B / neither",
     "simulated": "simulated winner: A (55% picked it)"},
    {"column": "q_objection", "question": "What, if anything, would stop you from going ahead?",
     "answers": "free text", "simulated": "top simulated objection: price (30%)"}]


def make_run(root):
    run = os.path.join(root, "mirofish_runs", "fitloop")
    os.makedirs(run)
    with open(os.path.join(run, "real_check.md"), "w", encoding="utf-8") as f:
        f.write(real_check.render_markdown(QUESTIONS, {"segments": ["Busy parents", "Students"]}, 96, "a margin", 2))
    with open(os.path.join(run, "real_check.csv"), "w", encoding="utf-8") as f:
        f.write(real_check.answer_sheet(QUESTIONS))
    with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"marketing": {"by_segment": [{"key": "Busy parents"}, {"key": "Students"},
                                                {"key": "Unassigned"}]}}, f)
    return run


def qualtrics_answers(path):
    """A Qualtrics 'export data' CSV: column ids, question texts, ImportId JSON, then one row per response."""
    head = ["StartDate", "Status", "Finished", "ResponseId", "RecipientEmail", "segment", "country", "gender", "age",
            "y", "q_message", "q_objection"]
    text = ["Start Date", "Response Type", "Finished", "Response ID", "Recipient Email", "Which of these...",
            "Which country...", "What is your gender?", "How old are you?", "Would you...", "Which of these...",
            "What, if anything..."]
    imp = ['{"ImportId":"startDate"}', '{"ImportId":"status"}', '{"ImportId":"finished"}', '{"ImportId":"_recordId"}',
           '{"ImportId":"recipientEmail"}'] + ['{"ImportId":"QID%d"}' % i for i in range(1, 8)]
    rows = [
        ["2026-11-02", "IP Address", "1", "R_1", "ann@example.com", "Busy parents", "US", "Woman", "34", "Yes", "A",
         "Too pricey, call me on +1 415 555 0134 or ann@example.com"],
        ["2026-11-02", "IP Address", "True", "R_2", "", "Students", "GB", "Man", "21", "No", "2", "Not for me"],
        ["2026-11-02", "IP Address", "1", "R_3", "", "None of these", "US", "Prefer not to say", "45", "Maybe",
         "neither", ""],
        ["2026-11-02", "IP Address", "1", "R_4", "", "Students", "IN", "Robot", "old", "1", "C", "ok"],
        ["2026-11-02", "Survey Preview", "1", "R_5", "", "Students", "US", "Man", "30", "Yes", "A", ""],
        ["2026-11-02", "IP Address", "0", "R_6", "", "Students", "US", "Man", "30", "Yes", "A", ""],
        ["2026-11-02", "IP Address", "1", "R_1", "", "Students", "US", "Man", "30", "No", "A", ""],
        ["2026-11-02", "IP Address", "1", "R_7", "", "Students", "US", "Man", "30", "", "A", ""],
    ]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerows([head, text, imp, *rows])


def calibrate_y(v):
    """The value mapping calibrate --real applies to the y column (mirofish.cmd_calibrate)."""
    return {"yes": 1.0, "maybe": 0.5, "no": 0.0, "1": 1.0, "0": 0.0, "true": 1.0, "false": 0.0}.get(str(v).strip().lower())


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.run = make_run(self.d)

    def test_questions_read_back(self):
        spec = pb.load_questions(self.run)
        self.assertEqual([q["column"] for q in spec["questions"]], ["y", "q_message", "q_objection"])
        self.assertEqual(spec["questions"][0]["choices"], ["Yes", "Maybe", "No"])
        self.assertEqual(spec["questions"][1]["choices"], ["A", "B", "Neither"])
        self.assertIsNone(spec["questions"][2]["choices"])
        self.assertEqual(spec["segments"], ["Busy parents", "Students"])

    def test_qualtrics_export(self):
        res = pb.export(self.run, "qualtrics")
        with open(res["survey"], encoding="utf-8") as f:
            txt = f.read()
        self.assertTrue(txt.startswith("[[AdvancedFormat]]"))
        ids = re.findall(r"\[\[ID:([^\]]+)\]\]", txt)
        self.assertEqual(ids, ["segment", "country", "gender", "age", "y", "q_message", "q_objection"])
        self.assertIn("[[Question:MC:SingleAnswer:Vertical]]\n[[ID:y]]\nWould you start a free trial for Fitloop?\n"
                      "[[Choices]]\nYes\nMaybe\nNo", txt)
        self.assertIn("[[Question:TE:Essay]]\n[[ID:q_objection]]", txt)
        self.assertNotIn("simulated", txt.lower())                  # real people never see simulated answers
        self.assertTrue(os.path.isfile(os.path.join(self.run, "panel_export.json")))

    def test_csv_export(self):
        res = pb.export(self.run, "csv")
        with open(res["survey"], encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["id"] for r in rows][-3:], ["y", "q_message", "q_objection"])
        self.assertEqual(rows[-3]["choices"], "Yes|Maybe|No")
        self.assertEqual(rows[-3]["required"], "yes")
        with self.assertRaises(ValueError):
            pb.export(self.run, "surveymonkey")

    def test_import_round_trip(self):
        pb.export(self.run, "qualtrics")
        answers = os.path.join(self.d, "answers.csv")
        qualtrics_answers(answers)
        rep = pb.import_answers(self.run, answers)
        self.assertEqual(rep["evidence"], "real")
        self.assertEqual(rep["read_as"], "Qualtrics export")
        self.assertEqual(rep["rows_read"], 8)
        self.assertEqual(rep["kept"], 4)
        self.assertEqual(rep["dropped"], {"preview, test or spam response": 1, "not finished": 1,
                                          "duplicate respondent": 1, "no valid answer to the first question (y)": 1})
        self.assertEqual(rep["invalid_answers"], {"gender": 1, "age": 1, "q_message": 1})
        self.assertEqual(rep["contact_details_removed"], 1)
        with open(rep["real_answers"], encoding="utf-8") as f:
            out = list(csv.DictReader(f))
        self.assertEqual(list(out[0]), ["respondent", "segment", "country", "gender", "age", "y", "q_message",
                                        "q_objection"])
        self.assertEqual([r["y"] for r in out], ["yes", "no", "maybe", "yes"])
        self.assertEqual([calibrate_y(r["y"]) for r in out], [1.0, 0.0, 0.5, 1.0])
        self.assertEqual([r["q_message"] for r in out], ["a", "b", "neither", ""])    # choice number 2 -> B
        self.assertEqual([r["segment"] for r in out], ["Busy parents", "Students", "", "Students"])
        self.assertEqual([r["gender"] for r in out], ["female", "male", "", ""])
        self.assertEqual([r["age"] for r in out], ["34", "21", "45", ""])
        with open(os.path.join(self.run, "panel_import.json"), encoding="utf-8") as f:
            text = json.dumps(out) + f.read()
        for leak in ("ann@example.com", "555 0134", "R_1", "R_2"):
            self.assertNotIn(leak, text)
        self.assertIn("[phone removed]", out[0]["q_objection"])
        self.assertEqual(rep["calibrate_command"],
                         f"python backend/claude_cli/mirofish.py calibrate --run-dir {os.path.abspath(self.run)} "
                         f"--real {rep['real_answers']}")
        self.assertEqual(rep["real_yes_pct"], 50.0)

    def test_plain_csv_with_map_and_refusals(self):
        plain = os.path.join(self.d, "plain.csv")
        with open(plain, "w", encoding="utf-8") as f:
            f.write("id,Q1,segment\na,yes,Students\nb,no,Students\n")
        rep = pb.import_answers(self.run, plain, {"y": "Q1"})
        self.assertEqual((rep["kept"], rep["read_as"]), (2, "one row per person"))
        with self.assertRaises(ValueError):
            pb.import_answers(self.run, plain)                       # no y column without the map
        os.remove(os.path.join(self.run, "real_check.md"))
        with self.assertRaises(ValueError):
            pb.export(self.run)


class ReviewFixes(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.run = make_run(self.d)

    def write(self, text):
        path = os.path.join(self.d, "plain.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_synthetic_responses_are_not_real(self):
        path = self.write("id,Status,Finished,y\na,IP Address,1,yes\nb,256,1,yes\nc,Synthetic,1,yes\nd,0,1,no\n")
        rep = pb.import_answers(self.run, path)
        self.assertEqual(rep["kept"], 2)
        self.assertEqual(rep["dropped"], {"synthetic response (Qualtrics synthetic panel)": 2})
        self.assertEqual(rep["real_yes_pct"], 50.0)

    def test_an_unusable_row_does_not_reserve_the_id(self):
        rep = pb.import_answers(self.run, self.write("id,y\nA,\nA,yes\nA,no\n"))
        self.assertEqual(rep["kept"], 1)
        self.assertEqual(rep["dropped"], {"no valid answer to the first question (y)": 1, "duplicate respondent": 1})
        self.assertEqual(rep["real_yes_pct"], 100.0)

    def test_contact_details_are_scrubbed_before_shortening(self):
        country = "x" * 115 + " alice@example.com"
        rep = pb.import_answers(self.run, self.write(f"id,y,country\na,yes,{country}\n"))
        with open(rep["real_answers"], encoding="utf-8") as f:
            row = next(csv.DictReader(f))
        self.assertNotIn("alice", row["country"])
        self.assertLessEqual(len(row["country"]), 120)
        self.assertEqual(rep["contact_details_removed"], 1)

    def test_non_decimal_choice_code_is_an_invalid_answer(self):
        rep = pb.import_answers(self.run, self.write("id,y,gender\na,yes,\u00b2\nb,yes,2\n"))
        self.assertEqual(rep["kept"], 2)
        self.assertEqual(rep["invalid_answers"], {"gender": 1})
        self.assertEqual(pb._choice("2", ["A", "B"]), "B")

    def test_command_is_quoted(self):
        run = os.path.join(self.d, "My Runs", "fitloop")
        shutil.copytree(self.run, run)
        rep = pb.import_answers(run, self.write("id,Q1\na,yes\n"), {"y": "Q1"})
        import shlex
        args = shlex.split(rep["calibrate_command"])
        self.assertEqual(args[args.index("--run-dir") + 1], os.path.abspath(run))
        self.assertEqual(args[-2:], ["--real", rep["real_answers"]])
        self.assertIn(" ", rep["real_answers"])
        self.assertEqual(shlex.split(pb.calibrate_command("/a b", "/c d.csv", ["--map", "y=Q 1"]))[-1], "y=Q 1")

    def test_answers_and_report_change_together(self):
        first = pb.import_answers(self.run, self.write("id,y\na,yes\n"))
        with open(first["real_answers"], encoding="utf-8") as f:
            before = f.read()
        real_replace = os.replace

        def fail_on_report(src, dst):
            if dst.endswith("panel_import.json"):
                raise PermissionError("read-only")
            return real_replace(src, dst)
        with mock.patch.object(pb.os, "replace", side_effect=fail_on_report):
            with self.assertRaises(OSError):
                pb.import_answers(self.run, self.write("id,y\nb,no\nc,no\n"))
        with open(first["real_answers"], encoding="utf-8") as f:
            self.assertEqual(f.read(), before)                         # the old answers are back
        with open(os.path.join(self.run, "panel_import.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["kept"], 1)
        self.assertEqual([n for n in os.listdir(self.run) if n.endswith(".tmp")], [])


class CLI(unittest.TestCase):
    def test_cli_round_trip(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        run = make_run(d)

        def cli(*args):
            p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "panel", *args],
                               capture_output=True, text=True, timeout=120)
            return p.returncode, json.loads(p.stdout)
        code, out = cli("export", "--run-dir", run, "--format", "csv")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["survey"].endswith("panel_survey.csv"))
        answers = os.path.join(d, "answers.csv")
        qualtrics_answers(answers)
        code, out = cli("import", "--run-dir", run, "--answers", answers)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["kept"], 4)
        code, out = cli("import", "--run-dir", run)
        self.assertEqual(code, 1)
        code, out = cli("--run-dir", run)                           # the analyst panel still needs --simulation
        self.assertEqual(code, 1)
        self.assertIn("--simulation", out["error"])


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_panel", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.run = make_run(self.d)
        self.answers = os.path.join(self.d, "answers.csv")
        qualtrics_answers(self.answers)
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
        self.assertIn("human_panel", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("human_panel", {"action": "export", "run": "fitloop"})
        args = self.calls[-1]
        self.assertEqual(args[:3], ["cli", "panel", "export"])
        self.assertTrue(args[args.index("--out") + 1].endswith(os.path.join("fitloop", "panel_survey.txt")))
        self.mcp.call("human_panel", {"action": "import", "run": "fitloop", "answers": self.answers, "map": ["y=Q1"]})
        self.assertIn("--answers", self.calls[-1])
        n = len(self.calls)
        for bad in ({"action": "export", "run": "../x"}, {"action": "import", "run": "fitloop", "answers": "a.csv"},
                    {"action": "import", "run": "fitloop", "answers": self.d}, {"action": "send", "run": "fitloop"},
                    {"action": "export", "run": "fitloop", "format": "docx"}):
            self.assertIn("error", self.mcp.call("human_panel", bad))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_panel", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("human_panel", t.MCP_TOOLS)
        self.assertEqual(t.classify("human_panel", {"action": "export"})["cost"], t.FREE)
        self.assertEqual(t.classify("cli", {"args": ["panel", "import"]})["cost"], t.FREE)
        self.assertEqual(t.classify("cli", {"args": ["panel", "--simulation", "x"]})["cost"], t.SPEND)
        for name in t.all_tools():
            self.assertTrue(any(name in t.phase_tools(p) for p in t.PHASES), name)


if __name__ == "__main__":
    unittest.main()
