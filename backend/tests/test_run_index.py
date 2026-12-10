"""The run index: build, freshness, queries, safety, full-text search, the graph, results and the free intents."""
import importlib
import json
import sqlite3
import threading

import pytest

from app.services import run_index as RI
from app.services.run_index import QueryError
from app.services.run_index.intents import match
from run_index_fixtures import touch, write_full, write_no_survey, write_seed_only


@pytest.fixture(autouse=True)
def index_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MM_RUN_INDEX_DIR", str(tmp_path / "index"))
    monkeypatch.setenv("MM_RUN_INDEX_STALE_S", "0")
    RI.results._CACHE.clear()


@pytest.fixture
def full(tmp_path):
    return write_full(tmp_path / "runs" / "fitloop_full")


# ---- build and freshness ---------------------------------------------------------------------------------------

def test_full_run_builds_every_table(full):
    ix = RI.open_index(full)
    assert ix.built and ix.build_ms is not None
    counts = ix.meta()["counts"]
    assert counts["people"] == 40 and counts["survey"] == 40 and counts["posts"] == 2 and counts["comments"] == 12
    assert counts["feed_sessions"] == 40 and counts["pitch_turns"] == 80 and counts["focus_turns"] == 6
    with ix.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM memberships").fetchone()[0] == 20
        assert c.execute("SELECT COUNT(*) FROM objections WHERE source = 'landing'").fetchone()[0] > 0
        assert c.execute("SELECT COUNT(*) FROM landing_steps WHERE creative_id = 'ad_b'").fetchone()[0] == 4
        assert c.execute("SELECT COUNT(*) FROM rounds").fetchone()[0] == 4
        assert c.execute("SELECT COUNT(*) FROM texts_fts WHERE texts_fts MATCH 'expensive'").fetchone()[0] > 0
        assert c.execute("SELECT segment FROM survey WHERE agent_id = 1").fetchone()[0] == "India students"
        assert c.execute("SELECT community FROM survey WHERE agent_id = 1").fetchone()[0] == "Budget Fitness Group"
        assert c.execute("SELECT is_brand FROM posts WHERE post_id = 1").fetchone()[0] == 1
        types = {r[0] for r in c.execute("SELECT DISTINCT type FROM edges")}
    assert {"belongs_to", "posted", "replied_to", "liked", "raised", "mentions", "saw", "clicked", "said_no_to",
            "follows", "lives_in", "related"} <= types


def test_index_lives_outside_the_run_folder(full, tmp_path):
    before = sorted(p.name for p in full.iterdir())
    mtime = full.stat().st_mtime_ns
    ix = RI.open_index(full)
    assert ix.path.parent == tmp_path / "index" and ix.path.name.endswith(".run_index.sqlite")
    assert sorted(p.name for p in full.iterdir()) == before and full.stat().st_mtime_ns == mtime


def test_unchanged_run_is_not_rebuilt(full):
    first = RI.open_index(full)
    second = RI.open_index(full)
    assert first.built and not second.built
    assert second.meta()["fingerprint"] == first.meta()["fingerprint"]


def test_changed_file_rebuilds(full):
    RI.open_index(full)
    data = json.loads((full / "survey.json").read_text())
    data["responses"] = data["responses"][:10]
    touch(full / "survey.json", json.dumps(data))
    again = RI.open_index(full)
    assert again.built and again.meta()["counts"]["survey"] == 10


def test_stale_index_is_served_inside_the_window(full, monkeypatch):
    RI.open_index(full)
    touch(full / "timeline.json", "[]")
    assert not RI.open_index(full, max_stale_s=60).built
    monkeypatch.setenv("MM_RUN_INDEX_STALE_S", "60")           # every reader shares the default window
    stale = RI.open_index(full)
    assert stale.stale and not stale.built
    monkeypatch.setenv("MM_RUN_INDEX_STALE_S", "0")
    assert RI.open_index(full).built


def test_progress_log_is_not_in_the_fingerprint(full):
    from app.services.run_index import store
    before = store.fingerprint(full)
    touch(full / "progress.log", "[12:00] round 3 of 4")
    assert store.fingerprint(full) == before
    RI.open_index(full)
    assert not RI.open_index(full).built


