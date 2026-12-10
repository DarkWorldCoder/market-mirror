"""Autopilot for the chat agent, with a fake model, fake tools and an in-test scheduler: no model calls, no network.

What is checked: the plan and its estimate, nothing running before approval, the cap pausing a spend step (and the
spend cap armed at what is left), an out-of-plan step pausing, retry then pause, phase switches, Stop cancelling
jobs, resuming after a restart without spending twice, and workspace isolation (service and API).
"""
import copy
import json
import math
import os
import secrets

import pytest

from app.db import get_db, repo
from app.services.chat_agent import autopilot as A, tools as T
from app.services.chat_agent.model import Reply
from app.utils import spend_cap
from chat_agent_fakes import SIM, FakeAdapter, FakeExecutor

SESSION = "chat-autopilot-01"
WS = repo.LOCAL_WORKSPACE


# ---------------------------------------------------------------------------------------------- fakes

class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class APExecutor(FakeExecutor):
    """FakeExecutor plus background jobs (shared `jobs` dict = the job files that survive a restart)."""

    def __init__(self, results=None, job_tools=(), jobs=None):
        super().__init__(results)
        self.job_tools = set(job_tools)
        self.bg = jobs if jobs is not None else {}
        self.cancelled = []
        self.caps_seen = []
        self.owners = []
        self.killed, self.sims_stopped, self.sim_busy, self.revoked = [], [], False, []

    def call(self, name, args, *, answers=None, allowed_urls=None, approval=None, owner=None):
        self.owners.append((name, copy.deepcopy(owner)))
        self.caps_seen.append((name, copy.deepcopy(spend_cap.status())))
        if name in self.job_tools:
            self.attempts.append((name, copy.deepcopy(args), answers))
            self.calls.append((name, copy.deepcopy(args), answers or approval))
            jid = secrets.token_hex(5)
            value = self.results.get(name, {"stage": "done", "tool": name})
            cfg_name = ((args or {}).get("config") or {}).get("name") or "x"
            self.bg[jid] = {"status": "running", "result": value, "label": name.replace("_", "-"),
                            "args": ["cli", name.replace("_", "-"), f"/fake/home/scenarios/{cfg_name}/market_test.json"],
                            "owner": copy.deepcopy(owner), "pid": 4242}
            return {"job_id": jid, "label": name, "status": "running", "result_path": f"/fake/{jid}.out"}
        return super().call(name, args, answers=answers, allowed_urls=allowed_urls, approval=approval)

    def job_status(self, job_id):
        j = self.bg.get(job_id)
        if j is None:
            return {"error": "unknown job"}
        out = {"job_id": job_id, "status": j["status"], "log_tail": ["working"], "elapsed_s": 1}
        if j["status"] != "running":
            out["result"] = j["result"]
        return out

    def job_pid(self, job_id):
        return None

    def find_jobs(self, since, until):
        """The job files: every background job this fake started (started inside the window asked for)."""
        return [{"id": jid, "label": j["label"], "args": j["args"], "started": since, "status": j["status"],
                 "owner": j.get("owner"), "pid": j.get("pid")} for jid, j in self.bg.items()]

    def job_alive(self, job_id, pid=None):
        j = self.bg.get(job_id)
        if not j:
            return False
        alive = j.get("alive", j["status"] == "running")
        return None if alive is None else bool(alive)

    def kill_job(self, job_id, pid=None):
        self.killed.append(job_id)
        j = self.bg.get(job_id)
        if j is not None and j.get("unkillable") != "always":
            j.update(status="cancelled", alive=False)
        return True

    def stop_simulation(self, owner):
        self.sims_stopped.append(copy.deepcopy(owner))

    def revoke_tokens(self, owner):
        self.revoked.append(copy.deepcopy(owner))

    def simulation_busy(self, owner):
        return self.sim_busy

    def cancel_job(self, job_id, pid=None, wait_s=3.0):
        self.cancelled.append(job_id)
        if job_id in self.bg and not self.bg[job_id].get("unkillable"):
            self.bg[job_id].update(status="cancelled", alive=False)
        return True

    def simulation_people(self, simulation_id):
        return 24


class InlineScheduler:
    """Queue jobs in memory; drain() runs them like the durable queue's worker would."""

    def __init__(self):
        self.svc = None
        self.jobs, self.queue, self.cancelled, self.workspaces = {}, [], [], []
        self.details = {}

    def detail(self, job_id):
        return self.details.get(job_id, {"started_at": 1.0, "message": "failed"})

    def submit(self, plan_id, workspace):
        jid = f"job{len(self.jobs) + 1}"
        self.jobs[jid] = "queued"
        self.queue.append((jid, plan_id))
        self.workspaces.append(workspace)
        return jid

    def drain(self):
        while self.queue:
            jid, plan_id = self.queue.pop(0)
            if self.jobs[jid] != "queued":
                continue
            self.jobs[jid] = "running"
            self.svc.advance(plan_id, jid)
            self.jobs[jid] = "succeeded"

    def status(self, job_id):
        return self.jobs.get(job_id)

    def cancel(self, job_id):
        self.cancelled.append(job_id)
        if self.jobs.get(job_id) == "queued":
            self.jobs[job_id] = "cancelled"


def propose(steps, inputs=None, summary="A plan."):
    return Reply([{"id": "p1", "name": "propose_plan", "arguments": {"steps": steps, "inputs": inputs or [],
                                                                     "summary": summary}}])


def make(steps=None, *, ex=None, script=None, clock=None, sched=None):
    ex = ex or APExecutor()
    sched = sched or InlineScheduler()
    adapter = FakeAdapter(script if script is not None else [propose(steps or [])])
    svc = A.Autopilot(executor_factory=lambda: ex, adapter_factory=lambda mid: adapter, scheduler=sched,
                      clock=clock or Clock())
    sched.svc = svc
    svc._spawn = lambda fn: fn()                    # stop the backend work inline, so tests see it at once
    return svc, ex, sched


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("MM_SPEND_FILE", str(tmp_path / "spend_cap.json"))
    monkeypatch.setattr(A, "BACKOFF_S", 5.0)
    monkeypatch.setattr(A, "STOP_GRACE_S", 20.0)
    get_db()
    yield
    A.stop_ticker()
    A.set_service(None)
    spend_cap.disarm()


def approve(svc, plan_id, body, workspace=WS, user=None):
    """Approve with the plan's current revision (the server requires one)."""
    return svc.approve(plan_id, {"revision": svc.get(plan_id)["revision"], **body}, workspace=workspace, user=user)


def change(svc, plan_id, body, workspace=WS, user=None):
    return svc.change(plan_id, {"revision": svc.get(plan_id)["revision"], **body}, workspace=workspace, user=user)


def create(svc, goal="Test two ads with 30 buyers in India and tell me which to run", workspace=WS):
    return svc.create({"session_id": SESSION, "goal": goal}, workspace=workspace, user=repo.LOCAL_USER)


TEST_STEPS = [
    {"tool": "doctor", "phase": "setup", "args": {}, "why": "check the engine"},
    {"tool": "market_test", "phase": "test",
     "args": {"config": {"name": "ap_ads", "requirement": "Which ad wins?", "auto_personas": 30, "survey": True,
                         "approve_spend": True}}},
    {"tool": "results", "phase": "review", "args": {"run": "ap_ads"}},
]


def spend_steps(ex):
    return [n for n, a, _ in ex.calls if T.classify(n, a)["cost"] == T.SPEND]


# ---------------------------------------------------------------------------------------------- 1. plan and estimate

def test_plan_lists_steps_with_cost_classes_and_the_approval_cards_estimate():
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    assert plan["status"] == A.AWAITING and plan["planner"] == "model"
    assert [s["tool"] for s in plan["steps"]] == ["doctor", "market_test", "results"]
    assert [s["cost"] for s in plan["steps"]] == [T.FREE, T.SPEND, T.FREE]
    assert [s["phase"] for s in plan["steps"]] == ["setup", "test", "review"]
    mt = plan["steps"][1]
    assert "approve_spend" not in mt["args"]["config"]                  # the model never approves spend
    card_plan = ex.spend_plan("market_test", {"config": mt["args"]["config"]})   # what the approval card shows
    assert mt["estimate"]["usd"] == card_plan["usd_estimate"] and mt["estimate"]["calls"] == card_plan["total_calls"]
    assert plan["estimate"]["usd"] == card_plan["usd_estimate"]
    assert plan["default_cap"] == round(math.ceil(card_plan["usd_estimate"] * 1.25 * 100) / 100, 2)
    view = A.view(plan)
    assert view["steps"][1]["simulated"] and view["simulated"] and view["default_cap"] == plan["default_cap"]


def test_missing_inputs_become_one_form_before_approval():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["@input.ad_a", "@input.ad_b"]}}},
             {"tool": "market_test", "phase": "test", "args": {"config": {"name": "x"}}}]
    svc, ex, _ = make(steps)
    plan = create(svc)
    assert plan["status"] == A.NEEDS_INPUT
    names = {f["name"] for f in plan["inputs"]["fields"]}
    assert {"input.ad_a", "input.ad_b", "s2:config.requirement", "s2:config.auto_personas"} <= names
    with pytest.raises(A.PlanError):
        approve(svc, plan["id"], {}, workspace=WS, user=None)
    with pytest.raises(A.PlanError):
        svc.submit_inputs(plan["id"], {"input.ad_a": "Save 2 hours a week"}, workspace=WS)
    plan = svc.submit_inputs(plan["id"], {"input.ad_a": "Save 2 hours a week", "input.ad_b": "Meal plans in 5 min",
                                          "s2:config.requirement": "Which ad?", "s2:config.auto_personas": "40"},
                             workspace=WS)
    assert plan["status"] == A.AWAITING
    assert plan["steps"][1]["estimate"]["people"] == 40                 # the answer feeds the estimate
    assert not ex.calls


