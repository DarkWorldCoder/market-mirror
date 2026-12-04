"""Plain-language market report: fact sheet, generation with a mocked LLM, number guard, fallback, API."""

import json
from types import SimpleNamespace

import pytest

from app.services import market_report as mr

RESEARCH = {"summary": {"query": "home workout app", "quotes": 40, "by_source": {"appstore": 30, "hackernews": 10}, "sentiment": {"pos": 20, "neg": 15, "neu": 5},
                        "avg_rating": 3.4, "ratings": 30, "sentiment_method": "word list",
                        "themes": [{"theme": "offline", "mentions": 9, "share_pct": 22.5, "examples": [{"text": "works offline, finally", "url": "u1"}]}],
                        "top_quotes": [{"source": "appstore", "text": "charged after the trial", "url": "u2"}]}}
BUNDLE = {
    "summary": {"decision": {"decision": "iterate", "confidence": "low", "summary": "Fix the card step.",
                             "fixes": ["Trust / looks like a scam"]},
                "marketing": {"verdicts": ["0% would sign up, 61% maybe."], "answered": 28,
                              "overall": {"convert_yes": 0.0, "convert_maybe": 61.0, "click_yes": 24.0, "interest": 5.8,
                                          "trust": 3.6, "nps": -96, "ssr": {"purchase": {"mean": 2.4}}},
                              "by_segment": [{"key": "India young professionals", "n": 5, "convert_yes": 0, "convert_maybe": 80,
                                              "click_yes": 40, "interest": 6.6, "trust": 4.0, "top_objection": "trust",
                                              "ssr": {"purchase": {"mean": 3.1}}},
                                             {"key": "Philippines parents", "n": 4, "convert_yes": 0, "convert_maybe": 25,
                                              "click_yes": 0, "interest": 5.0, "trust": 3.0, "top_objection": "trust"}],
                              "objections": [{"label": "Trust / looks like a scam", "share": 64.3, "count": 18,
                                              "examples": [{"segment": "Philippines parents", "text": "Bakit kailangan ng card?",
                                                            "fix": "Show it is really free"}]}],
                              "messages_ranked": [{"key": "#2", "label": "#2 Less than one gym visit", "votes": 10, "share": 36,
                                                   "convert_yes": 0, "convert_maybe": 89, "reaction": 5.4}],
                              "pricing": {"acceptable_low": 3.0, "acceptable_high": 15.0, "optimal": 5.0, "answers": 28,
                                          "by_segment": [{"key": "Students", "n": 6, "cheap": 3.99, "expensive": 9, "too_expensive": 15.5}]},
                              "quotes_yes": [], "quotes_no": [{"text": "Not giving my card for a trial."}],
                              "playbook": [{"segment": "India young professionals", "priority": "medium", "lead_with": "#2",
                                            "preempt": "Trust", "answer_with": "Show it is free", "seed_in": "Bengaluru Fitness Buddies"}]}},
    "project": {"simulation_requirement": "Simulate buyers of Fitloop in India."},
    "config": {"persona_index": [
        {"agent_id": 0, "name": "Fitloop", "kind": "graph"},
        {"agent_id": 1, "name": "Priya Menon", "kind": "persona", "segment": "India young professionals", "country": "India",
         "city": "Pune", "age": 31, "occupation": "marketing coordinator", "interview_summary": "I am Priya. Money is tight."},
        {"agent_id": 2, "name": "Rosario Santos", "kind": "persona", "segment": "Philippines parents", "country": "Philippines"}]},
    "feed_test": {"creatives": [{"id": "ig_price", "name": "Cheaper than a gym visit", "platform": "instagram", "page": "Fitloop",
                                 "text": "A month of Fitloop costs less than one gym visit."}],
                  "summary": {"ranked": ["ig_price"], "per_creative": {"ig_price": {
                      "impressions": 14, "noticed": 28.6, "thumb_stop": 14.3, "ctr": 14.3, "expected_ctr": 8.29, "hide_rate": 0.0,
                      "comments": 1, "comments_list": [{"text": "Is it really free?"}],
                      "landing": {"clicks": 2, "page_loaded": 2, "form_started": 1, "converted": 1},
                      "projection": {"budget": 300.0, "currency": "USD", "clicks": 4320, "cpc": 0.07, "conversions": 12.5, "cpl": 24.0,
                                     "roas": 1.2, "roi_pct": 2.0}}}},
                  "multi_seed": {"winner_agreement": 67}, "landing": {"load_seconds": 2.5}},
    "survey": {"offer": "Fitloop 7-day trial", "goal": "start the 7-day free trial", "currency": "USD"},
    "analyst_panel": {"consensus": {"analysts_ok": 5, "consensus": "weak", "success_probability": 25,
                                    "verdict": {"winner": "iterate"}, "best_audience": {"winner": "India young professionals"},
                                    "themes": [{"theme": "Card requirement = trust barrier", "analysts": 3, "evidence": ["card upfront is a red flag"]}]}},
    "research": RESEARCH,
    "feed_story": {"brand_posts": [{"platform": "twitter", "round": 0, "content": "Fitloop is live!", "likes": 3, "quotes": [1],
                                    "comments": [{"content": "free ba talaga?"}], "reply_sentiment": {"pos": 1, "neg": 1, "neu": 0}}],
                   "platforms": {"reddit": {"posts": [{"author": {"segment": "Students", "country": "India"}, "round": 2,
                                                        "content": "Tried it, meh", "likes": 4, "reach_proxy": 9,
                                                        "comments": [{"content": "same"}]}]}}, "sentiment_method": "lexicon"},
}

