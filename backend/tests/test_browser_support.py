"""Browser preview readiness and the in-app install: who may start it, fixed argv, one at a time, job progress,
process-group cleanup, and what other callers may see.

Nothing here downloads Playwright or Chromium: the command runner and the readiness checks are fakes, except the
runner tests, which start small Python processes.
"""
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from app import create_app, jobs
from app.api import setup
from app.services import browser_support as support
from test_accounts_auth import ORIGIN, REMOTE, TOKEN, headers, person, team_app  # noqa: F401
from test_team_permissions import team  # noqa: F401

H = {"X-Setup-Token": "support-test"}
NOT_READY = {"ready": False, "package": False, "chromium": False, "sandbox": None, "problem": "package",
             "reason": support.REASONS["package"], "command": support.MANUAL_COMMAND, "download_mb": 305,
             "checked_at": 0}
READY = {**NOT_READY, "ready": True, "problem": "", "reason": support.REASONS["ready"]}
REAL_VENV_READY = support.venv_ready
SYNC = ["/fake/bin/uv", "sync", "--locked", "--extra", "browser", "--inexact", "--no-dev", "--no-python-downloads"]
DRY = [*SYNC, "--dry-run"]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    support.forget_status()
    monkeypatch.setattr(support, "_stopping", False)
    monkeypatch.setattr(support, "STATE_DIR", tmp_path / "install-state")
    monkeypatch.delenv("MM_ALLOW_BROWSER_INSTALL", raising=False)
    monkeypatch.setattr(support.shutil, "which", lambda name: None if name == "google-chrome" else f"/fake/bin/{name}")
    monkeypatch.setattr(support, "venv_ready", lambda: None)
    jobs.stop_runner(timeout=5)
    yield
    jobs.stop_runner(timeout=5)
    support.forget_status()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(setup, "SETUP_TOKEN", "support-test")
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


@pytest.fixture
def fake_runner(monkeypatch):
    """Records every argv and replays canned output; `gate` holds a step open until the test releases it."""
    calls, gate = [], threading.Event()
    plan = ["Would install 3 packages", " + greenlet==3.5.6", " + playwright==1.64.0", " + pyee==14.0.0"]
    gate.set()

    def run(argv, cwd, env, on_line, should_stop, timeout_s=0):
        calls.append({"argv": list(argv), "cwd": cwd, "env": dict(env)})
        if "--dry-run" in argv:
            for line in plan:
                on_line(line)
            return 0
        if "playwright" in argv:
            for line in ("Downloading Chromium 140.0 (playwright build v1234)", "|■■■■■     |  50% of 170 MiB",
                         "|■■■■■■■■■■| 100% of 170 MiB", "Chromium downloaded"):
                on_line(line)
        else:
            on_line("\x1b[1mResolved 120 packages\x1b[0m")
            while not gate.wait(0.05):
                if should_stop():
                    raise InterruptedError("cancelled")
            on_line("Installed 3 packages in 64ms")
            for line in plan[1:]:
                on_line(line)
        return 0

    monkeypatch.setattr(support, "run_command", run)
    return calls, gate, plan


def failing_runner(monkeypatch, *lines, code=2):
    seen = []

    def run(argv, cwd, env, on_line, should_stop, timeout_s=0):
        seen.append(list(argv))
        for line in lines:
            on_line(line)
        return code

    monkeypatch.setattr(support, "run_command", run)
    return seen


