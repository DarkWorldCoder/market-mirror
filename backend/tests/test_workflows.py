"""Approved first-run workflows, actual engines and deterministic model responses.

No live credentials or network calls. Each test stores its own projects/tasks.
"""
import copy
import io
import json
import re
from types import SimpleNamespace as NS

import pytest

from app import create_app
from app.config import Config
from app.models.task import TaskManager, TaskStatus
from app.services import workflows as w
from app.services import workflow_engine as engine
from app.utils.model_pool import MultiProviderPool, ProviderSlot


INPUTS = {"name": "Fitloop", "product": "A fifteen-minute home workout app.", "audience": "Busy parents",
          "country": "Nepal", "people": 4, "variants": [{"text": "Workouts that fit your day."},
                                                         {"text": "A fifteen-minute workout at home."}]}


class FakeModel:
    def __init__(self):
        self.calls = []
        self.broken = False
        self.chat = NS(completions=NS(create=self.create))

    def with_options(self, **kwargs):
        assert kwargs["max_retries"] == 0
        return self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        prompt = kwargs["messages"][1]["content"]
        if self.broken:
            payload = {"invalid": True}
        elif "Fixed demographics" in prompt:
            count = int(re.search(r"Write (\d+) distinct", prompt)[1])
            payload = {"people": [{"i": i + 1, "name": f"Fictional buyer {i+1}", "occ": "Teacher",
                                    "city": "Kathmandu", "att": "Cautious about recurring fees", "con": ["billing"],
                                    "why": "Clear terms", "bio": "Busy working parent"} for i in range(count)]}
        elif "Grade each answer" in prompt:
            payload = {"grades": [{"i": 0, "grade": "correct"}]}
        elif "first five seconds" in prompt:
            payload = {"what_is_it": "A home workout app", "would_continue": "yes", "read_until": "end",
                       "confusing": "Billing terms", "confusing_type": "price"}
        elif "Simulate how this decision" in prompt:
            payload = {"participants": [{"role": "finance", "stance": "no", "concern": "Billing terms"}],
                       "outcome": "wait", "blocker": "Need billing terms", "what_would_unblock": "Clear pricing"}
        elif "new product idea" in prompt:
            payload = {"p_buy": 0.4 if "fifteen-minute workout at home" in prompt else 0.2,
                       "first_impression": "Looks handy", "unclear": "", "objection": "Another subscription",
                       "instead": "YouTube workouts"}
        elif "has just published this statement" in prompt:
            payload = {"trust_after": 0.7 if "fifteen-minute workout at home" in prompt else 0.3,
                       "feeling": "Unsure", "would_do": "talk_about_it",
                       "riskiest_phrase": "fit your day" if "fit your day" in prompt else "invented words",
                       "missing": ""}
        elif "come across this job posting" in prompt:
            payload = {"p_apply": 0.5 if "fifteen-minute workout at home" in prompt else 0.1,
                       "first_impression": "Could work", "fit": "unsure",
                       "put_off": "fit your day" if "fit your day" in prompt else "rockstar ninja",
                       "missing": "The pay"}
        elif "appeal for donations" in prompt:
            payload = {"p_give": 0.3 if "fifteen-minute workout at home" in prompt else 0.1,
                       "feeling": "Touched", "moved_by": "One family's story", "doubt": "Where the money goes"}
        elif "List 8 emails" in prompt:
            payload = {"emails": [{"from": "A fictional sender", "subject": f"Inbox message {i}"} for i in range(8)]}
        else:
            payload = {"p_click": 0.65 if "fifteen-minute workout at home" in prompt else 0.35,
                       "stopped": True, "reaction": "I need to know the commitment.",
                       "objection": "What are the billing terms?", "objection_type": "price",
                       "action": "click", "reason": "The offer is clear", "what_would_make_you_click": "Clear billing"}
        return NS(choices=[NS(message=NS(content=json.dumps(payload)), finish_reason="stop")],
                  model="test-model", usage=NS(prompt_tokens=20, completion_tokens=10))


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = FakeModel()
    pool = MultiProviderPool([ProviderSlot("openai", "test-model", "https://example.invalid/v1", "test-secret", fake)])
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-secret")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "test-model")
    monkeypatch.setattr(Config, "get_model_pool", classmethod(lambda cls: pool))
    app = create_app()
    app.config.update(TESTING=True)
    monkeypatch.setattr(w, "start_worker", w.run)
    from app.api.setup import SETUP_TOKEN
    c = app.test_client()
    c.environ_base["HTTP_X_SETUP_TOKEN"] = SETUP_TOKEN
    return c, fake, pool