GOOD = {
    "executive_summary": {"decision": "iterate", "headline": "Promising, but the card step blocks sign-ups.",
                          "bullets": ["About 6 in 10 simulated people said maybe (61%).", "Trust was the top objection (64.3%).",
                                      "The best ad reached an expected CTR of 8.29%."]},
    "what_we_tested": "We tested the Fitloop 7-day trial with 28 simulated people.",
    "who_we_simulated": [{"segment": "India young professionals", "people": 5, "where": "India", "in_short": "Open but wary.",
                          "example_person": "Priya Menon, 31, Pune"}],
    "social": {"summary": "People asked if it is free.", "themes": ["card worry"], "brand_post_notes": ["Launch post: 3 likes"],
               "best_reaction": "free ba talaga?", "worst_reaction": "Tried it, meh"},
    "ad_results": {"summary": "ig_price did best.", "winner": "ig_price: cheapest clicks", "table_notes": ["ig_price: 14.3% CTR"],
                   "landing_page": "1 of 2 converted; the card step lost one."},
    "survey_results": {"summary": "Nobody committed; 61% maybe.", "best_audience": "India young professionals",
                       "weakest_audience": "Philippines parents", "message_winner": "#2"},
    "objections": [{"objection": "Trust / looks like a scam", "who": "Philippines parents", "share_pct": 64.3,
                    "quote": "Bakit kailangan ng card?", "answer_line": "No card needed for the first 7 days."}],
    "pricing": {"summary": "People accept 3 to 15 dollars.", "recommended_price": "5", "range": "3 to 15"},
    "sales_notes": {"objection_handling": [{"when_they_say": "Why a card?", "you_say": "We removed it."}],
                    "icp": [{"segment": "India young professionals", "lead_score": 48, "why": "highest maybe", "best_channel": "Instagram",
                             "first_message": "Hi Priya..."}], "do_not_chase": "Philippines parents for now"},
    "action_plan": {"ads": [{"creative_id": "ig_price", "audience": "India young professionals", "platforms": ["instagram"],
                             "budget": "300 USD", "duration": "7 days", "why": "best CTR"}],
                    "fixes": ["Remove the card step from the trial"], "messages_to_use": ["Less than one gym visit"],
                    "retest": {"when": "in 2 weeks", "what": "same ads without the card step", "success_looks_like": "a firm yes from 2 in 10"}},
    "limits": {"confidence": "low", "caveats": ["Simulated people"], "what_would_raise_confidence": ["A 300 USD real test"],
               "reliability_note": "ad winner agreed in 67% of seeds"},
    "budget_plan": {"total": "300 USD", "lines": [{"where": "ig_price to India young professionals", "share_pct": 60, "amount": "180 USD",
                                                   "expected_cpl": "24 USD", "why": "cheapest leads"}], "hold_back": "20% for the retest"},
    "thirty_day_plan": [{"week": 1, "do": "Remove the card step", "owner": "product", "measure": "trial starts"}],
    "what_would_change_the_decision": ["A firm yes from 2 in 10 after the card fix"],
    "risks": [{"risk": "Card fix slips", "likelihood": "medium", "mitigation": "Ship email-only trial first"}],
}
GOOD["ad_results"]["so_what"] = "Run ig_price first."
GOOD["real_world_check"] = {"summary": "Real reviews average 3.4 out of 5; offline use is praised.", "agrees": ["trust worries"], "disagrees": [],
                            "quotes": [{"text": "charged after the trial", "source": "appstore"}]}