def test_index_files_are_private_and_orphans_are_pruned(tmp_path):
    import os
    import shutil
    from app.services.run_index import store
    run = write_full(tmp_path / "runs" / "gone")
    ix = RI.open_index(run)
    assert oct(os.stat(ix.path).st_mode & 0o777) == "0o600"
    assert oct(os.stat(ix.path.parent).st_mode & 0o777) == "0o700"
    sidecar = ix.path.with_name(ix.path.name + ".json")
    assert sidecar.is_file() and oct(os.stat(sidecar).st_mode & 0o777) == "0o600"
    keep = write_full(tmp_path / "runs" / "kept", n=5)
    kept = RI.open_index(keep)
    shutil.rmtree(run)
    assert store.prune() == [str(run.resolve())]
    assert not ix.path.exists() and not sidecar.exists() and kept.path.exists()


def test_a_failed_build_is_remembered_until_the_files_change(full, monkeypatch):
    from app.services.run_index import build, store
    calls = []
    real = build.build_index

    def broken(run_dir, dest, fp):
        calls.append(fp)
        raise ValueError("a name is a list")
    monkeypatch.setattr(build, "build_index", broken)
    with pytest.raises(store.IndexBuildFailed):
        RI.open_index(full)
    with pytest.raises(store.IndexBuildFailed, match="a name is a list"):
        RI.open_index(full)
    assert len(calls) == 1                                  # not rebuilt on every request
    marker = json.loads(store.index_path(full).with_name(store.index_path(full).name + ".failed").read_text())
    assert marker["schema_version"] == store.SCHEMA_VERSION and marker["at"] > 0
    monkeypatch.setattr(build, "build_index", real)
    touch(full / "timeline.json", "[]")
    assert RI.open_index(full).built                        # changed files retry


@pytest.mark.parametrize("error", [MemoryError(), OSError(28, "No space left on device"),
                                   sqlite3.OperationalError("database is locked"), RuntimeError("flaky")])
def test_transient_build_errors_are_never_remembered(full, monkeypatch, error):
    from app.services.run_index import build, store
    calls = []
    real = build.build_index

    def broken(run_dir, dest, fp):
        calls.append(fp)
        raise error
    monkeypatch.setattr(build, "build_index", broken)
    with pytest.raises(store.IndexBusy):
        RI.open_index(full)
    assert not store.index_path(full).with_name(store.index_path(full).name + ".failed").exists()
    with pytest.raises(store.IndexBusy):
        RI.open_index(full)
    assert len(calls) == 2                                  # the next request tries again
    monkeypatch.setattr(build, "build_index", real)
    assert RI.open_index(full).built


def test_remembered_failure_expires_and_follows_the_schema(full, monkeypatch):
    from app.services.run_index import build, store

    def broken(run_dir, dest, fp):
        raise TypeError("bad row")
    monkeypatch.setattr(build, "build_index", broken)
    with pytest.raises(store.IndexBuildFailed):
        RI.open_index(full)
    path, fp = store.index_path(full), store.fingerprint(full)
    assert store._failed(path, fp)
    monkeypatch.setenv("MM_RUN_INDEX_FAILED_TTL_S", "0")    # past its TTL: tried again
    assert store._failed(path, fp) is None
    monkeypatch.setenv("MM_RUN_INDEX_FAILED_TTL_S", "3600")
    store._FAILED.clear()                                   # a restart: only the sidecar is left
    assert store._failed(path, fp)
    marker = path.with_name(path.name + ".failed")
    data = json.loads(marker.read_text())
    marker.write_text(json.dumps({**data, "schema_version": store.SCHEMA_VERSION - 1}))
    assert store._failed(path, fp) is None                  # an older schema's failure does not block this one


def test_builds_share_a_global_limit_and_superseded_builds_exit(tmp_path, monkeypatch):
    import threading
    from app.services.run_index import build, store
    runs = [write_full(tmp_path / "runs" / f"r{i}", n=6) for i in range(3)]
    gate, running, peak, parsed = threading.Event(), [0], [0], []
    lock = threading.Lock()
    real = build.build_index

    def slow(run_dir, dest, fp):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        gate.wait(10)
        parsed.append((run_dir.name, fp))
        try:
            return real(run_dir, dest, fp)
        finally:
            with lock:
                running[0] -= 1
    monkeypatch.setattr(build, "build_index", slow)
    for r in runs:
        with pytest.raises(store.IndexBusy):
            RI.open_index(r, timeout_s=0.05)
    # the third run's files change twice while it waits for its turn: only its newest fingerprint is built
    touch(runs[2] / "timeline.json", "[1]")
    with pytest.raises(store.IndexBusy):
        RI.open_index(runs[2], timeout_s=0.05)
    touch(runs[2] / "timeline.json", "[1, 2]")
    newest = store.fingerprint(runs[2])
    gate.set()
    ix = RI.open_index(runs[2], timeout_s=30)
    assert ix.meta()["fingerprint"] == newest
    for r in runs[:2]:
        RI.open_index(r, timeout_s=30)
    assert peak[0] == 1                                     # MM_RUN_INDEX_MAX_BUILDS defaults to one at a time
    assert [fp for name, fp in parsed if name == "r2"] == [newest]


