"""Hardening checks: report ids, workspace-scoped insights, the open local API, proxies, the first owner, password
change limits, brain-response media paths, job workspaces, the brain sidecar and the Docker build context.

Each test shows the refused request and that normal use still works. No model or network calls: the only server
started is the brain sidecar on 127.0.0.1 with a fake predictor.
"""
import json
import os
import re
import secrets
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import requests

from app import create_app
from app.api import setup as setup_api
from app.db import get_db, repo
from app.services.report_agent import ReportManager
from app.utils import production

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
REMOTE = {"REMOTE_ADDR": "203.0.113.7"}
SETUP_TOKEN = "hardening-setup-token"


def fresh_password():
    return "pw-" + secrets.token_urlsafe(16)


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(setup_api, "SETUP_TOKEN", SETUP_TOKEN)
    monkeypatch.setenv("MIROFISH_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("MM_API_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("API_AUTH_TOKEN", raising=False)
    reports = tmp_path / "uploads" / "reports"
    reports.mkdir(parents=True)
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(reports))
    application = create_app()
    application.config.update(TESTING=True)
    return application


# ------------------------------------------------------------------------------------------- 1. report ids

def _report(reports: Path, report_id: str, meta=True) -> Path:
    folder = reports / report_id
    folder.mkdir()
    if meta:
        (folder / "meta.json").write_text(json.dumps({
            "report_id": report_id, "simulation_id": "sim_a", "graph_id": "g", "simulation_requirement": "q",
            "status": "completed", "markdown_content": "# Report"}))
    return folder


@pytest.mark.parametrize("bad", ["..", "%2e%2e", "report_..", "report_a%2F..", "x", "report_a.b", "..%2F.."])
def test_report_routes_refuse_ids_that_are_not_report_ids(app, bad):
    reports = Path(ReportManager.REPORTS_DIR)
    uploads = reports.parent
    (uploads / "keep.txt").write_text("project data")
    client = app.test_client()
    assert client.delete(f"/api/report/{bad}").status_code == 404
    assert client.get(f"/api/report/{bad}").status_code == 404
    assert client.get(f"/api/report/{bad}/download").status_code == 404
    assert uploads.is_dir() and reports.is_dir() and (uploads / "keep.txt").exists()


def test_report_manager_never_deletes_outside_the_reports_folder(app, tmp_path):
    reports = Path(ReportManager.REPORTS_DIR)
    assert ReportManager.delete_report("..") is False
    assert ReportManager.delete_report("../reports") is False
    assert ReportManager.get_report("../../etc") is None
    with pytest.raises(ValueError):
        ReportManager._get_report_folder("..")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "meta.json").write_text("{}")
    (reports / "report_link").symlink_to(outside, target_is_directory=True)
    assert ReportManager.delete_report("report_link") is False
    assert (outside / "meta.json").exists()
    assert reports.parent.is_dir()


def test_delete_needs_a_real_report_folder_and_still_deletes_reports(app):
    reports = Path(ReportManager.REPORTS_DIR)
    stray = _report(reports, "report_nometa", meta=False)
    client = app.test_client()
    assert client.delete("/api/report/report_nometa").status_code == 404
    assert stray.is_dir()
    real = _report(reports, "report_0123456789ab")
    assert client.get("/api/report/report_0123456789ab").status_code == 200
    assert client.delete("/api/report/report_0123456789ab").status_code == 200
    assert not real.exists() and reports.is_dir()


# ------------------------------------------------------------------------------------------- 2. insights scope

def _run(root: Path, name: str, title: str):
    run = root / name
    run.mkdir(parents=True)
    (run / "run_manifest.json").write_text(json.dumps({"title": title, "finished_at": "2026-11-20T10:00:00"}))
    (run / "summary.json").write_text(json.dumps({"decision": {"decision": "go"}, "marketing": {
        "overall": {"n": 10, "convert_yes": 40.0}, "objections": [{"label": f"{title} objection", "count": 3}]}}))