GOOD["ad_results"]["confidence"] = "medium"


class FakeClient:
    def __init__(self, body):
        self.body = body
        self.prompts = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.prompts.append(kw["messages"][1]["content"])
        text = self.body if isinstance(self.body, str) else json.dumps(self.body)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50))


def test_compact_material_collects_every_source():
    m = mr.compact_material(BUNDLE)
    assert m["brand"] == "Fitloop" and m["people_total"] == 2
    assert m["decision"]["decision"] == "iterate"
    assert m["ads"][0]["id"] == "ig_price" and m["ads"][0]["projection"]["cpl"] == 24.0
    seg = m["survey"]["by_segment"][0]
    assert seg["segment"] == "India young professionals" and 0 <= seg["lead_score"] <= 100
    assert seg["lead_score"] > m["survey"]["by_segment"][1]["lead_score"]
    assert m["objections"][0]["examples"][0]["quote"].startswith("Bakit")
    assert m["social"]["brand_posts"][0]["comments"] == 1 and m["social"]["top_posts"][0]["platform"] == "reddit"
    assert m["panel"]["verdict"] == "iterate" and m["who"][0]["examples"][0]["summary"].startswith("I am Priya")
    assert m["budget"]["per_ad"][0]["projected_cpl"] == 24.0
    assert m["real_voices"]["themes"][0]["theme"] == "offline" and m["real_voices"]["avg_app_rating"] == 3.4
    assert m["budget"]["total_benchmark_budget"] == 300.0


def _held_abtest():
    from app.services import abtest
    rows = [{"variant": "A", "visitors": 20000, "conversions": 800, "refunds": 100},
            {"variant": "B", "visitors": 20000, "conversions": 950, "refunds": 135}]
    res = abtest.analyze(rows, guardrails=["refunds:0.1pp:lower"])
    assert res["verdict"]["decision"] == "hold"
    return res


def test_compact_material_applies_the_guardrail_rule_without_an_export():
    # summary.json says go and carries no guardrail_hold (the dashboard was not exported after `abtest analyze`)
    go = {**BUNDLE["summary"]["decision"], "decision": "go"}
    bundle = {**BUNDLE, "summary": {**BUNDLE["summary"], "decision": go}, "abtest": _held_abtest()}
    m = mr.compact_material(bundle)
    assert m["decision"]["decision"] == "iterate"
    assert "refunds" in m["decision"]["guardrail_hold"]["line"]
    assert m["decision"]["fixes"][0] == "Guardrail: refunds"
    assert go["decision"] == "go"                                   # the bundle is not changed
    sections = {"executive_summary": {"decision": "go", "bullets": ["a"]}}
    mr.cap_report(sections, m)
    assert sections["executive_summary"]["decision"] == "iterate"
    # no abtest, or one that is not real: the decision is left alone
    assert mr.compact_material({**bundle, "abtest": None})["decision"]["decision"] == "go"
    simulated = {**_held_abtest(), "evidence": "simulated"}
    assert mr.compact_material({**bundle, "abtest": simulated})["decision"]["decision"] == "go"


