"""The page-test API with a mocked vision model: validation, the screenshot reaching the model as an image part,
the three kinds end to end, the saved A/B order and the simulated label."""

import base64
import json
import struct
import zlib
from types import SimpleNamespace

from app.services import page_tests as pt

PEOPLE = [{"agent_id": i, "name": f"P{i}", "segment": "Nurses" if i % 2 else "Students", "persona": "busy"} for i in range(10)]


def png(rgb):
    raw = b"".join(b"\x00" + bytes(rgb) * 8 for _ in range(6))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 6, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(data).decode()


A, B = png((250, 250, 250)), png((10, 10, 10))


class FakeLLM:
    def __init__(self):
        self.seen = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        parts = kw["messages"][1]["content"]
        assert isinstance(parts, list) and any(p.get("type") == "image_url" for p in parts)
        self.seen.append(parts)
        text = " ".join(p.get("text", "") for p in parts if p.get("type") == "text")
        images = [p["image_url"]["url"] for p in parts if p.get("type") == "image_url"]
        if "seconds to look" in text:
            out = {"offer": "a workout app", "for_whom": "nurses", "next_step": "start a trial", "remembered": ""}
        elif "Your task:" in text:
            out = {"element": "Start trial", "region": "top right", "why": "it says trial", "confidence": 4}
        else:
            out = {"choice": images.index(A) + 1, "reasons": "clearer", "strength": 4}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(out)), finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10))


def setup(monkeypatch, tmp_path):
    from app import create_app
    from app.api import market
    llm = FakeLLM()
    ran = {}
    monkeypatch.setattr(market, "_client", lambda: llm)
    monkeypatch.setattr(market, "_local_gateway", lambda: False)
    monkeypatch.setattr(market, "_similarity", lambda: None)
    monkeypatch.setattr(market, "_sim_dir", lambda sid: str(tmp_path))
    monkeypatch.setattr(market, "_people", lambda sid: ([dict(p) for p in PEOPLE], {}))
    monkeypatch.setattr(market, "_start", lambda kind, sid, work, **kw: ran.setdefault(kind, work(lambda d, t: None)) and "t1")
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client(), llm, ran


def test_validation(monkeypatch, tmp_path):
    c, _, _ = setup(monkeypatch, tmp_path)
    for body in ({"simulation_id": "s", "kind": "nope", "spec": {"pages": [{"image": A}]}},
                 {"simulation_id": "s", "kind": "preference", "spec": {"pages": [{"image": A}]}},
                 {"simulation_id": "s", "kind": "first_click", "spec": {"pages": [{"image": A}]}},
                 {"simulation_id": "s", "kind": "five_second", "spec": {"pages": [{"image": "a.png"}], "key_points": ["x"]}}):
        assert c.post("/api/simulation/page-test", json=body).status_code == 400, body


def test_three_kinds(monkeypatch, tmp_path):
    c, llm, ran = setup(monkeypatch, tmp_path)
    r = c.post("/api/simulation/page-test", json={"simulation_id": "s", "kind": "five_second", "max_personas": 6,
                                                  "spec": {"pages": [{"id": "a", "image": A}], "key_points": ["A workout app", "For nurses"]}})
    assert r.status_code == 200 and r.get_json()["data"]["people"] == 6
    fs = ran.pop("page-test")
    assert fs["answered"] == 6 and fs["pages"][0]["recall_mean"] == 1.0 and fs["simulated"] and fs["model"]
    r = c.post("/api/simulation/page-test", json={"simulation_id": "s", "kind": "first_click",
                                                  "spec": {"pages": [{"id": "a", "image": A, "target": "top-right"}], "task": "Start a trial"}})
    fc = ran.pop("page-test")
    assert fc["pages"][0]["target"]["share"] == 1.0 and fc["pages"][0]["grid"]["top_cell"] == "top-right"
    r = c.post("/api/simulation/page-test", json={"simulation_id": "s", "kind": "preference", "segment": "nurses",
                                                  "spec": {"pages": [{"id": "a", "image": A}, {"id": "b", "image": B}]}})
    assert r.get_json()["data"]["people"] == 5
    pf = ran.pop("page-test")
    assert pf["shares"]["a"]["share"] == 1.0 and all(len(x["order"]) == 2 for x in pf["responses"])
    assert pf["label"] == pt.LABEL
    assert sum(1 for p in llm.seen if sum(1 for x in p if x.get("type") == "image_url") == 2) == 5
