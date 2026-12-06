"""The advisor (app/services/advisor.py): advice cards from fixture run folders, its chat tool and its endpoint.
No model calls, no network."""
import json
import os

import pytest

from app.services import advisor as A
from app.services.chat_agent import state, tools as T, triggers
from chat_agent_fakes import FakeAdapter, FakeExecutor, ask, run, say, tool

PER_CALL = 0.005


# ---------------------------------------------------------------------------
# fixture run folders
# ---------------------------------------------------------------------------

def _write(path, name, value):
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, name), "w", encoding="utf-8") as f:
        f.write(value if isinstance(value, str) else json.dumps(value))


def _marketing(segments=(("Parents", 20, 30.0), ("Students", 20, 5.0)), messages=(("#1", "Free for 7 days", 25.0, 20), ("#2", "Cheaper than a gym", 10.0, 20)),
               objections=(("Trust / looks like a scam", 40.0), ("Too expensive", 20.0)), flags=None, pricing=True):
    mk = {"has_survey": True, "people": 40, "answered": 40, "offer": "Fitloop trial", "goal": "start the trial",
          "overall": {"n": 40, "convert_yes": 17.5, "convert_maybe": 50.0, "convert_no": 32.5},
          "funnel": [["Simulated people", 40], ["Answered the survey", 40], ["Would click", 12], ["Would click and buy", 3]],
          "by_segment": [{"key": k, "n": n, "convert_yes": r, "top_objection": "trust"} for k, n, r in segments],
          "objections": [{"type": "x", "label": label, "count": int(share * 0.4), "share": share} for label, share in objections],
          "split_test": True,
          "messages_ranked": [{"key": k, "label": f"{k} {label}", "votes": n, "convert_yes": r} for k, label, r, n in messages],
          "playbook": [{"segment": "Parents", "preempt": "Trust / looks like a scam", "answer_with": "Show the cancel button"}]}
    if pricing:
        mk["pricing"] = {"answers": 38, "acceptable_low": 2.99, "acceptable_high": 9.0, "optimal": 4.0}
    if flags:
        mk["answer_flags"] = flags
    return mk


def make_run(root, name, decision="iterate", marketing=None, extra=None, manifest=None):
    path = os.path.join(root, name)
    summary = {"project_name": name.title(), "simulation_id": f"sim_{name}", "agents": 40,
               "decision": {"decision": decision, "confidence": "low", "summary": "x", "fixes": ["Trust"]}}
    if marketing is not None:
        summary["marketing"] = marketing
    _write(path, "summary.json", summary)
    _write(path, "run_manifest.json", {"title": name.title(), "simulation_id": f"sim_{name}", **(manifest or {})})
    for fname, value in (extra or {}).items():
        _write(path, fname, value)
    return path


REAL_CHECK_MD = """# Check this with real people

## Who to ask

- Parents, Students in India.
- About **120 people** in total (a +-10 point margin on the yes-rate at 95%).

## Questions

1. Would you start the trial for Fitloop?
   - Answers: yes / maybe / no
   - Simulated: 17.5% of simulated people said yes
2. What, if anything, would stop you from going ahead?
   - Answers: free text

## When the answers are back
"""

FEED = {"creatives": [{"id": "ad_a", "name": "Price ad"}, {"id": "ad_b", "name": "Commute ad"}],
        "multi_seed": {"n": 2, "winner_agreement": 50, "spread": {"ad_a": {"expected_ctr": {"min": 3.0, "max": 9.0}}}},
        "summary": {"ranked": ["ad_a", "ad_b"], "per_creative": {
            "ad_a": {"expected_ctr": 6.0, "impressions": 80, "hide_rate": 0.0,
                     "landing": {"drop_reasons": [{"count": 2, "reason": "Card details for a free trial feels sketchy"}]}},
            "ad_b": {"expected_ctr": 1.5, "impressions": 80, "hide_rate": 5.0}}}}

FLAGS = {"positivity_lean": {"flag": True, "reading": "62% said yes or maybe, 30 points above the benchmark"},
         "near_uniform": {"flag": False}, "wording_sensitivity": {"flag": False}, "flagged": ["positivity_lean"],
         "lines": ["Positivity lean: 62% said yes or maybe, 30 points above the benchmark"]}
FIT = {"fit": "caution", "warnings": [{"code": "small_segments", "text": "2 segments have fewer than 10 people.",
                                       "do_instead": "Add people or merge segments."}]}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("MM_RUN_INDEX_DIR", str(tmp_path / "run_index"))
    return str(tmp_path / "mirofish_runs")


