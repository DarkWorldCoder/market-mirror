"""Exporter / CLI tests that need no LLM key and no running backend.

Run:  python -m unittest discover -s backend/claude_cli/tests -v
  or: cd backend && uv run --no-sync python -m pytest claude_cli/tests -q
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "sample_run")
sys.path.insert(0, CLI_DIR)

import exporter  # noqa: E402
import mirofish  # noqa: E402


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class MarkdownTests(unittest.TestCase):
    def test_blocks(self):
        md = ("# Title\n\nPara with **bold**, *em*, `code` and [link](https://x.org).\n\n"
              "- a\n- b\n  - nested\n\n1. one\n2. two\n\n> quote\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n"
              "```python\nprint('<x>')\n```\n\n---\n")
        h = exporter.markdown_to_html(md)
        for frag in ["<h1>Title</h1>", "<strong>bold</strong>", "<em>em</em>", "<code>code</code>",
                     '<a href="https://x.org" rel="noopener">link</a>', "<ul><li>a</li><li>b<ul><li>nested</li></ul></li></ul>",
                     "<ol><li>one</li><li>two</li></ol>", "<blockquote><p>quote</p></blockquote>",
                     "<th>A</th>", "<td>2</td>", "print(&#x27;&lt;x&gt;&#x27;)", "<hr>"]:
            self.assertIn(frag, h)

    def test_escapes_html_and_unsafe_links(self):
        h = exporter.markdown_to_html("<script>alert(1)</script> [x](javascript:alert(1))")
        self.assertNotIn("<script>", h)
        self.assertNotIn("javascript:", h)

    def test_snake_case_not_italic(self):
        self.assertNotIn("<em>", exporter.markdown_to_html("CREATE_POST and LIKE_POST"))


class GraphCountsTests(unittest.TestCase):
    def test_shown_and_omitted_entity_counts_match_the_dashboard(self):
        nodes = [{"uuid": str(i), "name": f"Entity {i}"} for i in range(3)]
        for count, cap in ((3, 2), (2, 2), (1, 2), (0, 2)):
            with self.subTest(count=count, cap=cap):
                html, stats = exporter.render_graph({"nodes": nodes[:count]}, max_nodes=cap)
                shown = min(count, cap)
                self.assertEqual(stats["node_count"], count)
                self.assertEqual(stats["rendered_node_count"], shown)
                self.assertEqual(stats["omitted_node_count"], count - shown)
                self.assertEqual(html.count("<circle"), shown)
                if count > cap:
                    self.assertIn(f"Showing the {shown} most-connected of {count} entities.", html)
                else:
                    self.assertNotIn("most-connected of", html)


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.paths = exporter.export_run_dir(FIXTURE, os.path.join(cls.tmp, "dash.html"))
        with open(cls.paths["html"], encoding="utf-8") as f:
            cls.html = f.read()

    def test_survey_csv_keeps_string_ids_and_matches_numeric_ids(self):
        with tempfile.TemporaryDirectory() as run:
            for name, data in {
                "config": {"persona_index": [{"agent_id": "p12", "kind": "persona", "segment": "Retail"},
                                             {"agent_id": 0, "kind": "persona", "segment": "Local"}, {}]},
                "survey": {"responses": [{"agent_id": "p12", "answer": {"interest": 7}},
                                         {"agent_id": "0", "answer": {"interest": 5, "would_convert": "yes"}},
                                         {"answer": {"interest": 9}}, {"agent_id": None}]},
                "pitch": {"people": [{"agent_id": 0, "lead_score": 90}]},
                "actions": [{"agent_id": "0", "action_type": "CREATE_POST"},
                            {"agent_id": 0, "action_type": "CREATE_POST"}],
            }.items():
                with open(os.path.join(run, name + ".json"), "w", encoding="utf-8") as f:
                    json.dump(data, f)
            paths = exporter.export_run_dir(run)
            self.assertTrue(os.path.isfile(paths["html"]))
            with open(paths["download:survey_answers.csv"], encoding="utf-8", newline="") as f:
                self.assertEqual([(r["agent_id"], r["segment"]) for r in csv.DictReader(f)],
                                 [("p12", "Retail"), ("0", "Local")])
            with open(paths["download:leads.csv"], encoding="utf-8", newline="") as f:
                lead = next(r for r in csv.DictReader(f) if r["agent_id"] == "0")
            self.assertEqual((lead["would_convert"], lead["interest"], lead["lead_score"]), ("yes", "5", "80"))
            page = _read(paths["html"])
            self.assertIn('data-verdict="yes" data-lead="80"', page)
            self.assertIn("<dd>2 actions</dd>", page)

    def test_malformed_feed_session_keeps_dashboard_and_report_downloads(self):
        bundle = {"feed_test": {"sessions": [{}]}, "report": {"markdown_content": "Saved report"},
                  "survey": {"responses": [{"agent_id": "p12", "answer": {"interest": 7}}]},
                  "analyst_panel": {"consensus": {"verdict": "review"}}}
        page, markdown, _ = exporter.render_dashboard(bundle)
        self.assertEqual(markdown, "Saved report")
        self.assertIn('data-dl="report.md"', page)
        self.assertIn('data-dl="summary.json"', page)
        self.assertIn('data-dl="analyst_panel.json"', page)
        self.assertIn('data-dl="survey_answers.csv"', page)
        self.assertNotIn('data-dl="feed_test_sessions.csv"', page)

    def test_outputs_exist(self):
        for p in self.paths.values():
            self.assertTrue(os.path.getsize(p) > 0, p)
        summary = json.loads(_read(self.paths["summary_json"]))
        self.assertEqual(summary["simulation_id"], "sim_demo123")
        self.assertEqual(summary["graph"]["node_count"], 24)
        self.assertEqual(summary["graph"]["rendered_node_count"], 24)
        self.assertEqual(summary["graph"]["omitted_node_count"], 0)
        self.assertEqual(summary["agents"], 24)
        self.assertEqual(summary["rounds_with_actions"], 12)
        self.assertIn("CREATE_POST", summary["action_types"])
        self.assertTrue(_read(self.paths["report_md"]).startswith("# Predicted Reaction"))

    def test_page_contract(self):
        h = self.html
        self.assertRegex(h, r"<title>[^<]{3,}</title>")
        self.assertIn('name="viewport"', h)
        self.assertIn("prefers-color-scheme:dark", h)
        self.assertIn(':root[data-theme="dark"]', h)
        self.assertNotRegex(h, r"<script[^>]+src=")          # no external scripts
        self.assertNotRegex(h, r"<link[^>]+stylesheet")       # no external CSS
        self.assertLess(len(h.encode()), 2_000_000)
        self.assertNotIn("http://", h.split("<body>")[0].split("<meta")[0])   # nothing fetched from the network

    def test_theme_tokens_and_switcher(self):
        h = self.html
        head = h.split("</head>")[0]
        self.assertIn("localStorage.getItem('mm-theme')", head)                 # pre-paint theme script
        self.assertLess(head.index("mm-theme"), head.index("<style>"))
        style = head.split("<style>")[1].split("</style>")[0]
        self.assertEqual(style.count("--bg:#eeeeea"), 1)                       # light palette once ...
        self.assertEqual(style.count("--bg:#0d0d0c"), 2)                       # ... dark block under both selectors
        self.assertGreater(style.rindex(":root{"), style.index(".sf-feed"))     # tokens loaded last
        self.assertIn('<button type="button" class="theme-btn" data-theme-toggle', h)
        self.assertLess(h.index('class="livebar"'), h.index("data-theme-toggle"))      # the toggle sits in the top bar
        used = set(re.findall(r"var\((--[a-z0-9-]+)", h))
        defined = set(re.findall(r"(--[a-z0-9-]+):", style))
        self.assertEqual(used - defined, set())                                # no undefined custom properties
        self.assertIn("prefers-reduced-motion", style)
        self.assertIn(":focus-visible", style)

    def test_scrollspy_sortable_tables_and_filter_roots(self):
        h = self.html
        self.assertIn('<nav class="toc" data-scrollspy aria-label="Sections">', h)
        self.assertIn("data-scrollspy", h.split("<script>")[-1])              # UI_JS is on the page
        self.assertLess(h.index("window.MM="), h.index("window.MM.theme()"))  # ui script before the chart scripts
        self.assertIn('<table class="personas sortable">', h)
        self.assertIn('data-sort="num" aria-sort="none" scope="col"', h)
        self.assertIn('data-filter-root data-filter-noun="posts"', h)          # social feed uses the generic filter root
        self.assertIn('data-filter="segment"', h)
        self.assertIn("data-filter-count", h)
        self.assertEqual(h.count('class="callout insight"') + 1, h.count('role="note"'))
        self.assertIn("Exploratory simulation.", h)
        self.assertGreaterEqual(h.count('class="callout insight"'), 2)        # timeline + graph insights on the fixture
        self.assertIn('<div class="kpis auto">', h)                            # run-details tiles are kpi tiles
        self.assertNotIn('class="tile"', h)
        self.assertNotIn("hero-stats", h)

    def test_sections(self):
        for sid in ["overview", "graph", "timeline", "agents", "socialfeed", "report"]:   # fixture has a feed story
            self.assertIn(f'<section id="{sid}"', self.html)
        graph = self.html.split('<section id="graph">')[1].split("</section>")[0]
        self.assertEqual(graph.count("<circle"), 24)                       # graph nodes (icons elsewhere use circles too)
        self.assertEqual(len(re.findall(r"<line x1=", self.html)), len([
            e for e in json.loads(_read(os.path.join(FIXTURE, "graph.json")))["data"]["edges"]
            if e["source_node_uuid"] != e["target_node_uuid"]]))
        self.assertIn("Lena Park", self.html)                 # persona table
        self.assertIn("Top posts", self.html)
        self.assertIn("<h2>2. Key actors</h2>", self.html)    # rendered report
        for sid in ["agents", "timeline", "graph", "overview", "socialfeed", "report"]:
            self.assertRegex(self.html, rf'<section id="{sid}"><div class="section-head">')
        self.assertIn("var(--other)", self.html)              # >8 entity types fold into Other

    def test_evidence_plan_and_prediction_sections_escape_sources(self):
        bundle = exporter.load_run_dir(FIXTURE)
        bundle["research"] = {"summary": {"notes": ["Reddit blocked"]}, "quotes": [
            {"text": "Needs offline workouts", "url": "https://example.org/review?x=1&y=2",
             "date": "2026-10-01", "market": "IN", "quality": "public_review_unverified"}]}
        bundle["campaign_plan"] = {"goal": "trial", "budget": {"amount": 100, "currency": "USD"},
                                   "test_specs": [{"type": "search_content", "exposure_context": "search results",
                                                   "actual_outcome_metric": "qualified_visit_rate",
                                                   "next_real_world_test": "Randomized search test"}], "unknowns": []}
        bundle["predictions"] = {"note": "No real pairs", "predictions": [
            {"what": "CTR", "simulated": 2.1, "predicted": None, "basis": "uncalibrated prior",
             "status": "directional_exploratory"}]}
        bundle["study_summary"] = {"metric_labels": {"intent": "Purchase intent"},
                                   "scenarios": [{"name": "control", "metrics": {"intent": {"mean": 2.5}}},
                                                 {"name": "treatment", "metrics": {"intent": {"mean": 3.1, "ci95": 0.2}}}],
                                   "conclusion": {"best_scenario": "treatment", "stability_pct": 75}}
        html, _, _ = exporter.render_dashboard(bundle)
        for section in ("evidence", "campaign", "predictions", "scenarios"):
            self.assertIn(f'<section id="{section}"', html)
        self.assertIn("https://example.org/review?x=1&amp;y=2", html)
        self.assertIn("Directional only", html)
        self.assertIn('data-kind="scenario_ranges"', html)
        self.assertIn("Observed seed range", html)

    def test_run_health_distinguishes_interview_mode_from_incomplete_rounds(self):
        bundle = exporter.load_run_dir(FIXTURE)
        bundle["run_status"] = {"runner_status": "running", "reddit_completed": True,
                                "reddit_running": False, "current_round": 6, "total_rounds": 6,
                                "total_actions_count": 50}
        page, _, _ = exporter.render_dashboard(bundle)
        self.assertIn("Rounds complete; interviews available", page)
        self.assertIn("6/6 rounds; 50 recorded actions", page)

    def test_empty_bundle_renders(self):
        page, md, summary = exporter.render_dashboard({})
        self.assertIn("No graph data", page)
        self.assertIn("No report yet", page)
        self.assertNotIn('id="engine-report"', page)
        self.assertEqual(md, "")

    def test_fallback_timeline_from_actions(self):
        b = exporter.load_run_dir(FIXTURE)
        b.pop("timeline")
        rounds, values, series = exporter.build_timeline(b)
        self.assertEqual(len(rounds), 12)
        self.assertEqual(sum(sum(v) for v in values.values()), len(b["actions"]))

    def test_layout_in_bounds(self):
        pos = exporter.force_layout(30, [(i, (i + 1) % 30) for i in range(30)], [i % 3 for i in range(30)], 1000, 680)
        for x, y in pos:
            self.assertTrue(0 <= x <= 1000 and 0 <= y <= 680)

    def test_run_tiles_split_people_from_accounts(self):
        bundle = exporter.load_run_dir(FIXTURE)
        bundle["config"]["persona_index"] = [
            {"agent_id": 0, "kind": "persona", "name": "A"},
            {"agent_id": 1, "kind": "persona", "name": "B"},
            {"agent_id": 2, "kind": "community", "name": "Forum"},
            {"agent_id": 3, "kind": "brand", "name": "Brand"},
            {"agent_id": 4, "kind": "graph", "name": "Entity"},
        ]
        html_out, _, summary = exporter.render_dashboard(bundle)
        self.assertRegex(html_out, r'<div class="v">2</div><div class="k">Simulated people</div>')
        self.assertRegex(html_out, r'<div class="v">3</div><div class="k">Accounts</div>')
        self.assertEqual(summary["people"], 2)
        self.assertEqual(summary["accounts"], 3)

    def test_workspace_views_card_grid_and_provider_badges(self):
        h = self.html
        self.assertIn('class="ws-bar"', h)
        self.assertIn('data-ws-tab="buyers"', h)
        self.assertIn('data-ws-search', h)
        # Render with multi-provider personas, BDE, and pitch/feed-test decision data
        bundle = exporter.load_run_dir(FIXTURE)
        bundle["config"]["persona_index"] = [
            {"agent_id": 1, "kind": "persona", "name": "Asha Rai", "segment": "Nepal students", "country": "Nepal",
             "age": 20, "gender": "female", "occupation": "student", "model_provider": "gemini", "model_name": "gemini-2.5-flash",
             "provenance": {"profile": "real_intake: customer_excerpts"}, "life_stage": "student_dependent", "payday_status": "end_of_month_tight",
             "bde": {"background": {"believes": "free trials trap cards"}, "decision_procedure": {"style": "satisficer", "stoppers": ["card upfront"]},
                     "evaluation": {"monthly_discretionary": "NPR 1500", "dealbreakers": ["auto-renew"]}}}
        ]
        bundle["pitch"] = {"answered": 1, "pitch_score": 72, "verdict_before": {"yes": 40}, "verdict_after": {"yes": 60},
                           "people": [{"agent_id": 1, "name": "Asha Rai", "segment": "Nepal students",
                                       "country": "Nepal", "final_verdict": "maybe", "lead_score": 75,
                                       "turn1": {"reply": "Is a card required?"}}]}
        bundle["survey"] = {"goal": "try", "responses": [
            {"agent_id": 1, "name": "Asha Rai", "segment": "Nepal students", "country": "Nepal",
             "answer": {"would_convert": "yes", "purchase_intent": 4, "trust": 4, "ad_appeal": 4, "value_for_money": 4}}
        ]}
        html2, _, _ = exporter.render_dashboard(bundle)
        self.assertIn('data-ws-tab="overview"', html2)
        self.assertIn('class="funnel-wf"', html2)
        self.assertIn("Models and sources", html2)
        self.assertIn('data-view-tab="crm"', html2)
        self.assertIn('class="sortable crm-table"', html2)
        self.assertIn('class="bde-drawer"', html2)
        self.assertIn("prov-pill-real", html2)
        self.assertIn("mm-provider-badge", html2)



class CLITests(unittest.TestCase):
    def test_offline_export_via_cli(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "x.html")
            proc = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "export",
                                   "--run-dir", FIXTURE, "--out", out], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["html"], out)
            self.assertTrue(os.path.exists(os.path.join(d, "summary.json")))

    def test_unreachable_backend_is_clean_json_error(self):
        try:
            import requests  # noqa: F401
        except ImportError:
            self.skipTest("requests not installed")
        proc = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "--base-url",
                               "http://127.0.0.1:9", "health"], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(json.loads(proc.stdout)["success"])

    def test_parser_has_all_commands(self):
        p = mirofish.build_parser()
        (subparsers,) = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
        self.assertEqual(set(subparsers.choices), set(mirofish.COMMANDS))
        a = p.parse_args(["run", "--seed", "a.md", "--requirement", "q", "--max-rounds", "3", "--platform", "reddit"])
        self.assertEqual((a.max_rounds, a.platform), (3, "reddit"))
        self.assertEqual(mirofish.platform_flags("reddit"), {"enable_twitter": False, "enable_reddit": True})


if __name__ == "__main__":
    unittest.main()