def test_a_slow_build_answers_busy_then_finishes(full, monkeypatch):
    import threading
    from app.services.run_index import build, store
    gate = threading.Event()
    real = build.build_index

    def slow(run_dir, dest, fp):
        gate.wait(10)
        return real(run_dir, dest, fp)
    monkeypatch.setattr(build, "build_index", slow)
    with pytest.raises(store.IndexBusy):
        RI.open_index(full, timeout_s=0.2)
    gate.set()
    ix = RI.open_index(full, timeout_s=20)
    assert ix.meta()["counts"]["survey"] == 40


def test_malformed_values_never_reach_sqlite_as_objects(full):
    pitch = json.loads((full / "pitch.json").read_text())
    pitch["people"][0]["name"] = {"first": "Ann"}
    pitch["people"][1]["agent_id"] = [3]
    touch(full / "pitch.json", json.dumps(pitch))
    feed = json.loads((full / "feed_test.json").read_text())
    feed["sessions"][0]["name"] = ["x"]
    feed["sessions"][0]["segment"] = {"a": 1}
    touch(full / "feed_test.json", json.dumps(feed))
    focus = json.loads((full / "focus_group.json").read_text())
    focus["participants"][0]["id"] = {"p": 1}
    touch(full / "focus_group.json", json.dumps(focus))
    ix = RI.open_index(full)
    assert ix.meta()["counts"]["pitch_turns"] >= 78 and ix.meta()["counts"]["feed_sessions"] == 40


def test_oversized_files_are_skipped(full, monkeypatch):
    from app.services.run_index import build
    monkeypatch.setattr(build, "MAX_JSON", 1000)
    ix = RI.open_index(full)
    status = {r["file"]: r["status"] for r in ix.rows("SELECT file, status FROM sources")}
    assert status["survey.json"] == "too_large" and status["config.json"] == "too_large"