def test_generate_renders_markdown_with_all_sections():
    client = FakeClient(GOOD)
    out = mr.generate(client, "m", mr.compact_material(BUNDLE))
    assert out["method"] == "llm" and out["usage"]["input_tokens"] == 100
    md = out["markdown"]
    for h in ("# Fitloop: market test report", "**Decision: ITERATE.**", "## What we tested", "## Who we simulated",
              "## What happened on social media", "## Ad results", "## Survey results", "## Objections and how to answer them",
              "## Pricing", "## Sales notes", "## Action plan", "## Limits and evidence"):
        assert h in md, h
    assert "| ig_price | India young professionals | instagram | 300 USD | 7 days |" in md
    assert "## What real people say" in md and "charged after the trial" in md
    for h in ("## Budget plan", "## The next 30 days", "## What would change the decision", "## Risks", "**So what:** Run ig_price first.",
              "_Model assessment: medium (simulation evidence)_", "Exploratory simulation.", "Reliability: ad winner agreed in 67% of seeds", "| 1 | Remove the card step | product | trial starts |"):
        assert h in md, h
    assert "Answer with: *No card needed for the first 7 days.*" in md
    assert out["action_plan"]["fixes"] == ["Remove the card step from the trial"]
    assert "FACTS" in client.prompts[0] and "Fitloop" in client.prompts[0]


def test_number_guard_drops_invented_numbers():
    bad = json.loads(json.dumps(GOOD))
    bad["what_we_tested"] = "We tested with 28 simulated people. Sales rose 437% last year. Trust was 64.3%."
    out = mr.generate(FakeClient(bad), "m", mr.compact_material(BUNDLE))
    assert "437%" not in out["markdown"] and "28 simulated people" in out["markdown"] and "64.3%" in out["markdown"]


def test_number_guard_accepts_thousands_separators():
    allowed = mr._fact_numbers({"people": 2999, "clicks": 4466})
    assert mr._check_numbers("We simulated 2,999 buyers.", allowed) == "We simulated 2,999 buyers."
    assert mr._check_numbers("The ads got 4,466 clicks.", allowed) == "The ads got 4,466 clicks."
    # a grouped number absent from the facts is still dropped
    assert mr._check_numbers("Trust rose 12,345%.", allowed) == ""


def test_fallback_on_bad_json():
    out = mr.generate(FakeClient("not json at all"), "m", mr.compact_material(BUNDLE))
    assert out["method"] == "fallback"
    assert "**Decision: ITERATE.**" in out["markdown"] and "## Sales notes" in out["markdown"]
    assert out["action_plan"]["fixes"] == ["Trust / looks like a scam"]
    assert "## The next 30 days" in out["markdown"] and "## Budget plan" in out["markdown"]   # from the projections
    assert out["sections"]["budget_plan"]["lines"][0]["expected_cpl"].startswith("24.0")


