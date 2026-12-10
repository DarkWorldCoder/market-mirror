import sqlite3

import pytest

from app import create_app
from app.config import Config


def _write_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE post (post_id INTEGER, content TEXT, created_at TEXT)")
    conn.execute("CREATE TABLE comment (comment_id INTEGER, post_id INTEGER, content TEXT, created_at TEXT)")
    conn.execute("INSERT INTO post VALUES (1, 'hello', '2026-01-01')")
    conn.execute("INSERT INTO comment VALUES (1, 1, 'reply', '2026-01-01')")
    conn.commit()
    conn.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    sim_dir = tmp_path / "sims" / "sim_1"
    sim_dir.mkdir(parents=True)
    _write_db(sim_dir / "twitter_simulation.db")
    # A database outside the simulation folder that a crafted platform could reach.
    _write_db(tmp_path / "sims" / "x_simulation.db")
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(tmp_path / "sims"))

    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


@pytest.mark.parametrize("route", ["posts", "comments"])
@pytest.mark.parametrize("platform", ["../x", "../../x", "facebook"])
def test_unknown_platform_is_rejected(client, route, platform):
    response = client.get(f"/api/simulation/sim_1/{route}", query_string={"platform": platform})

    assert response.status_code == 400
    assert response.json["success"] is False


def test_posts_still_read_for_a_valid_platform(client):
    response = client.get("/api/simulation/sim_1/posts", query_string={"platform": "twitter"})

    assert response.status_code == 200
    data = response.json["data"]
    assert data["platform"] == "twitter"
    assert data["total"] == 1
    assert data["posts"][0]["content"] == "hello"


def test_comments_still_read_for_a_valid_platform(client):
    response = client.get("/api/simulation/sim_1/comments", query_string={"platform": "twitter"})

    assert response.status_code == 200
    data = response.json["data"]
    assert data["count"] == 1
    assert data["comments"][0]["content"] == "reply"