def _team_app(monkeypatch, tmp_path, bootstrap="team-bootstrap-" + "x" * 24):
    monkeypatch.setenv("MM_ACCOUNTS", "on")
    if bootstrap:
        monkeypatch.setenv("MM_BOOTSTRAP_TOKEN", bootstrap)
    monkeypatch.setattr(setup_api, "SETUP_TOKEN", SETUP_TOKEN)
    monkeypatch.setenv("MIROFISH_RUNS_DIR", str(tmp_path / "runs"))
    application = create_app()
    application.config.update(TESTING=True)
    return application


def _signup(application, bootstrap=None, remote=True, **extra):
    client = application.test_client()
    if remote:
        client.environ_base.update(REMOTE)
    body = {"email": f"p-{secrets.token_hex(4)}@example.test", "password": fresh_password(), "name": "Test", **extra}
    if bootstrap:
        body["bootstrap_token"] = bootstrap
    response = client.post("/api/auth/signup", headers={"Origin": "http://localhost"}, json=body)
    return client, response, body


def _team_headers(response):
    data = response.json["data"]
    return {"Origin": "http://localhost", "X-CSRF-Token": data["csrf"], "X-MM-Workspace": data["workspace"]["id"]}


def test_insights_show_only_the_workspace_runs_and_ledger_rows(monkeypatch, tmp_path):
    root = tmp_path / "runs"
    _run(root, "alpha", "Alpha")
    _run(root, "bravo", "Bravo")
    ledger = [{"kind": "lock", "sha256": "a" * 64, "run": "alpha", "locked_at": "2026-11-01T00:00:00",
               "prediction": {"rate": 20.0}},
              {"kind": "lock", "sha256": "b" * 64, "run": "bravo", "locked_at": "2026-11-02T00:00:00",
               "prediction": {"rate": 30.0}}]
    (root / "forecast_ledger.jsonl").write_text("\n".join(json.dumps(e) for e in ledger) + "\n")
    application = _team_app(monkeypatch, tmp_path)
    first, r1, _ = _signup(application, bootstrap=os.environ["MM_BOOTSTRAP_TOKEN"])
    monkeypatch.setenv("MM_SIGNUPS", "open")
    second, r2, _ = _signup(application)
    assert r1.status_code == 201 and r2.status_code == 201
    ws1, ws2 = r1.json["data"]["workspace"]["id"], r2.json["data"]["workspace"]["id"]
    with get_db().transaction() as conn:
        repo.add_run(conn, ws1, "alpha", r1.json["data"]["account"]["id"])
        repo.add_run(conn, ws2, "bravo", r2.json["data"]["account"]["id"])

    one = first.get("/api/runs/insights", headers=_team_headers(r1)).json["data"]
    two = second.get("/api/runs/insights", headers=_team_headers(r2)).json["data"]
    text_one, text_two = json.dumps(one), json.dumps(two)
    assert "Alpha" in text_one and "Bravo" not in text_one and "bravo" not in text_one
    assert "Bravo" in text_two and "Alpha" not in text_two and "alpha" not in text_two
    assert [e["run"] for e in one["forecasts"]["entries"]] == ["alpha"]
    assert [e["run"] for e in two["forecasts"]["entries"]] == ["bravo"]
    assert one["root"] == "" and two["root"] == ""

    local = application.test_client()                      # this computer still sees everything
    everything = local.get("/api/runs/insights", headers={"X-Setup-Token": SETUP_TOKEN}).json["data"]
    assert "Alpha" in json.dumps(everything) and "Bravo" in json.dumps(everything)
    assert everything["forecasts"]["locked"] == 2 and everything["root"] == str(root)


# ------------------------------------------------------------------------------------------- 3. open local API

def test_foreign_host_is_refused_without_a_token(app, monkeypatch):
    client = app.test_client()
    assert client.get("/api/report/list", headers={"Host": "rebound.example:5001"}).status_code == 403
    assert client.get("/api/report/list", headers={"Host": "localhost:5001"}).status_code == 200
    assert client.get("/api/report/list", headers={"Host": "127.0.0.1:5001"}).status_code == 200
    assert client.get("/api/report/list", headers={"Host": "[::1]:5001"}).status_code == 200
    monkeypatch.setenv("MM_ALLOWED_HOSTS", "mm.lan")
    assert client.get("/api/report/list", headers={"Host": "mm.lan:5001"}).status_code == 200


