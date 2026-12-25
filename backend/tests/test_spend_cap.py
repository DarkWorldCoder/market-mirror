"""The hard dollar cap: prices, the run ledger, the stop before a call, retries, the API and the dashboard row."""

import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.utils import openai_chat_compat, retry, spend_cap


@pytest.fixture(autouse=True)
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("MM_SPEND_FILE", str(tmp_path / "spend_cap.json"))
    monkeypatch.delenv("MM_MAX_SPEND_USD", raising=False)
    monkeypatch.delenv("MM_USD_PER_MTOK", raising=False)
    monkeypatch.setitem(spend_cap._PROCESS, "spent_usd", 0.0)
    monkeypatch.setitem(spend_cap._PROCESS, "calls", 0)
    return tmp_path / "spend_cap.json"


class FakeClient:
    def __init__(self):
        self.sent = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.sent += 1
        return SimpleNamespace(model=kw.get("model"), choices=[], usage=SimpleNamespace(
            prompt_tokens=100_000, completion_tokens=10_000, prompt_tokens_details=SimpleNamespace(cached_tokens=40_000)))


def service_call(service, client):
    from app.services import feed_test, persona_planner
    from app.services.oasis_profile_generator import OasisProfileGenerator
    from app.services.simulation_config_generator import SimulationConfigGenerator

    if service == "persona":
        return persona_planner._llm_json(client, "test", "prompt")
    if service == "feed":
        return feed_test._llm_json(client, "test", "system", "prompt")
    if service == "config":
        config = SimulationConfigGenerator.__new__(SimulationConfigGenerator)
        config.client, config.model_name = client, "test"
        return config._call_llm_with_retry("prompt", "system")
    profiles = OasisProfileGenerator.__new__(OasisProfileGenerator)
    profiles.client, profiles.model_name = client, "test"
    return profiles._generate_profile_with_llm("Amy", "Person", "summary", {}, "context")


@pytest.mark.parametrize("service", ["persona", "feed", "config", "profile"])
@pytest.mark.parametrize("after_timeout", [False, True])
def test_service_stops_at_cap(monkeypatch, service, after_timeout):
    sleep = Mock()
    monkeypatch.setattr("time.sleep", sleep)
    cap = spend_cap.SpendCapReached("stop")
    client = FakeClient()
    create = client.chat.completions.create = Mock(side_effect=[TimeoutError(), cap] if after_timeout else [cap])
    with pytest.raises(spend_cap.SpendCapReached) as exc:
        service_call(service, client)
    assert exc.value is cap
    assert create.call_count == (2 if after_timeout else 1)
    assert sleep.call_count == int(after_timeout and service != "feed")


@pytest.mark.parametrize("service", ["persona", "feed", "config", "profile"])
def test_service_preserves_ordinary_failure_handling(monkeypatch, service):
    monkeypatch.setattr("time.sleep", Mock())
    client = FakeClient()
    error = TimeoutError("temporary")
    create = client.chat.completions.create = Mock(side_effect=error)
    if service == "profile":
        assert service_call(service, client)["persona"]
    else:
        with pytest.raises((RuntimeError, TimeoutError)) as exc:
            service_call(service, client)
        assert exc.value is error or exc.value.__cause__ is error
    assert create.call_count == 3


@pytest.mark.parametrize("service", ["persona", "feed", "config", "profile"])
def test_service_recovers_after_timeout(monkeypatch, service):
    monkeypatch.setattr("time.sleep", Mock())
    client = FakeClient()
    message = SimpleNamespace(content='{"bio":"writer","persona":"reader"}')
    reply = SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=None)
    create = client.chat.completions.create = Mock(side_effect=[TimeoutError(), reply])
    assert service_call(service, client)["persona"] == "reader"
    assert create.call_count == 2


@pytest.mark.parametrize("service", ["persona", "feed", "config", "profile"])
def test_outer_fallbacks_propagate_cap(monkeypatch, service):
    from app.services import feed_test, persona_planner
    from app.services.oasis_profile_generator import OasisProfileGenerator
    from app.services.simulation_config_generator import SimulationConfigGenerator

    cap = spend_cap.SpendCapReached("stop")
    call = Mock(side_effect=cap)
    monkeypatch.setattr("time.sleep", Mock())
    with pytest.raises(spend_cap.SpendCapReached) as exc:
        if service == "persona":
            caller = Mock(text=call)
            persona_planner._ask_rows(caller, 0, lambda batch, attempt: "prompt", [object()],
                                      "rows", Mock(), "test", 100, 0.5)
        elif service == "feed":
            monkeypatch.setattr(feed_test, "_llm_json", call)
            feed_test.organic_pool(FakeClient(), "test", next(iter(feed_test.PLATFORMS)), "US", "context")
        elif service == "config":
            config = SimulationConfigGenerator.__new__(SimulationConfigGenerator)
            config._call_llm_with_retry = call
            config._generate_time_config("context", 1)
        else:
            profiles = OasisProfileGenerator.__new__(OasisProfileGenerator)
            profiles.generate_profile_from_entity = call
            profiles.generate_profiles_from_entities([Mock() for _ in range(8)], parallel_count=1)
    assert exc.value is cap
    call.assert_called_once()