def data(response):
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def new(c, inputs=None):
    return data(c.post("/api/workflows", json={"inputs": inputs or INPUTS}))


def approve(c, record, phase, limit=None, retry=False):
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": phase}))
    return data(c.post(f"/api/workflows/{record['id']}/approve", json={"phase": phase, "digest": quote["digest"],
                     "call_limit": limit or quote["suggested_call_limit"], "approved": True, "retry": retry}))


def test_full_headline_journey_requires_two_approvals(client):
    c, fake, _ = client
    record = new(c)
    data(c.get("/api/workflows/meta"))
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}))
    assert not fake.calls and quote["cost_usd"] is None
    assert c.post(f"/api/workflows/{record['id']}/approve", json={"phase": "prepare"}).status_code == 400
    record = approve(c, record, "prepare")
    assert record["stages"]["prepare"]["status"] == "completed"
    assert len(record["people"]) == 4 and len(fake.calls) == 1
    assert "test" not in record["stages"]
    reloaded = data(c.get(f"/api/workflows/{record['id']}"))
    assert reloaded["people"] == record["people"] and len(fake.calls) == 1
    record = approve(c, record, "test")
    assert record["stages"]["test"]["status"] == "completed"
    assert len(fake.calls) == 9
    results = data(c.get(f"/api/workflows/{record['id']}/results"))
    assert results["complete"] and results["variants"][1]["mean"] == .65
    assert results["evidence_type"] == "simulation" and "real" in results["worksheet"]
    assert [r["person"] for r in record["exposures"].values()].count(0) == 2
    assert "test-secret" not in json.dumps(record)
    assert "test-secret" not in c.get(f"/api/workflows/{record['id']}/evidence").text
    assert approve(c, record, "test")["stages"]["test"]["task_id"] == record["stages"]["test"]["task_id"]
    assert len(fake.calls) == 9


def test_call_cap_and_retry_only_remaining_exposures(client):
    c, fake, _ = client
    record = approve(c, new(c), "prepare")
    record = approve(c, record, "test", limit=1)
    assert record["stages"]["test"]["status"] == "failed"
    assert record["stages"]["test"]["calls_used"] == 1
    assert len(record["exposures"]) == 1 and len(fake.calls) == 2
    original = copy.deepcopy(record["exposures"])
    record = approve(c, record, "test", limit=20, retry=True)
    assert len(fake.calls) == 9
    assert record["stages"]["test"]["status"] == "completed"
    for key, value in original.items():
        assert record["exposures"][key] == value


def test_failed_model_answers_are_not_zero_votes(client):
    c, fake, _ = client
    record = approve(c, new(c), "prepare")
    fake.broken = True
    record = approve(c, record, "test")
    result = w.result(record)
    assert record["stages"]["test"]["status"] == "failed"
    assert not result["complete"] and result["verdict"] == "No clear winner"
    assert all(g["mean"] is None and g["answered"] == 0 for g in result["variants"])
    fake.broken = False
    assert approve(c, record, "test", limit=100, retry=True)["stages"]["test"]["status"] == "completed"


def test_changed_inputs_and_provider_invalidate_approval(client):
    c, fake, pool = client
    record = new(c)
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}))
    changed = {**INPUTS, "country": "India"}
    data(c.put(f"/api/workflows/{record['id']}", json={"inputs": changed}))
    stale = {"phase": "prepare", "digest": quote["digest"], "call_limit": 30, "approved": True}
    assert c.post(f"/api/workflows/{record['id']}/approve", json=stale).status_code == 409
    assert not fake.calls
    record = approve(c, record, "prepare")
    assert c.put(f"/api/workflows/{record['id']}", json={"inputs": INPUTS}).status_code == 409
    revision = data(c.post("/api/workflows", json={"parent_id": record["id"], "inputs": INPUTS}))
    assert revision["revision"] == 2 and not revision["people"] and not revision["stages"]
    pool.slots[0].api_key = "another-account-secret"
    assert c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "test"}).status_code == 409