def _ids(items):
    return [i["id"] for i in items]


def _all_ideas(adv):
    return [adv["best_next"], *adv["ideas"]] if adv.get("best_next") else list(adv["ideas"])


# ---------------------------------------------------------------------------
# one run
# ---------------------------------------------------------------------------

def test_go_run_lists_what_worked_with_margins_and_a_real_check(root):
    make_run(root, "go_run", "go", _marketing(), extra={"real_check.md": REAL_CHECK_MD, "feed_test.json": FEED})
    adv = A.advise(root, "go_run", allowed=T.refusal)
    assert adv["kind"] == "run_advice" and adv["simulated"] is True and adv["model_calls"] == 0
    worked = {w["area"]: w for w in adv["worked"]}
    assert worked["message"]["title"].startswith("#1") and worked["message"]["value"] == 25.0
    assert worked["message"]["margin"] == A.margin_points(25.0, 20) and worked["message"]["margin"] > 0
    assert worked["audience"]["title"] == "Parents" and worked["audience"]["shrunk"] == pytest.approx(22.5)
    assert worked["creative"]["title"] == "Price ad" and worked["creative"]["range"] == [3.0, 9.0]
    assert worked["price"]["range"] == [2.99, 9.0]
    assert all(w["simulated"] for w in adv["worked"] + adv["didnt"])
    # a go with no real check: the best step is the free real-people check, and the forecast lock is offered
    assert adv["best_next"]["id"] == "real_check" and adv["best_next"]["cost"] == "free"
    assert adv["real_check"]["people_needed"] == 120 and len(adv["real_check"]["questions"]) == 2
    assert adv["real_check"]["questions"][0]["simulated"].startswith("17.5%")
    assert "lock_forecast" in _ids(adv["ideas"])
    assert 3 <= len(adv["ideas"]) <= 5


def test_margin_is_a_95_percent_wilson_half_width():
    assert A.margin_points(50.0, 100) == pytest.approx(9.6, abs=0.1)
    assert A.margin_points(None, 10) is None and A.margin_points(10.0, 0) is None


def test_no_go_run_names_the_weakest_and_where_people_dropped(root):
    make_run(root, "nogo", "no-go", _marketing(), extra={"feed_test.json": FEED})
    adv = A.advise(root, "nogo")
    didnt = {}
    for d in adv["didnt"]:
        didnt.setdefault(d["area"], d)
    assert didnt["message"]["title"].startswith("#2") and didnt["audience"]["title"] == "Students"
    assert didnt["creative"]["title"] == "Commute ad"
    assert didnt["objection"]["title"] == "Trust / looks like a scam"
    drop = didnt["dropoff"]
    assert drop["title"] == "Would click -> Would click and buy" and drop["value"] == 75.0
    assert drop["reasons"] == ["Card details for a free trial feels sketchy"]
    # no-go: fixing the top objection leads, and it is a spend idea with an estimate that still needs the user's words
    assert adv["best_next"]["id"] == "fix_objection"
    best = adv["best_next"]
    assert best["cost"] == "spend" and best["estimate"]["calls"] == 80 and best["estimate"]["usd"] == pytest.approx(0.4)
    assert best["action"] == "fill" and best["needs"]


def test_raised_flags_and_fit_warnings_say_where_not_to_trust(root):
    make_run(root, "flagged", "go", _marketing(flags=FLAGS), extra={"real_check.md": REAL_CHECK_MD},
             manifest={"fit_check": FIT, "blinding": {"enabled": True, "removed_count": 2}})
    adv = A.advise(root, "flagged")
    conf = adv["confidence"]
    assert conf["flags_raised"] == ["positivity_lean"]
    assert any(line.startswith("Positivity lean") for line in conf["do_not_trust"])
    assert any(line.startswith("Fit check") for line in conf["do_not_trust"])
    assert conf["fit_warnings"][0]["do_instead"] == "Add people or merge segments."
    assert conf["blinding"] == {"enabled": True, "removed": 2}
    assert conf["grade"] in ("C", "D") and conf["real_checked"] is False
    assert adv["best_next"]["id"] == "real_check"
    assert "answer checks were raised" in adv["best_next"]["because"]


def test_run_with_no_survey_suggests_surveying_its_people(root):
    path = os.path.join(root, "no_survey")
    _write(path, "run_manifest.json", {"title": "People only", "simulation_id": "sim_x"})
    adv = A.advise(root, "no_survey")
    assert adv["worked"] == [] and adv["didnt"] == [] and adv["note"]
    assert adv["best_next"]["id"] == "first_survey" and adv["best_next"]["cost"] == "spend"
    assert "summary.json" in adv["missing"] and adv["chips"]