def test_cross_site_form_post_makes_no_model_call(app, monkeypatch):
    from app.api import graph

    def boom(*a, **k):
        raise AssertionError("the ontology model must not be called")

    monkeypatch.setattr(graph, "OntologyGenerator", boom)
    client = app.test_client()
    form = {"simulation_requirement": "q", "files": (open(__file__, "rb"), "brief.md")}
    refused = client.post("/api/graph/ontology/generate", data=form, content_type="multipart/form-data",
                          headers={"Origin": "https://attacker.example", "Sec-Fetch-Site": "cross-site"})
    assert refused.status_code == 403
    no_origin = client.post("/api/graph/ontology/generate", data={"simulation_requirement": "q"},
                            content_type="multipart/form-data", headers={"Sec-Fetch-Site": "cross-site"})
    assert no_origin.status_code == 403
    null_origin = client.post("/api/report/generate/status", json={}, headers={"Origin": "null"})
    assert null_origin.status_code == 403
    for content_type in ("text/plain", "application/x-www-form-urlencoded"):
        r = client.post("/api/report/generate/status", data='{"task_id": "x"}', content_type=content_type)
        assert r.status_code == 415, content_type


def test_local_app_cli_and_sdk_requests_still_pass(app):
    client = app.test_client()
    # the local app: same-origin JSON, and a multipart upload from a loopback page (it reaches the view's own check)
    r = client.post("/api/report/generate/status", json={}, headers={"Origin": "http://127.0.0.1:5001",
                                                                       "Sec-Fetch-Site": "same-origin"})
    assert r.status_code not in (403, 415)
    r = client.post("/api/graph/ontology/generate", data={}, content_type="multipart/form-data",
                    headers={"Origin": "http://localhost:3000", "Sec-Fetch-Site": "same-site"})
    assert r.status_code == 400 and r.json["success"] is False          # missing fields, not refused
    # the CLI, SDK and MCP server use requests: JSON bodies and multipart uploads, no Origin
    for prepared in (requests.Request("POST", "http://127.0.0.1:5001/api/report/generate/status", json={}).prepare(),
                     requests.Request("POST", "http://127.0.0.1:5001/api/graph/ontology/generate",
                                      files={"files": ("b.md", b"# brief")}, data={"project_name": "x"}).prepare(),
                     requests.Request("DELETE", "http://127.0.0.1:5001/api/report/report_missing").prepare()):
        headers = {k: v for k, v in prepared.headers.items() if k.lower() != "content-length"}
        assert "Origin" not in headers
        r = client.open(prepared.path_url, method=prepared.method, data=prepared.body, headers=headers)
        assert r.status_code not in (403, 415), (prepared.method, prepared.path_url, r.json)


def test_api_token_callers_skip_the_open_api_checks(app, monkeypatch):
    monkeypatch.setenv("MM_API_AUTH_TOKEN", "t" * 40)
    client = app.test_client()
    bearer = {"Authorization": "Bearer " + "t" * 40, "Host": "api.internal:5001"}
    assert client.get("/api/report/list", headers=bearer).status_code == 200
    assert client.get("/api/report/list", headers={"Host": "api.internal:5001"}).status_code == 401


# ------------------------------------------------------------------------------------------- 5 + 12. proxies

def test_forwarded_requests_are_not_local_without_a_trusted_proxy(app):
    client = app.test_client()
    h = {"X-Setup-Token": SETUP_TOKEN}
    assert client.get("/api/setup/state", headers=h).status_code == 200
    for header in ("X-Forwarded-For", "Forwarded", "X-Real-IP"):
        value = "for=198.51.100.4" if header == "Forwarded" else "198.51.100.4"
        assert client.get("/api/setup/state", headers={**h, header: value}).status_code == 403, header
    assert client.get("/setup", headers={"X-Forwarded-For": "198.51.100.4"}).status_code == 403