def test_prices_and_cache_discount(monkeypatch):
    assert spend_cap.price_for("claude-haiku-4-5")[0] == (1.0, 5.0)
    assert spend_cap.price_for("claude-opus-4-1")[0] == (15.0, 75.0)
    assert spend_cap.price_for("something-new")[1].startswith("default")
    assert spend_cap.cost_usd("claude-haiku-4-5", 1_000_000, 0) == pytest.approx(1.0)
    assert spend_cap.cost_usd("claude-haiku-4-5", 1_000_000, 0, cache_read=1_000_000) == pytest.approx(0.1)
    monkeypatch.setenv("MM_USD_PER_MTOK", "2,4")
    assert spend_cap.cost_usd("claude-haiku-4-5", 1_000_000, 1_000_000) == pytest.approx(6.0)


def test_claude_3_5_haiku_ids_get_its_price():
    for model in ("claude-3-5-haiku-20241022", "claude-3-5-haiku-latest", "anthropic/claude-3.5-haiku",
                  "anthropic.claude-3-5-haiku-20241022-v1:0"):
        assert spend_cap.price_for(model)[0] == (0.8, 4.0), model
    assert spend_cap.price_for("claude-haiku-4-5")[0] == (1.0, 5.0)


def test_no_cap_means_no_ledger_and_no_stop(ledger):
    client = FakeClient()
    for _ in range(3):
        openai_chat_compat.create_chat_completion(client, model="claude-haiku-4-5", messages=[{"role": "user", "content": "hi"}])
    assert client.sent == 3 and not ledger.exists() and spend_cap.status() is None


def test_run_cap_stops_new_calls_and_records_spend():
    spend_cap.arm(0.1, "run-a")
    client = FakeClient()
    msgs = [{"role": "user", "content": "hi"}]
    openai_chat_compat.create_chat_completion(client, model="claude-haiku-4-5", messages=msgs)
    st = spend_cap.status()
    # 60k plain input at $1 + 40k cached at $0.10 + 10k output at $5 per million = $0.114
    assert st["calls"] == 1 and st["spent_usd"] == pytest.approx(0.114) and st["reached"]
    with pytest.raises(spend_cap.SpendCapReached, match="max_spend_usd"):
        openai_chat_compat.create_chat_completion(client, model="claude-haiku-4-5", messages=msgs)
    assert client.sent == 1                       # nothing was sent once the cap was reached
    final = spend_cap.disarm()
    assert final["label"] == "run-a" and spend_cap.status() is None
    assert os.path.exists(os.environ["MM_SPEND_FILE"]) and os.path.getsize(os.environ["MM_SPEND_FILE"]) == 0   # kept, empty
    openai_chat_compat.create_chat_completion(client, model="claude-haiku-4-5", messages=msgs)
    assert client.sent == 2


def test_bad_limits_are_refused():
    for bad in (0, -1, "abc", None):
        with pytest.raises(ValueError):
            spend_cap.arm(bad)


def test_stale_cap_lapses(monkeypatch):
    spend_cap.arm(0.01)
    spend_cap.charge_tokens("claude-haiku-4-5", 1_000_000, 0)
    with pytest.raises(spend_cap.SpendCapReached):
        spend_cap.check()
    monkeypatch.setattr(spend_cap, "TTL_S", 0)
    spend_cap.check()                               # a cap left by a killed run no longer blocks
    assert spend_cap.status() is None


def test_process_cap(monkeypatch):
    monkeypatch.setenv("MM_MAX_SPEND_USD", "0.5")
    spend_cap.charge_tokens("claude-haiku-4-5", 400_000, 0)
    spend_cap.check()
    spend_cap.charge_tokens("claude-haiku-4-5", 200_000, 0)
    with pytest.raises(spend_cap.SpendCapReached, match="MM_MAX_SPEND_USD"):
        spend_cap.check()