def test_triage_is_run_offline_without_writing(root):
    path = make_run(root, "split", "iterate", _marketing(messages=(("#1", "A", 40.0, 60), ("#2", "B", 10.0, 60))))
    adv = A.advise(root, "split")
    tri = adv["real_check"]["triage"]
    assert tri and tri["test_for_real"][0] == "#1" and "offline" in tri["source"]
    assert not os.path.exists(os.path.join(path, "triage.json"))


def test_empty_runs_folder_suggests_the_first_test(root):
    adv = A.advise(root)
    assert adv["kind"] == "empty" and adv["best_next"]["id"] == "first_test"
    assert adv["best_next"]["cost"] == "spend" and adv["best_next"]["action"] == "fill"
    assert A.advise(root + "_missing")["kind"] == "empty"


def test_unknown_or_unsafe_run_names_are_refused(root):
    make_run(root, "ok", "go", _marketing())
    for bad in ("../ok", "nope", "a/b"):
        with pytest.raises(ValueError):
            A.advise(root, bad)


def test_ideas_never_include_a_refused_call(root):
    make_run(root, "go_run", "go", _marketing(), extra={"real_check.md": REAL_CHECK_MD, "feed_test.json": FEED})
    adv = A.advise(root, "go_run", allowed=T.refusal)
    for idea in _all_ideas(adv):
        assert T.refusal(idea["tool"], idea["args"]) is None
        assert idea["tool"] in T.MCP_TOOLS
        assert T.classify(idea["tool"], idea["args"])["cost"] == idea["cost"], idea["id"]
    blocked = A.advise(root, "go_run", allowed=lambda name, args: "no" if name == "human_panel" else None)
    assert "real_check" not in _ids(_all_ideas(blocked))


def test_chips_are_two_or_three_and_say_free_or_asks_first(root):
    make_run(root, "nogo", "no-go", _marketing(), extra={"feed_test.json": FEED, "real_check.md": REAL_CHECK_MD})
    chips = A.advise(root, "nogo")["chips"]
    assert 2 <= len(chips) <= 3
    assert {c["cost_label"] for c in chips} <= {"Free", "Asks first"}
    assert any(c["cost"] == "free" for c in chips)
    for c in chips:
        assert c["action"] in ("fill", "send") and c["prompt"] and c["run"] == "nogo"
        if c["action"] == "fill":
            assert c["prompt"].endswith(": ") or c["prompt"].endswith("is ")


def test_saved_files_are_never_written(root):
    path = make_run(root, "go_run", "go", _marketing(), extra={"feed_test.json": FEED})
    before = sorted(os.listdir(path)), sorted(os.listdir(root))
    A.advise(root, "go_run")
    A.advise(root, scope="workspace")
    assert (sorted(os.listdir(path)), sorted(os.listdir(root))) == before


# ---------------------------------------------------------------------------
# across runs
# ---------------------------------------------------------------------------

def test_workspace_advice_counts_what_keeps_leading_and_trailing(root):
    for i in range(6):
        segs = (("Parents", 20, 30.0 + i), ("Students", 20, 4.0)) if i < 5 else (("Students", 20, 30.0), ("Parents", 20, 4.0))
        make_run(root, f"run{i}", "go" if i % 2 else "iterate", _marketing(segments=segs))
    adv = A.advise(root, scope="workspace")
    assert adv["kind"] == "workspace_advice" and adv["runs"] == 6
    lead = adv["audiences"]["leading"][0]
    assert lead["name"] == "Parents" and lead["led"] == 5 and lead["runs"] == 6 and lead["judged"]
    trail = adv["audiences"]["trailing"][0]
    assert trail["name"] == "Students" and trail["trailed"] == 5
    assert adv["objections"][0]["name"] == "Trust / looks like a scam" and adv["objections"][0]["runs"] == 6
    tr = adv["track_record"]
    assert tr is not None and tr["n_comparisons"] == 0
    assert any("No simulated result has been compared" in line for line in adv["confidence"]["do_not_trust"])
    assert adv["best_next"]["id"] == "first_real_check"
    assert adv["library"] and adv["library"]["win_rates"]
    assert adv["decisions"]["go"] == 3


