"""POST /api/abtest/analyze and /api/abtest/plan (app/api/abtest.py): real A/B results in the body, no files read."""

import pytest

from app import create_app
from app.api.registry import ENDPOINTS


@pytest.fixture
def client():
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def test_analyze_returns_verdict_and_markdown(client):
    rows = [{"variant": "A", "visitors": 1000, "conversions": 200}, {"variant": "B", "visitors": 1000, "conversions": 240}]
    r = client.post("/api/abtest/analyze", json={"rows": rows, "seed": 7, "split": "50,50"})
    assert r.status_code == 200, r.get_json()
    data = r.get_json()["data"]
    assert data["evidence"] == "real"
    assert data["verdict"]["headline"] == "Ship B"
    assert abs(data["comparisons"][0]["p_value"] - 0.0308) < 1e-3
    assert "What this result does not show" in data["markdown"]


def test_analyze_rejects_bad_input(client):
    assert client.post("/api/abtest/analyze", json={}).status_code == 400
    r = client.post("/api/abtest/analyze", json={"rows": [{"variant": "A", "visitors": 10, "conversions": 1}]})
    assert r.status_code == 400
    r = client.post("/api/abtest/analyze", json={"rows": [{"variant": "A", "visitors": 10, "conversions": 1},
                                                          {"variant": "B", "visitors": 10, "conversions": 2}],
                                                 "correction": "nope"})
    assert r.status_code == 400


def test_plan(client):
    r = client.post("/api/abtest/plan", json={"baseline": 0.10, "mde_abs": 0.02})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["n_per_arm"] == 3841
    assert client.post("/api/abtest/plan", json={"mde_rel": 0.1}).status_code == 400


def test_routes_are_in_the_registry(client):
    documented = {(e["method"], e["path"]) for e in ENDPOINTS}
    assert ("POST", "/api/abtest/analyze") in documented
    assert ("POST", "/api/abtest/plan") in documented


def test_seed_zero_and_string_booleans(client):
    rows = [{"variant": "A", "visitors": 1000, "conversions": 200}, {"variant": "B", "visitors": 1000, "conversions": 240}]
    r = client.post("/api/abtest/analyze", json={"rows": rows, "seed": 0, "sequential": "false"})
    assert r.status_code == 200, r.get_json()
    data = r.get_json()["data"]
    assert data["input"]["seed"] == 0
    assert data["input"]["sequential"] is False
    r = client.post("/api/abtest/analyze", json={"rows": rows, "sequential": "true"})
    assert r.get_json()["data"]["input"]["sequential"] is True
    assert client.post("/api/abtest/analyze", json={"rows": rows, "sequential": "maybe"}).status_code == 400
    assert client.post("/api/abtest/analyze", json={"rows": rows, "seed": 1.5}).status_code == 400


ROWS = [{"variant": "A", "visitors": 1000, "conversions": 200}, {"variant": "B", "visitors": 1000, "conversions": 240}]


def test_non_finite_options_are_refused(client):
    for key in ("alpha", "power", "min_lift", "tau"):
        r = client.post("/api/abtest/analyze", json={"rows": ROWS, key: "nan"})
        assert r.status_code == 400, key
        assert "finite" in r.get_json()["error"]
    assert client.post("/api/abtest/analyze", json={"rows": ROWS, "split": "nan,1"}).status_code == 400
    assert client.post("/api/abtest/plan", json={"baseline": 0.1, "mde_abs": "inf"}).status_code == 400


def test_non_object_bodies_are_a_json_400(client):
    for route in ("/api/abtest/analyze", "/api/abtest/plan"):
        r = client.post(route, json=[1, 2])
        assert r.status_code == 400, route
        assert r.get_json()["error"] == "the request body must be a JSON object"


def test_unexpected_errors_stay_in_the_log(client, monkeypatch):
    from app.services import abtest as svc

    def boom(*a, **k):
        raise RuntimeError("secret path /srv/data")
    monkeypatch.setattr(svc, "analyze", boom)
    r = client.post("/api/abtest/analyze", json={"rows": ROWS})
    assert r.status_code == 500
    assert "secret" not in r.get_json()["error"]
    monkeypatch.setattr(svc, "plan", boom)
    r = client.post("/api/abtest/plan", json={"baseline": 0.1, "mde_abs": 0.02})
    assert r.status_code == 500
    assert "secret" not in r.get_json()["error"]


def test_registry_example_runs(client):
    body = next(e for e in ENDPOINTS if e["path"] == "/api/abtest/analyze")["body"]
    r = client.post("/api/abtest/analyze", json=body)
    assert r.status_code == 200, r.get_json()


def test_more_than_ten_looks_are_refused(client):
    rows = [{"variant": "A", "visitors": 20000, "conversions": 800}, {"variant": "B", "visitors": 20000, "conversions": 880}]
    r = client.post("/api/abtest/analyze", json={"rows": rows, "look": 1, "looks": 11})
    assert r.status_code == 400
    assert "at most 10" in r.get_json()["error"]
    r = client.post("/api/abtest/plan", json={"baseline": 0.03, "mde_rel": 0.1, "looks": 50})
    assert r.status_code == 400
    assert "at most 10" in r.get_json()["error"]