def wait_for(client, job_id, states=("succeeded", "failed", "cancelled"), headers_=H, timeout=60, step=None):
    """Poll until the install reaches one of `states` (and, when given, has written progress for `step`)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/workspace/browser/support/install/{job_id}", headers=headers_).json["data"]
        if data["state"] in states and (step is None or data["step"] == step):
            return data
        time.sleep(0.05)
    raise AssertionError(f"install {job_id} did not reach {states}: {data}")


def start(client, headers_=H):
    response = client.post("/api/workspace/browser/support/install", headers=headers_, json={"confirm": True})
    assert response.status_code == 202, response.json
    return response.json["data"]["job_id"]


# ---------------------------------------------------------------------------------------------- status

def test_status_reports_each_missing_piece_in_plain_words(monkeypatch):
    present = {"package": False, "chromium": False}
    monkeypatch.setattr(support, "package_present", lambda: present["package"])
    monkeypatch.setattr(support, "chromium_present", lambda: present["chromium"])
    monkeypatch.setattr(support, "sandbox_probe", lambda: "sandbox")
    first = support.status()
    assert not first["ready"] and first["problem"] == "package" and "Playwright" in first["reason"]
    assert first["download_mb"] == support.PACKAGE_MB + support.CHROMIUM_MB
    assert "uv sync --locked --extra browser --inexact --no-dev" in first["command"]
    assert "playwright install chromium" in first["command"]
    present["package"] = True
    second = support.status(refresh=True)
    assert second["problem"] == "chromium" and second["download_mb"] == support.CHROMIUM_MB
    present["chromium"] = True
    third = support.status(refresh=True)
    assert third["problem"] == "sandbox" and third["sandbox"] is False and "sandbox" in third["reason"]


def test_status_is_cached_and_the_launch_check_runs_at_most_every_30_seconds(monkeypatch):
    probes = []
    monkeypatch.setattr(support, "package_present", lambda: True)
    monkeypatch.setattr(support, "chromium_present", lambda: True)
    monkeypatch.setattr(support, "sandbox_probe", lambda: probes.append(1))
    for _ in range(5):
        assert support.status()["ready"] is True
    assert len(probes) == 1
    support._status_cache["at"] = 0           # status cache expired, the launch check is still fresh
    support.status()
    assert len(probes) == 1
    for _ in range(10):                       # asked-for refreshes inside 30 s do not launch Chromium again
        support.status(refresh=True)
    assert len(probes) == 1
    support._probe_cache["at"] -= support.PROBE_MIN_GAP_S + 1
    support.status(refresh=True)
    assert len(probes) == 2


def test_a_running_launch_check_does_not_block_cached_status(monkeypatch):
    release, entered = threading.Event(), threading.Event()
    monkeypatch.setattr(support, "package_present", lambda: True)
    monkeypatch.setattr(support, "chromium_present", lambda: True)
    monkeypatch.setattr(support, "sandbox_probe", lambda: None)
    support.status()                                            # cache filled

    def slow_probe():
        entered.set()
        release.wait(10)
    monkeypatch.setattr(support, "sandbox_probe", slow_probe)
    support._probe_cache["at"] -= support.PROBE_MIN_GAP_S + 1
    worker = threading.Thread(target=support.status, kwargs={"refresh": True})
    worker.start()
    assert entered.wait(5)
    started = time.monotonic()
    assert support.status()["ready"] is True                    # served from the cache while Chromium "launches"
    assert time.monotonic() - started < 1
    release.set()
    worker.join(5)


def test_status_endpoint_needs_the_local_token_and_says_who_may_install(client, monkeypatch):
    asked = []
    monkeypatch.setattr(support, "status", lambda refresh=False: asked.append(refresh) or dict(NOT_READY))
    assert client.get("/api/workspace/browser/support").status_code == 403
    response = client.get("/api/workspace/browser/support?refresh=1", headers=H)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    data = response.json["data"]
    assert data["ready"] is False and data["install"] == {"allowed": True, "reason": ""}
    assert data["install_job"] is None and asked == [True]
    monkeypatch.setenv("MM_ALLOW_BROWSER_INSTALL", "0")
    data = client.get("/api/workspace/browser/support?refresh=1", headers=H).json["data"]
    assert data["install"]["allowed"] is False and "turned off" in data["install"]["reason"]
    assert asked[-1] is False                                   # refresh only for callers who may install


# ---------------------------------------------------------------------------------------------- who may install

def test_local_loopback_installs_with_fixed_argv_and_progress(client, monkeypatch, fake_runner):
    calls, _, _ = fake_runner
    monkeypatch.setattr(support, "status", lambda refresh=False: READY if refresh else dict(NOT_READY))
    monkeypatch.setenv("LLM_API_KEY", "sk-should-not-reach-the-installer")
    response = client.post("/api/workspace/browser/support/install", headers=H,
                           json={"confirm": True, "argv": ["rm", "-rf", "/"]})
    assert response.status_code == 400                          # nothing but the confirmation is accepted
    job_id = start(client)
    done = wait_for(client, job_id)
    assert done["state"] == "succeeded" and done["progress"] == 100 and done["status"]["ready"] is True
    assert [c["argv"] for c in calls] == [DRY, SYNC, ["/fake/bin/uv", "run", "--no-sync", "python", "-m", "playwright",
                                                 "install", "chromium"]]
    assert all(c["cwd"] == str(support.BACKEND_DIR) for c in calls)
    assert all("LLM_API_KEY" not in c["env"] for c in calls)
    assert "Resolved 120 packages" in done["lines"]             # colour codes removed
    assert any("100% of 170 MiB" in line for line in done["lines"])
    assert done["lines"][0].startswith("$ uv sync --locked")
    job = jobs.get(job_id)
    assert job["kind"] == support.JOB_KIND and job["spends"] == 0 and job["lane"] == support.LANE


def test_remote_callers_are_refused_in_local_mode(client, monkeypatch, fake_runner):
    calls, _, _ = fake_runner
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    remote = client.post("/api/workspace/browser/support/install", headers=H, json={"confirm": True},
                         environ_base=REMOTE)
    assert remote.status_code == 403 and "this computer" in remote.json["error"]
    no_token = client.post("/api/workspace/browser/support/install", json={"confirm": True})
    assert no_token.status_code == 403
    cross_site = client.post("/api/workspace/browser/support/install", headers={**H, "Origin": "https://evil.example"},
                             json={"confirm": True})
    assert cross_site.status_code == 403
    assert calls == []


def test_disabled_by_the_operator_even_on_this_computer(client, monkeypatch, fake_runner):
    calls, _, _ = fake_runner
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    monkeypatch.setenv("MM_ALLOW_BROWSER_INSTALL", "0")
    response = client.post("/api/workspace/browser/support/install", headers=H, json={"confirm": True})
    assert response.status_code == 403 and response.json["code"] == "install_disabled"
    assert "turned off" in response.json["error"]
    assert calls == []


def test_confirmation_is_required(client, monkeypatch, fake_runner):
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    for body in (None, {}, {"confirm": "yes"}, {"confirm": False}, []):
        assert client.post("/api/workspace/browser/support/install", headers=H, json=body).status_code == 400
    assert fake_runner[0] == []


def test_team_mode_is_off_by_default_and_never_open_to_signed_in_members(team, monkeypatch):
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    started = []
    monkeypatch.setattr(support, "start_install", lambda: started.append(1) or {"job_id": "job-1", "started": True})
    monkeypatch.setattr(support, "install_progress", lambda job_id, detailed=True: {"job_id": job_id, "state": "queued"})
    owner, oh = team["owner"]
    assert support.install_enabled() is False                   # MM_ACCOUNTS=on and nothing set
    off = owner.post("/api/workspace/browser/support/install", headers=oh, json={"confirm": True})
    assert off.status_code == 403 and off.json["code"] == "install_disabled"
    monkeypatch.setenv("MM_ALLOW_BROWSER_INSTALL", "1")
    for role in ("owner", "editor", "viewer"):                  # a session is never enough, whatever the role
        member, mh = team[role]
        assert member.post("/api/workspace/browser/support/install", headers=mh, json={"confirm": True}).status_code == 403
        seen = member.get("/api/workspace/browser/support", headers=mh).json["data"]
        assert seen["install"]["allowed"] is False and "computer that runs MarketMirror" in seen["install"]["reason"]
    assert started == []
    local = team["app"].test_client()                           # this computer with the setup token still may
    assert local.post("/api/workspace/browser/support/install", headers={"X-Setup-Token": TOKEN},
                      json={"confirm": True}).status_code == 202
    assert started == [1]


def test_install_is_offered_only_from_a_writable_backend_venv(client, monkeypatch, fake_runner):
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    monkeypatch.setattr(support, "venv_ready", lambda: "The server cannot write to backend/.venv.")
    seen = client.get("/api/workspace/browser/support", headers=H).json["data"]
    assert seen["install"] == {"allowed": False, "reason": "The server cannot write to backend/.venv."}
    refused = client.post("/api/workspace/browser/support/install", headers=H, json={"confirm": True})
    assert refused.status_code == 403 and fake_runner[0] == []


def test_venv_check_names_another_interpreter_and_a_read_only_venv(monkeypatch, tmp_path):
    monkeypatch.setattr(support, "BACKEND_DIR", tmp_path)
    venv = tmp_path / ".venv"
    (venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
    monkeypatch.setattr(sys, "prefix", "/usr")
    assert "does not run from backend/.venv" in REAL_VENV_READY()
    monkeypatch.setattr(sys, "prefix", str(venv))
    assert REAL_VENV_READY() is None
    monkeypatch.setattr(support.os, "access", lambda path, mode: Path(path).name != "site-packages")
    assert "cannot write" in REAL_VENV_READY()
    monkeypatch.undo()
    monkeypatch.setattr(support, "BACKEND_DIR", tmp_path)
    monkeypatch.setattr(sys, "prefix", str(venv))
    (venv / "lib" / "python3.12" / "site-packages").rmdir()
    assert "no site-packages" in REAL_VENV_READY()             # nothing to check is a refusal, not a pass


# ---------------------------------------------------------------------------------------------- what others see

def test_output_and_errors_only_for_callers_who_may_install(team, monkeypatch):
    monkeypatch.setenv("MM_ALLOW_BROWSER_INSTALL", "1")
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    failing_runner(monkeypatch, "Using CPython at /home/someone/.local/python", "error: index pypi.internal failed")
    local, lh = team["app"].test_client(), {"X-Setup-Token": TOKEN}
    job_id = start(local, lh)
    done = wait_for(local, job_id, headers_=lh)
    assert done["state"] == "failed" and any("/home/someone" in line for line in done["lines"])
    viewer, vh = team["viewer"]
    seen = viewer.get(f"/api/workspace/browser/support/install/{job_id}", headers=vh).json["data"]
    assert seen["state"] == "failed" and seen["lines"] == [] and seen["error"] == "The install did not finish."
    status = viewer.get("/api/workspace/browser/support", headers=vh).json["data"]
    assert status["install_job"]["lines"] == [] and "pypi.internal" not in str(status)
    assert viewer.post(f"/api/workspace/browser/support/install/{job_id}/cancel", headers=vh).status_code == 403


def test_clean_line_drops_credentials_colour_and_length():
    line = support.clean_line("\x1b[32mGET https://deploy:s3cret@pypi.example.com/simple/ and git+ssh://git@host/x\x1b[0m")
    assert "s3cret" not in line and "deploy" not in line and "git@" not in line
    assert "https://pypi.example.com/simple/" in line
    assert len(support.clean_line("x" * 5000)) == 300


def test_install_env_drops_model_keys_and_uv_env_files(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("UV_CACHE_DIR", "/tmp/uv")
    monkeypatch.setenv("UV_ENV_FILE", "../.env")
    monkeypatch.setenv("UV_PUBLISH_TOKEN", "pypi-secret")
    for name in ("UV_PROJECT_ENVIRONMENT", "UV_PROJECT", "UV_PYTHON", "UV_WORKING_DIR"):
        monkeypatch.setenv(name, "/somewhere/else")
    env = support.install_env()
    assert not {"UV_PROJECT_ENVIRONMENT", "UV_PROJECT", "UV_PYTHON", "UV_WORKING_DIR"} & set(env)
    assert "LLM_API_KEY" not in env and "ANTHROPIC_API_KEY" not in env and env["UV_CACHE_DIR"] == "/tmp/uv"
    assert "UV_ENV_FILE" not in env and "UV_PUBLISH_TOKEN" not in env and "PATH" in env


# ---------------------------------------------------------------------------------------------- the job

def test_one_install_at_a_time_and_progress_while_running(client, monkeypatch, fake_runner):
    calls, gate, _ = fake_runner
    gate.clear()
    monkeypatch.setattr(support, "status", lambda refresh=False: READY if refresh else dict(NOT_READY))
    first = start(client)
    running = wait_for(client, first, states=("running",), step=1)
    assert running["step"] == 1 and running["label"] == "Installing the browser add-on"
    second = client.post("/api/workspace/browser/support/install", headers=H, json={"confirm": True}).json["data"]
    assert second["job_id"] == first and second["started"] is False
    status = client.get("/api/workspace/browser/support", headers=H).json["data"]
    assert status["install_job"]["job_id"] == first
    gate.set()
    assert wait_for(client, first)["state"] == "succeeded"
    assert len(calls) == 3                                       # dry run, sync, Chromium: the second request added none


def test_failed_step_stops_and_reports_plainly(client, monkeypatch):
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    seen = failing_runner(monkeypatch, "error: Failed to download playwright")
    job_id = start(client)
    done = wait_for(client, job_id)
    assert done["state"] == "failed" and len(seen) == 1
    assert done["error"].startswith("Installing the browser add-on failed (exit code 2)")
    assert "error: Failed to download playwright" in done["lines"]
    later = client.get("/api/workspace/browser/support", headers=H).json["data"]   # a reloaded page still says why
    assert later["install_job"]["job_id"] == job_id and later["install_job"]["state"] == "failed"
    monkeypatch.setattr(support, "status", lambda refresh=False: READY)
    assert client.get("/api/workspace/browser/support", headers=H).json["data"]["install_job"] is None


def test_a_stale_lock_file_fails_with_the_manual_command(client, monkeypatch):
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    failing_runner(monkeypatch, "error: The lockfile at `uv.lock` needs to be updated, but `--locked` was provided.")
    done = wait_for(client, start(client))
    assert done["state"] == "failed" and "uv.lock does not match pyproject.toml" in done["error"]
    assert support.MANUAL_COMMAND in done["error"]


def test_the_output_kept_in_memory_is_bounded(client, monkeypatch):
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    failing_runner(monkeypatch, *[f"line {i}" for i in range(5000)])
    done = wait_for(client, start(client))
    assert len(done["lines"]) == support.MAX_LINES and done["lines"][-1] == "line 4999"


def test_cancel_endpoint_stops_the_running_step(client, monkeypatch, fake_runner):
    _, gate, _ = fake_runner
    gate.clear()
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    job_id = start(client)
    wait_for(client, job_id, states=("running",), step=1)
    assert client.post(f"/api/workspace/browser/support/install/{job_id}/cancel", environ_base=REMOTE,
                       headers=H).status_code == 403
    response = client.post(f"/api/workspace/browser/support/install/{job_id}/cancel", headers=H)
    assert response.status_code == 200
    assert wait_for(client, job_id)["state"] == "cancelled"
    assert client.post("/api/workspace/browser/support/install/nope/cancel", headers=H).status_code == 404
    assert support._install_lock.acquire(blocking=False)
    support._install_lock.release()


def test_installed_google_chrome_skips_the_chromium_download(client, monkeypatch, fake_runner):
    calls, _, _ = fake_runner
    monkeypatch.setattr(support.shutil, "which", lambda name: f"/fake/bin/{name}")
    monkeypatch.setattr(support, "status", lambda refresh=False: READY if refresh else dict(NOT_READY))
    done = wait_for(client, start(client))
    assert done["state"] == "succeeded" and done["steps"] == 1
    assert [c["argv"] for c in calls] == [DRY, SYNC]
    assert any("Google Chrome is installed" in line for line in done["lines"])


def test_a_venv_behind_the_lock_stops_before_any_package_moves(client, monkeypatch, fake_runner):
    calls, _, plan = fake_runner
    plan[:] = ["Would uninstall 1 package", " - idna==3.6", " + idna==3.20", " + pyee==14.0.0"]
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    done = wait_for(client, start(client))
    assert done["state"] == "failed" and [c["argv"] for c in calls] == [DRY]   # the real sync never ran
    assert "would also change packages the running server uses" in done["error"]
    assert "- idna==3.6" in done["error"] and support.MANUAL_COMMAND in done["error"]


def test_the_plan_check_reads_every_change_line_or_refuses():
    allowed = {"playwright", "greenlet", "pyee", "typing-extensions"}
    good = ["Would download 2 packages", "Would install 3 packages", " + greenlet==3.5.6", " + playwright==1.64.0",
            " + pyee==14.0.0"]
    assert support.unsafe_changes(good, allowed, need_playwright=True) == []
    assert support.unsafe_changes(["Resolved 207 packages", "Would make no changes"], allowed) == []
    # a URL, path or git source is never safe, even under an allowed name
    for source in (" + pyee @ file:///tmp/pyee", " + pyee @ git+https://github.com/x/pyee@abc"):
        problems = support.unsafe_changes(["Would install 1 package", source], allowed)
        assert problems == [source.strip()]
    # a change line in a form the app does not read
    assert any("cannot read" in p for p in support.unsafe_changes(["Would install 1 package", " + pyee (14.0.0)"], allowed))
    # empty output, or a format with no counts at all
    assert support.unsafe_changes([], allowed) == ["uv's dry run did not say what it would change"]
    assert "uv's dry run did not say what it would change" in support.unsafe_changes(["Planned 1 change", "Add pyee 14.0.0"], allowed)
    # counts that disagree with the listed lines
    assert any("would install 3 packages but listed 1" in p for p in support.unsafe_changes(
        ["Would install 3 packages", " + pyee==14.0.0"], allowed))
    assert any("would uninstall 0 packages but listed 1" in p for p in support.unsafe_changes(
        ["Would install 1 package", " - idna==3.6", " + pyee==14.0.0"], allowed))
    # Playwright missing but not planned
    assert support.unsafe_changes(["Would install 1 package", " + pyee==14.0.0"], allowed, need_playwright=True) == [
        "the plan does not install playwright"]
    assert support.unsafe_changes(["Would make no changes"], allowed, need_playwright=True) == [
        "the plan does not install playwright"]


def test_the_sync_may_not_do_more_than_its_plan():
    plan = ["Would install 1 package", " + pyee==14.0.0"]
    assert support.beyond_plan(["Installed 1 package in 5ms", " + pyee==14.0.0"], plan) == []
    assert support.beyond_plan(["Installed 2 packages in 5ms", " + pyee==14.0.0", " + idna==3.20"], plan) == [
        "+ idna==3.20"]
    assert support.beyond_plan([" ? weird", " + pyee==14.0.0"], plan) == []
    assert support.beyond_plan([" + pyee (14.0.0)"], plan) == ["a line uv printed that the app cannot read: + pyee (14.0.0)"]


def test_a_sync_that_does_more_than_planned_fails_the_install(client, monkeypatch, fake_runner):
    calls, _, plan = fake_runner
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))

    def run(argv, cwd, env, on_line, should_stop, timeout_s=0):
        calls.append({"argv": list(argv)})
        lines = plan if "--dry-run" in argv else ["Installed 4 packages in 1s", *plan[1:], " + idna==3.20"]
        for line in lines:
            on_line(line)
        return 0
    monkeypatch.setattr(support, "run_command", run)
    done = wait_for(client, start(client))
    assert done["state"] == "failed" and "changed more than it planned" in done["error"] and "+ idna==3.20" in done["error"]


def test_a_venv_or_lock_that_changes_after_the_check_stops_the_sync(client, monkeypatch, fake_runner):
    calls, _, _ = fake_runner
    monkeypatch.setattr(support, "status", lambda refresh=False: dict(NOT_READY))
    prints = iter(["before", "after"])
    monkeypatch.setattr(support, "environment_fingerprint", lambda: next(prints))
    done = wait_for(client, start(client))
    assert done["state"] == "failed" and "changed while the install was checking them" in done["error"]
    assert [c["argv"] for c in calls] == [DRY]


def test_the_fingerprint_covers_the_lock_and_the_installed_packages(monkeypatch, tmp_path):
    monkeypatch.setattr(support, "BACKEND_DIR", tmp_path)
    site = tmp_path / ".venv" / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)
    (tmp_path / "uv.lock").write_text("a")
    (tmp_path / "pyproject.toml").write_text("p")
    (site / "idna-3.6.dist-info").mkdir()
    first = support.environment_fingerprint()
    assert support.environment_fingerprint() == first
    (site / "idna-3.6.dist-info").rename(site / "idna-3.20.dist-info")
    second = support.environment_fingerprint()
    (tmp_path / "uv.lock").write_text("b")
    assert len({first, second, support.environment_fingerprint()}) == 3


def test_only_adding_playwright_and_what_it_needs_is_safe(tmp_path):
    lock = tmp_path / "uv.lock"
    lock.write_text('[[package]]\nname = "playwright"\ndependencies = [{ name = "greenlet" }, { name = "pyee" }]\n'
                    '[[package]]\nname = "pyee"\ndependencies = [{ name = "typing-extensions" }]\n'
                    '[[package]]\nname = "greenlet"\n[[package]]\nname = "typing-extensions"\n'
                    '[[package]]\nname = "flask"\n')
    allowed = support.playwright_closure(lock)
    assert allowed == {"playwright", "greenlet", "pyee", "typing-extensions"}
    assert support.unsafe_changes(["Would install 2 packages", "+ playwright==1.64.0", " + Typing_Extensions==4.15.0"],
                                  allowed) == []
    assert support.unsafe_changes(["Would uninstall 1 package", "Would install 2 packages", " - typing-extensions==4.9.0",
                                   " + typing-extensions==4.15.0", " + flask==3.1.0", " ~ greenlet==3.5.6"], allowed) == [
        "- typing-extensions==4.9.0", "+ flask==3.1.0", "~ greenlet==3.5.6"]
    (tmp_path / "empty.lock").write_text('[[package]]\nname = "flask"\n')
    with pytest.raises(RuntimeError, match="no playwright"):
        support.playwright_closure(tmp_path / "empty.lock")


def test_download_estimate_counts_only_what_is_missing(monkeypatch):
    monkeypatch.setattr(support, "package_present", lambda: False)
    monkeypatch.setattr(support, "chromium_present", lambda: True)    # an old build on disk: not trusted yet
    assert support.status(refresh=True)["download_mb"] == support.PACKAGE_MB + support.CHROMIUM_MB
    monkeypatch.setattr(support.shutil, "which", lambda name: f"/fake/bin/{name}")
    assert support.status(refresh=True)["download_mb"] == support.PACKAGE_MB


def test_no_uv_fails_with_a_way_forward(monkeypatch):
    monkeypatch.setattr(support.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="uv was not found"):
        support.steps()


# ---------------------------------------------------------------------------------------------- the real runner

def test_run_command_streams_lines_without_a_shell():
    lines = []
    code = support.run_command([sys.executable, "-c", "print('one'); print('two;rm -rf /')"], ".", {"PATH": ""},
                               lines.append, lambda: False)
    assert code == 0 and lines == ["one", "two;rm -rf /"]


def test_run_command_reads_long_output_in_bounded_pieces():
    lines = []
    code = support.run_command([sys.executable, "-c", "import sys; sys.stdout.write('y' * 30000); sys.stdout.flush()"],
                               ".", {}, lines.append, lambda: False)
    assert code == 0 and "".join(lines) == "y" * 30000
    assert len(lines) >= 4 and max(map(len, lines)) <= support.READ_LIMIT


def test_run_command_stops_on_cancel_and_timeout():
    sleeper = [sys.executable, "-c", "import time; print('start', flush=True); time.sleep(30)"]
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    started = time.time()
    with pytest.raises(InterruptedError):
        support.run_command(sleeper, ".", {}, lambda line: None, stop.is_set)
    with pytest.raises(TimeoutError):
        support.run_command(sleeper, ".", {}, lambda line: None, lambda: False, timeout_s=0.5)
    assert time.time() - started < 10


def _alive(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        return state not in ("Z", "X")
    except (FileNotFoundError, ProcessLookupError):
        return False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc to tell a reaped process")
@pytest.mark.parametrize("how", ["cancel", "timeout"])
def test_stopping_a_step_also_ends_the_processes_it_started(tmp_path, how):
    """uv starts the Playwright download (and build hooks) as children: they must not outlive a cancel or timeout."""
    pid_file = tmp_path / "grandchild.pid"
    script = ("import subprocess, sys, time\n"
              "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
              f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
              "print('started', flush=True)\n"
              "time.sleep(60)\n")
    stop = threading.Event()
    started = []

    def on_line(line):
        started.append(line)
        if how == "cancel":
            stop.set()
    expected = InterruptedError if how == "cancel" else TimeoutError
    with pytest.raises(expected):
        support.run_command([sys.executable, "-c", script], str(tmp_path), dict(os.environ), on_line, stop.is_set,
                            timeout_s=60 if how == "cancel" else 2)
    grandchild = int(pid_file.read_text())
    deadline = time.time() + 5
    while _alive(grandchild) and time.time() < deadline:
        time.sleep(0.05)
    assert started == ["started"] and not _alive(grandchild)


def test_a_cancelled_step_never_leaves_its_output_reader_blocked():
    flood = [sys.executable, "-c", "import sys\nfor i in range(200000): print('line', i)\nimport time; time.sleep(30)"]
    seen = []
    with pytest.raises(InterruptedError):
        support.run_command(flood, ".", {}, seen.append, lambda: len(seen) >= 1)
    deadline = time.time() + 5
    while any(t.name == "browser-install-output" for t in threading.enumerate()) and time.time() < deadline:
        time.sleep(0.05)
    assert not any(t.name == "browser-install-output" for t in threading.enumerate())


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc to tell a reaped process")
def test_server_shutdown_ends_a_running_step_and_its_children(tmp_path):
    """The step runs in its own session, so the server's Ctrl+C never reaches it: shutdown and atexit end it."""
    pid_file = tmp_path / "grandchild.pid"
    script = ("import subprocess, sys, time\n"
              "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
              f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
              "print('started', flush=True)\n"
              "time.sleep(60)\n")
    started, outcome = threading.Event(), {}

    def run():
        try:
            outcome["code"] = support.run_command([sys.executable, "-c", script], str(tmp_path), dict(os.environ),
                                                  lambda line: started.set(), lambda: False)
        except Exception as error:  # noqa: BLE001
            outcome["error"] = error
    worker = threading.Thread(target=run)
    worker.start()
    assert started.wait(10)
    assert support.stop_running_installs() == 1                  # what run.py's shutdown and atexit call
    worker.join(10)
    grandchild = int(pid_file.read_text())
    deadline = time.time() + 5
    while _alive(grandchild) and time.time() < deadline:
        time.sleep(0.05)
    assert not _alive(grandchild) and not worker.is_alive() and support._running == {}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc to tell a reaped process")