def test_interrupted_stage_never_silently_restarts(client, monkeypatch):
    c, fake, _ = client
    monkeypatch.setattr(w, "start_worker", lambda *args: None)
    record = approve(c, new(c), "prepare")
    task = record["stages"]["prepare"]["task_id"]
    TaskManager().fail_task(task, "server restarted")
    record = data(c.get(f"/api/workflows/{record['id']}"))
    assert record["stages"]["prepare"]["status"] == "interrupted"
    assert not fake.calls
    assert approve(c, record, "prepare")["stages"]["prepare"]["task_id"] == task


@pytest.mark.parametrize("change", [{"product": ""}, {"people": True}, {"people": 9999},
                                  {"recipe": "unknown"}, {"ad_budget": -1},
                                  {"variants": [{"text": "Real results, cancel any time"}, {"text": "Try it"}]}])
def test_invalid_or_unsupported_inputs_make_no_calls(client, change):
    c, fake, _ = client
    response = c.post("/api/workflows", json={"inputs": {**INPUTS, **change}})
    if response.status_code == 200:
        wid = response.get_json()["data"]["id"]
        assert c.post(f"/api/workflows/{wid}/estimate", json={"phase": "prepare"}).status_code == 400
    else:
        assert response.status_code == 400
    assert not fake.calls


def test_source_upload_worksheet_and_local_access(client):
    c, fake, _ = client
    text = data(c.post("/api/workflows/source", data={"file": (io.BytesIO(b"Actual billing terms"), "policies.md")}))
    assert text["text"] == "Actual billing terms" and not fake.calls
    assert c.post("/api/workflows/source", json={"url": "http://127.0.0.1:5001/"}).status_code == 400
    record = new(c)
    data(c.put(f"/api/workflows/{record['id']}/worksheet", json={"text": "My real experiment"}))
    assert data(c.get(f"/api/workflows/{record['id']}/results"))["worksheet"] == "My real experiment"
    assert c.get("/api/workflows", environ_overrides={"HTTP_X_SETUP_TOKEN": "wrong"}).status_code == 403
    assert c.get("/api/workflows", environ_overrides={"REMOTE_ADDR": "192.0.2.1"}).status_code == 403
    assert c.post("/api/workflows", json={"inputs": INPUTS}, headers={"Origin": "https://attacker.example"}).status_code == 403


def test_tie_is_inconclusive_and_evidence_is_escaped(client):
    c, _, _ = client
    record = new(c)
    record["exposures"] = {"a": {"variant": "v1", "person": 0, "score": .5}, "b": {"variant": "v2", "person": 0, "score": .5}}
    record["stages"] = {"test": {"status": "completed"}}
    assert w.result(record)["verdict"] == "No clear winner"
    record["inputs"]["product"] = "<script>alert(1)</script>"
    assert "<script>" not in w.evidence_html(record)


def test_local_metrics_only_collect_allowlisted_events(client):
    c, fake, _ = client
    record = new(c)
    data(c.post("/api/workflows/events", json={"name": "setup_connected"}))
    data(c.post("/api/workflows/events", json={"name": "active_seconds", "workflow_id": record["id"], "seconds": 12}))
    assert c.post("/api/workflows/events", json={"name": "product_text", "text": "secret"}).status_code == 400
    metrics = data(c.get("/api/workflows/metrics"))
    assert metrics["drafts"] == 1 and metrics["setup_connected"] == 1 and metrics["active_seconds"] == 12
    assert not fake.calls and "Fitloop" not in json.dumps(metrics)


def test_all_workflow_routes_are_documented(client):
    from app.api.registry import ENDPOINTS
    documented = {(e["method"], e["path"].replace("{wid}", "<wid>")) for e in ENDPOINTS}
    c, _, _ = client
    for rule in c.application.url_map.iter_rules():
        if rule.rule.startswith("/api/workflows"):
            for method in rule.methods - {"OPTIONS", "HEAD"}:
                assert (method, rule.rule) in documented


