"""Run index endpoints and chat agent tools: auth, read-only answers, cost classes and the free intents."""
import pytest

from app import create_app
from app.api import setup as setup_api
from app.services import run_index as RI
from app.services.chat_agent import run_index_tools as RIT, tools as T
from app.services.chat_agent.bridge import Executor
from chat_agent_fakes import FakeAdapter, FakeExecutor, ask, run, say, tool
from run_index_fixtures import write_full, write_seed_only

H = {"X-Setup-Token": "tok"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    write_full(root / "fitloop_v2")
    write_seed_only(root / "fitloop_v1")
    monkeypatch.setenv("MIROFISH_RUNS_DIR", str(root))
    monkeypatch.setenv("MM_RUN_INDEX_DIR", str(tmp_path / "index"))
    monkeypatch.setenv("MM_RUN_INDEX_STALE_S", "0")
    RI.results._CACHE.clear()
    return root


@pytest.fixture
def client(root, monkeypatch):
    monkeypatch.setattr(setup_api, "SETUP_TOKEN", "tok")
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def test_results_need_the_token(client):
    assert client.get("/api/workspace/runs/fitloop_v2/results").status_code == 403


def test_results_endpoint(client):
    r = client.get("/api/workspace/runs/fitloop_v2/results", headers=H)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    data = r.get_json()["data"]
    assert data["verdicts"]["overall"]["n"] == 40 and data["charts"]
    seed = client.get("/api/workspace/runs/fitloop_v1/results", headers=H).get_json()["data"]
    assert seed["decision"] is None and seed["missing"]


@pytest.mark.parametrize("name", ["../etc", "nope", "fitloop_v2%2F..%2F", ".hidden"])
def test_unknown_or_unsafe_runs_404(client, name):
    assert client.get(f"/api/workspace/runs/{name}/results", headers=H).status_code == 404


def test_query_search_graph_and_answer_endpoints(client):
    q = client.post("/api/workspace/runs/fitloop_v2/query", headers=H,
                    json={"spec": {"source": "survey", "group_by": ["country", "verdict"], "metric": "share"}})
    assert q.status_code == 200 and q.get_json()["data"]["chart"]["type"] == "stacked_bar"
    bad = client.post("/api/workspace/runs/fitloop_v2/query", headers=H, json={"spec": {"source": "survey; DROP"}})
    assert bad.status_code == 400 and "source" in bad.get_json()["error"]
    s = client.post("/api/workspace/runs/fitloop_v2/search", headers=H, json={"text": "price"})
    assert s.status_code == 200 and s.get_json()["data"]["hits"]
    g = client.post("/api/workspace/runs/fitloop_v2/graph", headers=H, json={"pattern": "influencers", "verdict": "no"})
    assert g.status_code == 200 and g.get_json()["data"]["influencers"]
    assert client.post("/api/workspace/runs/fitloop_v2/graph", headers=H, json={"sql": "x"}).status_code == 400
    a = client.post("/api/workspace/runs/fitloop_v2/answer", headers=H, json={"text": "who said no and why"})
    assert a.get_json()["data"]["matched"] is True
    a = client.post("/api/workspace/runs/fitloop_v2/answer", headers=H, json={"text": "write me a poem"})
    assert a.get_json()["data"]["matched"] is False
    c = client.get("/api/workspace/runs-compare?a=fitloop_v2&b=fitloop_v1", headers=H)
    assert c.status_code == 200 and c.get_json()["data"]["a"]["answered"] == 40


def test_workspace_scope_hides_other_runs(client, monkeypatch):
    from app import auth
    monkeypatch.setattr(auth, "run_allowed", lambda name: name == "fitloop_v1")
    assert client.get("/api/workspace/runs/fitloop_v2/results", headers=H).status_code == 404
    assert client.get("/api/workspace/runs/fitloop_v1/results", headers=H).status_code == 200


# ---- chat agent tools -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", RIT.NAMES)
def test_run_index_tools_are_free_and_everywhere(name):
    assert T.classify(name, {"run": "x", "spec": {"source": "survey"}})["cost"] == T.FREE
    assert T.refusal(name, {"run": "x"}) is None
    for phase in T.PHASES:
        assert name in T.phase_tools(phase)
    assert name in T.APP_TOOLS and T.LABELS[name]


def test_executor_runs_the_tools(root):
    ex = Executor()
    out = ex.call("run_query", {"run": "fitloop_v2", "spec": {"source": "objections", "group_by": ["type"]}})
    assert out["rows"]
    with pytest.raises(ValueError):
        ex.call("run_query", {"run": "fitloop_v2", "spec": {"source": "x"}})
    with pytest.raises(ValueError):
        ex.call("run_results", {"run": "../secret"})
    assert ex.call("runs_compare", {"a": "fitloop_v2", "b": "fitloop_v1"})["a"]["answered"] == 40


class IndexExecutor(FakeExecutor):
    """The fake engine, with the real run index tools."""

    def call(self, name, args, **kw):
        if name in RIT.TOOLS:
            self.calls.append((name, dict(args), None))
            return Executor.call(self, name, args, **kw)
        return super().call(name, args, **kw)


@pytest.mark.parametrize("text,tool", [("Show the results", "run_results"), ("who said no and why", "run_query"),
                                       ("objections by country", "run_query"),
                                       ("what did parents say about price", "run_search"),
                                       ("who influenced the no-voters", "run_graph")])
def test_free_intents_answer_with_no_model_call(root, text, tool):
    ex, adapter, events = IndexExecutor(), FakeAdapter([]), []
    out = run(ask(text, run="fitloop_v2"), ex, adapter, events)
    assert adapter.offered == []                       # the model was never asked
    assert out["status"] == "complete" and out["message"] and out["steps_used"] == 0
    assert [c[0] for c in ex.calls] == [tool]
    kinds = [e for e, _ in events]
    assert "tool_result" in kinds and "artifact" in kinds
    art = next(d for e, d in events if e == "artifact")
    assert art["kind"] == "run_index" and art["run"] == "fitloop_v2"
    assert out["suggestions"]


def test_newest_run_is_used_when_none_is_selected(root):
    ex, adapter = IndexExecutor(), FakeAdapter([])
    out = run(ask("who said no and why"), ex, adapter)
    assert adapter.offered == [] and "said **no**" in out["message"]


def test_other_questions_still_go_to_the_model(root):
    ex, adapter = IndexExecutor(), FakeAdapter([say("Here is a plan.")])
    out = run(ask("Plan a pricing test for next week", run="fitloop_v2"), ex, adapter)
    assert adapter.offered and out["message"] == "Here is a plan."


@pytest.mark.parametrize("path,body", [("search", {"text": "price", "limit": "abc"}), ("graph", {"pattern": "influencers", "limit": "x"}),
                                       ("graph", {"depth": [2]}), ("graph", {"pattern": "objection_spread", "objection": ["price"]})])
def test_bad_numbers_are_400_not_500(client, path, body):
    r = client.post(f"/api/workspace/runs/fitloop_v2/{path}", headers=H, json=body)
    assert r.status_code == 400 and r.get_json()["error"]


def test_busy_and_failed_builds_map_to_503_and_422(client, monkeypatch):
    from app.services.run_index import store
    monkeypatch.setattr(RI, "results_summary", lambda *a, **k: (_ for _ in ()).throw(store.IndexBusy("still indexing")))
    r = client.get("/api/workspace/runs/fitloop_v2/results", headers=H)
    assert r.status_code == 503 and r.headers["Retry-After"] == "5"
    monkeypatch.setattr(RI, "results_summary", lambda *a, **k: (_ for _ in ()).throw(store.IndexBuildFailed("bad file")))
    r = client.get("/api/workspace/runs/fitloop_v2/results", headers=H)
    assert r.status_code == 422 and r.get_json()["code"] == "index_failed"


def test_related_runs_in_the_api_follow_the_workspace(client, monkeypatch):
    from app import auth
    local = client.get("/api/workspace/runs/fitloop_v1/results", headers=H).get_json()["data"]
    assert local["related_runs"][0]["name"] == "fitloop_v2"          # same title, has results
    monkeypatch.setattr(auth, "run_allowed", lambda name: name == "fitloop_v1")
    data = client.get("/api/workspace/runs/fitloop_v1/results", headers=H).get_json()["data"]
    assert "related_runs" not in data


def test_ordinary_questions_never_open_an_index(root, monkeypatch):
    opened = []
    monkeypatch.setattr(RI, "open_index", lambda *a, **k: opened.append(a) or (_ for _ in ()).throw(AssertionError("opened")))
    assert RIT.free_answer("Plan a pricing test for next week", "fitloop_v2") is None
    assert opened == []


def test_agent_turn_runs_in_the_callers_scope(client, monkeypatch):
    from app import auth
    wrapped = []
    real = auth.run_in_scope

    def spy(fn):
        wrapped.append(fn)
        return real(fn)
    monkeypatch.setattr(auth, "run_in_scope", spy)
    client.post("/api/workspace/agent/stream", headers=H, json={"session_id": "scope-check-01",
                                                                 "messages": [{"role": "user", "content": "who said no and why"}],
                                                                 "run": "fitloop_v2"})
    assert wrapped and getattr(wrapped[0], "__name__", "") == "work"


def test_model_can_call_the_tools_and_reads_a_slim_result(root):
    ex = IndexExecutor()
    adapter = FakeAdapter([tool("run_results", {"run": "fitloop_v2"}), say("Iterate.")])
    out = run(ask("Tell me in detail what went wrong with this launch", run="fitloop_v2"), ex, adapter)
    assert out["message"] == "Iterate." and "run_results" in adapter.offered[0]
    sent = next(m for m in adapter.messages if m.get("role") == "tool")
    assert '"charts"' not in sent["content"] and "verdicts" in sent["content"]