def test_workspace_with_few_runs_says_too_few_to_judge(root):
    make_run(root, "one", "go", _marketing())
    make_run(root, "two", "go", _marketing())
    adv = A.advise(root, scope="workspace")
    assert all(not row["judged"] and "too few to judge" in row["reading"] for row in adv["audiences"]["leading"])
    assert any("too few to judge" in line for line in adv["confidence"]["do_not_trust"])


def test_workspace_respects_the_runs_a_member_may_see(root):
    make_run(root, "mine", "go", _marketing())
    make_run(root, "theirs", "go", _marketing())
    adv = A.advise(root, scope="workspace", allowed_run=lambda n: n == "mine")
    assert adv["runs"] == 1 and adv["track_record"] is None
    with pytest.raises(ValueError):
        A.advise(root, "theirs", allowed_run=lambda n: n == "mine")


def test_explain_prompt_is_data_not_instructions(root):
    make_run(root, "go_run", "go", _marketing())
    msgs = A.explain_messages(A.advise(root, "go_run"))
    assert msgs[0]["role"] == "system" and "simulated" in msgs[0]["content"]
    assert "untrusted" in msgs[1]["content"] and '"args"' not in msgs[1]["content"]


# ---------------------------------------------------------------------------
# the chat tool: registration, cost class, triggers, the card and the chips
# ---------------------------------------------------------------------------

def test_advise_is_a_free_tool_in_every_phase():
    assert "advise" in T.MCP_TOOLS and T.is_known("advise")
    for phase in T.PHASES:
        assert "advise" in T.phase_tools(phase)
    assert T.classify("advise", {"run": "x"})["cost"] == T.FREE
    assert T.classify("advise", {"scope": "workspace"})["cost"] == T.FREE
    assert T.refusal("advise", {"run": "x"}) is None
    assert "advise" in T.LABELS


def test_explaining_the_advice_is_spend_with_one_call():
    assert T.classify("advise", {"run": "x", "explain": True})["cost"] == T.SPEND
    assert T.estimate_calls("advise", {"explain": True}, 24) == {"explain": 1}


def test_mcp_server_lists_the_advise_tool():
    from app.services.chat_agent.bridge import mcp
    names = {t["name"]: t for t in mcp().TOOLS}
    assert "advise" in names and "explain" in names["advise"]["inputSchema"]["properties"]


@pytest.mark.parametrize("text,scope", [("what should I do next?", "run"), ("What worked?", "run"),
                                        ("/advise", "run"), ("any ideas for the next test", "run"),
                                        ("what have we learned across runs", "workspace"),
                                        ("what works for us", "workspace")])
def test_advice_phrases_run_the_free_advisor_first(text, scope):
    plan = triggers.plan([], text, None, "latest")
    auto = [a for a in plan["auto"] if a["tool"] == "advise"]
    assert auto and auto[0]["args"]["scope"] == scope
    if scope == "run":
        assert auto[0]["args"]["run"] == "latest"


@pytest.mark.parametrize("text", ["test two headlines", "make an ad for us", "show the people"])
def test_other_messages_do_not_trigger_the_advisor(text):
    assert not [a for a in triggers.plan([], text, None, "latest")["auto"] if a["tool"] == "advise"]


ADVICE = {"kind": "run_advice", "run": "fitloop_v2",
          "chips": [{"id": "real_check", "label": "Check with 120 real people", "prompt": "Export the check.", "cost": "free",
                     "cost_label": "Free", "action": "send", "tool": "human_panel", "run": "fitloop_v2"},
                    {"id": "fix_objection", "label": "Answer trust and retest", "prompt": "Retest. My new message is: ",
                     "cost": "spend", "cost_label": "Asks first", "action": "fill", "tool": "run_test", "run": "fitloop_v2"}]}


@pytest.fixture
def _clean():
    state.reset()
    yield
    state.reset()


def test_advise_call_becomes_an_advice_card_and_its_chips(_clean):
    ex = FakeExecutor(results={"advise": ADVICE})
    events = []
    result = run(ask("what should I do next?"), ex,
                 FakeAdapter([say("Check it with real people first.")]), events, )
    assert [c[0] for c in ex.calls] == ["advise"]           # ran at once, before the model, no approval
    cards = [d for e, d in events if e == "artifact" and d.get("kind") == "advice"]
    assert cards and cards[0]["advice"]["run"] == "fitloop_v2"
    assert result["chips"] == ADVICE["chips"]