def test_concurrent_readers_and_one_build(full):
    errors, built = [], []

    def read():
        try:
            ix = RI.open_index(full)
            built.append(ix.built)
            with ix.conn() as c:
                assert c.execute("SELECT COUNT(*) FROM survey").fetchone()[0] == 40
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)
    threads = [threading.Thread(target=read) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and built.count(True) == 1


def test_published_index_is_read_only(full):
    ix = RI.open_index(full)
    with ix.conn() as c, pytest.raises(sqlite3.OperationalError):
        c.execute("DELETE FROM people")


def test_corrupt_file_is_recorded_and_the_rest_indexed(full):
    touch(full / "survey.json", "{not json")
    ix = RI.open_index(full)
    status = {r["file"]: r for r in ix.rows("SELECT * FROM sources")}
    assert status["survey.json"]["status"] == "corrupt"
    assert ix.meta()["counts"]["posts"] == 2 and ix.meta()["counts"].get("survey", 0) == 0
    res = RI.results_summary(full)
    assert any("survey.json" in m for m in res["missing"]) and res["problems"][0]["file"] == "survey.json"


def test_partial_survey_is_used_when_the_full_one_is_missing(tmp_path):
    run = write_full(tmp_path / "runs" / "partial", summary=False)
    (run / "survey.json").rename(run / "survey_partial.json")
    res = RI.results_summary(run)
    assert res["verdicts"]["overall"]["n"] == 40
    assert any("part-way" in m for m in res["missing"])


# ---- results ---------------------------------------------------------------------------------------------------

def test_results_keep_a_saved_decision(full):
    res = RI.results_summary(full)
    assert res["decision"]["decision"] == "iterate" and not res["decision_derived"]
    o = res["verdicts"]["overall"]
    assert o["n"] == 40 and round(o["yes"]["pct"] + o["maybe"]["pct"] + o["no"]["pct"]) == 100
    assert o["yes"]["low"] <= o["yes"]["pct"] <= o["yes"]["high"]
    assert {r["key"] for r in res["verdicts"]["by_segment"]} == {"Kenya parents", "India students"}
    assert res["objections"][0]["type"] in ("price", "trust") and res["objections"][0]["quotes"]
    assert res["minds_changed"]["pitch"]["warmer"] > 0
    assert res["social"]["chart"]["type"] == "line" and res["feed"]["funnel"]["type"] == "funnel"
    assert {c["id"] for c in res["charts"]} >= {"verdict", "verdict_segment", "objections", "social", "feed", "funnel"}
    files = {r["file"]: r["line"] for r in res["reports"]}
    assert "40 people answered" in files["survey.json"] and files["report.md"] == "Narrative report"


def test_run_without_market_report_derives_a_decision(tmp_path):
    run = write_full(tmp_path / "runs" / "no_report", summary=False, market_report=False)
    res = RI.results_summary(run)
    assert res["decision_derived"] and res["decision"]["decision"] in ("go", "iterate", "no-go")
    assert res["decision"]["signals"][0]["name"] == "Buyer survey"
    assert "decision_basis" in res


def test_too_few_answers_give_no_decision(tmp_path):
    run = write_full(tmp_path / "runs" / "tiny", n=8, summary=False, market_report=False)
    res = RI.results_summary(run)
    assert res["decision"] is None and any("at least 30" in m for m in res["missing"])


def test_seed_only_run_says_what_is_missing(tmp_path):
    write_full(tmp_path / "runs" / "full")
    run = write_seed_only(tmp_path / "runs" / "seed")
    res = RI.results_summary(run)
    assert res["decision"] is None and res["status"]["stage"] == "seed_only"
    assert "63 of 100" in res["missing"][0]
    assert res["research"]["quotes"] == 3 and res["charts"] == []
    assert any(h["key"] == "market_map" for h in res["headline"])
    assert res["related_runs"][0]["name"] == "full"


def test_run_without_survey(tmp_path):
    run = write_no_survey(tmp_path / "runs" / "social")
    res = RI.results_summary(run)
    assert res["decision"] is None and res["social"]["rounds"]
    assert "verdicts" not in res and res["status"]["stage"] == "social_only"


def test_compare_two_runs(tmp_path):
    a = write_full(tmp_path / "runs" / "a")
    b = write_full(tmp_path / "runs" / "b", n=20)
    out = RI.compare(a, b)
    assert out["a"]["answered"] == 40 and out["b"]["answered"] == 20
    assert out["gap"]["intervals_overlap"] in (True, False) and out["chart"]["type"] == "stacked_bar"


# ---- queries ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("spec", [
    {"source": "people", "group_by": ["segment"]},
    {"source": "people", "group_by": ["country", "gender"], "metric": "share"},
    {"source": "survey", "group_by": ["verdict"], "metric": "share"},
    {"source": "survey", "group_by": ["segment", "verdict"], "metric": "share", "top": 5},
    {"source": "survey", "group_by": ["country"], "metric": "mean", "field": "interest"},
    {"source": "survey", "group_by": ["community"], "metric": "rate", "field": "noticed"},
    {"source": "survey", "group_by": ["objection"], "filters": {"verdict": "no"}, "quotes": 2},
    {"source": "objections", "group_by": ["country", "type"], "metric": "share"},
    {"source": "objections", "group_by": ["source"], "filters": {"segment": {"contains": "parent"}}},
    {"source": "posts", "group_by": ["is_brand"], "metric": "sum", "field": "likes"},
    {"source": "comments", "group_by": ["round", "sentiment"]},
    {"source": "reactions", "group_by": ["kind"]},
    {"source": "feed", "group_by": ["creative_id"], "metric": "rate", "field": "clicked"},
    {"source": "landing", "group_by": ["step"], "metric": "sum", "field": "n"},
    {"source": "pitch", "group_by": ["turn", "verdict"], "metric": "share"},
    {"source": "focus_group", "group_by": ["kind"]},
    {"source": "rounds", "group_by": ["round"], "metric": "sum", "field": "comments"},
    {"source": "survey", "metric": "count", "filters": {"verdict": ["yes", "maybe"], "segment": {"not": "Kenya parents"}}},
])
def test_every_query_type(full, spec):
    out = RI.query(full, spec)
    assert out["total"] > 0 and out["rows"]
    if spec.get("group_by"):
        assert out["chart"]["series"] and out["chart"]["x"]
    if spec.get("quotes"):
        assert out["quotes"]


def test_share_rows_carry_wilson_intervals(full):
    out = RI.query(full, {"source": "survey", "group_by": ["verdict"], "metric": "share"})
    for r in out["rows"]:
        assert r["low"] <= r["value"] <= r["high"]
    assert [r["group"][0] for r in out["rows"]] == ["yes", "maybe", "no"]