def test_concurrent_approval_reuses_one_task(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    c, fake, _ = client
    started = []
    monkeypatch.setattr(w, "start_worker", lambda *args: started.append(args))
    record = new(c)
    quote = w.estimate(record["id"], "prepare")
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: w.approve(record["id"], "prepare", quote["digest"], 20), [1, 2]))
    assert len(started) == 1 and not fake.calls
    assert results[0]["stages"]["prepare"]["task_id"] == results[1]["stages"]["prepare"]["task_id"]


def test_missing_provider_allows_drafts_but_no_approval(client, monkeypatch):
    c, fake, _ = client
    monkeypatch.setattr(Config, "LLM_API_KEY", "")
    monkeypatch.setattr(Config, "LLM_POOL", "")
    record = new(c)
    assert data(c.get("/api/workflows/meta"))["provider"]["configured"] is False
    quote = w.estimate(record["id"], "prepare")
    with pytest.raises(w.Conflict):
        w.approve(record["id"], "prepare", quote["digest"], 20)
    assert not fake.calls


@pytest.mark.parametrize("recipe", ["ads", "landing", "saas", "ecommerce", "email", "committee", "regional", "concept", "statement", "job", "appeal"])
def test_recipe_runs_existing_engines_without_live_models(client, recipe):
    c, _, _ = client
    record = new(c, {**INPUTS, "recipe": recipe, "facts": "Actual billing terms in this fictional test: 5 USD per month."})
    record = approve(c, record, "prepare")
    record = approve(c, record, "test")
    assert record["stages"]["test"]["status"] == "completed", record["stages"]["test"]
    assert len(record["exposures"]) == 8
    result = w.result(record)
    assert result["complete"] and all(v["mean"] is not None for v in result["variants"])


@pytest.mark.parametrize("recipe", ["landing", "email", "committee", "concept", "statement", "job", "appeal"])
def test_recipe_does_not_turn_invalid_answers_into_votes(client, recipe):
    c, fake, _ = client
    record = approve(c, new(c, {**INPUTS, "recipe": recipe}), "prepare")
    fake.broken = True
    record = approve(c, record, "test")
    assert record["stages"]["test"]["status"] == "failed"
    assert not record["exposures"]


def test_blank_worksheet_is_saved_without_replacing_it(client):
    c, _, _ = client
    record = new(c)
    data(c.put(f"/api/workflows/{record['id']}/worksheet", json={"text": ""}))
    assert data(c.get(f"/api/workflows/{record['id']}/results"))["worksheet"] == ""


def test_local_app_bootstraps_without_relaxing_public_or_production_validation(monkeypatch):
    import run
    monkeypatch.setattr(Config, "validate", classmethod(lambda cls: ["model missing"]))
    monkeypatch.setattr(Config, "production_errors", classmethod(lambda cls, host=None: ["production policy"]))
    assert run.startup_errors("127.0.0.1", False, local_app=True) == []
    assert run.startup_errors("0.0.0.0", False, local_app=True) == ["model missing"]
    assert run.startup_errors("127.0.0.1", True, local_app=True) == ["model missing", "production policy"]
    assert run.startup_errors("127.0.0.1", False) == ["model missing"]


def test_concept_and_statement_results_say_what_they_measure(client):
    c, _, _ = client
    concept = approve(c, approve(c, new(c, {**INPUTS, "recipe": "concept"}), "prepare"), "test")
    r = w.result(concept)
    assert r["metric_label"].startswith("Mean simulated chance of buying")
    assert r["variants"][1]["mean"] == 0.4 and r["variants"][0]["instead"] == ["YouTube workouts"]
    assert "purchase interest" in r["verdict"]
    statement = approve(c, approve(c, new(c, {**INPUTS, "recipe": "statement"}), "prepare"), "test")
    r = w.result(statement)
    assert r["metric_label"] == "Mean simulated trust after reading" and "kept more simulated trust" in r["verdict"]
    a, b = r["variants"]
    assert a["riskiest_phrases"] == [{"phrase": "fit your day", "people": 4}]
    assert b["riskiest_phrases"] == []                  # a phrase not in the statement is dropped, never invented
    assert a["would_do"] == {"talk_about_it": 4}