def test_trusted_proxy_uses_the_forwarded_client(monkeypatch, tmp_path):
    monkeypatch.setattr(setup_api, "SETUP_TOKEN", SETUP_TOKEN)
    monkeypatch.setenv("MM_TRUST_PROXY", "1")
    application = create_app()
    application.config.update(TESTING=True)
    client = application.test_client()
    h = {"X-Setup-Token": SETUP_TOKEN}
    assert client.get("/api/setup/state", headers={**h, "X-Forwarded-For": "127.0.0.1"}).status_code == 200
    assert client.get("/api/setup/state", headers={**h, "X-Forwarded-For": "198.51.100.4"}).status_code == 403


def test_untrusted_proxy_warning_is_logged_once(app, monkeypatch):
    seen = []

    class Recorder:
        def warning(self, message, *a, **k):
            seen.append(message)

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.setattr(production, "logger", Recorder())
    monkeypatch.setattr(production, "_proxy_warned", False)
    client = app.test_client()
    client.get("/api/report/list")
    assert not [m for m in seen if "MM_TRUST_PROXY" in m]
    for _ in range(3):
        client.get("/api/report/list", headers={"X-Forwarded-For": "198.51.100.4"})
    assert len([m for m in seen if "MM_TRUST_PROXY" in m]) == 1