@pytest.mark.parametrize("spec", [
    {"source": "people; DROP TABLE people"},
    {"source": "survey", "group_by": ["segment; DROP TABLE people"]},
    {"source": "survey", "group_by": ["verdict) UNION SELECT name FROM sqlite_master --"]},
    {"source": "survey", "filters": {"segment) OR 1=1 --": "x"}},
    {"source": "survey", "metric": "mean", "field": "interest); DELETE FROM survey; --"},
    {"source": "survey", "group_by": ["verdict"], "order": "desc; DROP TABLE survey"},
    {"source": "survey", "sql": "SELECT * FROM people"},
    {"source": "survey", "filters": {"segment": {"contains": "x", "raw": "1=1"}}},
    {"source": "survey", "filters": {"segment": ["x"] * 51}},
    {"source": "survey", "top": "1; DROP TABLE people"},
    "SELECT * FROM people",
])
def test_injection_through_the_spec_is_refused(full, spec):
    with pytest.raises(QueryError):
        RI.query(full, spec)


def test_hostile_values_are_only_data(full):
    for value in ("x' OR '1'='1", "'; DROP TABLE survey; --", "\" OR 1=1 --"):
        out = RI.query(full, {"source": "survey", "group_by": ["verdict"], "filters": {"segment": value}})
        assert out["total"] == 0
        out = RI.query(full, {"source": "survey", "group_by": ["verdict"], "filters": {"segment": {"contains": value}}})
        assert out["total"] == 0
    assert RI.query(full, {"source": "survey"})["total"] == 40


def test_search_text_cannot_inject_fts_syntax(full):
    for text in ('price" OR "', "NEAR(price card)", "* OR -", "price'); DROP TABLE texts; --", "^price AND NOT x"):
        try:
            out = RI.search(full, text)
        except QueryError:          # nothing searchable left after cleaning: refused, never passed to FTS5
            continue
        assert isinstance(out["hits"], list)
    assert RI.query(full, {"source": "survey"})["total"] == 40


# ---- full-text search ------------------------------------------------------------------------------------------

def test_search_finds_price_talk_by_segment(full):
    out = RI.search(full, "price", {"segment": {"contains": "parent"}})
    assert out["hits"] and all(h["segment"] == "Kenya parents" for h in out["hits"])
    assert "price" in out["topics"]


def test_search_uses_the_objection_type_too(full):
    out = RI.search(full, "cost")
    assert any(h["objection"] == "price" for h in out["hits"])


def test_search_needs_words(full):
    with pytest.raises(QueryError):
        RI.search(full, "   ")


# ---- graph -----------------------------------------------------------------------------------------------------

def test_influencers_of_the_no_voters(full):
    out = RI.graph(full, pattern="influencers", verdict="no")
    assert out["voters"] == 16 and out["influencers"]
    top = out["influencers"][0]
    assert top["id"] == "person:1" and top["reached"] >= 3 and out["chart"]["type"] == "bar"


def test_communities_that_spread_the_price_objection(full):
    out = RI.graph(full, pattern="objection_spread", objection="price")
    row = out["communities"][0]
    assert row["community"] == "Budget Fitness Group" and row["raised"] > 0 and row["low"] <= row["share"] <= row["high"]


def test_replies_under_the_brand_post_by_segment(full):
    out = RI.graph(full, pattern="brand_replies")
    assert out["brand_posts"] == 1 and out["replies"] == 6 and out["chart"]["type"] == "stacked_bar"


def test_neighbourhood_and_path(full):
    out = RI.graph(full, "segment:Kenya parents", "belongs_to", 1, direction="in")
    assert out["reached"] == 20 and out["by_type"] == {"person": 20}
    out = RI.graph(full, "objection:price", "any", 2, direction="in")
    assert out["by_type"].get("person") and out["by_type"].get("comment")
    p = RI.graph(full, "person:1", pattern="path", target="objection:price")
    assert p["found"] and p["hops"] == 1 and p["steps"][0]["edge"] == "raised"
    with pytest.raises(QueryError):
        RI.graph(full, "person:1", "drop_table", 2)