def test_job_and_appeal_results_say_what_they_measure(client):
    c, _, _ = client
    job = approve(c, approve(c, new(c, {**INPUTS, "recipe": "job"}), "prepare"), "test")
    r = w.result(job)
    assert r["metric_label"] == "Mean simulated chance of applying" and "simulated applications" in r["verdict"]
    a, b = r["variants"]
    assert a["fit"] == {"unsure": 4} and a["riskiest_phrases"] == [{"phrase": "fit your day", "people": 4}]
    assert b["riskiest_phrases"] == []                  # words not in the posting are dropped
    appeal = approve(c, approve(c, new(c, {**INPUTS, "recipe": "appeal"}), "prepare"), "test")
    r = w.result(appeal)
    assert r["metric_label"] == "Mean simulated chance of giving" and "to give" in r["verdict"]
    assert r["variants"][1]["mean"] == 0.3 and r["variants"][0]["moved_by"] == ["One family's story"]
    assert "Where the money goes" in r["variants"][0]["objections"]


def test_three_versions_run_and_pick_the_top_two_gap(client):
    """The chat form allows two to four ideas; every person sees each version and the lead is read off the top two."""
    c, fake, _ = client
    three = {**INPUTS, "variants": [*INPUTS["variants"], {"text": "Train at home before work."}]}
    record = new(c, three)
    assert [v["label"] for v in record["inputs"]["variants"]] == ["Version A", "Version B", "Version C"]
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}))
    prepare_price, test_price = w.call_usd("prepare", "test-model"), w.call_usd("test", "test-model")
    assert quote["later_calls"] == 4 * 3 and quote["usd_per_call"] == prepare_price and quote["later_usd_per_call"] == test_price
    assert quote["rough_usd"] == round(quote["estimated_calls"] * prepare_price, 2)
    assert quote["rough_usd_total"] == round(quote["estimated_calls"] * prepare_price + 12 * test_price, 2)
    assert not fake.calls
    record = approve(c, record, "prepare")
    assert data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "test"}))["remaining_items"] == 12
    record = approve(c, record, "test")
    assert record["stages"]["test"]["status"] == "completed" and len(record["exposures"]) == 12
    result = w.result(record)
    assert result["verdict"].startswith("Version B") and result["what_differed"].startswith("The top two versions")
    assert "Version C: Train at home before work." in result["worksheet"]


@pytest.mark.parametrize("variants", [[{"text": "Only one"}], [{"text": str(i)} for i in range(5)]])
def test_variant_count_is_two_to_four(client, variants):
    c, _, _ = client
    assert c.post("/api/workflows", json={"inputs": {**INPUTS, "variants": variants}}).status_code == 400


def test_duplicate_among_three_versions_is_refused_before_spend(client):
    c, fake, _ = client
    record = new(c, {**INPUTS, "variants": [*INPUTS["variants"], {"text": "Workouts that fit your day."}]})
    assert c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}).status_code == 400
    assert not fake.calls


def test_source_url_returns_title_and_description_without_model_calls(client, monkeypatch):
    c, fake, _ = client
    from app.services import cro_and_sparring
    monkeypatch.setattr(cro_and_sparring, "fetch_url_snapshot", lambda url: {
        "url": url, "title": "Fitloop | Run your first 5k", "meta_description": "A running app for beginners.",
        "h1": "Start running today", "text": "Fitloop helps beginners run."})
    page = data(c.post("/api/workflows/source", json={"url": "https://fitloop.app"}))
    assert page["title"] == "Fitloop | Run your first 5k" and page["description"] == "A running app for beginners."
    assert page["h1"] == "Start running today" and page["text"] == "Fitloop helps beginners run." and not fake.calls


def test_spend_limit_is_priced_for_the_model_and_caps_both_approvals(client, monkeypatch):
    """At $1 per million tokens a prepare call plans at $0.006 and a test call at $0.00225; the limit is in dollars."""
    c, fake, _ = client
    monkeypatch.setenv("MM_USD_PER_MTOK", "1,1")
    record = new(c, {**INPUTS, "max_spend_usd": 0.05})
    assert record["inputs"]["max_spend_usd"] == 0.05
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}))
    assert quote["usd_per_call"] == 0.006 and quote["later_usd_per_call"] == 0.00225 and quote["model"] == "test-model"
    assert quote["spend_cap_calls"] == 8 and quote["suggested_call_limit"] == 3 and quote["spend_enough"] is True
    assert quote["spend_needed_usd"] == round(0.006 + 8 * 0.00225, 2)
    record = approve(c, record, "prepare", limit=1000)
    assert record["stages"]["prepare"]["call_limit"] == 8 and record["stages"]["prepare"]["calls_used"] == 1
    # what prepare really spent (20 + 10 tokens) comes off before the comparison's share
    assert w.spent_usd(record) == 30 / 1e6
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "test"}))
    assert quote["spend_cap_calls"] == 22 and quote["suggested_call_limit"] == 22
    record = approve(c, record, "test", limit=1000)
    assert record["stages"]["test"]["call_limit"] == 22
    assert record["stages"]["test"]["status"] == "completed" and len(fake.calls) == 9


