"""Small synthetic run folders for the run index tests (invented people, no real run data)."""
import json
import os
from pathlib import Path

SEGMENTS = [("Kenya parents", "Kenya", "Nairobi"), ("India students", "India", "Pune")]
COMMUNITY = "Budget Fitness Group"


def _w(folder: Path, name: str, value) -> None:
    text = value if isinstance(value, str) else json.dumps(value)
    (folder / name).write_text(text, encoding="utf-8")


def people(n: int):
    out = [{"agent_id": 0, "name": "Fitloop", "kind": "graph", "entity_type": "Brand", "segment": None, "country": None}]
    for i in range(1, n + 1):
        seg, country, city = SEGMENTS[i % 2]
        out.append({"agent_id": i, "name": f"Person {i}", "kind": "persona", "segment": seg, "country": country,
                    "city": city, "age": 20 + i % 30, "gender": "female" if i % 3 else "male", "income_level": "low",
                    "communities": [COMMUNITY] if i % 2 else [], "model_provider": "claude"})
    return out


def answer(i: int):
    """Verdicts: every 5th says yes, every other one no, the rest maybe. No-voters object to price or trust."""
    verdict = "yes" if i % 5 == 0 else "no" if i % 2 else "maybe"
    otype = "price" if i % 4 in (1, 2) else "trust" if verdict != "yes" else "none"
    texts = {"yes": "Yes: fifteen minutes at home fits my evenings and the free trial is easy.",
             "maybe": "Maybe: I would try the free trial if cancelling is clear.",
             "no": "No: four dollars a month is too expensive when free videos exist."}
    return {"agent_id": i, "name": f"Person {i}", "assigned_message": i % 2,
            "answer": {"noticed": True, "interest": 5 + i % 4, "trust": 3 + i % 3, "would_click": verdict,
                       "would_convert": verdict, "recommend": 4, "objection_type": otype,
                       "main_objection": "The price is too expensive for my budget." if otype == "price" else
                       "I do not trust an app with no reviews." if otype == "trust" else "",
                       "would_change_mind": "A cheaper local price and clear cancellation.",
                       "quote": f"Person {i} says hello",
                       "texts": {"purchase": texts[verdict]},
                       "ssr": {"purchase": {"mean": 4.2 if verdict == "yes" else 2.1 if verdict == "no" else 3.3}}}}