# ---- free intents ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,intent", [
    ("Show the results", "results"), ("show me the results", "results"), ("What are the results?", "results"),
    ("who said no and why", "who_said"), ("Who said maybe?", "who_said"), ("Why did people say no?", "who_said"),
    ("objections by country", "objections_by"), ("Show objections by segment", "objections_by"),
    ("verdict by segment", "verdicts_by"), ("Answers by country", "verdicts_by"),
    ("sentiment over rounds", "sentiment_rounds"), ("what were the top objections", "objections"),
    ("what did parents say about price", "said_about"), ("What did people say about the trial?", "said_about"),
    ("who influenced the no-voters", "influencers"),
    ("which communities spread the objection about price", "objection_spread"),
    ("replies under the brand's post by segment", "brand_replies"),
])
def test_free_intents_match(text, intent):
    found = match(text, segments=["Kenya parents", "India students"], countries=["Kenya", "India"])
    assert found and found["intent"] == intent


@pytest.mark.parametrize("text", ["Run a new test on pricing", "Why is trust low and what should we change in the ad?",
                                  "what did the aliens say about price", "objections by round", "hello",
                                  "compare the last two runs"])
def test_ordinary_questions_go_to_the_model(text):
    assert match(text, segments=["Kenya parents"], countries=["Kenya"]) is None


def test_answers_need_no_model(full):
    for text in ("show the results", "who said no and why", "objections by country", "what did parents say about price",
                 "who influenced the no-voters", "which communities spread the objection about price"):
        out = RI.answer(full, text)
        assert out and out["message"], text
    msg = RI.answer(full, "who said no and why")["message"]
    assert "16 people" in msg and "said **no**" in msg
    assert "Kenya" in RI.answer(full, "objections by country")["message"]


def test_keyword_contrast_survives_one_word_groups():
    from app.services.run_index import textutil as tu
    assert tu.contrast(["expensive"] * 5, ["expensive"] * 5) == []
    words = tu.contrast(["short workouts at home"] * 20 + ["cheap"], ["too expensive card"] * 20)
    assert words and all(w for w, _, _ in words)


def test_tiny_survey_summary_does_not_fail(tmp_path):
    run = write_full(tmp_path / "runs" / "same", n=3, summary=False, market_report=False)
    assert RI.results_summary(run)["verdicts"]["overall"]["n"] == 3


# ---- review fixes ----------------------------------------------------------------------------------------------

def test_related_runs_respect_the_callers_workspace_and_are_not_cached_across_callers(tmp_path):
    write_full(tmp_path / "runs" / "full")
    seed = write_seed_only(tmp_path / "runs" / "seed")
    assert RI.results_summary(seed)["related_runs"][0]["name"] == "full"           # local: every run
    hidden = RI.results_summary(seed, allowed=lambda name: name == "seed")         # another workspace's run is hidden
    assert "related_runs" not in hidden
    assert RI.results_summary(seed)["related_runs"][0]["name"] == "full"


def test_segment_and_country_shares_are_shrunk_with_a_close_call_note(full):
    res = RI.results_summary(full)
    rows = res["verdicts"]["by_segment"]
    overall = res["verdicts"]["overall"]["yes"]["pct"]
    for r in rows:
        assert r["yes_shrunk"] == pytest.approx(overall + 0.4 * (r["yes"]["pct"] - overall), abs=0.11)
    assert {"segment", "country"} <= set(res["shrink"])
    assert res["shrink"]["segment"]["factor"] == 0.4 and "close_call" in res["shrink"]["segment"]
    msg = RI.answer(full, "verdict by segment")["message"]
    assert "once simulated gaps are shrunk" in msg and "maybe" in msg and msg.count("–") >= 6


def test_every_composed_share_carries_a_margin(full):
    for text in ("who said no and why", "what were the top objections", "objections by country", "show the results"):
        msg = RI.answer(full, text)["message"]
        shares = [line for line in msg.splitlines() if "%" in line]
        assert shares and all("–" in line for line in shares), (text, msg)


def test_objection_share_is_the_surveys_own(full):
    res = RI.results_summary(full)
    n = res["verdicts"]["overall"]["n"]
    ix = RI.open_index(full)
    for o in res["objections"]:
        survey = ix.one("SELECT COUNT(DISTINCT agent_id) AS k FROM objections WHERE source = 'survey' AND type = ?", (o["type"],))["k"]
        assert o["survey"] == survey and o["share"] == round(100 * survey / n, 1)
    price = next(o for o in res["objections"] if o["type"] == "price")
    assert price["pitch"] == 40 and price["landing"] > 0 and price["share"] < 100   # counted apart, never in the share