def test_a_dearer_model_gets_fewer_calls_for_the_same_limit(client, monkeypatch):
    c, _, _ = client
    record = new(c, {**INPUTS, "max_spend_usd": 1})
    monkeypatch.setenv("MM_USD_PER_MTOK", "1,5")        # Haiku list price
    haiku = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}))
    monkeypatch.setenv("MM_USD_PER_MTOK", "3,15")       # Sonnet list price: three times the dollars per call
    sonnet = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}))
    assert sonnet["usd_per_call"] == round(3 * haiku["usd_per_call"], 6)
    assert sonnet["spend_cap_calls"] == haiku["spend_cap_calls"] // 3


def test_a_limit_too_small_for_the_whole_comparison_is_refused_before_anything_runs(client, monkeypatch):
    c, fake, _ = client
    monkeypatch.setenv("MM_USD_PER_MTOK", "1,1")
    record = new(c, {**INPUTS, "people": 20, "max_spend_usd": 0.05})      # 4 prepare calls + 40 test calls: about $0.11
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "prepare"}))
    assert quote["spend_enough"] is False and quote["spend_needed_usd"] == 0.11
    response = c.post(f"/api/workflows/{record['id']}/approve", json={"phase": "prepare", "digest": quote["digest"],
                      "call_limit": 50, "approved": True})
    assert response.status_code == 409 and "preparing the people again" in response.get_json()["error"]
    assert not fake.calls and not data(c.get(f"/api/workflows/{record['id']}"))["stages"]


def test_the_run_stops_at_the_dollar_limit_and_a_used_up_limit_refuses_a_retry(client, monkeypatch):
    """Real calls cost more than planned: the server stops before the call that would cross the limit."""
    c, fake, _ = client
    monkeypatch.setenv("MM_USD_PER_MTOK", "1000,1000")                  # each fake call (30 tokens) costs $0.03
    monkeypatch.setattr(w, "TYPICAL_TOKENS", {"prepare": (1, 1), "test": (1, 1)})   # but plans at $0.002
    record = approve(c, new(c, {**INPUTS, "max_spend_usd": 0.05}), "prepare")
    record = approve(c, record, "test", limit=50)
    assert record["stages"]["test"]["status"] == "failed" and "$0.05 spend limit is reached" in record["stages"]["test"]["error"]
    assert len(fake.calls) == 2 and w.spent_usd(record) <= 0.05 + 0.03
    quote = data(c.post(f"/api/workflows/{record['id']}/estimate", json={"phase": "test"}))
    assert quote["spend_limit_reached"]
    response = c.post(f"/api/workflows/{record['id']}/approve", json={"phase": "test", "digest": quote["digest"],
                      "call_limit": 50, "approved": True, "retry": True})
    assert response.status_code == 409 and "used up" in response.get_json()["error"]
    assert len(fake.calls) == 2


@pytest.mark.parametrize("cap", [0.01, 51, "5", True])
def test_spend_limit_is_checked(client, cap):
    c, _, _ = client
    assert c.post("/api/workflows", json={"inputs": {**INPUTS, "max_spend_usd": cap}}).status_code == 400


