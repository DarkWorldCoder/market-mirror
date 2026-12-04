"""Autopilot for the chat agent, with a fake model, fake tools and an in-test scheduler: no model calls, no network.

What is checked: the plan and its estimate, nothing running before approval, the cap pausing a spend step (and the
spend cap armed at what is left), an out-of-plan step pausing, retry then pause, phase switches, Stop cancelling
jobs, resuming after a restart without spending twice, and workspace isolation (service and API).
"""
import copy
import math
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

    def call(self, name, args, *, answers=None, allowed_urls=None, approval=None):
        self.caps_seen.append((name, copy.deepcopy(spend_cap.status())))
        if name in self.job_tools:
            self.attempts.append((name, copy.deepcopy(args), answers))
            self.calls.append((name, copy.deepcopy(args), answers or approval))
            jid = secrets.token_hex(5)
            value = self.results.get(name, {"stage": "done", "tool": name})
            self.bg[jid] = {"status": "running", "result": value}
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

    def cancel_job(self, job_id, pid=None):
        self.cancelled.append(job_id)
        if job_id in self.bg:
            self.bg[job_id]["status"] = "cancelled"
        return True

    def simulation_people(self, simulation_id):
        return 24


class InlineScheduler:
    """Queue jobs in memory; drain() runs them like the durable queue's worker would."""

    def __init__(self):
        self.svc = None
        self.jobs, self.queue, self.cancelled, self.workspaces = {}, [], [], []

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
            self.svc.advance(plan_id)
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
        svc.approve(plan["id"], {}, workspace=WS, user=None)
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
    plan = svc.approve(plan["id"], {"revision": plan["revision"], "cap_usd": plan["default_cap"]}, workspace=WS,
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
    svc.approve(plan["id"], {"cap_usd": 0.05}, workspace=WS, user=None)      # below the market test's estimate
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
    svc.approve(plan["id"], {"cap_usd": 1.0}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": 0.5}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    svc.pause(plan["id"], workspace=WS)
    sched.drain()
    plan = svc.get(plan["id"])
    assert plan["status"] == A.PAUSED and ex.calls == []
    # a cheaper replacement keeps the approval for the cost, but the new spend tool is not in the plan
    plan = svc.change(plan["id"], {"revision": plan["revision"], "steps": [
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
    svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    svc.pause(plan["id"], workspace=WS)
    plan = svc.change(plan["id"], {"steps": [
        {"id": "s1", "tool": "doctor", "args": {}},
        {"tool": "run_test", "args": {"simulation_id": SIM, "spec": {"type": "ad", "variants": ["A", "B"]}}}]},
        workspace=WS, user=None)
    assert plan["status"] == A.AWAITING and plan["approval"]["superseded_at"]
    sched.drain()
    assert ex.calls == []
    plan = svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    sched.drain()
    assert svc.get(plan["id"])["status"] == A.DONE and spend_steps(ex) == ["run_test"]


# ---------------------------------------------------------------------------------------------- 5. retry then pause

def test_a_failed_step_is_retried_with_backoff_then_pauses_with_a_question():
    clock = Clock()
    ex = APExecutor({"results": RuntimeError("run folder is locked")})
    steps = [{"tool": "doctor", "args": {}}, {"tool": "results", "phase": "review", "args": {"run": "fitloop_v2"}}]
    svc, ex, sched = make(steps, ex=ex, clock=clock)
    plan = create(svc)
    svc.approve(plan["id"], {}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
    job_id = svc.get(plan["id"])["job"]
    assert jobs.get(job_id)["status"] == "queued" and jobs.get(job_id)["handler"] == "autopilot"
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
        svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": plan["default_cap"]}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": round(est * 3, 2)}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": round(est * 1.25, 2)}, workspace=WS, user=None)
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
    svc.approve(plan["id"], {"cap_usd": round(plan["estimate"]["usd"] * 3, 2)}, workspace=WS, user=None)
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
                 lambda: svc.approve(plan["id"], {}, workspace=other, user=user),
                 lambda: svc.stop(plan["id"], workspace=other),
                 lambda: svc.change(plan["id"], {"steps": []}, workspace=other, user=user)):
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
    assert b.post(f"/api/workspace/autopilot/plans/{plan['id']}/approve", headers=hb, json={}).status_code == 404
    assert b.get("/api/workspace/autopilot/plans", headers=hb).json["data"]["plans"] == []
    assert a.get(f"/api/workspace/autopilot/plans/{plan['id']}", headers=ha).status_code == 200
    assert ex.calls == []