def test_influencers_rank_is_exact_with_no_walk_cap(full, monkeypatch):
    G = importlib.import_module("app.services.run_index.graph")
    before = RI.graph(full, pattern="influencers", verdict="no")
    monkeypatch.setattr(G, "WALK_CAP", 3)
    after = RI.graph(full, pattern="influencers", verdict="no")
    assert after["influencers"] == before["influencers"]
    wide = RI.graph(full, "segment:Kenya parents", "any", 3, direction="both")
    assert wide["capped"] and "lower bound" in wide["note"]


def test_semantic_search_never_downloads_the_model(full, monkeypatch, tmp_path):
    Q = importlib.import_module("app.services.run_index.query")
    from app.utils import embeddings

    class NotDownloaded:
        model_name = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
        cache_dir = str(tmp_path / "empty_cache")
        _model = None
        _failed = False

        def embed(self, *a, **k):  # pragma: no cover - must not be called
            raise AssertionError("embed would download the model")
    monkeypatch.setattr(embeddings, "get_default_embedder", lambda: NotDownloaded())
    out = RI.search(full, "price", semantic=True)
    assert out["hits"] and "not on this computer" in out["method"]
    model = tmp_path / "empty_cache" / "models--qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx"
    (model / "blobs").mkdir(parents=True)
    assert not Q.model_on_disk(NotDownloaded())             # the folder alone is not a model
    (model / "blobs" / "abc123.incomplete").write_bytes(b"x" * 10)
    (model / "snapshots" / "rev").mkdir(parents=True)
    (model / "snapshots" / "rev" / "model_optimized.onnx").write_bytes(b"onnx")
    assert not Q.model_on_disk(NotDownloaded())             # a half-finished download would resume on the request
    (model / "blobs" / "abc123.incomplete").unlink()
    assert Q.model_on_disk(NotDownloaded())
    (model / "snapshots" / "rev" / "model_optimized.onnx").write_bytes(b"")
    assert not Q.model_on_disk(NotDownloaded())             # an empty .onnx is not a model either


@pytest.mark.parametrize("kwargs", [{"limit": "abc"}, {"limit": [1]}, {"depth": "deep"}, {"objection": ["price"]}])
def test_bad_numbers_and_lists_are_query_errors(full, kwargs):
    pattern = "objection_spread" if "objection" in kwargs else "influencers" if "limit" in kwargs else "neighbourhood"
    with pytest.raises(QueryError):
        RI.graph(full, "segment:Kenya parents", pattern=pattern, **kwargs)
    if "limit" in kwargs:
        with pytest.raises(QueryError):
            RI.search(full, "price", limit=kwargs["limit"])


def test_second_group_field_is_capped():
    from app.services.run_index.query import SECOND_TOP, _ordered
    rows = [{"group": ["A", f"city{i}"], "n": 100 - i} for i in range(25)]
    out = _ordered(rows, {"group_by": ["segment", "city"], "top": 12, "metric": "count", "order": "desc"})
    assert len({r["group"][1] for r in out}) == SECOND_TOP and out[0]["group"][1] == "city0"


def test_path_cycle_check_uses_whole_ids(full):
    # person:1 and person:10 share a prefix; the walk must still reach person:10 through a shared segment
    p = RI.graph(full, "person:1", pattern="path", target="person:10", depth=3)
    assert p["found"] and p["steps"][-1]["to"] == "person:10"


# ---- second review ---------------------------------------------------------------------------------------------

def test_answers_that_depend_on_a_skipped_file_say_so(full, monkeypatch):
    from app.services.run_index import build
    real_read = build.Builder.read

    def read(self, name):                                               # actions.json is over the size cap
        if name == "actions.json":
            self.mark(name, "too_large", note="90 MB, over the index limit")
            return None
        return real_read(self, name)
    monkeypatch.setattr(build.Builder, "read", read)
    ix = RI.open_index(full)
    assert [f["file"] for f in ix.meta()["incomplete"]] == ["actions.json"]
    infl = RI.graph(full, pattern="influencers", verdict="no")
    assert infl["incomplete"] == ["actions.json"] and "actions.json" in infl["incomplete_note"]
    msg = RI.answer(full, "who influenced the no-voters")["message"]
    assert "actions.json" in msg and "Nobody" not in msg
    assert "incomplete" not in RI.query(full, {"source": "survey", "group_by": ["verdict"]})     # survey does not use it
    assert RI.query(full, {"source": "reactions", "group_by": ["kind"]})["incomplete"] == ["actions.json"]
    assert RI.results_summary(full)["incomplete"] == ["actions.json"]