def test_interpreter_exit_ends_a_running_step(tmp_path):
    """Ctrl+C on the dev server ends the interpreter normally: the atexit hook stops the install it leaves behind."""
    pid_file = tmp_path / "step.pid"
    program = f"""
import sys, threading, time
sys.path.insert(0, {str(support.BACKEND_DIR)!r})
from app.services import browser_support as support
def run():
    support.run_command([sys.executable, '-c', 'import time; time.sleep(60)'], '.', {{}}, lambda line: None, lambda: False)
threading.Thread(target=run, daemon=True).start()
deadline = time.time() + 10
while not support._running and time.time() < deadline:
    time.sleep(0.05)
open({str(pid_file)!r}, 'w').write(str(next(iter(support._running))))
sys.exit(0)
"""
    support.subprocess.run([sys.executable, "-c", program], cwd=str(support.BACKEND_DIR), timeout=60, check=True,
                           capture_output=True)
    step = int(pid_file.read_text())
    deadline = time.time() + 5
    while _alive(step) and time.time() < deadline:
        time.sleep(0.05)
    assert not _alive(step)


def test_no_step_starts_once_shutdown_has_begun(tmp_path):
    """A job thread between the dry run and the sync must not start the sync after the server's cleanup ran."""
    assert support.stop_running_installs() == 0
    with pytest.raises(RuntimeError, match="shutting down"):
        support.run_command([sys.executable, "-c", "print('should not run')"], str(tmp_path), {}, lambda line: None,
                            lambda: False)
    assert support._running == {}


