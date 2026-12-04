"""Twin mode of the intake API with a mocked model: twins built by the intake path answer held-out questions, the
answers are normalised (invalid ones left missing), plain personas from a run answer too, and scoring works on what
comes back."""

import json
import os
import re
from types import SimpleNamespace

from app.services import intake
from app.services import twins as tw

HERE = os.path.dirname(os.path.abspath(__file__))
SURVEY = os.path.join(os.path.dirname(HERE), "claude_cli", "tests", "fixtures", "twins", "survey.csv")
PEOPLE = [{"agent_id": i, "name": f"P{i}", "segment": "Nurses", "persona": "busy"} for i in range(6)]


class FakeLLM:
    def __init__(self):
        self.systems = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        system, user = kw["messages"][0]["content"], kw["messages"][1]["content"]
        self.systems.append(system)
        freq = re.search(r"work out\?: (\w+)", system)
        out = {}
        for qid, text in re.findall(r"^(q\d+)\. (.*)$", user, re.M):
            if "recommend" in text:
                out[qid] = {"Daily": 9, "Weekly": 7, "Rarely": 3}.get(freq.group(1)) if freq else 42   # 42: out of range
            else:
                out[qid] = "Lose weight"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"answers": out})),
                                                        finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=20, completion_tokens=5))


def client(monkeypatch, tmp_path):
    from app import create_app
    from app.api import market
    llm = FakeLLM()
    monkeypatch.setattr(market, "_client", lambda: llm)
    monkeypatch.setattr(market, "_sim_dir", lambda sid: str(tmp_path))
    monkeypatch.setattr(market, "_people", lambda sid: ([dict(p) for p in PEOPLE], {}))
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client(), llm


def build():
    rows = intake.read_sources([SURVEY])
    cols = tw.question_columns(rows)
    types = {c: tw.infer_type(c, [r.get(c) for r in rows]) for c in cols}
    held, kept = tw.choose_split(cols, types, ["Q2", "Q3"])
    twins, _ = tw.build_twins(rows, held, kept)
    return twins, tw.questions_for(held, types)


def test_twins_mode(monkeypatch, tmp_path):
    c, llm = client(monkeypatch, tmp_path)
    twins, questions = build()
    body = {"mode": "twins", "twins": [{"id": t["id"], "profile": tw.profile_text(t)} for t in twins],
            "questions": [{k: q[k] for k in ("id", "text", "type", "options", "min", "max") if k in q} for q in questions],
            "simulation_id": "s", "plain_people": 4}
    r = c.post("/api/simulation/intake", json=body)
    assert r.status_code == 200, r.get_json()
    data = r.get_json()["data"]
    assert len(data["answers"]) == len(twins) and data["plain_people"] == 4 and len(data["plain"]) == 4
    assert data["answers"]["Twin 1"] == {"q1": "Lose weight", "q2": 9.0}
    assert all(p["q2"] is None for p in data["plain"])                      # 42 is outside 0-10: left missing
    assert not any("Feel less stressed" in s for s in llm.systems)          # no held-out answer in any prompt
    res = tw.score(twins, data["answers"], questions)
    assert res["aggregate"]["scale"]["mae"] == 0.5 and res["aggregate"]["choice"]["n_answers"] == len(twins)
    assert data["usage"]["calls"] == len(twins) + 4


def test_twins_mode_validation(monkeypatch, tmp_path):
    c, _ = client(monkeypatch, tmp_path)
    q = [{"id": "q1", "text": "x", "type": "choice", "options": ["a", "b"]}]
    for body in ({"mode": "twins", "twins": [], "questions": q},
                 {"mode": "twins", "twins": [{"profile": "x"}], "questions": q},
                 {"mode": "twins", "twins": [{"id": "t", "profile": "x"}], "questions": []},
                 {"mode": "twins", "twins": [{"id": "t", "profile": "x"}],
                  "questions": [{"id": "q1", "type": "scale", "min": 5, "max": 1}]}):
        assert c.post("/api/simulation/intake", json=body).status_code == 400, body