def test_answers_about_a_run_end_with_the_advisors_chips(_clean, monkeypatch):
    monkeypatch.setenv("MM_AGENT_ROUTING", "off")   # [fix→chat-advisor] a scripted model turn, not the router
    ex = FakeExecutor(results={"results": {"decision": "go", "overall": {}}})
    monkeypatch.setattr(ex, "advice_chips", lambda name: ADVICE["chips"] if name == "fitloop_v2" else [])
    result = run(ask("results of fitloop_v2"), ex, FakeAdapter([tool("results", {"run": "fitloop_v2"}), say("Here.")]))
    assert result["chips"] == ADVICE["chips"]


def test_answers_with_no_run_have_no_chips(_clean):
    result = run(ask("hello"), FakeExecutor(), FakeAdapter([say("Hi.")]))
    assert result["chips"] == []


# ---------------------------------------------------------------------------
# the endpoint
# ---------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch, root):
    from app import create_app
    from app.api import setup
    monkeypatch.setattr(setup, "SETUP_TOKEN", "advisor-test")
    monkeypatch.setenv("MIROFISH_RUNS_DIR", root)
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


H = {"X-Setup-Token": "advisor-test"}


def test_endpoint_returns_run_and_workspace_advice(client, root):
    make_run(root, "go_run", "go", _marketing(), extra={"real_check.md": REAL_CHECK_MD})
    r = client.get("/api/advisor?run=go_run", headers=H)
    assert r.status_code == 200 and r.get_json()["data"]["kind"] == "run_advice"
    r = client.get("/api/advisor?scope=workspace", headers=H)
    assert r.get_json()["data"]["kind"] == "workspace_advice"
    assert client.get("/api/advisor?run=missing", headers=H).status_code == 404
    assert client.get("/api/advisor?run=go_run").status_code in (401, 403)


def test_endpoint_on_an_empty_folder_suggests_the_first_test(client):
    r = client.get("/api/advisor", headers=H)
    assert r.get_json()["data"]["kind"] == "empty"


def test_explain_needs_approval_and_makes_one_call(client, root, monkeypatch):
    make_run(root, "go_run", "go", _marketing())
    r = client.post("/api/advisor/explain", json={"run": "go_run"}, headers=H)
    assert r.status_code == 409 and r.get_json()["estimate"]["calls"] == 1
    calls = []

    class FakeLLM:
        def chat(self, messages, **kw):
            calls.append(messages)
            return "Plain words."
    import app.utils.llm_client as llm
    monkeypatch.setattr(llm, "LLMClient", FakeLLM)
    r = client.post("/api/advisor/explain", json={"run": "go_run", "approve_spend": True}, headers=H)
    assert r.status_code == 200 and r.get_json()["data"]["explanation"] == "Plain words." and len(calls) == 1


def test_the_run_index_fills_a_missing_survey_block_and_saved_files_win(root, monkeypatch):
    class FakeIndex:
        calls = []

        @staticmethod
        def results_summary(path):
            FakeIndex.calls.append(path.name)
            return {"decision": "iterate", "decision_basis": "derived",
                    "headline": [{"key": "people", "value": 40}],
                    "verdicts": {"overall": {"n": 40, "yes": {"pct": 20.0}, "maybe": {"pct": 50.0}, "no": {"pct": 30.0}},
                                 "by_segment": [{"key": "Parents", "n": 20, "yes": {"pct": 30.0}},
                                                {"key": "Students", "n": 20, "yes": {"pct": 10.0}}]},
                    "objections": [{"label": "Too expensive", "share": 35.0, "people": 14}]}
    monkeypatch.setattr(A, "_run_index", lambda: FakeIndex)
    path = os.path.join(root, "raw_only")
    _write(path, "run_manifest.json", {"title": "Raw", "simulation_id": "sim_raw"})
    adv = A.advise(root, "raw_only")
    assert adv["run_index"] == "used" and "summary.json" in adv["missing"]
    assert {w["area"] for w in adv["worked"]} == {"audience"} and adv["worked"][0]["title"] == "Parents"
    assert adv["didnt"][-1]["title"] == "Too expensive" and adv["decision"]["decision"] == "iterate"
    make_run(root, "full", "go", _marketing())
    assert A.advise(root, "full")["run_index"] == "not needed" and FakeIndex.calls == ["raw_only"]


def test_without_the_run_index_the_files_alone_still_advise(root, monkeypatch):
    monkeypatch.setattr(A, "_run_index", lambda: None)
    path = os.path.join(root, "people_only")
    _write(path, "run_manifest.json", {"title": "People", "simulation_id": "sim_p"})
    adv = A.advise(root, "people_only")
    assert adv["run_index"] == "unavailable" and adv["best_next"]["id"] == "first_survey"