def write_full(folder: Path, n: int = 40, *, summary: bool = True, market_report: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    idx = people(n)
    _w(folder, "run_manifest.json", {"title": "Fitloop test: small market", "simulation_id": "sim_1",
                                     "profile": {"name": "Fitloop"}, "started_at": "2026-11-01T10:00:00"})
    members = [p["agent_id"] for p in idx if p.get("communities")]
    _w(folder, "config.json", {"persona_index": idx, "llm_model": "claude",
                               "simulation_requirement": "Would parents and students start the free trial?",
                               "community_config": {"communities": [{"name": COMMUNITY, "kind": "whatsapp_group",
                                                                     "member_ids": members, "norms": "share deals"}],
                                                    "follows": [[i, 1] for i in range(2, n + 1, 2)]}})
    _w(folder, "survey.json", {"offer": "Fitloop trial", "goal": "start the trial", "messages": ["Msg A", "Msg B"],
                               "responses": [answer(i) for i in range(1, n + 1)]})
    _w(folder, "posts_reddit.json", [
        {"post_id": 1, "user_id": 0, "content": "Fitloop is live: 7 days free, then $4.99.", "num_likes": 3},
        {"post_id": 2, "user_id": 1, "content": "Heads up: the price is too expensive and needs a card.", "num_likes": 5}])
    comments = []
    actions = [{"action_type": "CREATE_POST", "agent_id": 0, "round_num": 0, "platform": "reddit",
                "action_args": {"post_id": 1}},
               {"action_type": "CREATE_POST", "agent_id": 1, "round_num": 1, "platform": "reddit",
                "action_args": {"post_id": 2}}]
    for c in range(1, 13):
        aid = c + 1
        content = "Love it, great idea!" if c % 3 == 0 else "Too expensive, what a scam." if c % 3 == 1 else "Ok noted."
        post = 1 if c % 2 else 2
        comments.append({"comment_id": c, "post_id": post, "user_id": aid, "content": content, "num_likes": c % 2})
        actions.append({"action_type": "CREATE_COMMENT", "agent_id": aid, "round_num": 1 + c % 3, "platform": "reddit",
                        "action_args": {"comment_id": c, "content": content}})
        actions.append({"action_type": "LIKE_POST", "agent_id": aid * 2 if aid * 2 <= n else aid, "round_num": 1 + c % 3,
                        "platform": "reddit", "action_args": {"post_id": 2}})
    for no_voter in (3, 7, 9):
        actions.append({"action_type": "LIKE_POST", "agent_id": no_voter, "round_num": 2, "platform": "reddit",
                        "action_args": {"post_id": 2}})
    _w(folder, "comments_reddit.json", comments)
    _w(folder, "actions.json", actions)
    _w(folder, "timeline.json", [{"round_num": r, "total_actions": 5, "active_agents_count": 4} for r in range(0, 4)])
    sessions = []
    for i in range(1, n + 1):
        clicked = i % 4 == 0
        s = {"agent_id": i, "name": f"Person {i}", "creative_id": "ad_a" if i % 2 else "ad_b", "platform": "facebook",
             "exposure": 1, "ad": {"noticed": i % 3 == 0, "stopped": i % 3 == 0, "click": clicked, "hide": False,
                                   "dwell": 2.5, "thought": "Looks fine but pricey." if i % 2 else "Nice short workout idea."}}
        if clicked:
            s["landing"] = {"loaded": True, "started_form": i % 8 == 0, "completed": i % 16 == 0,
                            "drop_reason": None if i % 16 == 0 else "Card details required up front for the trial."}
        sessions.append(s)
    _w(folder, "feed_test.json", {"creatives": [{"id": "ad_a", "name": "Ad A", "platform": "facebook"},
                                                {"id": "ad_b", "name": "Ad B", "platform": "facebook"}],
                                  "sessions": sessions,
                                  "summary": {"ranked": ["ad_b", "ad_a"], "per_creative": {
                                      "ad_a": {"expected_ctr": 1.1, "hide_rate": 0, "impressions": n // 2},
                                      "ad_b": {"expected_ctr": 2.0, "hide_rate": 0, "impressions": n // 2}}}})
    pitch_people = []
    for i in range(1, n + 1):
        before = "no" if i % 2 else "maybe"
        after = "maybe" if i % 6 == 1 else before
        pitch_people.append({"agent_id": i, "name": f"Person {i}",
                             "turn1": {"verdict": before, "objection_type": "price", "objection": "Too costly", "reply": "Hmm, pricey."},
                             "turn2": {"verdict": after, "moved": "partly", "reply": "OK, no card helps, I might try it." if after != before else "Still no."}})
    _w(folder, "pitch.json", {"people": pitch_people, "people_pitched": n, "verdict_before": {"yes": 0, "maybe": 50, "no": 50},
                              "verdict_after": {"yes": 0, "maybe": 58, "no": 42}})
    _w(folder, "focus_group.json", {"guide": ["Would you try it?"],
                                    "participants": [{"id": "P1", "agent_id": 1, "segment": "India students", "pre": "no", "post": "maybe",
                                                      "pre_text": "No, too expensive.", "post_text": "Maybe if cheaper."},
                                                     {"id": "P2", "agent_id": 2, "segment": "Kenya parents", "pre": "maybe", "post": "maybe",
                                                      "pre_text": "Maybe.", "post_text": "Still maybe."}],
                                    "transcript": [{"q": 0, "speaker": "Moderator", "text": "Would you try it?"},
                                                   {"q": 0, "speaker": "P1", "segment": "India students", "text": "The price worries me."}],
                                    "shift": {"n": 2, "mean_pre": 1.5, "mean_post": 2.0}})
    if summary:
        _w(folder, "summary.json", {"decision": {"decision": "iterate", "summary": "Fix the price first."},
                                    "marketing": {"people": n}})
    if market_report:
        _w(folder, "market_report.json", {"sections": {"executive_summary": {"headline": "Lukewarm, fix the price.",
                                                                             "decision": "iterate"}}})
    _w(folder, "report.md", "# Narrative report\n\nPeople liked the short workouts.\n")
    _w(folder, "graph.json", {"nodes": [{"uuid": "u1", "name": "Parents", "labels": ["Entity", "Audience"]},
                                        {"uuid": "u2", "name": "Card requirement", "labels": ["Entity", "Objection"]}],
                              "edges": [{"source_node_uuid": "u1", "target_node_uuid": "u2", "name": "OBJECTS_TO",
                                         "fact": "Parents dislike entering a card."}]})
    return folder


def write_seed_only(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _w(folder, "run_manifest.json", {"title": "Fitloop test: small market", "simulation_id": "sim_2",
                                     "out_dir": "/somewhere/fitloop_full"})
    _w(folder, "simulation.json", {"status": "preparing", "profiles_count": 0, "profiles_generated": False})
    _w(folder, "run_status.json", {"runner_status": "idle", "current_round": 0, "total_rounds": 0})
    _w(folder, "actions.json", [])
    _w(folder, "posts_reddit.json", [])
    _w(folder, "graph.json", {"nodes": [{"uuid": "u1", "name": "Students"}], "edges": []})
    _w(folder, "research.json", {"summary": {"query": "home workouts", "quotes": 3, "sentiment": {"pos": 2, "neg": 1}},
                                 "quotes": [{"text": "a"}, {"text": "b"}, {"text": "c"}]})
    (folder / "progress.log").write_text("[1] prepare: processing 33% [2/4] Personas 63/100: Kenya parents\n")
    return folder


def write_no_survey(folder: Path, n: int = 12) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _w(folder, "run_manifest.json", {"title": "Social only"})
    _w(folder, "config.json", {"persona_index": people(n)})
    _w(folder, "posts_reddit.json", [{"post_id": 1, "user_id": 0, "content": "Hello from the brand", "num_likes": 1}])
    _w(folder, "comments_reddit.json", [{"comment_id": 1, "post_id": 1, "user_id": 2, "content": "Great, love it"}])
    _w(folder, "actions.json", [{"action_type": "CREATE_COMMENT", "agent_id": 2, "round_num": 1, "platform": "reddit",
                                 "action_args": {"comment_id": 1}}])
    return folder


def touch(path: Path, text: str) -> None:
    """Rewrite a file and move its mtime forward, so the fingerprint changes even on coarse clocks."""
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