def test_shrink_covers_every_group_with_the_runs_own_factor(full):
    data = json.loads((full / "survey.json").read_text())
    data["shrink"] = {"segment_factor": 0.25, "segment_basis": "our own backtest"}
    touch(full / "survey.json", json.dumps(data))
    out = RI.query(full, {"source": "survey", "group_by": ["segment", "verdict"], "metric": "share", "top": 1})
    sh = out["shrink"]
    assert sh["factor"] == 0.25 and sh["basis"] == "our own backtest"
    assert set(sh["groups"]) == {"Kenya parents", "India students"}            # all groups, though top=1 shows one
    assert sh["overall_yes"] == round(100 * 8 / 40, 1)                         # anchored on every answer
    for g in sh["groups"].values():
        assert g["yes_shrunk"] == pytest.approx(sh["overall_yes"] + 0.25 * (g["yes"] - sh["overall_yes"]), abs=0.11)
        assert set(g) == {"n", "yes", "yes_shrunk"}             # a point estimate, no made-up interval
    msg = RI.answer(full, "verdict by segment")["message"]
    assert "as simulated" in msg and "shrunk by 0.25" in msg
    res = RI.results_summary(full)
    assert res["shrink"]["segment"]["factor"] == 0.25
    assert all(r["yes_shrunk"] is not None and "yes_shrunk_low" not in r for r in res["verdicts"]["by_segment"])
    assert "rough point estimate" in msg and "shrunk by 0.25 (" in msg


def test_prune_removes_legacy_indexes_with_no_sidecar(tmp_path):
    from app.services.run_index import store
    root = tmp_path / "runs"
    live = write_full(root / "live", n=5)
    ix = RI.open_index(live)
    legacy = store.index_dir() / "deleted_run-0123456789ab.run_index.sqlite"
    legacy.write_bytes(b"old")
    ix.path.with_name(ix.path.name + ".json").unlink()                # a live run's legacy index has no sidecar either
    assert store.prune() == []                                         # without the runs folder nothing is guessed
    assert store.prune(runs_root=root) == [legacy.name]
    assert not legacy.exists() and ix.path.exists()


def test_listing_runs_prunes_deleted_runs(tmp_path, monkeypatch):
    import shutil
    from app import create_app
    from app.api import setup as setup_api
    from app.services.run_index import store
    root = tmp_path / "runs"
    gone = write_full(root / "gone", n=5)
    (gone / "run_manifest.json").write_text(json.dumps({"title": "x"}))
    ix = RI.open_index(gone)
    monkeypatch.setenv("MIROFISH_RUNS_DIR", str(root))
    monkeypatch.setattr(setup_api, "SETUP_TOKEN", "tok")
    store._LAST_PRUNE.clear()
    client = create_app().test_client()
    shutil.rmtree(gone)
    store._LAST_PRUNE.clear()
    assert client.get("/api/runs", headers={"X-Setup-Token": "tok"}).status_code == 200
    assert not ix.path.exists()


# ---- third review ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("factor", [0, 0.0, None, "abc", 1.5, -0.2])
def test_a_zero_or_invalid_factor_means_the_prior_as_in_marketing(full, factor):
    data = json.loads((full / "survey.json").read_text())
    data["shrink"] = {"segment_factor": factor}
    touch(full / "survey.json", json.dumps(data))
    sh = RI.query(full, {"source": "survey", "group_by": ["segment", "verdict"], "metric": "share"})["shrink"]
    assert sh["factor"] == 0.4                                                          # never 0: groups keep their gap
    for g in sh["groups"].values():
        assert g["yes_shrunk"] == pytest.approx(sh["overall_yes"] + 0.4 * (g["yes"] - sh["overall_yes"]), abs=0.11)


def test_sidecar_is_written_before_the_index_is_published(tmp_path, monkeypatch):
    from app.services.run_index import store
    run = write_full(tmp_path / "elsewhere" / "outside_runs_root", n=5)          # not under any runs folder
    seen = []
    real_replace = store.os.replace

    def replace(src, dst):
        if str(dst).endswith(store.SUFFIX):
            sidecar = store.Path(str(dst) + ".json")
            seen.append(sidecar.is_file())
            # another process prunes in this window: the index must not look orphaned
            assert store.prune(runs_root=tmp_path / "runs_root_without_it") == []
        return real_replace(src, dst)
    monkeypatch.setattr(store.os, "replace", replace)
    (tmp_path / "runs_root_without_it").mkdir()
    ix = RI.open_index(run)
    assert seen == [True] and ix.path.exists()
