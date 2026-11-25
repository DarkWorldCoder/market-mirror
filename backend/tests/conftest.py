import pytest

from app.config import Config
from app.utils import local_graph


@pytest.fixture(autouse=True)
def _isolated_local_graph_db(tmp_path, monkeypatch):
    """Never let a test touch the real backend/uploads/local_graph.db."""

    monkeypatch.setattr(Config, "LOCAL_GRAPH_DB", str(tmp_path / "local_graph.db"))
    # Never let a test touch the real backend/uploads/tasks.sqlite either.
    monkeypatch.setenv("MM_TASK_DB_PATH", str(tmp_path / "tasks.sqlite"))
    # ...nor the people cache (backend/uploads/population_cache.sqlite): every test starts with an empty one
    monkeypatch.setenv("MM_POPULATION_CACHE", str(tmp_path / "population_cache.sqlite"))
    # files the services write under the upload folder (debug answers and the like) go to the test's folder
    from app import config as _config
    monkeypatch.setattr(_config, "UPLOAD_ROOT", str(tmp_path))
    # no real pauses between re-asks or after a run of failures
    from app.services import fast_population, persona_planner
    monkeypatch.setattr(persona_planner, "RETRY_PAUSE_S", 0)
    monkeypatch.setattr(fast_population, "BREAK_PAUSE_S", 0)
    # Tests never download an embedding model; embedding tests inject a fake.
    monkeypatch.setattr(Config, "MEMORY_EMBEDDINGS", False)
    # ...and never call the real Jev: no key from the environment or a .env file (Jev tests pass env or a fake)
    for k in ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY", "JEV_VIA", "JEV_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "no.env").write_text("")
    monkeypatch.setenv("MIROFISH_ENV_FILE", str(tmp_path / "no.env"))
    # The workspace database lives in the test's folder (via UPLOAD_ROOT); team mode is off unless a test turns it on.
    for k in (
        "MM_DATABASE_URL",
        "MM_ACCOUNTS",
        "MM_SIGNUPS",
        "MM_PUBLIC_ORIGIN",
        "MM_API_AUTH_TOKEN",
        "API_AUTH_TOKEN",
        "MM_BOOTSTRAP_TOKEN",
        "MM_TRUST_PROXY",
        "TRUST_PROXY_HEADERS",
        "MM_ALLOWED_HOSTS",
        "MM_BRAIN_RESPONSE_MEDIA_DIRS",
    ):
        monkeypatch.delenv(k, raising=False)
    # the first-owner code file of team mode stays in the test's folder
    monkeypatch.setenv("MM_BOOTSTRAP_TOKEN_FILE", str(tmp_path / "bootstrap.token"))
    from app import db as _db
    _db.reset_cache()
    local_graph.clear_local_zep_clients()
    yield
    local_graph.clear_local_zep_clients()