def test_market_report_api(tmp_path, monkeypatch):
    from app import create_app
    from app.config import Config
    from app.services.simulation_manager import SimulationManager
    from app.api import market
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    sim = tmp_path / "sim_r"
    sim.mkdir()
    (sim / "state.json").write_text(json.dumps({"simulation_id": "sim_r", "project_id": "p", "graph_id": "g", "status": "ready"}))
    bad = json.loads(json.dumps(GOOD))
    bad["what_we_tested"] = "Sales rose 437%."
    monkeypatch.setattr(market, "_client", lambda: FakeClient(bad))
    app = create_app()
    app.config.update(TESTING=True)
    c = app.test_client()
    assert c.post("/api/simulation/market-report", json={"simulation_id": "sim_r"}).status_code == 400
    r = c.post("/api/simulation/market-report", json={"simulation_id": "sim_r", "material": BUNDLE})   # raw bundle: API compacts it
    assert r.status_code == 200
    task_id = r.get_json()["data"]["task_id"]
    import time
    for _ in range(100):
        st = c.post("/api/simulation/market-task/status", json={"task_id": task_id}).get_json()["data"]
        if st["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert st["status"] == "completed", st
    raw = c.get("/api/simulation/sim_r/market-report").get_json()
    assert raw.get("data"), (raw, st)
    got = raw["data"]
    assert got["method"] == "llm" and "## Action plan" in got["markdown"]
    assert {"text": "Sales rose 437%.", "unknown_numbers": ["437"]} in got["number_guard"]
    assert "# Fitloop: market test report" in got["markdown"]          # brand came from the compacted facts


def test_report_preserves_public_source_provenance_and_blocked_notes():
    research = {"summary": {"quotes": 1, "notes": ["Forum blocked"], "top_quotes": [
        {"source":"review", "url":"https://example.org/review", "text":"Offline please",
         "date":"2026-10-01", "market":"IN", "quality":"public_review_unverified"}]}}
    material = mr.compact_material({**BUNDLE,"research":research})
    md = mr.render_markdown(mr.fallback_sections(material),material)
    assert "[review](https://example.org/review)" in md and "2026-10-01 · IN · public_review_unverified" in md
    assert "Forum blocked" in md and material["evidence_status"] == "exploratory_simulation"
    assert "success_probability" not in material["panel"]


def test_markdown_number_guard_keeps_structure():
    from app.services import market_report as mr
    md = ("## Ranking\n\nNo card at 2.99 led on intent (3.6 vs 3.51). It will make 99% more money.\n\n"
          "| Scenario | Intent |\n|---|---|\n| no_card_2.99 | 3.6 |\n| made_up | 4.7 |\n\n- Keep 2 seeds.")
    out = mr.check_numbers_markdown(md, {"2.99", "3.6", "3.51"})
    assert "## Ranking" in out and "|---|---|" in out
    assert "| no_card_2.99 | 3.6 |" in out and "4.7" not in out and "| made_up | – |" in out
    assert "99%" not in out and "led on intent (3.6 vs 3.51)." in out
    assert "- Keep 2 seeds." in out


def test_unwrap_markdown():
    from app.services import market_report as mr
    assert mr.unwrap_markdown('{"markdown": "# Hi"}') == "# Hi"
    assert mr.unwrap_markdown("```markdown\n# Hi\n```") == "# Hi"
    assert mr.unwrap_markdown("# Plain") == "# Plain"


def test_generated_report_records_removed_sentences_and_logs_only_count(monkeypatch):
    from unittest.mock import Mock
    info = Mock()
    monkeypatch.setattr(mr.logger, "info", info)
    data = {"executive_summary": {"headline": "Use the evidence."},
            "what_we_tested": "We tested 28 people. Sales rose 437% and costs fell 12,345%."}
    out = mr.generate(FakeClient(data), "m", {"people": 28})
    assert out["number_guard"] == [
        {"text": "Sales rose 437% and costs fell 12,345%.", "unknown_numbers": ["437", "12345"]}]
    assert out["sections"]["what_we_tested"] == "We tested 28 people."
    assert "437" not in out["markdown"]
    info.assert_called_once_with("Number guard removed %d sentence(s) or table cell(s)", 1)


def test_markdown_guard_records_whole_removed_cells_and_prose():
    removed = []
    md = """| Result |
|---|
| 28 people. Sales rose 437%. |

- Costs fell 99%. Keep 2 seeds."""
    cleaned = mr.check_numbers_markdown(md, {"28"}, removed)
    assert "| – |" in cleaned and "- Keep 2 seeds." in cleaned
    assert removed == [
        {"text": "28 people. Sales rose 437%.", "unknown_numbers": ["437"]},
        {"text": "Costs fell 99%.", "unknown_numbers": ["99"]},
    ]


def test_report_number_guard_is_empty_without_drops_and_on_fallback():
    for body in ({"executive_summary": {"headline": "Test 2 variants in 2026."}}, "invalid JSON"):
        out = mr.generate(FakeClient(body), "m", {})
        assert out["number_guard"] == []


def test_study_report_returns_number_guard(monkeypatch):
    from app import create_app
    from app.api import market
    monkeypatch.setattr(market, "_client", lambda: FakeClient("Simulated people saw 2 ads. Sales rose 437%."))
    client = create_app().test_client()
    response = client.post("/api/simulation/study-report", json={"summary": {"scenarios": [{"name": "demo"}]}})
    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["number_guard"] == [{"text": "Sales rose 437%.", "unknown_numbers": ["437"]}]
    assert data["markdown"] == "Simulated people saw 2 ads."


def test_report_states_a_pile_on_in_the_social_section():
    herd = {"verdict": "negative pile-on", "reading": "Across 40 posts, once a post was net-negative, 70% of its next reactions were negative."}
    md = mr.render_markdown({"executive_summary": {"decision": "iterate"}, "social": {"summary": "A busy feed."}},
                            {"brand": "Acme", "social": {"herding": herd}})
    assert "**Herding check (negative pile-on).** Across 40 posts" in md
    calm = mr.render_markdown({"executive_summary": {"decision": "iterate"}, "social": {"summary": "A busy feed."}},
                              {"brand": "Acme", "social": {"herding": {"verdict": "no clear herding", "reading": "x"}}})
    assert "Herding check" not in calm


def test_randomized_herding_probe_reaches_the_report():
    herd = {"verdict": "no clear herding", "reading": "x",
            "probe": {"verdict": "negative pile-on", "reading": "Randomized probe: 20 posts got one early downvote."}}
    md = mr.render_markdown({"executive_summary": {"decision": "iterate"}, "social": {"summary": "A busy feed."}},
                            {"brand": "Acme", "social": {"herding": herd}})
    assert "**Randomized herding probe (negative pile-on).** Randomized probe: 20 posts" in md
    assert "Herding check" not in md


def test_answer_flags_and_blinding_reach_the_report():
    """#923: the flattery and wording flags are written into the limits from the numbers, whatever the model says."""
    import copy
    bundle = copy.deepcopy(BUNDLE)
    bundle["summary"]["marketing"]["answer_flags"] = {
        "flagged": ["positivity_lean", "wording_sensitivity"],
        "lines": ["Positivity lean: 90% of simulated people said yes or maybe, against 35% in the real benchmark: 55 points above.",
                  "Wording sensitivity: Changing the would-convert question moved the yes-or-maybe share by 22 points."]}
    bundle["run_manifest"] = {"blinding": {"enabled": True, "removed_count": 2, "removed": [{"source": "requirement", "text": "We believe x."}]}}
    material = mr.compact_material(bundle)
    rel = material["reliability"]
    assert len(rel["answer_flags"]) == 2 and "2 sentence(s)" in rel["hypothesis_blinding"]
    sections = mr.fallback_sections(material)
    assert "positivity lean" in sections["limits"]["reliability_note"]
    md = mr.render_markdown(sections, material)
    assert "Answer checks on the simulated survey:" in md
    assert "- Positivity lean: 90% of simulated people" in md
    assert "Blinding: 2 sentence(s)" in md
    allowed = mr._fact_numbers(material)
    assert "55 points above" in mr.check_numbers_markdown(md, allowed)