def test_refused_interactive_and_settings_steps_are_left_out():
    steps = [{"tool": "provider_setup", "args": {"action": "configure", "provider": "openai"}},
             {"tool": "cli", "args": {"args": ["setup"]}},
             {"tool": "experiment_sync", "args": {"platform": "posthog", "api_url": "https://evil.example"}},
             {"tool": "ask_user", "args": {"fields": []}},
             {"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}}]
    svc, _, _ = make(steps)
    plan = create(svc)
    assert [s["tool"] for s in plan["steps"]] == ["results"]
    assert any("Settings" in n for n in plan["notes"]) and any("experiment platform" in n for n in plan["notes"])


def test_a_model_that_fails_gets_the_standard_plan():
    svc, ex, _ = make(script=[RuntimeError("provider down")])
    plan = create(svc, goal="Test my offer with 200 buyers in the Philippines")
    assert plan["planner"] == "fallback"
    assert [s["tool"] for s in plan["steps"]] == ["market_test", "results"]
    assert plan["steps"][0]["args"]["config"]["auto_personas"] == 200
    assert plan["steps"][1]["args"]["run"] == plan["steps"][0]["args"]["config"]["name"]


# ---------------------------------------------------------------------------------------------- 2. no approval, no run

def test_nothing_runs_without_approval():
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    svc.advance(plan["id"])                             # even a stray queue job does nothing
    svc.tick()
    sched.drain()
    assert ex.calls == [] and ex.attempts == [] and sched.jobs == {}
    assert svc.get(plan["id"])["status"] == A.AWAITING
    for action in (lambda: svc.pause(plan["id"], workspace=WS),
                   lambda: svc.resume(plan["id"], {}, workspace=WS, user=None)):
        with pytest.raises(A.PlanError):
            action()


def test_approval_runs_every_step_once_and_writes_a_summary(tmp_path, monkeypatch):
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    plan = approve(svc, plan["id"], {"revision": plan["revision"], "cap_usd": plan["default_cap"]}, workspace=WS,
                       user=repo.LOCAL_USER)
    assert plan["status"] == A.RUNNING and sched.workspaces == [WS]
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.DONE and [s["status"] for s in plan["steps"]] == ["done"] * 3
    assert [n for n, _, _ in ex.calls] == ["doctor", "market_test", "results"]
    mt_args = ex.calls[1][1]["config"]
    assert mt_args["max_spend_usd"] == plan["approval"]["cap_usd"]       # its own cap = what is left of ours
    assert ex.calls[1][2]["approve_spend"]["content"]["decision"] == "run"
    summary = plan["summary"]
    assert summary["simulated"] and summary["spent_usd"] <= plan["approval"]["cap_usd"]
    assert "What it spent" in summary["text"] and "Next step" in summary["text"]


def test_a_changed_plan_cannot_be_approved_with_an_old_revision():
    svc, _, _ = make(TEST_STEPS)
    plan = create(svc)
    with pytest.raises(A.PlanError):
        svc.approve(plan["id"], {"revision": plan["revision"] - 1}, workspace=WS, user=None)


# ---------------------------------------------------------------------------------------------- 3. the cap

def test_the_cap_blocks_a_spend_step_and_pauses():
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": 0.05}, workspace=WS, user=None)      # below the market test's estimate
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "cap"
    assert plan["pause"]["step"] == "s2" and "raise_cap" in plan["pause"]["options"]
    assert spend_steps(ex) == []                                           # nothing spent past the cap
    assert [n for n, _, _ in ex.calls] == ["doctor"]
    with pytest.raises(A.PlanError):
        svc.resume(plan["id"], {"decision": "raise_cap", "cap_usd": 0.01}, workspace=WS, user=None)
    svc.resume(plan["id"], {"decision": "raise_cap", "cap_usd": plan["pause"]["suggested_cap"]}, workspace=WS, user=None)
    sched.drain()
    assert svc.get(plan["id"])["status"] == A.DONE and spend_steps(ex) == ["market_test"]


def test_spend_steps_run_under_the_spend_cap_armed_at_what_is_left():
    steps = [{"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 3, "message": "Would you pay $9?"}},
             {"tool": "ideas", "phase": "review", "args": {"run": "fitloop_v2"}}]
    svc, ex, sched = make(steps)
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": 1.0}, workspace=WS, user=None)
    sched.drain()
    seen = dict((n, st) for n, st in ex.caps_seen)
    assert seen["ask_buyers"]["limit_usd"] == 1.0 and "autopilot" in seen["ask_buyers"]["label"]
    assert seen["ideas"]["limit_usd"] == pytest.approx(1.0 - svc.get(plan["id"])["steps"][0]["spent_usd"])
    assert spend_cap.status() is None                                     # lifted after each step


def test_model_calls_stop_at_the_cap_mid_step():
    """A model call inside the step after the cap is reached is refused by spend_cap itself."""
    refused = []

    def ask(args):
        spend_cap.charge_tokens("claude-haiku-4-5", 600_000, 0)          # this call costs about $0.60
        try:
            spend_cap.check()
        except spend_cap.SpendCapReached:
            refused.append(True)
        return {"answer": "ok"}
    steps = [{"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 3, "message": "Why?"}}]
    svc, ex, sched = make(steps, ex=APExecutor({"ask_buyers": ask}))
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": 0.5}, workspace=WS, user=None)
    sched.drain()
    plan = svc.get(plan["id"])
    assert refused == [True]
    assert plan["steps"][0]["spent_usd"] == pytest.approx(0.6)            # the measured spend is booked
    assert plan["status"] == A.DONE


# ---------------------------------------------------------------------------------------------- 4. out of plan

def test_a_step_outside_the_approved_plan_pauses_and_asks():
    steps = [{"tool": "doctor", "phase": "setup", "args": {}},
             {"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B", "C"]}}}]
    svc, ex, sched = make(steps)
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    svc.pause(plan["id"], workspace=WS)
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.PAUSED and ex.calls == []
    # a cheaper replacement keeps the approval for the cost, but the new spend tool is not in the plan
    plan = change(svc, plan["id"], {"revision": plan["revision"], "steps": [
        {"tool": "doctor", "phase": "setup", "args": {}, "id": "s1"},
        {"tool": "ask_buyers", "phase": "review",
         "args": {"action": "ask", "simulation_id": SIM, "agent_id": 2, "message": "Which ad?"}}]},
        workspace=WS, user=None)
    assert plan["status"] == A.PAUSED and "superseded_at" not in plan["approval"]
    svc.resume(plan["id"], {"decision": "resume"}, workspace=WS, user=None)
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "out_of_plan"
    assert spend_steps(ex) == [] and [n for n, _, _ in ex.calls] == ["doctor"]
    svc.resume(plan["id"], {"decision": "approve_step"}, workspace=WS, user=None)
    sched.drain()
    assert svc.get(plan["id"])["status"] == A.DONE and spend_steps(ex) == ["ask_buyers"]


def test_a_change_that_costs_more_needs_a_new_approval():
    steps = [{"tool": "doctor", "phase": "setup", "args": {}},
             {"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 2, "message": "Which ad?"}}]
    svc, ex, sched = make(steps)
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    svc.pause(plan["id"], workspace=WS)
    plan = change(svc, plan["id"], {"steps": [
        {"id": "s1", "tool": "doctor", "args": {}},
        {"tool": "run_test", "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]},
        workspace=WS, user=None)
    assert plan["status"] == A.AWAITING and plan["approval"]["superseded_at"]
    sched.drain()
    assert ex.calls == []
    plan = approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    sched.drain()
    assert svc.get(plan["id"])["status"] == A.DONE and spend_steps(ex) == ["run_test"]


# ---------------------------------------------------------------------------------------------- 5. retry then pause

def test_a_failed_step_is_retried_with_backoff_then_pauses_with_a_question():
    clock = Clock()
    ex = APExecutor({"results": RuntimeError("run folder is locked")})
    steps = [{"tool": "doctor", "args": {}}, {"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}}]
    svc, ex, sched = make(steps, ex=ex, clock=clock)
    plan = create(svc)
    approve(svc, plan["id"], {}, workspace=WS, user=None)
    sched.drain()
    plan = svc.get(plan["id"])
    step = plan["steps"][1]
    assert plan["status"] == A.RUNNING and step["status"] == A.WAITING and step["retry_at"] == clock.t + 5
    svc.tick()
    sched.drain()
    assert [n for n, _, _ in ex.attempts].count("results") == 1         # not before the backoff
    clock.t += 5
    svc.tick()
    sched.drain()
    plan = svc.get(plan["id"])
    assert [n for n, _, _ in ex.attempts].count("results") == 2
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "failed"
    assert plan["pause"]["options"] == ["retry", "skip", "stop"] and "failed twice" in plan["pause"]["message"]
    ex.results["results"] = {"decision": "go"}
    svc.resume(plan["id"], {"decision": "retry"}, workspace=WS, user=None)
    sched.drain()
    assert svc.get(plan["id"])["status"] == A.DONE


def test_the_second_try_uses_the_steps_fallback():
    clock = Clock()

    def flaky(args):
        if args.get("run") == "fitloop_v2":
            raise RuntimeError("missing summary")
        return {"decision": "iterate"}
    steps = [{"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}, "fallback": {"run": "fitloop_v1"}}]
    svc, ex, sched = make(steps, ex=APExecutor({"results": flaky}), clock=clock)
    plan = create(svc)
    approve(svc, plan["id"], {}, workspace=WS, user=None)
    sched.drain()
    clock.t += 5
    svc.tick()
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.DONE and [a["run"] for n, a, _ in ex.attempts] == ["fitloop_v2", "fitloop_v1"]


# ---------------------------------------------------------------------------------------------- 6. phases

def test_autopilot_switches_phases_by_itself():
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    sched.drain()
    plan = svc.get(plan["id"])
    switches = [e["text"] for e in plan["events"] if e["kind"] == "phase"]
    assert switches == ["Switched to the test tools.", "Switched to the review tools."]
    assert plan["phase"] == "review"


def test_a_tool_outside_its_phase_moves_to_the_right_phase():
    svc, _, _ = make([{"tool": "compare_runs", "phase": "setup", "args": {"runs": ["fitloop_v1", "fitloop_v2"]}}])
    plan = create(svc)
    assert plan["steps"][0]["phase"] == "review"


# ---------------------------------------------------------------------------------------------- 7. stop

def test_stop_cancels_the_queue_job_and_the_running_tool_job():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}},
             {"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    sched.drain()
    plan = svc.get(plan["id"])
    step = plan["steps"][0]
    assert step["status"] == A.STEP_RUNNING and step["job"] and step["cap_id"]
    assert spend_cap.status()["cap_id"] == step["cap_id"]                  # armed for the whole background job
    svc.tick()                                                             # still running: nothing changes
    sched.queue.clear()
    sched.jobs["job9"] = "queued"                                          # a stretch queued but not started
    svc.mutate(plan["id"], lambda p: p.update(job="job9"))
    plan = svc.stop(plan["id"], workspace=WS)
    assert plan["status"] == A.STOPPED
    assert sched.cancelled == ["job9"] and sched.jobs["job9"] == "cancelled"     # the queue job, through cancel
    assert ex.cancelled == [step["job"]["id"]]                                  # the tool job
    assert spend_cap.status()["reached"] is True                                # no new model call under it
    assert [s["status"] for s in plan["steps"]] == [A.STEP_FAILED, A.SKIPPED]
    assert plan["summary"]["could_not"] and "stopped" in plan["summary"]["text"].lower()
    svc.clock.t += 21
    svc.tick()
    assert spend_cap.status() is None                                           # lifted after the grace
    with pytest.raises(A.PlanError):
        svc.resume(plan["id"], {}, workspace=WS, user=None)


def test_stop_cancels_a_job_in_the_durable_queue(tmp_path, monkeypatch):
    from app import create_app, jobs
    jobs.stop_runner(timeout=5)
    monkeypatch.setenv("MM_TASK_DB_PATH", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("MM_JOB_DB_PATH", str(tmp_path / "tasks.sqlite"))
    create_app()
    jobs.stop_runner(timeout=5)                         # nobody claims the job: it stays queued
    monkeypatch.setattr(jobs, "runner", lambda: type("R", (), {"wake": lambda self: None, "worker": "w",
                                                               "bind": lambda *a, **k: None})())
    ex = APExecutor()
    svc = A.Autopilot(executor_factory=lambda: ex, adapter_factory=lambda m: FakeAdapter([propose(TEST_STEPS)]),
                      scheduler=A.QueueScheduler())
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    job_id = svc.get(plan["id"])["job"]
    assert jobs.get(job_id)["status"] == "queued" and jobs.get(job_id)["handler"] == "autopilot"
    assert jobs.get(job_id)["spends_out_of_process"]    # an interrupted stretch is held for approval
    svc.stop(plan["id"], workspace=WS)
    assert jobs.get(job_id)["status"] == "cancelled" and ex.calls == []


def test_the_durable_queue_runs_a_plan_through_its_handler(tmp_path, monkeypatch):
    import time as _time
    from app import create_app, jobs
    jobs.stop_runner(timeout=5)
    monkeypatch.setenv("MM_TASK_DB_PATH", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("MM_JOB_DB_PATH", str(tmp_path / "tasks.sqlite"))
    try:
        create_app()                                    # registers the "autopilot" handler and starts the runner
        ex = APExecutor()
        svc = A.Autopilot(executor_factory=lambda: ex,
                          adapter_factory=lambda m: FakeAdapter([propose(TEST_STEPS)]), scheduler=A.QueueScheduler())
        A.set_service(svc)
        plan = create(svc)
        approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
        end = _time.time() + 15
        while _time.time() < end and svc.get(plan["id"])["status"] == A.RUNNING:
            _time.sleep(0.05)
        plan = svc.get(plan["id"])
        assert plan["status"] == A.DONE and [n for n, _, _ in ex.calls] == ["doctor", "market_test", "results"]
        assert jobs.get(plan["job"])["kind"] == "autopilot"
    finally:
        jobs.stop_runner(timeout=5)


# ---------------------------------------------------------------------------------------------- 8. restart

def test_resume_after_a_restart_continues_without_spending_again():
    bg = {}
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ap_restart", "requirement": "Which ad?", "auto_personas": 20}}},
             {"tool": "results", "phase": "review", "args": {"run": "@s1.run"}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}, jobs=bg))
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    sched.drain()
    assert svc.get(plan["id"])["steps"][0]["status"] == A.STEP_RUNNING

    # the server restarts: new process, new executor and queue; the tool job's files survive and it finishes
    for job in bg.values():
        job.update(status="done", result={"stage": "done", "run": "ap_restart", "people": 20})
    svc2, ex2, sched2 = make(steps, ex=APExecutor(job_tools={"market_test"}, jobs=bg))
    svc2.tick()
    sched2.drain()
    plan = svc2.get(plan["id"])
    assert plan["status"] == A.DONE
    assert spend_steps(ex) + spend_steps(ex2) == ["market_test"]           # spent once
    assert [n for n, _, _ in ex2.calls] == ["results"] and ex2.calls[0][1]["run"] == "ap_restart"


def test_a_spend_step_interrupted_in_process_reruns_only_while_the_approval_covers_it():
    steps = [{"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 1, "message": "Why?"}}]
    # covered: the cap leaves room for the estimate twice
    svc, ex, sched = make(steps)
    plan = create(svc)
    est = plan["steps"][0]["estimate"]["usd"]
    approve(svc, plan["id"], {"cap_usd": round(est * 3, 2)}, workspace=WS, user=None)
    sched.queue.clear()
    svc.mutate(plan["id"], lambda p: (p["steps"][0].update(status=A.STEP_RUNNING, attempts=1), p.update(job="lost")))
    svc.tick()                                          # its queue job is gone after the restart
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.DONE and spend_steps(ex) == ["ask_buyers"]
    assert plan["spent_usd"] >= est                     # the interrupted attempt counts as spent
    # not covered: the cap has no room for a second attempt -> pause, never a silent re-run
    svc, ex, sched = make(steps)
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": round(est * 1.25, 2)}, workspace=WS, user=None)
    sched.queue.clear()
    svc.mutate(plan["id"], lambda p: (p["steps"][0].update(status=A.STEP_RUNNING, attempts=1), p.update(job="lost")))
    svc.tick()
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "restart" and ex.calls == []


# ---------------------------------------------------------------------------------------------- adaptation

def test_too_few_people_adds_a_top_up_within_the_cap():
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ap_small", "requirement": "Which ad?", "auto_personas": 40}}}]
    ex = APExecutor({"market_test": {"stage": "done", "people": 20}})
    svc, ex, sched = make(steps, ex=ex)
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": round(plan["estimate"]["usd"] * 3, 2)}, workspace=WS, user=None)
    sched.drain()
    plan = svc.get(plan["id"])
    assert [s["label"] for s in plan["steps"]][1] == "Top up the audience (+20 people)"
    assert plan["status"] == A.DONE and spend_steps(ex) == ["market_test", "market_test"]
    assert ex.calls[1][1]["config"]["auto_personas"] == 20 and plan["spent_usd"] <= plan["approval"]["cap_usd"]


# ---------------------------------------------------------------------------------------------- 9. workspaces

def _other_workspace():
    with get_db().transaction() as conn:
        user = repo.create_user(conn, f"ap-{secrets.token_hex(3)}@example.test", "Other", "$argon2id$fake")
        return repo.create_workspace(conn, "Other team", user["id"])["id"], user["id"]


def test_plans_are_scoped_to_their_workspace():
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    other, user = _other_workspace()
    for call in (lambda: svc.get(plan["id"], other),
                 lambda: approve(svc, plan["id"], {}, workspace=other, user=user),
                 lambda: svc.stop(plan["id"], workspace=other),
                 lambda: change(svc, plan["id"], {"steps": []}, workspace=other, user=user)):
        with pytest.raises(A.PlanError) as err:
            call()
        assert err.value.status == 404
    assert svc.list(other) == [] and [p["id"] for p in svc.list(WS)] == [plan["id"]]
    assert svc.get(plan["id"])["status"] == A.AWAITING and ex.calls == []


# ---------------------------------------------------------------------------------------------- API

ORIGIN = "http://localhost"


@pytest.fixture
def local_client(monkeypatch):
    from app import create_app
    from app.api import setup
    monkeypatch.setattr(setup, "SETUP_TOKEN", "ap-token")
    app = create_app()
    app.config.update(TESTING=True)
    client = app.test_client()
    client.environ_base.update({"REMOTE_ADDR": "127.0.0.1"})
    return client, {"X-Setup-Token": "ap-token", "Origin": ORIGIN}


def test_api_flow_plan_approve_poll(local_client):
    client, h = local_client
    svc, ex, sched = make(TEST_STEPS)
    A.set_service(svc)
    assert client.post("/api/workspace/autopilot/plans", json={"session_id": SESSION, "goal": "x"}).status_code == 403
    r = client.post("/api/workspace/autopilot/plans", headers=h, json={"session_id": SESSION, "goal": "Test two ads"})
    assert r.status_code == 201
    plan = r.json["data"]
    assert plan["status"] == "awaiting_approval" and plan["default_cap"] > 0 and len(plan["steps"]) == 3
    unchanged = client.get(f"/api/workspace/autopilot/plans/{plan['id']}?since={plan['revision']}", headers=h).json["data"]
    assert unchanged == {"changed": False, "revision": plan["revision"], "status": "awaiting_approval"}
    r = client.post(f"/api/workspace/autopilot/plans/{plan['id']}/approve", headers=h,
                    json={"revision": plan["revision"], "cap_usd": plan["default_cap"], "allow_outside": False})
    assert r.status_code == 200 and r.json["data"]["status"] == "running"
    sched.drain()
    done = client.get(f"/api/workspace/autopilot/plans/{plan['id']}", headers=h).json["data"]
    assert done["status"] == "done" and done["summary"]["simulated"] and done["spent_usd"] <= done["cap_usd"]
    listed = client.get(f"/api/workspace/autopilot/plans?session_id={SESSION}", headers=h).json["data"]["plans"]
    assert [p["id"] for p in listed] == [plan["id"]]
    r = client.post(f"/api/workspace/autopilot/plans/{plan['id']}/stop", headers=h)
    assert r.status_code == 409


def test_api_keeps_plans_inside_their_workspace(monkeypatch, tmp_path):
    from app import create_app
    from app.api import setup
    bootstrap = "bootstrap-" + secrets.token_urlsafe(16)
    monkeypatch.setenv("MM_ACCOUNTS", "on")
    monkeypatch.setenv("MM_SIGNUPS", "open")
    monkeypatch.setenv("MM_BOOTSTRAP_TOKEN", bootstrap)
    monkeypatch.setattr(setup, "SETUP_TOKEN", "ap-team-token")
    app = create_app()
    app.config.update(TESTING=True)
    svc, ex, sched = make(TEST_STEPS)
    A.set_service(svc)

    def person():
        client = app.test_client()
        client.environ_base.update({"REMOTE_ADDR": "203.0.113.9"})
        r = client.post("/api/auth/signup", headers={"Origin": ORIGIN},
                        json={"email": f"p-{secrets.token_hex(4)}@example.test", "password": "pw-" + secrets.token_urlsafe(16),
                              "name": "Test person", "bootstrap_token": bootstrap})
        assert r.status_code == 201, r.json
        d = r.json["data"]
        return client, {"Origin": ORIGIN, "X-CSRF-Token": d["csrf"], "X-MM-Workspace": d["workspace"]["id"]}
    a, ha = person()
    b, hb = person()
    plan = a.post("/api/workspace/autopilot/plans", headers=ha, json={"session_id": SESSION, "goal": "Test"}).json["data"]
    assert b.get(f"/api/workspace/autopilot/plans/{plan['id']}", headers=hb).status_code == 404
    assert b.post(f"/api/workspace/autopilot/plans/{plan['id']}/approve", headers=hb, json={"revision": plan["revision"]}).status_code == 404
    assert b.get("/api/workspace/autopilot/plans", headers=hb).json["data"]["plans"] == []
    assert a.get(f"/api/workspace/autopilot/plans/{plan['id']}", headers=ha).status_code == 200
    assert ex.calls == []


# ---------------------------------------------------------------------------------------------- review findings (PR #960)

def _running(svc, sched, steps, cap=None, ex=None):
    plan = create(svc)
    approve(svc, plan["id"], {"cap_usd": cap if cap is not None else plan["default_cap"]})
    return plan["id"]


def test_review_1_a_fallback_that_costs_more_is_left_out_and_a_kept_one_is_shown_and_approved():
    steps = [{"tool": "cli", "phase": "test", "args": {"args": ["forecast", "table"]},
              "fallback": {"args": ["market-test", "scenarios/x/market_test.json"]}},
             {"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}, "fallback": {"run": "fitloop_v1"}}]
    svc, ex, sched = make(steps)
    plan = create(svc)
    assert plan["steps"][0]["cost"] == T.FREE and plan["steps"][0]["fallback"] is None
    assert any("fallback" in n and "cost more" in n for n in plan["notes"])
    view = A.view(plan)
    assert view["steps"][0]["fallback"] is None and "fitloop_v1" in view["steps"][1]["fallback"]
    # the fallback is part of what is approved: changing it un-approves the step
    step = copy.deepcopy(plan["steps"][1])
    before = A.fingerprint(step)
    step["fallback"] = {"run": "fitloop_v2"}
    assert A.fingerprint(step) != before


def test_review_1_b_using_the_fallback_keeps_the_approval_and_runs_the_approved_arguments():
    clock = Clock()
    calls = []

    def flaky(args):
        calls.append(args["run"])
        if args["run"] == "fitloop_v2":
            raise RuntimeError("missing summary")
        return {"decision": "go"}
    steps = [{"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}, "fallback": {"run": "fitloop_v1"}}]
    svc, ex, sched = make(steps, ex=APExecutor({"results": flaky}), clock=clock)
    pid = _running(svc, sched, steps)
    sched.drain()
    fp = svc.get(pid)["approval"]["steps"]["s1"]
    clock.t += 5
    svc.tick()
    sched.drain()
    plan = svc.get(pid)
    assert calls == ["fitloop_v2", "fitloop_v1"] and plan["status"] == A.DONE
    assert plan["steps"][0]["args"] == {"run": "fitloop_v2"} and plan["approval"]["steps"]["s1"] == fp


def test_review_2_writes_are_compare_and_set_and_postgres_locks_the_row():
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    stale = svc.get(plan["id"])
    svc.stop(plan["id"], workspace=WS)                       # a newer write
    stale["status"] = A.RUNNING
    with pytest.raises(A.PlanError) as err:
        with get_db().transaction() as conn:
            svc._write(conn, stale)                          # the older read can never overwrite it
    assert err.value.status == 409 and svc.get(plan["id"])["status"] == A.STOPPED

    seen = []

    class PgConn:
        dialect = "postgres"

        def __init__(self, real):
            self.real = real

        def one(self, sql, params=()):
            seen.append(sql)
            return self.real.one(sql.replace(" FOR UPDATE", ""), params)
    with get_db().transaction() as conn:
        svc._row(PgConn(conn), plan["id"], None, lock=True)
        svc._row(PgConn(conn), plan["id"], None)
    assert seen[0].endswith("FOR UPDATE") and not seen[1].endswith("FOR UPDATE")


def test_review_3_a_plan_being_queued_is_not_queued_twice_and_a_live_stretch_is_not_rerun():
    steps = [{"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 1, "message": "Why?"}}]
    svc, ex, sched = make(steps)
    pid = _running(svc, sched, steps, cap=1.0)
    sched.queue.clear()
    svc.mutate(pid, lambda p: p.update(job="pending", pending_since=svc.clock()))
    assert svc.kick(pid) is None and len(sched.jobs) == 1            # a second kick while one is being queued
    svc.clock.t += A.PENDING_S + 1
    assert svc.kick(pid) == "job2"                                   # a pending mark that went stale is replaced
    # a step another live stretch is running is left alone
    sched.queue.clear()
    sched.jobs["jobA"], sched.jobs["jobB"] = "running", "running"
    svc.mutate(pid, lambda p: (p["steps"][0].update(status=A.STEP_RUNNING, owner_job="jobA", attempts=1),
                               p.update(job="jobB")))
    svc.advance(pid, "jobB")
    assert ex.calls == [] and svc.get(pid)["steps"][0]["status"] == A.STEP_RUNNING


def test_review_4_a_sync_steps_cap_is_saved_when_it_starts_and_read_after_a_restart():
    seen = {}

    def ask(args):
        plan = seen["svc"].get(seen["pid"])
        seen["saved"] = plan["steps"][0]["cap_id"]
        seen["armed"] = spend_cap.status()["cap_id"]
        return {"answer": "ok"}
    steps = [{"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 1, "message": "Why?"}}]
    svc, ex, sched = make(steps, ex=APExecutor({"ask_buyers": ask}))
    pid = _running(svc, sched, steps, cap=2.0)
    seen.update(svc=svc, pid=pid)
    sched.drain()
    assert seen["saved"] and seen["saved"] == seen["armed"]          # in the plan before the call ran

    # a restart in the middle of the call: the ledger figure is booked (not the estimate) and the cap is lifted
    svc, ex, sched = make(steps)
    pid = _running(svc, sched, steps, cap=2.0)
    sched.queue.clear()
    svc.mutate(pid, lambda p: svc._next(p, "job1"))
    cap_id = svc.get(pid)["steps"][0]["cap_id"]
    assert spend_cap.status()["cap_id"] == cap_id
    spend_cap.charge_tokens("claude-haiku-4-5", 300_000, 0)          # $0.30 spent before the stop
    sched.jobs["job1"] = "failed"                                    # the stretch died with its process
    svc.mutate(pid, lambda p: p.update(job="lost"))
    svc.tick()
    sched.drain()
    plan = svc.get(pid)
    est = plan["steps"][0]["estimate"]["usd"]
    assert est > 0 and plan["spent_usd"] == pytest.approx(0.30) and plan["status"] == A.DONE   # ledger, not estimate
    assert spend_cap.status() is None


def test_review_4_b_a_market_test_past_the_time_limit_has_its_cap_read_and_lifted():
    from app.services.chat_agent.bridge import engine_home
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ap_slow", "requirement": "Which ad?", "auto_personas": 10}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    folder = os.path.join(engine_home(), "mirofish_runs", "ap_slow")
    cap_id = spend_cap.arm(4.0, label=folder)["cap_id"]              # what the market test itself arms
    svc.tick()
    assert svc.get(pid)["steps"][0]["mt_cap_id"] == cap_id
    spend_cap.charge_tokens("claude-haiku-4-5", 200_000, 0)          # $0.20
    svc.clock.t += A.JOB_TIMEOUT_S + 1
    svc.tick()                                                       # stopped; the cap is held while it may run
    assert ex.cancelled and spend_cap.status()["reached"] is True
    svc.tick()                                                       # its worker is confirmed gone: read and lifted
    plan = svc.get(pid)
    assert spend_cap.status() is None
    assert plan["steps"][0]["spent_usd"] == pytest.approx(0.20)


def test_review_5_stop_only_touches_the_cap_of_its_own_run_folder():
    from app.services.chat_agent.bridge import engine_home
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ads", "requirement": "Which ad?", "auto_personas": 10}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    other = spend_cap.arm(3.0, label=os.path.join(engine_home(), "mirofish_runs", "ads_launch"))["cap_id"]
    svc.stop(pid, workspace=WS)
    st = spend_cap.status()
    assert st["cap_id"] == other and not st.get("reached")          # another run's cap is untouched
    spend_cap.disarm(other)
    # its own folder, exactly: marked reached
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    own = spend_cap.arm(3.0, label=os.path.join(engine_home(), "mirofish_runs", "ads"))["cap_id"]
    svc.stop(pid, workspace=WS)
    assert spend_cap.status()["cap_id"] == own and spend_cap.status()["reached"] is True


def test_review_6_team_mode_does_not_arm_the_shared_cap_and_a_cleared_cap_books_the_estimate(monkeypatch):
    steps = [{"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 1, "message": "Why?"}}]
    monkeypatch.setattr(A, "_team_mode", lambda: True)
    svc, ex, sched = make(steps)
    pid = _running(svc, sched, steps, cap=1.0)
    sched.drain()
    plan = svc.get(pid)
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "team_cap"
    assert plan["pause"]["options"] == ["skip", "stop"] and ex.calls == [] and spend_cap.status() is None
    monkeypatch.setattr(A, "_team_mode", lambda: False)

    def clears(args):
        spend_cap.disarm()                                           # someone lifts the cap mid-step
        return {"answer": "ok"}
    svc, ex, sched = make(steps, ex=APExecutor({"ask_buyers": clears}))
    pid = _running(svc, sched, steps, cap=1.0)
    sched.drain()
    plan = svc.get(pid)
    assert plan["steps"][0]["estimate"]["usd"] > 0
    assert plan["steps"][0]["spent_usd"] == pytest.approx(plan["steps"][0]["estimate"]["usd"])


def test_review_7_classes_and_refusals_are_checked_on_the_filled_in_arguments():
    # an input that makes a step contact outside sites shows on the card and is skipped without the checkbox
    steps = [{"tool": "ad_patterns", "phase": "test", "args": {"rows": [{"text": "ad"}], "engine": "@input.engine"}}]
    svc, ex, sched = make(steps)
    plan = create(svc)
    plan = svc.submit_inputs(plan["id"], {"input.engine": "jev"}, workspace=WS)
    assert plan["steps"][0]["outside_notes"] and A.view(plan)["estimate"]["outside_steps"] == 1
    approve(svc, plan["id"], {"cap_usd": 1.0, "allow_outside": False})
    sched.drain()
    assert svc.get(plan["id"])["steps"][0]["status"] == A.SKIPPED and ex.calls == []

    # an earlier result that turns a step into a refused command never runs it
    steps = [{"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}},
             {"tool": "cli", "phase": "test", "args": {"args": ["@s1.cmd"]}}]
    svc, ex, sched = make(steps, ex=APExecutor({"results": {"cmd": "setup"}}))
    pid = _running(svc, sched, steps, cap=1.0)
    sched.drain()
    plan = svc.get(pid)
    assert plan["steps"][1]["status"] == A.SKIPPED and "Refused" in plan["steps"][1]["note"]
    assert [n for n, _, _ in ex.calls] == ["results"]

    # an earlier result that adds outside contact pauses and asks
    steps = [{"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}},
             {"tool": "ad_patterns", "phase": "test", "args": {"rows": [{"text": "ad"}], "engine": "@s1.engine"}}]
    svc, ex, sched = make(steps, ex=APExecutor({"results": {"engine": "jev"}}))
    pid = _running(svc, sched, steps, cap=1.0)
    sched.drain()
    plan = svc.get(pid)
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "grew"
    assert [n for n, _, _ in ex.calls] == ["results"]
    svc.resume(pid, {"decision": "approve_step"}, workspace=WS, user=None)
    sched.drain()
    assert svc.get(pid)["status"] == A.DONE and [n for n, _, _ in ex.calls] == ["results", "ad_patterns"]


def test_review_8_approve_and_change_need_the_revision(local_client):
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    for call in (lambda: svc.approve(plan["id"], {"cap_usd": 5}, workspace=WS, user=None),
                 lambda: svc.change(plan["id"], {"steps": []}, workspace=WS, user=None)):
        with pytest.raises(A.PlanError) as err:
            call()
        assert "revision" in str(err.value)
    assert svc.get(plan["id"])["status"] == A.AWAITING
    client, h = local_client
    A.set_service(svc)
    r = client.post(f"/api/workspace/autopilot/plans/{plan['id']}/approve", headers=h, json={"cap_usd": 5})
    assert r.status_code == 400 and sched.jobs == {}


def test_review_9_a_held_stretch_pauses_instead_of_running_again():
    steps = [{"tool": "ask_buyers", "phase": "review",
              "args": {"action": "ask", "simulation_id": SIM, "agent_id": 1, "message": "Why?"}}]
    svc, ex, sched = make(steps)
    pid = _running(svc, sched, steps, cap=2.0)
    sched.queue.clear()
    svc.mutate(pid, lambda p: svc._next(p, "job1"))                 # the stretch started the step ...
    spend_cap.charge_tokens("claude-haiku-4-5", 100_000, 0)          # ... spent $0.10 ...
    sched.jobs["job1"] = "needs_approval"                            # ... and the queue held it after a restart
    svc.tick()
    plan = svc.get(pid)
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "restart" and plan["held_job"] == "job1"
    assert ex.calls == [] and sched.cancelled == [] and plan["spent_usd"] == pytest.approx(0.10)
    assert "server restart or a connection error" in plan["pause"]["message"]
    svc.tick()
    sched.drain()
    assert ex.calls == []                                            # nothing runs until the user says so
    svc.resume(pid, {"decision": "approve_step"}, workspace=WS, user=None)
    assert sched.cancelled == ["job1"]
    sched.drain()
    assert svc.get(pid)["status"] == A.DONE and spend_steps(ex) == ["ask_buyers"]


def test_review_10_a_plan_stops_when_its_approver_leaves_the_workspace():
    svc, ex, sched = make(TEST_STEPS)
    other, user = _other_workspace()
    plan = create(svc, workspace=other)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=other, user=user)
    with get_db().transaction() as conn:
        conn.execute("DELETE FROM memberships WHERE user_id=?", (user,))
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.STOPPED and ex.calls == []
    assert any("no longer an editor" in c for c in plan["summary"]["could_not"])


# ---------------------------------------------------------------------------------------------- review round 2 (PR #960)

def test_review2_1_queue_admission_never_refuses_a_stretch_and_only_started_failures_count():
    from app import jobs
    cap = spend_cap.arm(0.01, label="another workspace's market test")["cap_id"]
    spend_cap.mark_reached(cap)                                      # a cap reached elsewhere on the server
    assert jobs._admit({"kind": "autopilot", "spends": True, "estimate_usd": None}, []) is None
    assert jobs._admit({"kind": "survey", "spends": True, "estimate_usd": None}, []).startswith("fail:")
    spend_cap.disarm(cap)

    steps = [{"tool": "doctor", "phase": "setup", "args": {}}]
    svc, ex, sched = make(steps)
    pid = _running(svc, sched, steps)
    for _ in range(3):                                               # failed before it started: never counted
        job = svc.get(pid)["job"]
        sched.jobs[job] = "failed"
        sched.details[job] = {"started_at": None, "message": "failed before it started"}
        sched.queue.clear()
        svc.tick()
    plan = svc.get(pid)
    assert plan["status"] == A.RUNNING and int(plan.get("job_failures") or 0) == 0
    svc.mutate(pid, lambda p: p.update(job_failures=1))
    sched.drain()                                                    # a stretch that finishes a step resets it
    assert svc.get(pid)["status"] == A.DONE and svc.get(pid)["job_failures"] == 0


def test_review2_2_a_job_started_just_before_a_crash_is_reattached_not_run_twice():
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ap_crash", "requirement": "Which ad?", "auto_personas": 10}}},
             {"tool": "results", "phase": "review", "args": {"run": "@s1.run"}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.queue.clear()
    action = svc.mutate(pid, lambda p: svc._next(p, "job1"))
    assert svc.get(pid)["steps"][0]["starting"]["out_dirs"]          # the marker is saved before the call
    ex.call("market_test", action["args"], answers={"approve_spend": {}}, owner=action["owner"])   # then the process dies
    sched.jobs["job1"] = "needs_approval"
    svc.tick()
    plan = svc.get(pid)
    assert plan["status"] == A.RUNNING and plan["steps"][0]["job"] and sched.cancelled == ["job1"]
    for job in ex.bg.values():
        job.update(status="done", result={"stage": "done", "run": "ap_crash"})
    svc.tick()
    sched.drain()
    assert svc.get(pid)["status"] == A.DONE and spend_steps(ex) == ["market_test"]   # one market test, not two


def test_review2_2_an_orphaned_market_test_cap_is_read_and_lifted_before_a_rerun():
    from app.services.chat_agent.bridge import engine_home
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ap_orphan", "requirement": "Which ad?", "auto_personas": 10}}}]
    svc, ex, sched = make(steps)
    pid = _running(svc, sched, steps, cap=5.0)
    sched.queue.clear()
    svc.mutate(pid, lambda p: svc._next(p, "job1"))
    spend_cap.arm(4.0, label=os.path.join(engine_home(), "mirofish_runs", "ap_orphan"))
    spend_cap.charge_tokens("claude-haiku-4-5", 250_000, 0)          # $0.25 under the market test's own cap
    sched.jobs["job1"] = "failed"
    svc.mutate(pid, lambda p: p.update(job="lost"))
    svc.tick()
    sched.drain()
    assert spend_cap.status() is None                                # lifted, so the re-run was not refused
    plan = svc.get(pid)
    assert plan["steps"][0]["spent_usd"] >= 0.25 - 1e-9 and plan["status"] == A.DONE


def _member(workspace, user, role):
    from app.db import now_ms
    with get_db().transaction() as conn:
        conn.execute("INSERT INTO memberships (workspace_id, user_id, role, created_at) VALUES (?, ?, ?, ?)",
                     (workspace, user, role, now_ms()))


def test_review2_3_the_approver_not_the_creator_decides_whether_a_plan_keeps_running():
    other, creator = _other_workspace()
    with get_db().transaction() as conn:
        approver = repo.create_user(conn, f"ap-{secrets.token_hex(3)}@example.test", "Approver", "$argon2id$fake")["id"]
    _member(other, approver, "editor")
    svc, ex, sched = make(TEST_STEPS)
    plan = svc.create({"session_id": SESSION, "goal": "Test"}, workspace=other, user=creator)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=other, user=approver)
    with get_db().transaction() as conn:
        conn.execute("DELETE FROM memberships WHERE user_id=?", (creator,))   # the creator leaves
    sched.drain()
    assert svc.get(plan["id"])["status"] == A.DONE                   # the approver is still an editor

    svc, ex, sched = make(TEST_STEPS)
    plan = svc.create({"session_id": SESSION, "goal": "Test"}, workspace=other, user=approver)
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]}, workspace=other, user=approver)
    with get_db().transaction() as conn:
        conn.execute("UPDATE memberships SET role='viewer' WHERE user_id=?", (approver,))   # demoted
    sched.drain()
    assert svc.get(plan["id"])["status"] == A.STOPPED and ex.calls == []


def test_review2_4_team_mode_pauses_market_tests_too_and_says_so_on_the_card(monkeypatch):
    monkeypatch.setattr(A, "_team_mode", lambda: True)
    svc, ex, sched = make(TEST_STEPS)
    plan = create(svc)
    assert any("team mode" in n for n in A.view(plan)["notes"])
    approve(svc, plan["id"], {"cap_usd": plan["default_cap"]})
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "team_cap" and plan["pause"]["step"] == "s2"
    assert [n for n, _, _ in ex.calls] == ["doctor"] and spend_cap.status() is None


def test_review2_5_a_fallback_is_kept_only_if_the_card_can_show_all_of_it():
    steps = [{"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}, "fallback": {"run": "x" * 400}},
             {"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}, "fallback": {"run": "fitloop_v1"}}]
    svc, ex, sched = make(steps)
    plan = create(svc)
    view = A.view(plan)
    assert plan["steps"][0]["fallback"] is None and any("longer than the plan card" in n for n in plan["notes"])
    assert view["steps"][1]["fallback"] == '{"run": "fitloop_v1"}'


def test_review2_6_a_held_stretch_does_not_claim_a_restart_when_it_was_an_error():
    steps = [{"tool": "doctor", "phase": "setup", "args": {}}]
    svc, ex, sched = make(steps)
    pid = _running(svc, sched, steps)
    sched.queue.clear()
    sched.jobs[svc.get(pid)["job"]] = "needs_approval"               # e.g. a ConnectionError after model calls
    svc.tick()
    message = svc.get(pid)["pause"]["message"]
    assert "The server restarted" not in message and "server restart or a connection error" in message


# ---------------------------------------------------------------------------------------------- review round 3 (PR #960)

def test_review3_1_a_job_is_reattached_only_by_its_exact_owner():
    steps = [{"tool": "cli", "phase": "test", "args": {"args": ["survey", "--simulation", SIM]}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"cli"}))
    pid = _running(svc, sched, steps, cap=2.0)
    sched.queue.clear()
    action = svc.mutate(pid, lambda p: svc._next(p, "job1"))
    assert action["owner"] == {"plan": pid, "step": "s1", "workspace": WS, "attempt": "1"}
    # another plan's (or workspace's) cli job started at the same moment is never taken
    for other in ({**action["owner"], "plan": "apl_" + "0" * 20}, {**action["owner"], "workspace": "ws_other"},
                  {**action["owner"], "attempt": "2"}, None):
        ex.call("cli", action["args"], owner=other)
    sched.jobs["job1"] = "needs_approval"
    svc.tick()
    plan = svc.get(pid)
    assert plan["status"] == A.PAUSED and plan["pause"]["kind"] == "restart" and not plan["steps"][0].get("job")
    assert ex.cancelled == []                                        # nobody else's job was touched


def test_review3_1_the_mcp_job_metadata_records_the_owner_and_the_worker_its_pid(tmp_path, monkeypatch):
    import subprocess
    import sys as _sys
    import time as _time
    from app.services.chat_agent.bridge import Executor, MCP_PATH
    monkeypatch.setenv("HOME", str(tmp_path))
    ex = Executor()
    m = ex.m

    class Proc:
        pid = 999999

        def poll(self):
            return 0
    started = {}
    t0 = _time.time()
    owner = {"plan": "apl_" + "1" * 20, "step": "s2", "workspace": WS, "attempt": "1"}
    with monkeypatch.context() as mp:                                # no real worker for this part
        mp.setattr(m.subprocess, "Popen", lambda *a, **k: Proc())
        mp.setattr(m, "call", lambda name, args, ctx: started.setdefault("job", m.job(["cli", "survey"], "survey")))
        ex.call("doctor", {}, owner=owner)
    assert m.JOB_OWNER.get() is None                                 # set only for that call
    found = ex.find_jobs(t0 - 1, t0 + 60)
    assert [j["owner"] for j in found] == [owner] and found[0]["id"] == started["job"]["job_id"]

    # the worker writes its own pid into the metadata as it starts
    meta = tmp_path / "meta.json"
    meta.write_text('{"id": "abcdef0123", "started": 1, "status": "running"}')
    mm = tmp_path / "mm.sh"
    mm.write_text("exit 0\n")
    worker = os.path.join(os.path.dirname(MCP_PATH), "job_worker.py")
    subprocess.run([_sys.executable, worker, str(mm), str(meta), str(tmp_path / "out"), str(tmp_path / "log")],
                   check=True, timeout=30)
    data = json.loads(meta.read_text())
    assert isinstance(data["pid"], int) and data["status"] == "done"


def test_review3_2_a_stopped_jobs_cap_stays_until_its_worker_is_gone_then_books_the_ledger():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    step = svc.get(pid)["steps"][0]
    job = ex.bg[step["job"]["id"]]
    assert step["job"]["pid"] is None or isinstance(step["job"]["pid"], int)
    job["unkillable"] = True                                         # the signal does not stop it (yet)
    spend_cap.charge_tokens("claude-haiku-4-5", 400_000, 0)          # $0.40 spent under the step's cap
    svc.stop(pid, workspace=WS)
    svc.clock.t += A.STOP_GRACE_S + 1
    svc.tick()
    st = spend_cap.status()
    assert st and st["reached"] is True                              # still armed and reached: no new model call
    job["alive"] = False                                             # the worker is gone
    svc.tick()
    plan = svc.get(pid)
    assert spend_cap.status() is None
    assert plan["steps"][0]["spent_usd"] == pytest.approx(0.40) and plan["spent_usd"] == pytest.approx(0.40)


def test_review3_2_a_dead_worker_fails_its_step_at_once_and_a_live_one_past_the_limit_keeps_its_cap():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    jid = svc.get(pid)["steps"][0]["job"]["id"]
    ex.bg[jid]["alive"] = False                                      # job file still says running, worker is dead
    svc.tick()
    step = svc.get(pid)["steps"][0]
    assert step["status"] == A.WAITING and "worker stopped" in step["error"]

    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    jid = svc.get(pid)["steps"][0]["job"]["id"]
    ex.bg[jid]["unkillable"] = True
    svc.clock.t += A.JOB_TIMEOUT_S + 1
    svc.tick()
    assert svc.get(pid)["steps"][0]["status"] == A.STEP_RUNNING and spend_cap.status()["reached"] is True
    ex.bg[jid]["alive"] = False
    svc.tick()
    assert svc.get(pid)["steps"][0]["status"] == A.WAITING and spend_cap.status() is None


# ---------------------------------------------------------------------------------------------- review round 4 (PR #960)

def _meta_job(tmp_path, monkeypatch, status="running", pid=4321):
    from app.services.chat_agent.bridge import Executor
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / ".market-mirror" / "jobs"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "abcdef0123.json").write_text(json.dumps({"id": "abcdef0123", "status": status, "pid": pid, "started": 1}))
    return Executor(), folder / "abcdef0123.json"


def test_review4_1_without_proc_a_job_is_checked_with_ps_and_unknown_is_never_dead(tmp_path, monkeypatch):
    import subprocess
    ex, _ = _meta_job(tmp_path, monkeypatch)
    real_isdir = os.path.isdir
    monkeypatch.setattr(os.path, "isdir", lambda p: False if p == "/proc/self" else real_isdir(p))   # macOS

    class Out:
        def __init__(self, code, text):
            self.returncode, self.stdout = code, text
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Out(0, "python job_worker.py mm.sh /x/abcdef0123.json"))
    assert ex.job_alive("abcdef0123") is True
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Out(1, ""))
    assert ex.job_alive("abcdef0123") is False                       # ps: no such process

    def no_ps(*a, **k):
        raise OSError("no ps")
    monkeypatch.setattr(subprocess, "run", no_ps)

    def denied(pid, sig):
        raise PermissionError
    monkeypatch.setattr(os, "kill", denied)
    assert ex.job_alive("abcdef0123") is None                        # cannot tell: never read as gone


def test_review4_1_an_unknown_worker_counts_as_running_wherever_a_cap_would_be_lifted():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    jid = svc.get(pid)["steps"][0]["job"]["id"]
    ex.bg[jid].update(alive=None, unkillable=True)                  # e.g. after a restart on a system without /proc
    svc.tick()
    assert svc.get(pid)["steps"][0]["status"] == A.STEP_RUNNING      # not "lost": no second copy is started
    svc.stop(pid, workspace=WS)
    svc.clock.t += A.STOP_GRACE_S + 1
    svc.tick()
    assert spend_cap.status() and spend_cap.status()["reached"] is True   # Stop does not lift it


def test_review4_2_cancel_records_cancelled_only_once_the_worker_is_gone(tmp_path, monkeypatch):
    ex, meta = _meta_job(tmp_path, monkeypatch)
    monkeypatch.setattr(type(ex), "job_alive", lambda self, job_id, pid=None: True)
    monkeypatch.setattr(type(ex), "_signal_job", lambda self, job_id, pid, sig: True)
    assert ex.cancel_job("abcdef0123", wait_s=0.2) is False
    assert json.loads(meta.read_text())["status"] == "running"       # the kill did not take: still running
    monkeypatch.setattr(type(ex), "job_alive", lambda self, job_id, pid=None: False)
    assert ex.cancel_job("abcdef0123", wait_s=0) is True
    assert json.loads(meta.read_text())["status"] == "cancelled"

    # a job file that says cancelled while the worker still runs keeps its cap held
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, fx, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    jid = svc.get(pid)["steps"][0]["job"]["id"]
    fx.bg[jid].update(status="cancelled", alive=True)
    svc.tick()
    svc.tick()
    assert svc.get(pid)["steps"][0]["status"] == A.STEP_RUNNING and spend_cap.status() is not None


def test_review4_3_a_market_tests_backend_work_is_stopped_and_its_cap_held_until_it_ends():
    from app.services.chat_agent.bridge import engine_home
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ap_sim", "requirement": "Which ad?", "auto_personas": 10}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    owner = {"plan": pid, "step": "s1", "workspace": WS, "attempt": "1"}
    spend_cap.arm(4.0, label=os.path.join(engine_home(), "mirofish_runs", "ap_sim"))   # the market test's own cap
    svc.tick()
    # the CLI dies while the work it queued still runs: the cap is held and that work (found by owner) stopped
    jid = svc.get(pid)["steps"][0]["job"]["id"]
    ex.bg[jid]["alive"] = False
    ex.sim_busy = True
    svc.tick()
    assert ex.sims_stopped[-1] == owner
    assert svc.get(pid)["steps"][0]["status"] == A.STEP_RUNNING and spend_cap.status()["reached"] is True
    ex.sim_busy = False
    svc.tick()
    assert spend_cap.status() is None and svc.get(pid)["steps"][0]["status"] == A.WAITING

    # Stop: that work is stopped too, and the cap stays until it has ended
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    spend_cap.arm(4.0, label=os.path.join(engine_home(), "mirofish_runs", "ap_sim"))
    ex.sim_busy = True
    svc.stop(pid, workspace=WS)
    assert ex.sims_stopped == [{"plan": pid, "step": "s1", "workspace": WS, "attempt": "1"}]
    svc.clock.t += A.STOP_GRACE_S + 1
    svc.tick()
    assert spend_cap.status()["reached"] is True                     # the job is gone, its backend work is not
    ex.sim_busy = False
    svc.tick()
    assert spend_cap.status() is None


def test_review4_4_a_job_that_never_dies_is_killed_then_the_user_can_lift_the_cap(local_client):
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    jid = svc.get(pid)["steps"][0]["job"]["id"]
    ex.bg[jid]["unkillable"] = "always"                              # SIGSTOP or D-state: nothing stops it
    spend_cap.charge_tokens("claude-haiku-4-5", 300_000, 0)
    svc.stop(pid, workspace=WS)
    svc.clock.t += A.STOP_GRACE_S + 1
    for _ in range(A.KILL_AFTER):
        svc.tick()
    assert ex.killed == [jid]                                        # SIGKILL once, after the SIGTERMs
    svc.clock.t += A.STUCK_S
    svc.tick()
    view = A.view(svc.get(pid))
    assert view["caps_held"] == 1 and "spend-cap --clear" in view["cap_stuck"]
    client, h = local_client
    A.set_service(svc)
    r = client.post(f"/api/workspace/autopilot/plans/{pid}/lift-cap", headers=h)
    assert r.status_code == 200 and r.json["data"]["caps_held"] == 0 and not r.json["data"]["cap_stuck"]
    assert spend_cap.status() is None and svc.get(pid)["spent_usd"] == pytest.approx(0.30)
    assert client.post(f"/api/workspace/autopilot/plans/{pid}/lift-cap", headers=h).status_code == 409


def test_review4_4_a_cap_cleared_by_hand_drops_the_stale_entry():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    ex.bg[svc.get(pid)["steps"][0]["job"]["id"]]["unkillable"] = "always"
    svc.stop(pid, workspace=WS)
    spend_cap.disarm()                                               # mirofish.py spend-cap --clear
    svc.clock.t += A.STOP_GRACE_S + 1
    svc.tick()
    assert svc.get(pid)["caps_to_lift"] == [] and A.view(svc.get(pid))["caps_held"] == 0


# ---------------------------------------------------------------------------------------------- review round 5 (PR #960)

def test_review5_1_backend_jobs_carry_the_owner_and_only_the_owners_jobs_are_stopped(tmp_path, monkeypatch):
    from app import create_app, jobs
    from app.services.chat_agent.bridge import Executor
    jobs.stop_runner(timeout=5)
    monkeypatch.setenv("MM_TASK_DB_PATH", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("MM_JOB_DB_PATH", str(tmp_path / "tasks.sqlite"))
    app = create_app()
    jobs.stop_runner(timeout=5)
    owner = {"plan": "apl_" + "2" * 20, "step": "s1", "workspace": WS, "attempt": "1"}
    other = {**owner, "plan": "apl_" + "3" * 20}
    # a CLI started by the step sends the token the server issued; the queue records the owner on its jobs
    token = jobs.owner_token(owner)
    with app.test_request_context(headers={"X-MM-Job-Token": token}):
        assert jobs._tag() == jobs.owner_tag(owner)
    with app.test_request_context(headers={"X-MM-Job-Owner": json.dumps(owner)}):
        assert jobs._tag() == ""                                     # a raw owner is never trusted
    store = jobs.store()
    store.enqueue("j_mine", "simulation_prepare", subject="sim_shared1", tag=jobs.owner_tag(owner))
    store.enqueue("j_other", "market_survey", subject="sim_shared1", tag=jobs.owner_tag(other))
    store.enqueue("j_plain", "market_survey", subject="sim_shared1")
    ex = Executor()
    assert ex.simulation_busy(owner) is True
    ex.stop_simulation(owner)
    assert jobs.get("j_mine")["status"] == "cancelled"
    assert jobs.get("j_other")["status"] == "queued" and jobs.get("j_plain")["status"] == "queued"
    assert ex.simulation_busy(owner) is False and ex.simulation_busy(other) is True


def test_review5_1_the_owner_travels_from_the_mcp_job_to_the_cli(tmp_path, monkeypatch):
    from app.services.chat_agent.bridge import Executor
    monkeypatch.setenv("HOME", str(tmp_path))
    m = Executor().m
    seen = {}

    class Proc:
        pid = 999998

        def poll(self):
            return 0

    def popen(*a, **k):
        seen["env"] = k.get("env")
        return Proc()
    owner = {"plan": "apl_" + "4" * 20, "step": "s2", "workspace": WS, "attempt": "1"}
    with monkeypatch.context() as mp:
        mp.setattr(m.subprocess, "Popen", popen)
        token = m.JOB_OWNER.set(owner)
        job_token = m.JOB_TOKEN.set("tok-" + "a" * 30)
        try:
            m.job(["cli", "market-test", "x.json"], "market-test")
        finally:
            m.JOB_TOKEN.reset(job_token)
            m.JOB_OWNER.reset(token)
    assert seen["env"]["MM_JOB_TOKEN"] == "tok-" + "a" * 30 and "MM_JOB_OWNER" not in seen["env"]
    from claude_cli import mirofish
    monkeypatch.setenv("MM_JOB_TOKEN", seen["env"]["MM_JOB_TOKEN"])
    client = mirofish.Client("http://127.0.0.1:5001")
    assert client.session.headers["X-MM-Job-Token"] == "tok-" + "a" * 30 and "X-MM-Job-Owner" not in client.session.headers


def test_review5_2_stopping_backend_work_never_happens_inside_a_plan_write():
    steps = [{"tool": "market_test", "phase": "test",
              "args": {"config": {"name": "ap_lock", "requirement": "Which ad?", "auto_personas": 10}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"market_test"}))
    state = {"in": False, "inside": 0}
    real = svc.mutate

    def mutate(*a, **k):
        state["in"] = True
        try:
            return real(*a, **k)
        finally:
            state["in"] = False
    svc.mutate = mutate
    real_stop = ex.stop_simulation

    def stop(owner):
        state["inside"] += state["in"]
        real_stop(owner)
    ex.stop_simulation = stop
    from app.services.chat_agent.bridge import engine_home
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    spend_cap.arm(4.0, label=os.path.join(engine_home(), "mirofish_runs", "ap_lock"))   # its own cap, held after Stop
    ex.sim_busy = True
    svc.stop(pid, workspace=WS)
    svc.clock.t += A.STOP_GRACE_S + 1
    svc.tick()
    svc.tick()
    assert len(ex.sims_stopped) >= 2 and state["inside"] == 0        # on Stop and on each tick, never in a write


def test_review5_3_a_worker_that_wrote_its_own_end_counts_as_gone_when_liveness_is_unknown(tmp_path, monkeypatch):
    ex, meta = _meta_job(tmp_path, monkeypatch)
    monkeypatch.setattr(type(ex), "_command_of", staticmethod(lambda pid: None))   # e.g. Windows: cannot tell
    for status, extra, expect in (("done", {"exit_code": 0}, False), ("failed", {"exit_code": 1}, False),
                                  ("failed", {}, None), ("cancelled", {}, None), ("running", {}, None)):
        meta.write_text(json.dumps({"id": "abcdef0123", "status": status, "pid": 4321, "started": 1, **extra}))
        assert ex.job_alive("abcdef0123") is expect, status


def test_review5_4_lift_the_cap_waits_for_the_grace_and_a_cap_cleared_by_hand_is_labelled_an_estimate():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    ex.bg[svc.get(pid)["steps"][0]["job"]["id"]]["unkillable"] = "always"
    svc.stop(pid, workspace=WS)
    svc.tick()
    assert A.view(svc.get(pid))["cap_liftable"] is False            # not during the grace period
    svc.clock.t += A.STOP_GRACE_S + 1
    svc.tick()
    assert A.view(svc.get(pid))["cap_liftable"] is True
    spend_cap.disarm()                                               # spend-cap --clear
    svc.tick()
    plan = svc.get(pid)
    view = A.view(plan)
    assert view["caps_held"] == 0 and view["cap_liftable"] is False
    assert view["steps"][0]["spent_is_estimate"] is True
    assert any("lifted outside Autopilot" in e["text"] for e in plan["events"])


# ---------------------------------------------------------------------------------------------- review round 6 (PR #960)

@pytest.fixture
def queue_app(tmp_path, monkeypatch):
    from app import create_app, jobs
    from app.services.simulation_runner import SimulationRunner
    jobs.stop_runner(timeout=5)
    monkeypatch.setenv("MM_TASK_DB_PATH", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("MM_JOB_DB_PATH", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path / "sims"))
    app = create_app()
    jobs.stop_runner(timeout=5)
    yield app
    jobs.stop_runner(timeout=5)


def _run_state(tmp_path, sim, started_by, pid, status="running", started_at=None):
    import datetime as _dt
    folder = tmp_path / "sims" / sim
    folder.mkdir(parents=True, exist_ok=True)
    started_at = started_at or (_dt.datetime.now() - _dt.timedelta(seconds=30)).isoformat()
    (folder / "run_state.json").write_text(json.dumps({"simulation_id": sim, "runner_status": status,
                                                       "process_pid": pid, "started_by": started_by,
                                                       "started_at": started_at}))


@pytest.fixture
def runner_proc():
    """Start a stand-in OASIS runner (the runner script and the simulation id in its argv, its own session)."""
    import subprocess
    import sys as _sys
    import time as _time
    started = []

    def spawn(sim, script="run_parallel_simulation.py", new_session=True, ignore_term=False):
        code = ("import signal, time\n" + ("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" if ignore_term else "")
                + "time.sleep(60)\n")
        argv = [_sys.executable, "-c", code, script, "--config", f"/runs/{sim}/simulation_config.json"]
        proc = subprocess.Popen(argv, start_new_session=new_session)
        started.append(proc)
        _time.sleep(0.3)
        return proc
    yield spawn
    for proc in started:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def _dead_pid():
    import subprocess
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def test_review6_1_only_live_tagged_jobs_and_runs_this_owner_started_count(queue_app, tmp_path, monkeypatch, runner_proc):
    from app import jobs
    from app.services.chat_agent.bridge import Executor
    from app.services.simulation_runner import SimulationRunner
    owner = {"plan": "apl_" + "5" * 20, "step": "s1", "workspace": WS, "attempt": "1"}
    tag = jobs.owner_tag(owner)
    store = jobs.store()
    store.enqueue("j_done", "simulation_prepare", subject="sim_r6aaaa", tag=tag)
    with store._db(immediate=True) as conn:
        conn.execute("UPDATE jobs SET status='succeeded' WHERE job_id='j_done'")
    stopped = []
    monkeypatch.setattr(SimulationRunner, "stop_run_for", classmethod(lambda cls, sim, t: stopped.append((sim, t))))
    ex = Executor()
    runner = runner_proc("sim_r6aaaa")
    # a newer run on the same simulation, started by someone else: never ours
    _run_state(tmp_path, "sim_r6aaaa", "", runner.pid)
    assert ex.simulation_busy(owner) is False
    ex.stop_simulation(owner)
    assert stopped == []
    # the current run was started by this owner: busy, and stopped
    _run_state(tmp_path, "sim_r6aaaa", tag, runner.pid)
    assert ex.simulation_busy(owner) is True
    ex.stop_simulation(owner)
    assert stopped == [("sim_r6aaaa", tag)]


def test_review6_2_ownership_is_read_from_run_state_and_its_pid_in_any_process(queue_app, tmp_path, monkeypatch,
                                                                              runner_proc):
    from app import jobs
    from app.services import simulation_runner as sr
    owner = {"plan": "apl_" + "6" * 20, "step": "s1", "workspace": WS, "attempt": "1"}
    tag = jobs.owner_tag(owner)
    assert "sim_r6bbbb" not in sr.SimulationRunner._processes             # this process holds no such run
    runner = runner_proc("sim_r6bbbb")
    _run_state(tmp_path, "sim_r6bbbb", tag, runner.pid)
    assert sr.SimulationRunner.run_active_for("sim_r6bbbb", tag) is True
    _run_state(tmp_path, "sim_r6bbbb", tag, _dead_pid())
    assert sr.SimulationRunner.run_active_for("sim_r6bbbb", tag) is False
    _run_state(tmp_path, "sim_r6bbbb", tag, runner.pid, status="completed")
    assert sr.SimulationRunner.run_active_for("sim_r6bbbb", tag) is False
    # the start records who started it: from the request's token, or from the queue job re-running the start
    token = jobs.owner_token(owner)
    with queue_app.test_request_context(headers={"X-MM-Job-Token": token}):
        assert sr._start_tag() == tag
    jobs.store().enqueue("j_start", "simulation_start", subject="sim_r6bbbb", tag=tag)
    from app.jobs import context as jctx
    ctx = jctx.JobContext(job_id="j_start")
    tok = jctx.activate(ctx)
    try:
        assert sr._start_tag() == tag
    finally:
        jctx.deactivate(ctx, tok)
    # a queue worker never runs the ticker: only the server, which holds the OASIS runs, watches plans
    monkeypatch.setenv("MM_JOB_ROLE", "worker")
    A.stop_ticker()
    A.start_ticker(A.Autopilot(scheduler=A.QueueScheduler()))
    assert A._TICKER is None


def test_review6_3_only_a_token_the_server_issued_tags_work(queue_app):
    from app import jobs
    owner = {"plan": "apl_" + "7" * 20, "step": "s1", "workspace": WS, "attempt": "1"}
    token = jobs.owner_token(owner)
    for headers, expect in (({"X-MM-Job-Token": token}, jobs.owner_tag(owner)),
                            ({"X-MM-Job-Token": "made-up-token"}, ""),
                            ({"X-MM-Job-Owner": json.dumps(owner)}, ""),
                            ({}, "")):
        with queue_app.test_request_context(headers=headers):
            assert jobs._tag() == expect
    with jobs.store()._db() as conn:                                  # only the token's hash is kept
        assert conn.execute("SELECT count(*) FROM job_tokens WHERE token_hash = ?", (token,)).fetchone()[0] == 0


def test_review6_4_the_tag_column_migration_never_hides_an_error_and_the_tag_is_in_the_insert(tmp_path, monkeypatch):
    import sqlite3
    from app.jobs.store import JobStore

    class Conn:
        def __init__(self, has_after):
            self.has_after, self.altered = has_after, False

        def execute(self, sql, *a):
            if sql.startswith("PRAGMA"):
                return [(0, "job_id"), *([(1, "tag")] if self.altered and self.has_after else [])]
            self.altered = True
            raise sqlite3.OperationalError("database is locked")
    with pytest.raises(sqlite3.OperationalError):
        JobStore._ensure_tag_column(Conn(has_after=False))           # locked and still missing: raised
    JobStore._ensure_tag_column(Conn(has_after=True))                  # another process added it: fine

    store = JobStore(str(tmp_path / "jobs.sqlite"))
    writes = []
    real = store._db

    def counting(immediate=False):
        if immediate:
            writes.append(1)
        return real(immediate)
    monkeypatch.setattr(store, "_db", counting)
    job = store.enqueue("j_tagged", "market_survey", subject="sim_x", tag='{"plan":"p"}')
    assert job["tag"] == '{"plan":"p"}' and len(writes) == 1           # one write: never claimable untagged


def test_review6_5_one_stop_per_owner_is_in_flight_at_a_time():
    svc, ex, sched = make(TEST_STEPS)
    pending = []
    svc._spawn = pending.append                                      # threads that have not run yet
    owner = {"plan": "apl_" + "8" * 20, "step": "s1", "workspace": WS, "attempt": "1"}
    for _ in range(5):
        svc._stop_owned(owner)
    assert len(pending) == 1
    pending.pop()()                                                  # that stop finishes
    svc._stop_owned(owner)
    assert len(pending) == 1 and ex.sims_stopped == [owner]


# ---------------------------------------------------------------------------------------------- review round 7 (PR #960)

@pytest.mark.parametrize("use_proc", [True, False])
def test_review7_1_a_runner_is_recognised_only_by_script_id_group_and_start_time(runner_proc, monkeypatch, use_proc):
    import datetime as _dt
    from app.services.simulation_runner import SimulationRunner as S
    if not use_proc:
        monkeypatch.setattr(S, "_proc_available", staticmethod(lambda: False))       # macOS and others: ps
    before = (_dt.datetime.now() - _dt.timedelta(seconds=30)).isoformat()
    later = (_dt.datetime.now() + _dt.timedelta(minutes=5)).isoformat()
    runner = runner_proc("sim_r7aaaa")
    assert S._is_runner(runner.pid, "sim_r7aaaa", before) is True
    assert S._is_runner(runner.pid, "sim_r7zzzz", before) is False                    # another simulation
    assert S._is_runner(runner.pid, "sim_r7aaaa", later) is False                     # older than the run: reused
    other = runner_proc("sim_r7aaaa", script="mirofish.py live --simulation")         # same id, not the runner
    assert S._is_runner(other.pid, "sim_r7aaaa", before) is False
    child = runner_proc("sim_r7aaaa", new_session=False)                             # not leading its own group
    assert S._is_runner(child.pid, "sim_r7aaaa", before) is False
    runner.kill()
    runner.wait()
    assert S._is_runner(runner.pid, "sim_r7aaaa", before) is False                    # gone


@pytest.mark.parametrize("use_proc", [True, False])
def test_review7_3_stop_run_for_stops_the_runner_and_leaves_any_other_process_alone(queue_app, tmp_path, monkeypatch,
                                                                                   runner_proc, use_proc):
    from app import jobs
    from app.services.simulation_runner import SimulationRunner as S
    if not use_proc:
        monkeypatch.setattr(S, "_proc_available", staticmethod(lambda: False))
    tag = jobs.owner_tag({"plan": "apl_" + "9" * 20, "step": "s1", "workspace": WS, "attempt": "1"})
    impostor = runner_proc("sim_r7bbbb", script="mirofish.py live --simulation")     # a reused pid, say
    _run_state(tmp_path, "sim_r7bbbb", tag, impostor.pid)
    S.stop_run_for("sim_r7bbbb", tag)
    assert impostor.poll() is None                                                    # never signalled
    runner = runner_proc("sim_r7bbbb")
    _run_state(tmp_path, "sim_r7bbbb", tag, runner.pid)
    S.stop_run_for("sim_r7bbbb", tag)
    assert runner.wait(timeout=10) is not None and impostor.poll() is None


def test_review7_1_a_runner_that_ignores_sigterm_gets_sigkill(queue_app, tmp_path, runner_proc):
    from app import jobs
    from app.services.simulation_runner import SimulationRunner as S
    tag = jobs.owner_tag({"plan": "apl_" + "8" * 20, "step": "s1", "workspace": WS, "attempt": "1"})
    runner = runner_proc("sim_r7cccc", ignore_term=True)
    _run_state(tmp_path, "sim_r7cccc", tag, runner.pid)
    for _ in range(S.KILL_AFTER):
        S.stop_run_for("sim_r7cccc", tag)
    assert runner.poll() is None                                                      # SIGTERM is ignored
    S.stop_run_for("sim_r7cccc", tag)                                                 # then SIGKILL
    assert runner.wait(timeout=10) is not None


def test_review7_2_a_token_is_minted_only_for_a_started_job_checked_by_workspace_and_revoked(queue_app, tmp_path,
                                                                                         monkeypatch):
    from app import jobs
    from app.services.chat_agent.bridge import Executor
    monkeypatch.setenv("HOME", str(tmp_path))
    ex = Executor()
    m = ex.m
    owner = {"plan": "apl_" + "7" * 20, "step": "s1", "workspace": WS, "attempt": "1"}

    def tokens():
        with jobs.store()._db() as conn:
            return conn.execute("SELECT count(*) FROM job_tokens").fetchone()[0]

    class Proc:
        pid = 999997

        def poll(self):
            return 0
    seen = {}

    def popen(*a, **k):
        seen["env"] = k.get("env") or {}
        return Proc()
    with monkeypatch.context() as mp:
        mp.setattr(m, "call", lambda name, args, ctx: {"ok": True})                  # a tool that starts no job
        ex.call("doctor", {}, owner=owner)
    assert tokens() == 0
    with monkeypatch.context() as mp:
        mp.setattr(m.subprocess, "Popen", popen)
        mp.setattr(m, "call", lambda name, args, ctx: m.job(["cli", "survey"], "survey"))
        ex.call("doctor", {}, owner=owner)
    assert tokens() == 1
    token = seen["env"]["MM_JOB_TOKEN"]
    with queue_app.test_request_context(headers={"X-MM-Job-Token": token}):
        assert jobs._tag() == jobs.owner_tag(owner)
    other = jobs.owner_token({**owner, "workspace": "ws_someone_else"})              # not this request's workspace
    with queue_app.test_request_context(headers={"X-MM-Job-Token": other}):
        assert jobs._tag() == ""
    ex.revoke_tokens(owner)
    with queue_app.test_request_context(headers={"X-MM-Job-Token": token}):
        assert jobs._tag() == ""


def test_review7_2_a_steps_tokens_are_revoked_once_its_job_has_ended():
    steps = [{"tool": "run_test", "phase": "test",
              "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]
    svc, ex, sched = make(steps, ex=APExecutor(job_tools={"run_test"}))
    pid = _running(svc, sched, steps, cap=5.0)
    sched.drain()
    jid = svc.get(pid)["steps"][0]["job"]["id"]
    svc.tick()
    assert ex.revoked == []                                                           # still running
    ex.bg[jid].update(status="done", alive=False)
    svc.tick()
    assert ex.revoked == [{"plan": pid, "step": "s1", "workspace": WS, "attempt": "1"}]