def test_retry_does_not_retry_a_reached_cap():
    calls = []

    @retry.retry_with_backoff(max_retries=3, initial_delay=0)
    def call():
        calls.append(1)
        raise spend_cap.SpendCapReached("cap")
    with pytest.raises(spend_cap.SpendCapReached):
        call()
    assert len(calls) == 1


def test_api_arms_reads_and_lifts_the_cap():
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    headers = {}
    token = os.environ.get("MM_API_AUTH_TOKEN") or os.environ.get("API_AUTH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    c = app.test_client()
    assert c.post("/api/simulation/spend-cap", json={"max_spend_usd": "x"}, headers=headers).status_code == 400
    armed = c.post("/api/simulation/spend-cap", json={"max_spend_usd": 2, "label": "r"}, headers=headers).get_json()["data"]
    assert armed["limit_usd"] == 2 and armed["cap_id"]
    busy = c.post("/api/simulation/spend-cap", json={"max_spend_usd": 3, "label": "other"}, headers=headers)
    assert busy.status_code == 409 and busy.get_json()["cap_busy"]
    assert c.get("/api/simulation/spend-cap", headers=headers).get_json()["data"]["label"] == "r"
    assert c.delete("/api/simulation/spend-cap?cap_id=nope", headers=headers).get_json()["data"] is None
    assert c.delete(f"/api/simulation/spend-cap?cap_id={armed['cap_id']}", headers=headers).get_json()["data"]["label"] == "r"
    assert c.get("/api/simulation/spend-cap", headers=headers).get_json()["data"] is None


def test_dashboard_row():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "claude_cli"))
    import exporter
    assert exporter.spend_cap_row({}) == ""
    row = exporter.spend_cap_row({"spend_cap": {"limit_usd": 5, "spent_usd": 5.2, "calls": 300, "reached": True}})
    assert "$5.20 of $5.00" in row and "300 model calls" in row and "reached" in row


def test_bad_ttl_env_falls_back(monkeypatch):
    monkeypatch.setenv("MM_SPEND_CAP_TTL_S", "a day")
    assert spend_cap._ttl() == 24 * 3600


def test_a_second_run_cannot_replace_an_armed_cap_and_cleanup_is_by_id():
    first = spend_cap.arm(1.0, "run-a")
    with pytest.raises(spend_cap.CapBusy, match="run-a"):
        spend_cap.arm(2.0, "run-b")
    second = spend_cap.arm(2.0, "run-b", replace=True)
    assert spend_cap.disarm(first["cap_id"]) is None              # run-a's late cleanup leaves run-b's cap alone
    assert spend_cap.status()["cap_id"] == second["cap_id"]
    assert spend_cap.disarm(second["cap_id"])["label"] == "run-b" and spend_cap.status() is None
    spend_cap.arm(1.0, "run-c")                                    # free again


def test_cli_cap_helpers():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "claude_cli"))
    import mirofish

    class FakeClient:
        def __init__(self):
            self.calls = []

        def data(self, method, path, **kw):
            self.calls.append((method, kw.get("params"), kw.get("json")))
            if method == "POST":
                raise mirofish.CLIError("POST /api/simulation/spend-cap -> HTTP 409: another run's spend cap is armed")
            return None
    fc = FakeClient()
    with pytest.raises(mirofish.CLIError, match="spend-cap --clear"):
        mirofish.arm_spend_cap(fc, 5, "/runs/x")
    mirofish.disarm_spend_cap(fc, "abc")
    assert fc.calls[-1] == ("DELETE", {"cap_id": "abc"}, None)
    assert mirofish.disarm_spend_cap(fc, None) is None
    assert mirofish.spend_cap_stopped(mirofish.CLIError("POST /x -> HTTP 409: spend cap reached: about $5.01"))
    assert not mirofish.spend_cap_stopped(mirofish.CLIError("POST /x -> HTTP 500: boom"))


def test_market_test_lifts_its_cap_when_it_fails(monkeypatch):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "claude_cli"))
    import mirofish
    lifted = []

    def failing_run(c, a, armed):
        armed.append("cap-1")
        raise mirofish.CLIError("upload failed")
    monkeypatch.setattr(mirofish, "_market_test", failing_run)
    monkeypatch.setattr(mirofish, "disarm_spend_cap", lambda c, cid: lifted.append(cid))
    with pytest.raises(mirofish.CLIError, match="upload failed"):
        mirofish.cmd_market_test(object(), SimpleNamespace(config="x.json"))
    assert lifted == ["cap-1"]