def test_rate_limits_key_on_the_forwarded_client_only_behind_a_trusted_proxy(monkeypatch):
    monkeypatch.setenv("MM_RATE_LIMIT_RPM", "2")
    monkeypatch.setenv("MM_TRUST_PROXY", "1")
    production._RATE_WINDOWS.clear()
    application = create_app()
    application.config.update(TESTING=True)
    client = application.test_client()
    for _ in range(2):
        assert client.get("/api/report/list", headers={"X-Forwarded-For": "198.51.100.1"}).status_code != 429
    assert client.get("/api/report/list", headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 429
    assert client.get("/api/report/list", headers={"X-Forwarded-For": "198.51.100.2"}).status_code != 429
    production._RATE_WINDOWS.clear()


# ------------------------------------------------------------------------------------------- 6. first owner

def test_first_owner_needs_the_bootstrap_code_from_the_file(monkeypatch, tmp_path):
    application = _team_app(monkeypatch, tmp_path, bootstrap=None)
    code_file = Path(os.environ["MM_BOOTSTRAP_TOKEN_FILE"])
    assert code_file.is_file() and oct(code_file.stat().st_mode & 0o777) == "0o600"
    code = code_file.read_text().strip()
    state = application.test_client().get("/api/auth/session", environ_base=REMOTE).json["data"]
    assert state["first_account"] and state["bootstrap_required"]
    _, missing, _ = _signup(application)
    assert missing.status_code == 403 and missing.json["code"] == "bootstrap_required"
    _, wrong, _ = _signup(application, bootstrap="not-the-code-" + "z" * 30)
    assert wrong.status_code == 403
    _, ok, _ = _signup(application, bootstrap=code)
    assert ok.status_code == 201 and ok.json["data"]["workspace"]["role"] == "owner"
    assert not code_file.exists()                                    # works once
    _, again, _ = _signup(application, bootstrap=code)
    assert again.status_code == 403 and again.json["code"] == "invite_required"


def test_first_owner_with_env_code_local_dev_or_open_signups(monkeypatch, tmp_path):
    application = _team_app(monkeypatch, tmp_path, bootstrap="env-code-" + "q" * 30)
    _, ok, _ = _signup(application, bootstrap="env-code-" + "q" * 30)
    assert ok.status_code == 201


def test_first_owner_on_this_computer_in_development(monkeypatch, tmp_path):
    application = _team_app(monkeypatch, tmp_path, bootstrap=None)
    _, ok, _ = _signup(application, remote=False)
    assert ok.status_code == 201
    _, second, _ = _signup(application, remote=False)               # second person: invitation rules as before
    assert second.status_code == 403 and second.json["code"] == "invite_required"


def test_forwarded_first_signup_is_not_local(monkeypatch, tmp_path):
    application = _team_app(monkeypatch, tmp_path, bootstrap=None)
    client = application.test_client()
    r = client.post("/api/auth/signup", headers={"Origin": "http://localhost", "X-Forwarded-For": "198.51.100.9"},
                    json={"email": "first@example.test", "password": fresh_password()})
    assert r.status_code == 403 and r.json["code"] == "bootstrap_required"


def test_open_signups_skip_the_bootstrap_code(monkeypatch, tmp_path):
    monkeypatch.setenv("MM_SIGNUPS", "open")
    application = _team_app(monkeypatch, tmp_path, bootstrap=None)
    assert not Path(os.environ["MM_BOOTSTRAP_TOKEN_FILE"]).exists()
    _, ok, _ = _signup(application)
    assert ok.status_code == 201


def test_production_needs_the_code_even_on_this_computer(monkeypatch, tmp_path):
    application = _team_app(monkeypatch, tmp_path, bootstrap=None)
    monkeypatch.setenv("MM_ENV", "production")
    _, refused, _ = _signup(application, remote=False)
    assert refused.status_code == 403 and refused.json["code"] == "bootstrap_required"


# ------------------------------------------------------------------------------------------- 7. password change

def test_password_change_is_rate_limited_and_ends_the_session(monkeypatch, tmp_path):
    application = _team_app(monkeypatch, tmp_path)
    client, response, body = _signup(application, bootstrap=os.environ["MM_BOOTSTRAP_TOKEN"])
    h = _team_headers(response)
    for n in range(10):
        r = client.post("/api/auth/password", headers=h, json={"current_password": f"wrong-guess-{n:04d}",
                                                               "new_password": fresh_password()})
        assert r.status_code == 403, n
    blocked = client.post("/api/auth/password", headers=h, json={"current_password": body["password"],
                                                                 "new_password": fresh_password()})
    assert blocked.status_code == 429
    assert client.get("/api/auth/session").json["data"]["account"] is None      # signed out


def test_password_change_still_works_after_a_typo(monkeypatch, tmp_path):
    application = _team_app(monkeypatch, tmp_path)
    client, response, body = _signup(application, bootstrap=os.environ["MM_BOOTSTRAP_TOKEN"])
    h = _team_headers(response)
    assert client.post("/api/auth/password", headers=h, json={"current_password": "typo-" + "x" * 12,
                                                              "new_password": fresh_password()}).status_code == 403
    new = fresh_password()
    changed = client.post("/api/auth/password", headers=h, json={"current_password": body["password"], "new_password": new})
    assert changed.status_code == 200
    with get_db().transaction() as conn:
        assert repo.attempts(conn, "email:" + body["email"], "login_failure", 900) == 0


# ------------------------------------------------------------------------------------------- 8. brain-response paths

def test_brain_plan_reads_only_allowed_folders(tmp_path):
    from app.services import brain_response as br
    run = tmp_path / "run"
    run.mkdir()
    (run / "ad.mp4").write_bytes(b"\x00fake")
    secret = tmp_path / "private.mp4"
    secret.write_bytes(b"\x00private")
    roots = [str(run)]
    kind, src, reason = br.plan({"video": "ad.mp4"}, str(run), roots)
    assert reason is None and src == os.path.realpath(run / "ad.mp4")
    outside = br.plan({"video": str(secret)}, str(run), roots)
    dotted = br.plan({"video": "../private.mp4"}, str(run), roots)
    missing = br.plan({"video": "nothing-here.mp4"}, str(run), roots)
    assert outside[1] is None and dotted[1] is None and missing[1] is None
    assert outside[2] == dotted[2] == missing[2]                       # one reason: existence is not revealed
    assert str(secret) not in outside[2]
    (run / "link.mp4").symlink_to(secret)
    assert br.plan({"video": "link.mp4"}, str(run), roots)[1] is None
    assert br.plan({"video": str(secret)}, str(run))[1] == str(secret)   # the local CLI (no roots) is unchanged


def test_brain_route_limits_paths_by_caller(app, monkeypatch, tmp_path):
    from app.api import market
    from app.services import brain_response as br
    sim = tmp_path / "sim"
    sim.mkdir()
    monkeypatch.setattr(market, "_sim_dir", lambda sid: str(sim))
    monkeypatch.setenv("MM_BRAIN_RESPONSE_URL", "http://127.0.0.1:9")
    seen = {}

    def fake_run(creatives, run_dir, base_dir=None, progress=None, cfg=None, log=None, allowed_roots=None):
        seen["roots"] = allowed_roots
        return {"ok": 0}

    monkeypatch.setattr(br, "run", fake_run)
    monkeypatch.setattr(market, "_start", lambda kind, sid, work, *a, **k: (work(lambda d, t: None), "task_x")[1])
    body = {"simulation_id": "sim_x", "creatives": [{"id": "a", "video": "/etc/hostname"}]}
    remote = app.test_client()
    remote.environ_base.update(REMOTE)
    assert remote.post("/api/simulation/brain-response", json=body).status_code == 200
    assert seen["roots"] == []                                       # a remote caller's paths are never read
    local = app.test_client()
    assert local.post("/api/simulation/brain-response", json=body).status_code == 200
    assert str(sim) in seen["roots"] and any(r.endswith("scenarios") for r in seen["roots"])
    assert "/" not in seen["roots"] and "/etc" not in seen["roots"]
    forwarded = local.post("/api/simulation/brain-response", json=body, headers={"X-Forwarded-For": "198.51.100.4"})
    assert forwarded.status_code == 200 and seen["roots"] == []
    (sim / "feed_test.json").write_text(json.dumps({"creatives": [{"id": "a", "video": "ad.mp4"}]}))
    assert remote.post("/api/simulation/brain-response", json={"simulation_id": "sim_x"}).status_code == 200
    assert str(sim) in seen["roots"]                                 # the run's own media stays readable


def test_job_replay_keeps_whether_the_caller_was_local(app):
    from app.jobs import replay
    with app.test_request_context("/api/x", method="POST", json={}, environ_base=REMOTE):
        assert replay.request_payload()["local"] is False
    with app.test_request_context("/api/x", method="POST", json={}, environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        assert replay.request_payload()["local"] is True


# ------------------------------------------------------------------------------------------- 10. job workspaces

def test_job_workspace_comes_from_the_caller_not_the_header(app, monkeypatch):
    from flask import g

    from app import auth, jobs
    with get_db().transaction() as conn:
        user = repo.create_user(conn, "owner@example.test", "Owner", "x")
        real = repo.create_workspace(conn, "Real", user["id"])["id"]
    with app.test_request_context("/api/simulation/start", method="POST", headers={"X-MM-Workspace": real},
                                  json={"workspace_id": real}):
        assert jobs._workspace() == "local"                           # no token: a header names nothing
    with app.test_request_context("/api/x", method="POST", headers={"X-MM-Workspace": "other"}):
        g.mm_scope = auth.Scope(user_id=user["id"], workspace_id=real, role="editor", via="session", runs=frozenset())
        assert jobs._workspace() == real                              # a session: its own workspace only
        g.mm_scope = auth.Scope(user_id=repo.LOCAL_USER, workspace_id=repo.LOCAL_WORKSPACE, role="owner", via="local")
        assert jobs._workspace() == "local"
    monkeypatch.setenv("MM_API_AUTH_TOKEN", "k" * 40)
    bearer = {"Authorization": "Bearer " + "k" * 40}
    with app.test_request_context("/api/x", method="POST", headers={**bearer, "X-MM-Workspace": real}):
        assert jobs._workspace() == real                              # a token caller may name a real workspace
    with app.test_request_context("/api/x", method="POST", headers={**bearer, "X-MM-Workspace": "made-up"}):
        assert jobs._workspace() == "local"
    with app.test_request_context("/api/x", method="POST", headers={"Authorization": "Bearer wrong",
                                                                     "X-MM-Workspace": real}):
        assert jobs._workspace() == "local"


def test_workspace_limit_holds_when_headers_vary(app, monkeypatch, tmp_path):
    from app.jobs.limits import Limits, parse
    from app import jobs
    names = set()
    for n in range(5):
        with app.test_request_context("/api/x", method="POST", headers={"X-MM-Workspace": f"spread-{n}"}):
            names.add(jobs._workspace())
    assert names == {"local"}
    limits = Limits(provider=parse("", 0), workspace=parse("local=1", 2), lane=parse("", 0))
    running = {"provider": {}, "workspace": {"local": 1}, "lane": {}}
    assert "workspace local" in limits.allows({"provider": "", "workspace": names.pop(), "lane": "default"}, running)


# ------------------------------------------------------------------------------------------- 11. brain sidecar

def _load_sidecar():
    import importlib.util
    spec = importlib.util.spec_from_file_location("tribe_server_hardening", BACKEND / "brain_sidecar" / "tribe_server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tokenless_sidecar_refuses_cross_site_and_non_json_posts():
    ts = _load_sidecar()

    class Predictor:
        model_id, loaded = "fake", True

        def device(self):
            return "cpu"

        def predict(self, kind, path):
            raise AssertionError("never reached in this test")

    srv = ts.make_server("127.0.0.1", 0, Predictor(), lambda: ([], [], []), token="")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/predict"

    def post(body, headers):
        req = urllib.request.Request(url, data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    try:
        body = json.dumps({"kind": "nope"}).encode()
        assert post(body, {"Content-Type": "text/plain"}) == 415
        assert post(body, {"Content-Type": "application/x-www-form-urlencoded"}) == 415
        assert post(body, {"Content-Type": "application/json", "Origin": "https://attacker.example"}) == 403
        assert post(body, {"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"}) == 403
        assert post(body, {"Content-Type": "application/json", "Accept": "application/json"}) == 400   # reaches the body check
    finally:
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------------------------------- 9. Docker context

def _dockerignore_excludes(rules, path):
    """Docker's rules: the last matching pattern wins; `!` re-includes; `**` spans folders; a match on a parent
    folder excludes what is inside it."""
    def regex(pattern):
        out, i = "", 0
        while i < len(pattern):
            if pattern.startswith("**/", i):
                out, i = out + "(?:.*/)?", i + 3
            elif pattern.startswith("**", i):
                out, i = out + ".*", i + 2
            elif pattern[i] == "*":
                out, i = out + "[^/]*", i + 1
            elif pattern[i] == "?":
                out, i = out + "[^/]", i + 1
            else:
                out, i = out + re.escape(pattern[i]), i + 1
        return re.compile(out + "$")

    parts = path.split("/")
    candidates = ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
    excluded = False
    for rule in rules:
        negate = rule.startswith("!")
        pattern = regex(rule[1:] if negate else rule)
        if any(pattern.match(c) for c in candidates):
            excluded = not negate
    return excluded


def test_docker_context_leaves_out_every_secret_env_file():
    rules = [ln.strip() for ln in (REPO / ".dockerignore").read_text().splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    secret = [".env", ".env.local", ".env.production", ".env.codex", ".env.claude", ".env.gemini", ".env.antigravity",
              ".env.chatgpt", ".env.development.local", "backend/.env", "backend/.env.codex",
              "backend/memory_sidecar/.env.local"]
    for path in secret:
        assert _dockerignore_excludes(rules, path), path
    for path in (".env.example", ".env.production.example", "backend/app/config.py", "backend/run.py", "Dockerfile"):
        assert not _dockerignore_excludes(rules, path), path
    # every secret env file the repository's .gitignore names stays out of the image too
    for line in (REPO / ".gitignore").read_text().splitlines():
        name = line.strip()
        if name.startswith(".env") and "*" not in name and not name.endswith(".example"):
            assert _dockerignore_excludes(rules, name), name