class OneCall:
    def __init__(self, reply):
        self.calls, self.reply = [], reply

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_extract_makes_one_tool_free_call_with_the_chosen_model(client, monkeypatch):
    c, fake, _ = client
    from app.services import workspace_chat
    model = OneCall('Here you go: {"name": "Fitloop", "audience": "Beginner runners", "ideas": ["a", "b", "c", "d", "e"], '
                    '"people": 30, "action": "browse_page", "country": 7, "details": "  Price ₹299  "} done')
    chosen = []
    monkeypatch.setattr(workspace_chat, "_model", lambda model_id=None: chosen.append(model_id) or model)
    out = data(c.post("/api/workflows/extract", json={"text": "fitloop, for beginner runners", "model": "m_" + "a" * 24}))
    assert out == {"fields": {"name": "Fitloop", "audience": "Beginner runners", "details": "Price ₹299",
                              "ideas": ["a", "b", "c", "d"], "people": 30}, "model_calls": 1}
    assert chosen == ["m_" + "a" * 24] and len(model.calls) == 1 and not fake.calls
    messages, kwargs = model.calls[0]
    # plain chat(): no JSON-mode request that a provider could reject and send again, and no tools
    assert "response_format" not in kwargs and "tools" not in kwargs and [m["role"] for m in messages] == ["system", "user"]
    assert "browse_page" not in messages[0]["content"]
    assert w.first_json_object("no json here") == {} and w.first_json_object('x {"a": 1} {"b": 2}') == {"a": 1}


def test_extract_checks_input_and_passes_model_errors(client, monkeypatch):
    c, _, _ = client
    from app.services import workspace_chat
    from app.utils.spend_cap import SpendCapReached
    assert c.post("/api/workflows/extract", json={"text": " "}).status_code == 400
    assert c.post("/api/workflows/extract", json={"text": "x" * 2001}).status_code == 400
    assert c.post("/api/workflows/extract", json={"text": "hi", "model": "gpt-4"}).status_code == 400

    def refuse(model_id=None):
        raise workspace_chat.ChatError("Connect a model in Model settings, then send your message again.", 409)
    monkeypatch.setattr(workspace_chat, "_model", refuse)
    response = c.post("/api/workflows/extract", json={"text": "runners"})
    assert response.status_code == 409 and "Connect a model" in response.get_json()["error"]
    monkeypatch.setattr(workspace_chat, "_model", lambda model_id=None: OneCall(SpendCapReached("The $5 spend cap is reached.")))
    response = c.post("/api/workflows/extract", json={"text": "runners"})
    assert response.status_code == 409 and response.get_json() == {"success": False, "error": "The $5 spend cap is reached."}
    monkeypatch.setattr(workspace_chat, "_model", lambda model_id=None: OneCall(RuntimeError("401 key sk-secret rejected")))
    response = c.post("/api/workflows/extract", json={"text": "runners"})
    assert response.status_code == 502 and "sk-secret" not in response.get_data(as_text=True)
    assert response.get_json()["error"].startswith("The model did not answer")


def test_documents_are_read_only_as_far_as_the_form_keeps(client, tmp_path):
    import fitz
    from app.utils.file_parser import FileParser
    pdf = tmp_path / "long.pdf"
    doc = fitz.open()
    for n in range(80):
        doc.new_page().insert_text((72, 72), f"Page {n + 1} of the product brief.")
    doc.save(pdf)
    doc.close()
    text, cut = FileParser.extract_text_bounded(str(pdf), max_chars=24000, max_pages=60, timeout_s=10)
    assert cut and "Page 60 " in text and "Page 61 " not in text
    text, cut = FileParser.extract_text_bounded(str(pdf), max_chars=100, max_pages=60, timeout_s=10)
    assert cut and len(text) <= 100
    text, cut = FileParser.extract_text_bounded(str(pdf), max_chars=24000, max_pages=60, timeout_s=0)
    assert cut and text == ""
    short = tmp_path / "short.txt"
    short.write_text("Real billing terms")
    assert FileParser.extract_text_bounded(str(short)) == ("Real billing terms", False)
    c, fake, _ = client
    page = data(c.post("/api/workflows/source", data={"file": (io.BytesIO(pdf.read_bytes()), "long.pdf")}))
    assert page["truncated"] and "Page 61 " not in page["text"] and not fake.calls


def test_an_oversized_upload_is_refused_before_it_is_parsed(client):
    c, _, _ = client
    big = io.BytesIO(b"x" * (6 * 1024 * 1024))
    response = c.post("/api/workflows/source", data={"file": (big, "big.txt")})
    assert response.status_code == 413 and response.get_json() == {"success": False, "error": "The document must be smaller than 5 MB"}