def test_a_step_records_its_group_and_forgets_it_when_done(tmp_path):
    seen = {}

    def on_line(line):
        seen["records"] = sorted(p.name for p in support._state_dir().glob("*.pgid"))
    support.run_command([sys.executable, "-c", "print('hi', flush=True)"], str(tmp_path), {}, on_line, lambda: False)
    assert len(seen["records"]) == (0 if os.name == "nt" else 1)
    assert list(support._state_dir().glob("*.pgid")) == []


@pytest.mark.skipif(os.name == "nt", reason="process groups are Unix; Windows steps die with their Job Object")
def test_leftover_groups_from_a_killed_server_are_ended_on_the_next_start(tmp_path):
    """A group whose server died is recorded on disk; the next install ends it, and only when it still looks like
    ours, so a reused group id is left alone."""
    ours = support.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "playwright"],
                                     start_new_session=True)
    other = support.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        support._state_dir().mkdir(parents=True, exist_ok=True)
        for process in (ours, other):
            (support._state_dir() / f"{process.pid}.pgid").write_text("0")
        (support._state_dir() / "junk.pgid").write_text("0")
        assert support.reap_leftover_groups() == 1
        assert ours.wait(timeout=10) == -int(support.signal.SIGKILL)
        assert other.poll() is None                               # not ours: untouched
        assert list(support._state_dir().glob("*.pgid")) == []
    finally:
        for process in (ours, other):
            if process.poll() is None:
                process.kill()
                process.wait()


# ---------------------------------------------------------------------------------------------- viewports

@pytest.mark.parametrize("viewport", ["watch", ["phone"], {"width": 9000}, 3])
def test_observe_accepts_only_the_three_viewports(client, viewport):
    response = client.post("/api/workspace/browser/observe", headers=H,
                           json={"url": "https://example.com", "viewport": viewport})
    assert response.status_code == 400
