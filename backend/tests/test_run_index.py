"""The run index: build, freshness, queries, safety, full-text search, the graph, results and the free intents."""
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


def test_stale_index_is_served_inside_the_window(full):
    RI.open_index(full)
    touch(full / "progress.log", "round 2")
    assert not RI.open_index(full, max_stale_s=60).built
    assert RI.open_index(full).built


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
