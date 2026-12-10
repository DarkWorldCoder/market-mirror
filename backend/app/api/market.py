"""
MarketMirror API: marketing tests that run on a prepared simulation's personas.

    POST /api/simulation/feed-test             {simulation_id, creatives:[...], organic_per_feed?, max_personas?, parallel?}
    POST /api/simulation/market-task/status    {task_id}
    GET  /api/simulation/<simulation_id>/feed-test
    POST /api/simulation/analyst-panel         {simulation_id, material:{...}, analysts?, brief?}
    GET  /api/simulation/<simulation_id>/analyst-panel
    POST /api/simulation/ssr                   {items:[{id, scale, text}], temperature?, engine?}  (synchronous)
    POST /api/simulation/objection-check       {items:[{id, text, self_tag}]}  (synchronous, Jev)
    POST /api/simulation/brain-response        {simulation_id, creatives?}  (TRIBE v2 sidecar; off unless MM_BRAIN_RESPONSE_URL)
    POST /api/simulation/page-test             {simulation_id, kind: five_second|first_click|preference, spec}

The feed test takes `seeds` (repeat with different seeds and report the spread)
or `seed` (one run with that seed).

Long work runs in a background thread tracked by the shared TaskManager; results
are saved as JSON in the simulation folder so exports can pick them up later.
"""

import json
import os
import traceback
from typing import Any, Dict, List

from flask import jsonify, request

from claude_cli import actuals
from ..services import predict as prediction
from ..services import creative_vision, feed_test

from . import simulation_bp
from ..config import Config
from .. import jobs
from ..models.task import TaskManager, TaskStatus
from ..services.simulation_manager import SimulationManager
from ..utils.logger import get_logger

logger = get_logger('mirofish.api.market')

RESULT_FILES = {"feed-test": "feed_test.json", "analyst-panel": "analyst_panel.json",
                "market-report": "market_report.json", "pitch": "pitch.json", "email-test": "email_test.json",
                "website-test": "website_test.json", "thought-stream": "thought_stream.json",
                "focus-group": "focus_group.json", "choice-test": "choice_test.json",
                "questionnaire": "questionnaire.json", "brain-response": "brain_response.json",
                "page-test": "page_test.json"}


@simulation_bp.route('/website-test', methods=['POST'])
def start_website_test():
    """Run a bounded real-browser journey with the simulation's existing personas."""
    from ..services import website_test
    import uuid
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "request body must be an object"}), 400
    sid = data.get("simulation_id") or ""
    try:
        root = _sim_dir(sid)
        spec = website_test.normalize(data.get("spec"))
        people, _ = _people(sid)
        if not people:
            raise ValueError("prepare personas before testing a website")
    except LookupError as error:
        return jsonify({"success": False, "error": str(error)}), 404
    except (ValueError, TypeError) as error:
        return jsonify({"success": False, "error": str(error)}), 400
    run_id = "website_" + uuid.uuid4().hex[:12]
    def work(progress):
        client = _client().with_options(timeout=60, max_retries=1)
        result = website_test.run(client, Config.LLM_MODEL_NAME, people, spec,
                                  os.path.join(root, run_id), progress)
        result["run_id"] = run_id
        with open(result["files"]["result"], "w", encoding="utf-8") as output:
            json.dump(result, output, ensure_ascii=False, indent=2)
        if result["status"] == "failed":
            raise RuntimeError("All browser sessions failed; inspect " + result["files"]["result"])
        return result
    return jsonify({"success": True, "data": {"task_id": _start("website-test", sid, work, replay=False),
                                               "simulation_id": sid, "run_id": run_id}})


@simulation_bp.route('/<simulation_id>/website-test', methods=['GET'])
def get_website_test(simulation_id):
    try:
        root = _sim_dir(simulation_id)
        run_id = request.args.get("run_id")
        if run_id:
            if not __import__('re').fullmatch(r"website_[a-f0-9]{12}", run_id):
                raise ValueError("invalid website run_id")
            root = os.path.join(root, run_id)
        with open(os.path.join(root, "website_test.json"), encoding="utf-8") as source:
            return jsonify({"success": True, "data": json.load(source)})
    except (LookupError, FileNotFoundError) as error:
        return jsonify({"success": False, "error": str(error)}), 404
    except ValueError as error:
        return jsonify({"success": False, "error": str(error)}), 400


@simulation_bp.route('/actuals-import', methods=['POST'])
def import_actuals():
    """Normalize a local export with row-level validation and provenance."""
    data = request.get_json(silent=True) or {}
    try:
        result = actuals.normalize(str(data.get("file") or ""), str(data.get("source_type") or ""),
                                   data.get("mapping"), str(data.get("source") or ""),
                                   str(data.get("market") or ""), str(data.get("date") or ""),
                                   str(data.get("quality") or ""))
        out_dir = os.path.join(Config.UPLOAD_FOLDER, "actuals_imports")
        path = actuals.save(result, os.path.join(out_dir, f"actuals_{__import__('uuid').uuid4().hex[:12]}.json"))
        return jsonify({"success": True, "data": {"file": path, **result}})
    except (OSError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400


@simulation_bp.route('/holdout-backtest', methods=['POST'])
def holdout_backtest():
    data = request.get_json(silent=True) or {}
    try:
        pairs = data.get("pairs")
        if not isinstance(pairs, list):
            raise ValueError("pairs must be an array")
        return jsonify({"success": True, "data": prediction.holdout_backtest(pairs)})
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400


def _client():
    """The configured model client: always the provider pool (one slot for a single provider), so Claude with an
    API key goes through the native Messages API with prompt caching."""
    if not Config.LLM_POOL and not Config.LLM_API_KEY:
        raise ValueError("LLM_API_KEY is not configured")
    pool = Config.get_model_pool()
    if not pool.slots:
        raise ValueError("no model provider is configured")
    return pool


def _client_for(people):
    """The client for a test on these people: with several providers each person is answered by the provider
    that wrote them."""
    client = _client()
    if getattr(client, "is_multi", False) and hasattr(client, "with_people"):
        return client.with_people(people)
    return client


def _local_gateway() -> bool:
    """True when a provider slot is a local login gateway (it passes text only)."""
    try:
        pool = Config.get_model_pool()
    except Exception:  # noqa: BLE001
        return False
    for slot in getattr(pool, "slots", []) or []:
        url = str(getattr(slot, "base_url", "") or getattr(getattr(slot, "client", None), "base_url", "") or "")
        if "127.0.0.1" in url or "localhost" in url:
            return True
    return False


def _vision_complete():
    """complete(system, parts) -> (text, usage) on the configured model, for creative_vision."""
    client = _client()

    def complete(system, parts):
        from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
        resp = create_chat_completion(client, model=Config.LLM_MODEL_NAME, temperature=0, max_tokens=1500,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": parts}])
        u = getattr(resp, "usage", None)
        return extract_chat_completion_text(resp), {
            "input_tokens": getattr(u, "prompt_tokens", 0) or 0, "output_tokens": getattr(u, "completion_tokens", 0) or 0}
    return complete


def _sim_dir(simulation_id: str) -> str:
    manager = SimulationManager()
    if not manager.get_simulation(simulation_id):
        raise LookupError(f"simulation not found: {simulation_id}")
    return manager._get_simulation_dir(simulation_id)


def _people(simulation_id: str):
    from ..services.feed_test import people_from_simulation
    manager = SimulationManager()
    cfg = manager.get_simulation_config(simulation_id) or {}
    profiles = []
    for platform in ("reddit", "twitter"):
        try:
            profiles = manager.get_profiles(simulation_id, platform)
        except ValueError:
            profiles = []
        if profiles:
            break
    return people_from_simulation(profiles, cfg.get("persona_index") or []), cfg


def _profile(simulation_id: str):
    """The project's product profile (or None) for a simulation."""
    try:
        from ..models.project import ProjectManager
        from ..services import product_profile as pp
        state = SimulationManager().get_simulation(simulation_id)
        pid = getattr(state, "project_id", None) if state else None
        return pp.load(ProjectManager._get_project_dir(pid)) if pid else None
    except Exception:  # noqa: BLE001 - optional
        return None


def _voices(simulation_id: str):
    """voices.json of the simulation's project (from `research`), or None."""
    try:
        from ..models.project import ProjectManager
        state = SimulationManager().get_simulation(simulation_id)
        pid = getattr(state, "project_id", None) if state else None
        path = os.path.join(ProjectManager._get_project_dir(pid), "voices.json") if pid else ""
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    except Exception:  # noqa: BLE001 - optional
        pass
    return None


MEMORY_EVENTS = {"feed-test": "events_from_feed_test", "email-test": "events_from_email_test", "pitch": "events_from_pitch"}


def _memory_scope(data) -> str:
    """Which behaviour-state scope a test reads and writes ("" = memory off). Study cells pass their own name."""
    scope = data.get("memory_scope")
    if scope is False or (scope is not None and str(scope).lower() in ("off", "none", "false")):
        return ""
    return str(scope or "default")[:80]


def _emotion_mode(data) -> str:
    """off | observe | on: whether the simulated people report feelings, and whether those feelings steer them."""
    from ..services import emotion
    return emotion.mode((data or {}).get("emotions"))


def _traits_by_agent(people) -> dict:
    from ..services import emotion
    return {str(p["agent_id"]): p.get("affect_traits") or emotion.affect_traits(p) for p in people or []
            if p.get("agent_id") is not None}


def _brand(simulation_id: str) -> str:
    prof = _profile(simulation_id) or {}
    return str(prof.get("name") or "the brand")[:60]


def _with_history(people, simulation_id: str, scope: str, mode: str = None):
    """Copy of people with each person's memory block (what already happened to them) under "history", and (unless
    emotions are off) their stable affect traits; in emotions mode "on" the block also says how they feel now."""
    from ..services import emotion
    emo_mode = emotion.mode(mode)
    if emo_mode != "off":
        people = [{**p, "affect_traits": p.get("affect_traits") or emotion.affect_traits(p)} for p in people]
    if not scope:
        return people
    from ..services import behavior_state
    try:
        sim_dir = _sim_dir(simulation_id)
    except LookupError:
        return people
    data = behavior_state.load(sim_dir)
    brand = _brand(simulation_id) if emo_mode == "on" else ""
    out = [{**p, "history": behavior_state.prompt_block(sim_dir, p["agent_id"], scope, data=data, mode=emo_mode, brand=brand)}
           for p in people]
    if emo_mode == "on":                      # the mood when this test reaches them drives the couplings
        agents = ((data.get("scopes") or {}).get(scope) or {})
        for p in out:
            rec = agents.get(str(p["agent_id"])) or {}
            now = emotion.at_next_test(rec.get("state"), p.get("affect_traits"))
            if now:
                p["affect_now"] = now
    return out


def _words_check(result) -> None:
    """Check each recorded feeling's pleasantness against the person's own words (local embeddings, no model call)."""
    emo = result.get("emotion") if isinstance(result, dict) else None
    if not isinstance(emo, dict) or emo.get("mode") in (None, "off"):
        return
    from ..services import emotion, ssr
    pairs = emotion.feel_pairs({k: v for k, v in result.items() if k != "emotion"})
    if not pairs:
        return
    try:
        emo["words_check"] = ssr.affect_agreement(pairs)
    except Exception as e:  # noqa: BLE001 - an extra quality check, never fails a test
        logger.info(f"feelings words check skipped: {e}")


def _jev_extras(kind: str, simulation_id: str, result) -> None:
    """After-the-fact Jev labels (when a key is set): grouped landing-page drop causes for a feed test, and an
    independent check of the pitch's objection tags. Never fails a test."""
    if not isinstance(result, dict) or kind not in ("feed-test", "pitch"):
        return
    from ..services import jev_labels
    try:
        if not jev_labels.enabled():
            return
        cache = os.path.join(_sim_dir(simulation_id), jev_labels.CACHE_FILE)
        if kind == "feed-test":
            dc = jev_labels.drop_causes(result, cache)
            if dc:
                result["drop_causes"] = dc
                for cid, causes in dc["per_creative"].items():     # next to each ad's landing funnel
                    lf = (((result.get("summary") or {}).get("per_creative") or {}).get(cid) or {}).get("landing")
                    if isinstance(lf, dict) and causes:
                        lf["drop_causes"] = causes
                        lf["drop_causes_basis"] = {"labelled": sum(c["count"] for c in causes),
                                                   "reasons": dc["per_creative_reasons"].get(cid, 0)}
        else:
            from ..services import pitch as pitch_mod
            chk = jev_labels.pitch_objection_check(result, pitch_mod.OBJECTION_TYPES)
            if chk:
                result["objection_check"] = chk
    except Exception as e:  # noqa: BLE001 - an extra, never fails a test
        logger.info(f"{kind}: Jev labels skipped: {e}")


def _record_memory(kind: str, simulation_id: str, result, scope: str, emotions: str = None, traits=None) -> None:
    if not scope or kind not in MEMORY_EVENTS or not isinstance(result, dict):
        return
    from ..services import behavior_state
    try:
        events = getattr(behavior_state, MEMORY_EVENTS[kind])(result, _brand(simulation_id))
        n = behavior_state.record(_sim_dir(simulation_id), events, scope, mode=emotions, traits_by_agent=traits)
        result["memory"] = {"scope": scope, "events_recorded": n}
    except Exception as e:  # noqa: BLE001 - memory is an extra, never fails a test
        logger.warning(f"{kind}: behaviour memory not recorded: {e}")


def _start(kind: str, simulation_id: str, work, memory_scope: str = "", emotions: str = None, traits=None,
           replay: bool = True, spends=True):
    """Queue `work` as a durable job (app/jobs) behind a task the client polls. The job keeps this request, so a queue
    worker in another process, or this server after a restart, can run it again; cancelled jobs write no result.
    replay=False for an endpoint that hands the client an id it made up before queueing (the re-run would make
    another): such a job runs only in this process. spends="out_of_process" for work whose model calls happen in
    the simulation subprocess (pitch): an interrupted attempt then always waits for approval."""
    tm = TaskManager()
    task_id = tm.create_task(task_type=f"market_{kind}", metadata={"simulation_id": simulation_id})

    def progress(done, total):
        jobs.checkpoint()                    # a cancelled job stops at its next progress update
        tm.update_task(task_id, progress=int(100 * done / max(total, 1)), message=f"{kind}: {done}/{total}")

    def run():
        tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=1, message=f"{kind} started")
        result = work(progress)
        _words_check(result)
        _jev_extras(kind, simulation_id, result)
        jobs.checkpoint()                    # cancelled: keep no memory and write no result
        _record_memory(kind, simulation_id, result, memory_scope, emotions, traits)
        path = os.path.join(_sim_dir(simulation_id), RESULT_FILES[kind])
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        out = {"simulation_id": simulation_id, "file": path}
        tm.complete_task(task_id, out)
        return out

    jobs.submit(task_id, run, kind=f"market_{kind}", subject=simulation_id, replay=replay, spends=spends)
    return task_id


@simulation_bp.route('/feed-test', methods=['POST'])
def start_feed_test():
    from ..services import feed_test
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    try:
        _sim_dir(sid or "")
        creatives = feed_test.normalize_creatives(data.get("creatives"))
        landing = feed_test.normalize_landing(data.get("landing"))
        competitor = feed_test.normalize_competitor(data.get("competitor"))
        from ..services import exposure_effects
        exposure_effects.parse_wearout(data.get("wearout"))      # bad settings fail now, not inside the task
        exposure_effects.parse_dwell(data.get("dwell"))
        people, cfg = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    if not people:
        return jsonify({"success": False, "error": "no personas yet: prepare the simulation first"}), 400
    try:
        seed = int(data.get("seed") or 5)
        n_seeds = max(1, min(int(data.get("seeds") or 1), 10))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "seed and seeds must be integers"}), 400
    limit = data.get("max_personas")
    if isinstance(limit, int) and limit > 0:
        people = people[:limit]
    organic = max(2, min(int(data.get("organic_per_feed") or 5), 12))
    parallel = max(1, min(int(data.get("parallel") or 8), 32))
    context = json.dumps((cfg.get("persona_spec") or {}).get("segments") or [], ensure_ascii=False)[:2000]
    prof = _profile(sid)
    if prof:
        from ..services import product_profile as pp
        context = pp.render_text(prof, 1500) + "\n" + context

    voices = _voices(sid)
    scope = _memory_scope(data)
    emo = _emotion_mode(data)
    people = _with_history(people, sid, scope, emo)

    vision = str(data.get("vision") or "describe").lower()
    if vision not in ("describe", "direct", "off"):
        return jsonify({"success": False, "error": "vision must be describe, direct or off"}), 400
    if vision == "direct" and _local_gateway():
        logger.info("feed test: vision direct needs an API provider; the local login gateway gets the described image")
        vision = "describe"
    sim_dir = _sim_dir(sid)

    def work(progress):
        nonlocal creatives
        vision_info = None
        if vision != "off" and any(creative_vision.has_visual(c) for c in creatives):
            creatives, vision_info = creative_vision.prepare(creatives, _vision_complete(),
                                                             os.path.join(sim_dir, "creative_vision"), logger.warning)
        result = feed_test.run_multi_seed(_client_for(people), Config.LLM_MODEL_NAME, creatives, people,
                                        seeds=feed_test.seed_list(seed, n_seeds), context=context, voices=voices,
                                        organic_per_feed=organic, parallel=parallel, progress=progress,
                                        waves=int(data.get("waves") or 3), landing=landing,
                                        exposures=int(data.get("exposures") or 2),
                                        attention_gate=data.get("attention_gate", True) is not False,
                                        benchmarks=data.get("benchmarks") if isinstance(data.get("benchmarks"), dict) else None,
                                        competitor=competitor,
                                        include_generic_baseline=bool(data.get("include_generic_baseline")),
                                        vision=vision, emotions=emo, wearout=data.get("wearout"),
                                        dwell=data.get("dwell"))
        if vision_info:
            result["vision_pass"] = vision_info
        return result

    task_id = _start("feed-test", sid, work, **({"memory_scope": scope} if scope else {}), emotions=emo,
                     traits=_traits_by_agent(people))
    feeds = len(feed_test.assign(creatives, people))
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "personas": len(people),
                                              "feeds": feeds, "creatives": len(creatives), "seeds": n_seeds}})


@simulation_bp.route('/choice-test', methods=['POST'])
def start_choice_test():
    """POST {simulation_id, kind: maxdiff|conjoint|gabor_granger, spec, max_personas?, segment?} -> background task
    writing choice_test.json (one call per person with all their tasks; simulated directions)."""
    from ..services import choice_methods as cm
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    kind = str(data.get("kind") or "").lower()
    spec = data.get("spec") if isinstance(data.get("spec"), dict) else {}
    try:
        _sim_dir(sid or "")
        people, _ = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if kind not in ("maxdiff", "conjoint", "gabor_granger"):
        return jsonify({"success": False, "error": "kind must be maxdiff, conjoint or gabor_granger"}), 400
    seg = str(data.get("segment") or "").lower()
    people = [p for p in people if not seg or str(p.get("segment") or "").lower() == seg]
    limit = data.get("max_personas")
    if isinstance(limit, int) and limit > 0:
        people = people[:limit]
    if not people:
        return jsonify({"success": False, "error": "no matching simulated people"}), 400
    try:                                           # validate the spec before starting (designs raise on bad input)
        if kind == "maxdiff":
            cm.maxdiff_design([str(x) for x in spec.get("items") or []])
        elif kind == "conjoint":
            cm.cbc_design({str(a): list(v) for a, v in (spec.get("attributes") or {}).items()})
        elif len(spec.get("prices") or []) < 3:
            raise ValueError("Gabor-Granger needs 3+ prices")
    except (ValueError, TypeError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    client = _client()

    def complete(system, user):
        from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
        resp = create_chat_completion(client, model=Config.LLM_MODEL_NAME, temperature=0.7, max_tokens=1200,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        u = getattr(resp, "usage", None)
        return extract_chat_completion_text(resp), {
            "input_tokens": getattr(u, "prompt_tokens", 0) or 0, "output_tokens": getattr(u, "completion_tokens", 0) or 0}

    def work(progress):
        return cm.run(kind, people, spec, complete, parallel=max(1, min(int(data.get("parallel") or 8), 32)))

    task_id = _start("choice-test", sid, work)
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "kind": kind, "people": len(people)}})


def _similarity():
    """cosine(a, b) on the local embeddings (cached per text), or None when embeddings are off or unavailable."""
    try:
        from ..utils.embeddings import get_default_embedder
        embedder = get_default_embedder()
    except Exception:  # noqa: BLE001 - optional
        return None
    if embedder is None:
        return None
    cache: Dict[str, Any] = {}

    def sim(a: str, b: str):
        missing = [t for t in dict.fromkeys((a, b)) if t not in cache]
        if missing:
            vectors = embedder.embed(missing)
            if vectors is None:
                return None
            cache.update(zip(missing, vectors))
        return float(cache[a] @ cache[b])
    return sim


@simulation_bp.route('/page-test', methods=['POST'])
def start_page_test():
    """POST {simulation_id, kind: five_second|first_click|preference, spec: {pages: [{id, name, image, key_points?,
    target?}], task?, question?, key_points?, seconds?}, max_personas?, segment?, seed?, embeddings?} -> background
    task writing page_test.json. One vision call per person: each sees a page screenshot (five-second recall, first
    click on a 3x3 grid) or both designs in a seeded random order (preference). Simulated people, labelled so."""
    from ..services import page_tests
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "request body must be an object"}), 400
    sid = data.get("simulation_id") or ""
    kind = str(data.get("kind") or "").lower()
    try:
        _sim_dir(sid)
        people, _ = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    try:
        spec = page_tests.normalize(kind, data.get("spec"))
        seed = int(data.get("seed") if data.get("seed") is not None else 7)
        limit = int(data.get("max_personas") or 0)
    except (ValueError, TypeError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    if _local_gateway():
        return jsonify({"success": False, "error": "page tests show the screenshot to the model; the local login "
                                                   "gateway passes text only, so use an API provider"}), 400
    group = pick_group(people, limit if limit > 0 else len(people), str(data.get("segment") or ""))
    if not group:
        return jsonify({"success": False, "error": "no matching people: prepare the simulation or change the segment"}), 400
    client = _client()

    def complete(system, parts):
        from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
        resp = create_chat_completion(client, model=Config.LLM_MODEL_NAME, temperature=0.7, max_tokens=500,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": parts}])
        u = getattr(resp, "usage", None)
        return extract_chat_completion_text(resp), {
            "input_tokens": getattr(u, "prompt_tokens", 0) or 0, "output_tokens": getattr(u, "completion_tokens", 0) or 0}

    sim = _similarity() if kind == "five_second" and data.get("embeddings") is not False else None

    def work(progress):
        out = page_tests.run(kind, group, spec, complete, parallel=max(1, min(int(data.get("parallel") or 8), 32)),
                             seed=seed, similarity=sim, progress=progress)
        out["model"] = Config.LLM_MODEL_NAME
        return out

    task_id = _start("page-test", sid, work)
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "kind": kind,
                                              "people": len(group), "pages": len(spec["pages"])}})


def _plain_complete(temperature: float = 0.8, max_tokens: int = 600):
    client = _client()

    def complete(system, user):
        from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
        resp = create_chat_completion(client, model=Config.LLM_MODEL_NAME, temperature=temperature, max_tokens=max_tokens,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        u = getattr(resp, "usage", None)
        return extract_chat_completion_text(resp), {
            "input_tokens": getattr(u, "prompt_tokens", 0) or 0, "output_tokens": getattr(u, "completion_tokens", 0) or 0}
    return complete


def pick_group(people: List[Dict[str, Any]], n: int, segment: str = "", ids: Any = None) -> List[Dict[str, Any]]:
    """Explicit agent ids, else up to n people taken in turn from each segment (in agent-id order)."""
    if isinstance(ids, list) and ids:
        want = {int(i) for i in ids if str(i).lstrip("-").isdigit()}
        return [p for p in people if p["agent_id"] in want]
    pool = [p for p in people if not segment or str(p.get("segment") or "").lower() == segment.lower()]
    by_seg: Dict[str, List[Dict[str, Any]]] = {}
    for p in sorted(pool, key=lambda p: p["agent_id"]):
        by_seg.setdefault(str(p.get("segment") or ""), []).append(p)
    out: List[Dict[str, Any]] = []
    while len(out) < n and any(by_seg.values()):
        for seg in sorted(by_seg):
            if by_seg[seg] and len(out) < n:
                out.append(by_seg[seg].pop(0))
    return out


@simulation_bp.route('/ask', methods=['POST'])
def ask_person():
    """POST {simulation_id, agent_id, message, history?: [{role: user|person, text}]} -> {reply} (synchronous).
    Talks to a saved persona after the run: no live simulation environment needed."""
    from ..services import focus_group
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    try:
        _sim_dir(sid or "")
        people, _ = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if not str(data.get("message") or "").strip():
        return jsonify({"success": False, "error": "message is required"}), 400
    try:
        person = next(p for p in _with_history(people, sid, _memory_scope(data), _emotion_mode(data))
                      if p["agent_id"] == int(data.get("agent_id")))
    except (StopIteration, TypeError, ValueError):
        return jsonify({"success": False, "error": "agent_id is not one of this simulation's people"}), 404
    try:
        reply = focus_group.chat(person, str(data["message"])[:2000], _plain_complete(),
                                 [t for t in data.get("history") or [] if isinstance(t, dict)])
    except Exception as e:  # noqa: BLE001
        logger.error(f"ask failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500
    return jsonify({"success": True, "data": {"agent_id": person["agent_id"], "name": person.get("name"),
                                              "segment": person.get("segment"), "reply": reply,
                                              "note": "A simulated person's answer, not a real buyer's."}})


@simulation_bp.route('/focus-group', methods=['POST'])
def start_focus_group():
    """POST {simulation_id, guide: [questions], people?: 6, segment?, agent_ids?, offer?, goal?, rounds?: 1}
    -> background task writing focus_group.json (private verdict, moderated discussion, private verdict, themes)."""
    from ..services import focus_group
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    try:
        _sim_dir(sid or "")
        people, _ = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    guide = data.get("guide")
    if isinstance(guide, str):
        guide = [q for q in guide.splitlines() if q.strip()]
    if not isinstance(guide, list) or not any(str(q).strip() for q in guide):
        return jsonify({"success": False, "error": "guide must be a list of questions"}), 400
    n = max(2, min(int(data.get("people") or 6), focus_group.MAX_PEOPLE))
    scope = _memory_scope(data)
    group = pick_group(_with_history(people, sid, scope, _emotion_mode(data)), n, str(data.get("segment") or ""),
                       data.get("agent_ids"))
    if len(group) < 2:
        return jsonify({"success": False, "error": "fewer than 2 matching people"}), 400
    complete = _plain_complete()

    emo_mode = _emotion_mode(data)

    def work(progress):
        res = focus_group.run_group(group, guide, complete, str(data.get("offer") or "")[:600],
                                    str(data.get("goal") or "")[:200], int(data.get("rounds") or 1))
        if emo_mode != "off":
            from ..services import ssr
            try:
                split = focus_group.affect_split(res, lambda texts: ssr.rate_affect(texts, ("valence",)))
                if split:
                    res["affect"] = split
            except Exception as e:  # noqa: BLE001 - an extra check, never fails the group
                logger.info(f"focus group feelings check skipped: {e}")
        return res

    task_id = _start("focus-group", sid, work)
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "people": len(group),
                                              "questions": len([q for q in guide if str(q).strip()])}})


def _engine_commit() -> Dict[str, Any]:
    """The engine's git commit and whether the working tree had local changes (None outside a git checkout)."""
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, capture_output=True,
                               text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "local_changes": None}
    return {"commit": commit or None, "local_changes": bool(dirty) if commit else None}


@simulation_bp.route('/provenance', methods=['GET'])
def provenance():
    """GET -> {models: [{provider, model}], engine: {commit, local_changes}, at}: what a run's manifest records so the
    run can be described and repeated. Public metadata only; never keys or endpoints."""
    from datetime import datetime, timezone
    try:
        slots = getattr(Config.get_model_pool(), "slots", []) or []
        models = [{"provider": str(s.provider), "model": str(s.model)} for s in slots]
    except Exception:  # noqa: BLE001 - no provider configured yet
        models = []
    # The effort the server's own model calls use (same reading as anthropic_native): unset = low, empty = model default.
    effort = os.environ.get("MM_CLAUDE_EFFORT", "low").strip().lower() or "model default"
    return jsonify({"success": True, "data": {"models": models, "engine": _engine_commit(), "effort": effort,
                                              "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}})


@simulation_bp.route('/questionnaire', methods=['POST'])
def start_questionnaire():
    """POST {simulation_id, questions: [...] or text lines, title?, intro?, people?, segment?, agent_ids?, seed?}
    -> background task writing questionnaire.json: your own questions answered by the saved personas."""
    from ..services import questionnaire
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    try:
        _sim_dir(sid or "")
        people, _ = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    try:
        raw = data.get("questions")
        spec = questionnaire.normalize(raw if isinstance(raw, (str, dict)) else
                                       {"questions": raw, "title": data.get("title"), "intro": data.get("intro")})
        seed = int(data.get("seed") if data.get("seed") is not None else 7)
        limit = int(data.get("people") or 0)
    except (ValueError, TypeError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    group = pick_group(_with_history(people, sid, _memory_scope(data), _emotion_mode(data)),
                       limit if limit > 0 else len(people), str(data.get("segment") or ""), data.get("agent_ids"))
    if not group:
        return jsonify({"success": False, "error": "no matching people: prepare the simulation or change the segment"}), 400
    complete = _plain_complete(temperature=0.8, max_tokens=300 + 120 * len(spec["questions"]))
    task_id = _start("questionnaire", sid, lambda progress: questionnaire.run(group, spec, complete, seed=seed,
                                                                             progress=progress))
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "people": len(group),
                                              "questions": len(spec["questions"])}})


@simulation_bp.route('/creative-check', methods=['POST'])
def creative_check():
    """POST {creatives: [{id, platform, image (data URI / https) or frames, text?, headline?, cta?, page?}]} ->
    {creatives: [{id, platform, visual: {description, on_image_text, brand_visible, first_glance, checks}}], usage}
    (synchronous). A pre-flight look at the real creative before any simulated buyer sees it; no simulation needed."""
    data = request.get_json() or {}
    try:
        creatives = feed_test.normalize_creatives(data.get("creatives"))
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    if not any(creative_vision.has_visual(c) for c in creatives):
        return jsonify({"success": False, "error": "no creative has an image or frames"}), 400
    try:
        described, info = creative_vision.prepare(creatives, _vision_complete(), os.path.join(Config.UPLOAD_FOLDER, "creative_vision"),
                                                  logger.warning)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    out = [{k: c.get(k) for k in ("id", "platform", "name", "visual", "media_brief") if c.get(k) is not None}
           for c in described]
    return jsonify({"success": True, "data": {"creatives": out, **info, "model": Config.LLM_MODEL_NAME,
                                              "note": "A model's reading of the creative plus measured aspect ratio: a "
                                                      "pre-flight check, not a measured attention or recall score."}})


@simulation_bp.route('/brain-response', methods=['POST'])
def start_brain_response():
    """POST {simulation_id, creatives?} -> background task writing brain_response.json: the predicted brain response
    of an average viewer to each ad (Meta TRIBE v2 research model, noncommercial license) from the owner's sidecar.
    Off unless MM_BRAIN_RESPONSE_URL is set. Creatives default to the simulation's feed test; video / audio paths are
    files on this server. Never given to the simulated people and changes no simulated number."""
    from ..services import brain_response
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "request body must be an object"}), 400
    sid = data.get("simulation_id") or ""
    try:
        root = _sim_dir(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    cfg = brain_response.settings()
    if not brain_response.enabled(cfg):
        return jsonify({"success": False, "error": "brain response is off: set MM_BRAIN_RESPONSE_URL (see docs/brain-response.md)"}), 400
    creatives = data.get("creatives")
    from_run = creatives is None
    if from_run:
        creatives = brain_response.creatives_from_run(root)
    if not isinstance(creatives, list) or not creatives or not all(isinstance(c, dict) for c in creatives):
        return jsonify({"success": False, "error": "creatives must be a non-empty list of objects (or run a feed test first)"}), 400
    creatives = creatives[:50]
    # Media files are read only from the simulation's folder, scenarios/ and MM_BRAIN_RESPONSE_MEDIA_DIRS; file paths
    # in creatives sent with the request are read only for a caller on this computer.
    from ..utils.production import is_local_request
    scenarios = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
                             "scenarios")
    roots = [root, scenarios, *brain_response.media_dirs_from_env()] if (from_run or is_local_request()) else []
    task_id = _start("brain-response", sid, lambda progress: brain_response.run(creatives, root, root, progress, cfg,
                                                                                 allowed_roots=roots))
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "creatives": len(creatives),
                                              "label": brain_response.LABEL}})


@simulation_bp.route('/survey-estimate', methods=['POST'])
def survey_estimate():
    """POST {simulation_id, offer, goal, message?} -> per segment, how its answers would spread over the five
    verdicts on interest, trust, purchase and recommend (two calls per segment, both verdict orders averaged)."""
    from ..services import survey_estimate as se
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    try:
        _sim_dir(sid or "")
        people, _ = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    segments: Dict[str, List[Dict[str, Any]]] = {}
    for p in people:
        segments.setdefault(str(p.get("segment") or "Everyone"), []).append(p)
    if not segments:
        return jsonify({"success": False, "error": "no personas yet: prepare the simulation first"}), 400
    client = _client()

    def complete(system, user):
        from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
        resp = create_chat_completion(client, model=Config.LLM_MODEL_NAME, temperature=0.3, max_tokens=1200,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        u = getattr(resp, "usage", None)
        return extract_chat_completion_text(resp), {
            "input_tokens": getattr(u, "prompt_tokens", 0) or 0, "output_tokens": getattr(u, "completion_tokens", 0) or 0}
    try:
        out = se.run(segments, str(data.get("offer") or "")[:1500], str(data.get("goal") or "")[:300], complete,
                     str(data.get("message") or "")[:1000])
        out["model"] = Config.LLM_MODEL_NAME
        return jsonify({"success": True, "data": out})
    except Exception as e:  # noqa: BLE001
        logger.error(f"survey estimate failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500


SSR_TEMPERATURE_RANGE = (0.05, 10.0)


def _ssr_temperature(raw: Any) -> float:
    """The SSR softmax temperature: 1.0 when absent, otherwise a finite number inside SSR_TEMPERATURE_RANGE."""
    if raw is None or raw == "":
        return 1.0
    low, high = SSR_TEMPERATURE_RANGE
    try:
        value = float(raw) if not isinstance(raw, bool) else float("nan")
    except (TypeError, ValueError, OverflowError):   # OverflowError: an integer too large for a float
        value = float("nan")
    if not low <= value <= high:   # also false for NaN
        raise ValueError(f"temperature must be a number between {low} and {high}")
    return value


@simulation_bp.route('/ssr', methods=['POST'])
def semantic_similarity_rating():
    """Map free-text survey answers to 5-point rating distributions (arXiv 2510.08338)."""
    from ..services import ssr
    data = request.get_json() or {}
    items = data.get("items")
    if not isinstance(items, list) or len(items) > 5000:
        return jsonify({"success": False, "error": "items must be a list of {id, scale, text} (max 5000)"}), 400
    rows = [it if isinstance(it, dict) else {} for it in items]
    try:
        temperature = _ssr_temperature(data.get("temperature"))
        # engine: embeddings (default, or SSR_ENGINE), jev, or auto (Jev, embeddings for what it did not rate)
        rated, engines, info = ssr.rate_engine([(str(r.get("scale") or ""), r.get("text")) for r in rows],
                                               engine=data.get("engine"), temperature=temperature)
    except ssr.jev.JevUnavailable as e:
        return jsonify({"success": False, "error": str(e)}), 503
    except ssr.SSRUnavailable as e:
        return jsonify({"success": False, "error": str(e)}), 503
    except (TypeError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    per_item = info["engine"] == "auto"
    return jsonify({"success": True, "data": {
        **info, "anchors_version": ssr.ANCHORS_VERSION, "scales": list(ssr.SCALES), "temperature": temperature,
        "results": [{"id": r.get("id"), "scale": r.get("scale"), **res, **({"engine": eng} if per_item else {})}
                    for r, res, eng in zip(rows, rated, engines) if res]}})


@simulation_bp.route('/affect-ssr', methods=['POST'])
def affect_ssr():
    """How free-text feelings read on valence and arousal (local embeddings, no model call), plus how well the
    self-reported pleasantness agrees with the words. POST {items:[{id, text, pleasant?}]} (max 5000)."""
    from ..services import ssr
    data = request.get_json() or {}
    items = data.get("items")
    if not isinstance(items, list) or len(items) > 5000:
        return jsonify({"success": False, "error": "items must be a list of {id, text, pleasant?} (max 5000)"}), 400
    rows = [it for it in items if isinstance(it, dict) and str(it.get("text") or "").strip()]
    try:
        rated = ssr.rate_affect([str(r["text"])[:400] for r in rows], ("valence", "arousal"))
        pairs = [(r["pleasant"], r["text"]) for r in rows if isinstance(r.get("pleasant"), (int, float))]
        check = ssr.affect_agreement(pairs) if pairs else {"n": 0}
    except ssr.SSRUnavailable as e:
        return jsonify({"success": False, "error": str(e)}), 503
    return jsonify({"success": True, "data": {
        "anchors_version": ssr.AFFECT_ANCHORS_VERSION, "words_check": check,
        "results": [{"id": r.get("id"), **{k: {"mean": v["mean"], "signed": v["signed"]} for k, v in res.items()}}
                    for r, res in zip(rows, rated) if res]}})


@simulation_bp.route('/objection-check', methods=['POST'])
def objection_check():
    """Jev labels survey objections with the survey's own types; agreement with each person's self-tag.
    POST {items:[{id, text, self_tag}]} (synchronous, needs a Jev key)."""
    from claude_cli import marketing
    from ..services import jev, search_and_geo
    data = request.get_json() or {}
    items = data.get("items")
    if not isinstance(items, list) or len(items) > 5000:
        return jsonify({"success": False, "error": "items must be a list of {id, text, self_tag} (max 5000)"}), 400
    if not jev.available():
        return jsonify({"success": False, "error": f"Jev is not configured: {jev.settings()['reason']}"}), 503
    criteria = {t: marketing.OBJECTION_LABELS.get(t, t) for t in marketing.OBJECTION_TYPES}
    try:
        res = search_and_geo.run_objection_check(items, criteria)
    except jev.JevUnavailable as e:
        return jsonify({"success": False, "error": str(e)}), 503
    return jsonify({"success": True, "data": res})


@simulation_bp.route('/analyst-panel', methods=['POST'])
def start_analyst_panel():
    from ..services import analyst_panel
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    try:
        _sim_dir(sid or "")
        material = analyst_panel.normalize_material(data.get("material"))
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    analysts = max(2, min(int(data.get("analysts") or 5), 9))
    brief = str(data.get("brief") or "")[:4000]

    def work(progress):
        return analyst_panel.run_panel(_client(), Config.LLM_MODEL_NAME, material, brief, analysts, progress=progress)

    task_id = _start("analyst-panel", sid, work)
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "analysts": analysts}})


@simulation_bp.route('/pitch', methods=['POST'])
def start_pitch():
    """POST {simulation_id, script, rebuttals?: {objection_type: text, "*": generic} | text, product?, channel?,
    segment?, agents?[], batch?} -> task. Pitches every simulated buyer (interview API, so the environment must be
    alive), then answers objections with the matching rebuttal. Result: pitch.json (GET /<sid>/pitch)."""
    from ..services import pitch as pitch_svc
    from ..services.simulation_runner import SimulationRunner
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    script = str(data.get("script") or "").strip()
    if not script:
        return jsonify({"success": False, "error": "script is required"}), 400
    try:
        people, cfg = _people(sid or "")
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if data.get("segment"):
        people = [p for p in people if p.get("segment") == data["segment"]]
    if data.get("agents"):
        wanted = {int(a) for a in data["agents"]}
        people = [p for p in people if p["agent_id"] in wanted]
    if not people:
        return jsonify({"success": False, "error": "no simulated people match (prepare the simulation first)"}), 400
    rebuttals = pitch_svc.parse_rebuttals(data.get("rebuttals"))
    platform = data.get("platform") or ("reddit" if (cfg.get("enable_reddit", True)) else "twitter")
    timeout = float(data.get("timeout") or 720)       # each interview has its own 540 s deadline
    batch = max(1, min(int(data.get("batch") or 120), 200))

    def interview_batch(items):
        res = SimulationRunner.interview_agents_batch(
            sid, [{"agent_id": it["agent_id"], "prompt": it["prompt"], "platform": platform} for it in items],
            platform=platform, timeout=timeout)
        out = {}
        results = (res.get("result") or {}).get("results") if isinstance(res.get("result"), dict) else None
        if isinstance(results, dict):
            results = list(results.values())
        for it in results or []:
            if isinstance(it, dict) and it.get("agent_id") is not None and it.get("response") not in (None, ""):
                resp = it["response"]
                out[int(it["agent_id"])] = json.dumps(resp, ensure_ascii=False) if isinstance(resp, (dict, list)) else str(resp)
        return out

    product = str(data.get("product") or "")
    if not product:
        prof = _profile(sid)
        product = (prof or {}).get("one_liner") or (prof or {}).get("name") or ""

    scope = _memory_scope(data)
    emo = _emotion_mode(data)
    people = _with_history(people, sid, scope, emo)

    def work(progress):
        return pitch_svc.run(interview_batch, people, script, rebuttals, product,
                             str(data.get("channel") or "message"), batch=batch, progress=progress, emotions=emo)

    task_id = _start("pitch", sid, work, **({"memory_scope": scope} if scope else {}), emotions=emo,
                     traits=_traits_by_agent(people), spends="out_of_process")   # interviews spend in OASIS
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "people": len(people),
                                              "rebuttals": sorted(rebuttals)}})


@simulation_bp.route('/email-test', methods=['POST'])
def start_email_test():
    """POST {simulation_id, emails: [...] | {emails, list_size, benchmarks, familiarity}, seed?, parallel?, max_personas?}
    -> task writing email_test.json (GET /<sid>/email-test). Subject lines, senders, send times and sequences
    tested on the simulated people's inboxes."""
    from ..services import email_test
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    try:
        _sim_dir(sid or "")
        emails, opts = email_test.normalize_emails(data.get("emails"))
        people, cfg = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    if not people:
        return jsonify({"success": False, "error": "no personas yet: prepare the simulation first"}), 400
    limit = data.get("max_personas")
    if isinstance(limit, int) and limit > 0:
        people = people[:limit]
    seed = int(data.get("seed") or 5)
    parallel = max(1, min(int(data.get("parallel") or 8), 32))
    list_size = data.get("list_size") or opts.get("list_size")
    bench = data.get("benchmarks") or opts.get("benchmarks")
    fam = float(data.get("familiarity") if data.get("familiarity") is not None else opts.get("familiarity", 0.2))
    prof = _profile(sid)
    product = ((prof or {}).get("one_liner") or (prof or {}).get("name") or "")
    scope = _memory_scope(data)
    emo = _emotion_mode(data)
    people = _with_history(people, sid, scope, emo)

    def work(progress):
        return email_test.run_email_test(_client_for(people), Config.LLM_MODEL_NAME, emails, people, product=product, seed=seed,
                                         parallel=parallel, list_size=int(list_size) if list_size else None,
                                         benchmarks=bench, familiarity=fam, progress=progress, emotions=emo)

    task_id = _start("email-test", sid, work, **({"memory_scope": scope} if scope else {}), emotions=emo,
                     traits=_traits_by_agent(people))
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "emails": len(emails), "people": len(people)}})


@simulation_bp.route('/predict', methods=['POST'])
def predict_run():
    """POST {brand, summary, feed_test?, email_test?, targets?: {ctr, cpl, would_convert, click_rate}} -> predictions with
    intervals and P(target), scaled by the calibration store; synchronous, no LLM."""
    from ..services import predict
    data = request.get_json() or {}
    if not isinstance(data.get("summary"), dict) and not data.get("feed_test"):
        return jsonify({"success": False, "error": "summary (summary.json) or feed_test is required"}), 400
    out = predict.predict_run(data.get("summary") or {}, data.get("feed_test") or {}, str(data.get("brand") or ""),
                              {k: float(v) for k, v in (data.get("targets") or {}).items() if v is not None}, data.get("email_test"))
    return jsonify({"success": True, "data": out})


@simulation_bp.route('/forecast', methods=['POST'])
def forecast_run():
    """POST {feed_test, feed_story?, spend?, days?} -> adoption curve over time from the best ad, its landing conversion
    and the word of mouth seen in the rounds; synchronous."""
    from ..services import predict
    data = request.get_json() or {}
    out = predict.forecast_run(data.get("feed_test") or {}, data.get("feed_story") or {}, data.get("spend"), int(data.get("days") or 90))
    if not out:
        return jsonify({"success": False, "error": "forecast needs a feed test with benchmarks (cpm and budget)"}), 400
    return jsonify({"success": True, "data": out})


@simulation_bp.route('/calibration-pairs', methods=['POST', 'GET'])
def calibration_pairs():
    """POST {brand, metric, pairs: [{sim, real, label}], source} stores real-vs-simulated pairs; GET lists the fits."""
    from ..services import predict
    if request.method == "GET":
        store = predict.load_store()
        metrics = sorted({p.get("metric") for p in store.get("pairs") or []})
        brands = sorted({p.get("brand") for p in store.get("pairs") or []})
        return jsonify({"success": True, "data": {"pairs": len(store.get("pairs") or []), "brands": brands,
                                                  "fits": {m: predict.fit(request.args.get("brand") or "", m, store) for m in metrics}}})
    data = request.get_json() or {}
    pairs = data.get("pairs")
    if not isinstance(pairs, list) or not data.get("metric"):
        return jsonify({"success": False, "error": "metric and pairs are required"}), 400
    n = predict.add_pairs(str(data.get("brand") or ""), str(data["metric"]), pairs, str(data.get("source") or "manual"))
    return jsonify({"success": True, "data": {"stored": n}})


@simulation_bp.route('/study-report', methods=['POST'])
def study_report():
    """POST {summary: study_summary.json, brand?} -> {markdown, method, number_guard} (one Claude call, number-guarded; synchronous)."""
    from ..services import market_report
    from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
    data = request.get_json() or {}
    summary = data.get("summary")
    if not isinstance(summary, dict) or not summary.get("scenarios"):
        return jsonify({"success": False, "error": "summary with scenarios is required"}), 400
    brand = str(data.get("brand") or summary.get("name") or "the brand")[:120]
    facts = json.dumps(summary, ensure_ascii=False, default=str)[:50000]
    prompt = (f"Write a short study report for {brand} from these facts (several scenarios run on the same simulated people, "
              f"each with several random seeds).\n\nFACTS:\n{facts}\n\n"
              "Markdown, under 500 words, for a business owner: a one-line exploratory scenario ranking with its agreement across simulated seeds, a table of the scenarios "
              "side by side (mean and seed-to-seed spread), what changed against the first scenario and whether the change is "
              "outside the spread, the decision agreement across seeds, and what to do next. Every number must come from the facts. "
              "Say 'simulated people' at least once. Do not call seed agreement real-world confidence, predict a success probability, or claim real-world lift without an independent held-out backtest. Spreads describe simulation variation only.")
    try:
        system = market_report.SYSTEM.replace("Return only valid JSON.", "Answer in Markdown only (no JSON, no code fence).")
        resp = create_chat_completion(_client(), model=Config.LLM_MODEL_NAME, temperature=0.3, max_tokens=3000,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}])
        md = market_report.unwrap_markdown(extract_chat_completion_text(resp) or "")
        number_guard = []
        md = market_report.check_numbers_markdown(md, market_report._fact_numbers(summary), number_guard)
        logger.info("Number guard removed %d sentence(s) or table cell(s)", len(number_guard))
        return jsonify({"success": True, "data": {"markdown": md, "method": "llm", "number_guard": number_guard}})
    except Exception as e:  # noqa: BLE001
        logger.error(f"study report failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@simulation_bp.route('/calibrate', methods=['POST'])
def calibrate_panel():
    """POST {synthetic: [rows], real: [rows], key?} rows = {segment, country, gender, age, y in [0,1]}
    -> overlap, per-subgroup calibration, verdict, AIPW-corrected rate (synchronous, no LLM)."""
    from ..services import calibration
    data = request.get_json() or {}
    syn, real = data.get("synthetic") or [], data.get("real") or []
    if not isinstance(syn, list) or not isinstance(real, list) or not syn or not real:
        return jsonify({"success": False, "error": "synthetic and real rows are required"}), 400
    try:
        out = calibration.diagnose([r for r in syn if isinstance(r, dict) and "y" in r],
                                   [r for r in real if isinstance(r, dict) and "y" in r], str(data.get("key") or "segment"),
                                   halfwidth=max(0.005, min(0.5, float(data.get("halfwidth") or 0.05))),
                                   budget=max(0, min(100000, int(data["budget"]))) if data.get("budget") not in (None, "") else None)
        out["field"] = data.get("field")
        corr = out.get("corrected") or {}
        if corr.get("estimate") is not None and corr.get("naive_syn"):
            from ..services import predict
            predict.add_pairs(str(data.get("brand") or ""), "would_convert" if str(data.get("field") or "would_convert") == "would_convert" else str(data.get("field")),
                              [{"sim": 100 * corr["naive_syn"], "real": 100 * corr["real_mean"], "label": "calibrate"}], "calibrate")
            out["stored_pair"] = True
        return jsonify({"success": True, "data": out})
    except Exception as e:  # noqa: BLE001
        logger.error(f"calibrate failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500


@simulation_bp.route('/ideas', methods=['POST'])
def generate_ideas():
    """POST {brand?, brief?, ads?: [rows from an ad-account export or a connected ads tool] | ads_summary?,
    run_summary?: summary.json of a run, n?} -> {ideas: [...], evidence: [...]} (synchronous, one LLM call).
    Proposes the next tests to run from what real ads and the simulation already showed."""
    from ..services import ideas as ideas_svc
    data = request.get_json() or {}
    try:
        evidence = ideas_svc.build_evidence(data.get("ads") or [], data.get("ads_summary") or {},
                                            data.get("run_summary") or {}, str(data.get("brief") or ""),
                                            profile=data.get("profile") if isinstance(data.get("profile"), dict) else None)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    if not evidence["signals"]:
        return jsonify({"success": False, "error": "nothing to reason from: pass ads rows, an ads summary or a run summary"}), 400
    try:
        out = ideas_svc.generate(_client(), Config.LLM_MODEL_NAME, evidence, str(data.get("brand") or ""),
                                 n=int(data.get("n") or 8))
        return jsonify({"success": True, "data": out})
    except Exception as e:  # noqa: BLE001
        logger.error(f"ideas failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500


@simulation_bp.route('/ad-patterns', methods=['POST'])
def ad_patterns():
    """POST {ads: [rows: Meta Ad Library / scraper JSON, an ad-account export or a sheet], creatives?: feed-test
    creatives (or feed_test?: a run's feed_test.json), engine?: auto|llm|jev|supplied, brand?, now?: collection date,
    max_ads?} -> ad_patterns payload (synchronous). Labels each ad on seven creative dimensions and reports
    real-ad longevity, real results (when rows carry metrics) and the simulated creatives on the same labels."""
    from ..services import ad_patterns as ap
    from ..services import jev
    data = request.get_json() or {}
    try:
        ads = ap.normalize_ads(data.get("ads") or [], now=data.get("now"),
                               limit=max(1, min(int(data.get("max_ads") or ap.MAX_ADS), ap.MAX_ADS)))
        feed = data.get("feed_test") if isinstance(data.get("feed_test"), dict) else None
        if not feed and isinstance(data.get("creatives"), list):
            feed = {"creatives": data["creatives"]}
        ads += ap.creatives_from_feed_test(feed or {})
    except (TypeError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    if not any(a["source"] == "real" for a in ads):
        return jsonify({"success": False, "error": "no ads with words to label: pass ads rows with text, headline or visual_notes"}), 400
    engine = str(data.get("engine") or "auto").lower()
    if engine not in ("auto", "llm", "jev", "supplied"):
        return jsonify({"success": False, "error": "engine must be auto, llm, jev or supplied"}), 400
    pending = [a for a in ads if a["status"] == "pending"]
    if engine == "auto":
        engine = "supplied" if not pending else ("jev" if jev.available() else "llm")
    meta = {"brand": str(data.get("brand") or "")[:120]}
    try:
        if engine == "jev" and pending:
            meta["usage"] = ap.label_jev(ads, jev)
        elif engine == "llm" and pending:
            client = _client()

            def complete(system: str, user: str):
                from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
                resp = create_chat_completion(client, model=Config.LLM_MODEL_NAME, temperature=0, max_tokens=4000,
                                              messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
                u = getattr(resp, "usage", None)
                return extract_chat_completion_text(resp), {
                    "input_tokens": getattr(u, "prompt_tokens", 0) or 0, "output_tokens": getattr(u, "completion_tokens", 0) or 0}

            meta["usage"] = ap.label_llm(ads, complete)
            meta["model"] = Config.LLM_MODEL_NAME
        return jsonify({"success": True, "data": ap.analyse(ads, engine, meta)})
    except jev.JevUnavailable as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:  # noqa: BLE001
        logger.error(f"ad patterns failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500


@simulation_bp.route('/intake', methods=['POST'])
def customer_intake():
    """POST {rows: [raw rows from transcripts, reviews, NPS/survey verbatims or CRM notes], engine?: llm|supplied,
    context?, id_field?, segment_field?, text_field?, segment?, max_people?} -> {records: real_profiles records,
    counts, usage, note} (synchronous). Contact details are scrubbed before the model call; quotes are verbatim.
    mode "twins": see _intake_twins."""
    from ..services import intake
    data = request.get_json() or {}
    if data.get("mode") == "twins":
        return _intake_twins(data)
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        return jsonify({"success": False, "error": "rows must be a non-empty list"}), 400
    engine = str(data.get("engine") or "llm").lower()
    complete = None
    if engine == "llm":
        client = _client()

        def complete(system: str, user: str):
            from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
            resp = create_chat_completion(client, model=Config.LLM_MODEL_NAME, temperature=0, max_tokens=6000,
                                          messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
            u = getattr(resp, "usage", None)
            return extract_chat_completion_text(resp), {
                "input_tokens": getattr(u, "prompt_tokens", 0) or 0, "output_tokens": getattr(u, "completion_tokens", 0) or 0}
    try:
        out = intake.run(rows, engine=engine, complete=complete, context=str(data.get("context") or "")[:2000],
                         id_field=str(data.get("id_field") or ""), segment_field=str(data.get("segment_field") or ""),
                         text_field=str(data.get("text_field") or ""), segment=str(data.get("segment") or ""),
                         max_people=max(1, min(int(data.get("max_people") or intake.MAX_PEOPLE), intake.MAX_PEOPLE)))
        if engine == "llm":
            out["model"] = Config.LLM_MODEL_NAME
        return jsonify({"success": True, "data": out})
    except (TypeError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:  # noqa: BLE001
        logger.error(f"intake failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500


def _intake_twins(data: Dict[str, Any]):
    """POST {mode: "twins", twins: [{id, profile}], questions: [{id, text, type, options | min, max}],
    simulation_id?, plain_people?, segment?} -> {answers: {twin id: {question id: answer or None}}, plain: [...],
    usage} (synchronous). Each twin's profile holds only its kept answers (the CLI builds it and keeps the held-out
    answers local); with simulation_id, that many plain personas from the run answer the same questions too."""
    from ..services import twins as tw
    profiles = data.get("twins")
    questions = data.get("questions")
    if not isinstance(profiles, list) or not profiles or not all(isinstance(p, dict) and p.get("id") for p in profiles):
        return jsonify({"success": False, "error": "twins must be a non-empty list of {id, profile}"}), 400
    if not isinstance(questions, list) or not questions:
        return jsonify({"success": False, "error": "questions must be a non-empty list"}), 400
    try:
        qs = []
        for q in questions:
            if q.get("type") == "choice" and len(q.get("options") or []) >= 2:
                qs.append({"id": str(q["id"]), "text": str(q.get("text") or "")[:400], "type": "choice",
                           "options": [str(o)[:200] for o in q["options"]][:tw.MAX_OPTIONS]})
            elif q.get("type") == "scale" and float(q["min"]) < float(q["max"]):
                qs.append({"id": str(q["id"]), "text": str(q.get("text") or "")[:400], "type": "scale",
                           "min": float(q["min"]), "max": float(q["max"])})
            else:
                raise ValueError(f"question {q.get('id')}: a choice needs 2+ options, a scale min < max")
        plain_n = max(0, min(int(data.get("plain_people") or 0), 200))
    except (KeyError, TypeError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    people = []
    if plain_n and data.get("simulation_id"):
        try:
            _sim_dir(str(data["simulation_id"]))
            everyone, _ = _people(str(data["simulation_id"]))
        except LookupError as e:
            return jsonify({"success": False, "error": str(e)}), 404
        people = pick_group(everyone, plain_n, str(data.get("segment") or ""))
    complete = _plain_complete(temperature=0.7, max_tokens=200 + 60 * len(qs))
    try:
        answers, usage = tw.answer_all([{"id": str(p["id"]), "profile": str(p.get("profile") or "")}
                                        for p in profiles[:tw.MAX_PEOPLE]], qs, complete)
        plain, plain_usage = ({}, {})
        if people:
            plain, plain_usage = tw.answer_all([{"id": str(p["agent_id"]), "profile": tw.plain_profile(p)} for p in people],
                                               qs, complete)
    except Exception as e:  # noqa: BLE001
        logger.error(f"intake twins failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500
    for k, v in (plain_usage or {}).items():
        usage[k] = usage.get(k, 0) + v
    return jsonify({"success": True, "data": {"answers": answers, "plain": list(plain.values()), "plain_people": len(people),
                                              "usage": usage, "model": Config.LLM_MODEL_NAME}})


@simulation_bp.route('/market-report', methods=['POST'])
def start_market_report():
    """POST {simulation_id, material, brand?} -> background job writing market_report.json (plain-language report)."""
    from ..services import market_report
    data = request.get_json() or {}
    sid = data.get("simulation_id")
    material = data.get("material")
    try:
        _sim_dir(sid or "")
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if not isinstance(material, dict) or not material:
        return jsonify({"success": False, "error": "material (the compact fact sheet) is required"}), 400
    brand = str(data.get("brand") or material.get("brand") or "")[:120]

    prof = _profile(sid)

    def work(progress):
        progress(1, 2)
        facts = market_report.compact_material(material) if "summary" in material else material
        if prof and isinstance(facts, dict) and "product" not in facts:
            facts["product"] = {k: prof.get(k) for k in ("name", "category", "one_liner", "offer", "pricing", "proofs",
                                                         "differentiators", "competitors", "likely_objections", "funnel_goal")}
        out = market_report.generate(_client(), Config.LLM_MODEL_NAME, facts, brand or None)
        progress(2, 2)
        return out

    task_id = _start("market-report", sid, work)
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid}})


@simulation_bp.route('/<simulation_id>/market-report', methods=['GET'], defaults={"kind": "market-report"})
def market_report_result(simulation_id: str, kind: str):
    return market_result(simulation_id, kind)


@simulation_bp.route('/market-task/status', methods=['POST'])
def market_task_status():
    task_id = (request.get_json() or {}).get("task_id")
    task = TaskManager().get_task(task_id) if task_id else None
    if not task:
        return jsonify({"success": False, "error": "task not found"}), 404
    data = task.to_dict()
    queue = jobs.summary(task_id)
    if queue:
        data["job"] = queue                  # additive: queue place, attempts, model calls, needs_approval
    return jsonify({"success": True, "data": data})


@simulation_bp.route('/<simulation_id>/feed-test', methods=['GET'], defaults={"kind": "feed-test"})
@simulation_bp.route('/<simulation_id>/analyst-panel', methods=['GET'], defaults={"kind": "analyst-panel"})
@simulation_bp.route('/<simulation_id>/pitch', methods=['GET'], defaults={"kind": "pitch"})
@simulation_bp.route('/<simulation_id>/email-test', methods=['GET'], defaults={"kind": "email-test"})
@simulation_bp.route('/<simulation_id>/choice-test', methods=['GET'], defaults={"kind": "choice-test"})
@simulation_bp.route('/<simulation_id>/focus-group', methods=['GET'], defaults={"kind": "focus-group"})
@simulation_bp.route('/<simulation_id>/questionnaire', methods=['GET'], defaults={"kind": "questionnaire"})
@simulation_bp.route('/<simulation_id>/brain-response', methods=['GET'], defaults={"kind": "brain-response"})
@simulation_bp.route('/<simulation_id>/page-test', methods=['GET'], defaults={"kind": "page-test"})
def market_result(simulation_id: str, kind: str):
    if kind not in RESULT_FILES:
        return jsonify({"success": False, "error": "not found"}), 404
    try:
        path = os.path.join(_sim_dir(simulation_id), RESULT_FILES[kind])
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if not os.path.exists(path):
        return jsonify({"success": False, "error": f"no {kind} result yet"}), 404
    with open(path, encoding="utf-8") as f:
        return jsonify({"success": True, "data": json.load(f)})


# --------------------------------------------------------------------------
# Brand posts and scheduled events inside the simulation (MarketMirror)
# --------------------------------------------------------------------------

def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (TypeError, ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True


def _runner_status(sim_dir: str) -> str:
    """The runner status on file; "running" whose process is gone (machine restart, killed server) reads as "stopped"."""
    try:
        with open(os.path.join(sim_dir, "run_state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return ""
    status = str(st.get("runner_status") or "")
    if status == "running" and st.get("process_pid") and not _pid_alive(st["process_pid"]):
        return "stopped"
    return status


@simulation_bp.route('/<simulation_id>/memory', methods=['GET', 'POST'])
def simulation_memory(simulation_id: str):
    """GET ?scope=&agent= -> behaviour-state summary (or one person's state and memories); GET ?raw=1 -> the whole file.
    POST {scope?, events?: [{agent_id, test, kind, text}], survey?: {responses, offer}} -> record events."""
    from ..services import behavior_state
    try:
        sim_dir = _sim_dir(simulation_id)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if request.method == "GET":
        if request.args.get("raw") in ("1", "true"):        # the whole file, for the dashboard's people cards
            return jsonify({"success": True, "data": behavior_state.load(sim_dir)})
        scope = request.args.get("scope") or "default"
        agent = request.args.get("agent")
        if agent is not None:
            data = behavior_state.load(sim_dir)
            person = ((data.get("scopes") or {}).get(scope) or {}).get(str(agent))
            return jsonify({"success": True, "data": {"scope": scope, "agent_id": agent, "person": person}})
        return jsonify({"success": True, "data": behavior_state.summary(sim_dir, scope)})
    data = request.get_json() or {}
    scope = str(data.get("scope") or "") or _memory_scope(data) or "default"
    events = [e for e in (data.get("events") or []) if isinstance(e, dict)]
    survey = data.get("survey")
    if isinstance(survey, dict):
        events += behavior_state.events_from_survey(survey.get("responses") or [], str(survey.get("offer") or ""))
    traits = None
    try:
        people, _ = _people(simulation_id)
        traits = _traits_by_agent(people)
    except Exception:  # noqa: BLE001 - traits fall back to name-derived ones
        traits = None
    n = behavior_state.record(sim_dir, events, scope, mode=_emotion_mode(data), traits_by_agent=traits)
    return jsonify({"success": True, "data": {"scope": scope, "events_recorded": n, **behavior_state.summary(sim_dir, scope)}})


@simulation_bp.route('/<simulation_id>/context', methods=['PUT', 'GET'])
def simulation_context(simulation_id: str):
    """PUT {text, source?, round?} appends a context update (news, what people say today, a competitor move) to
    event_config.context_updates; the runner re-reads the file every round and every persona card carries it from
    that round on. Allowed while the simulation runs: that is the point. GET lists the updates."""
    try:
        sim_dir = _sim_dir(simulation_id)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    cfg_path = os.path.join(sim_dir, "simulation_config.json")
    if not os.path.exists(cfg_path):
        return jsonify({"success": False, "error": "prepare the simulation first (no simulation_config.json)"}), 400
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    ev = cfg.setdefault("event_config", {})
    ups = ev.setdefault("context_updates", [])
    if request.method == "GET":
        return jsonify({"success": True, "data": {"context_updates": ups}})
    data = request.get_json(silent=True) or {}
    text = str(data.get("text") or "").strip()
    if not text:
        return jsonify({"success": False, "error": "text is required"}), 400
    try:
        rnd = int(data.get("round")) if data.get("round") is not None else None
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "round must be an integer"}), 400
    if rnd is None:                                            # default: from the next round on
        try:
            with open(os.path.join(sim_dir, "run_state.json"), encoding="utf-8") as f:
                rnd = int((json.load(f).get("current_round") or 0)) + 1
        except (OSError, ValueError, TypeError):
            rnd = 0
    ups.append({"round": rnd, "text": text[:400], "source": str(data.get("source") or "")[:60]})
    tmp = cfg_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, cfg_path)
    return jsonify({"success": True, "data": {"context_updates": ups, "running": _runner_status(sim_dir) == "running"}})


@simulation_bp.route('/<simulation_id>/events', methods=['PUT', 'GET'])
def simulation_events(simulation_id: str):
    """PUT {posts:[{agent, content, platform?}], events:[{round, agent, content, platform?, label?}]}
    writes event_config.initial_posts / scheduled_events into simulation_config.json. GET returns them."""
    import sys
    scripts_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from event_schedule import normalize_events
    try:
        sim_dir = _sim_dir(simulation_id)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    cfg_path = os.path.join(sim_dir, "simulation_config.json")
    if not os.path.exists(cfg_path):
        return jsonify({"success": False, "error": "prepare the simulation first (no simulation_config.json)"}), 400
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    if request.method == 'GET':
        ev = cfg.get("event_config") or {}
        return jsonify({"success": True, "data": {"initial_posts": ev.get("initial_posts") or [],
                                                  "scheduled_events": ev.get("scheduled_events") or []}})
    if _runner_status(sim_dir) == "running":
        return jsonify({"success": False, "error": "simulation is running; stop it before changing events"}), 409
    data = request.get_json() or {}
    try:
        frag = normalize_events(cfg, data.get("posts"), data.get("events"))
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    ev = cfg.setdefault("event_config", {})
    if data.get("posts") is not None:
        ev["initial_posts"] = frag["initial_posts"] if data.get("replace", True) else (ev.get("initial_posts") or []) + frag["initial_posts"]
    if data.get("events") is not None:
        ev["scheduled_events"] = frag["scheduled_events"]
    tmp = cfg_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, cfg_path)
    return jsonify({"success": True, "data": {"initial_posts": ev.get("initial_posts") or [],
                                              "scheduled_events": ev.get("scheduled_events") or []}})


CAPTION_SYSTEM = (
    "You are a senior social media copywriter who writes platform-native posts and ad captions that real people "
    "in the target country would stop for. Write in the language mix the audience uses. Never invent statistics, "
    "awards or customer numbers. Return only valid JSON."
)


@simulation_bp.route('/captions', methods=['POST'])
def generate_captions():
    """POST {brief, platform, n?, audience?, objections?[], tone?, language?, brand?} -> {captions:[...]}
    Each caption: {hook, body, hashtags[], cta, format, why}. Usable as brand posts or feed-test creatives."""
    from ..services.persona_planner import parse_json_block
    from ..utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
    data = request.get_json() or {}
    brief = str(data.get("brief") or "").strip()
    if not brief:
        return jsonify({"success": False, "error": "brief is required"}), 400
    platform = str(data.get("platform") or "instagram").lower()
    n = max(1, min(int(data.get("n") or 6), 12))
    objections = [str(x) for x in (data.get("objections") or [])][:8]
    language = data.get("language") or "the audience's everyday mix"
    prompt = (
        f"Write {n} different {platform} posts/ad captions for this brief.\n\nBrief:\n{brief[:4000]}\n\n"
        f"Audience: {data.get('audience') or 'see brief'}\nLanguage: {language}\n"
        f"Tone: {data.get('tone') or 'natural for the platform'}\n"
        + (f"Objections real people raised that the captions should pre-empt: {'; '.join(objections)}\n" if objections else "")
        + f"\nRules for {platform}: " + {
            "instagram": "first line is the hook (under 8 words), 2-4 short lines, emoji ok, 3-6 hashtags, one clear CTA.",
            "facebook": "conversational, 2-5 sentences, one question people will answer in comments, CTA at the end.",
            "tiktok": "on-screen hook under 6 words plus a 15-second script in 3 beats, casual, no hashtags over 4.",
            "reddit": "honest, no marketing speak, a title under 90 chars and a body that gives real information, no hashtags.",
            "linkedin": "professional, a story or a number, line breaks, no hashtags over 3.",
            "x": "under 240 characters, punchy, one hashtag at most.",
        }.get(platform, "short and native to the platform.")
        + "\nMake them genuinely different angles (price, proof, fear of missing out, how-to, social proof, humour, question).\n"
        'Return JSON: {"captions": [{"angle": "...", "hook": "...", "body": "...", "hashtags": ["..."], "cta": "...", '
        '"format": "image|video|reel|carousel|text", "media": "what the image/video should show", "why": "one line"}]}'
    )
    try:
        resp = create_chat_completion(_client(), model=Config.LLM_MODEL_NAME, temperature=0.9, max_tokens=3500,
                                      messages=[{"role": "system", "content": CAPTION_SYSTEM},
                                                {"role": "user", "content": prompt}])
        parsed = parse_json_block(extract_chat_completion_text(resp))
        rows = parsed.get("captions") if isinstance(parsed, dict) else parsed
        caps = []
        for i, r in enumerate([x for x in (rows or []) if isinstance(x, dict)][:n]):
            hook, body = str(r.get("hook") or "").strip(), str(r.get("body") or "").strip()
            text = (hook + "\n" + body).strip() if hook and hook not in body else (body or hook)
            caps.append({"id": f"{platform[:2]}_{i + 1}", "platform": platform, "angle": str(r.get("angle") or "")[:60],
                         "hook": hook[:200], "body": body[:1500], "text": text[:1700],
                         "hashtags": [str(h).lstrip("#") for h in (r.get("hashtags") or [])][:8],
                         "cta": str(r.get("cta") or "")[:60], "format": str(r.get("format") or "image")[:20],
                         "media": str(r.get("media") or "")[:300], "why": str(r.get("why") or "")[:200]})
        return jsonify({"success": True, "data": {"platform": platform, "captions": caps}})
    except Exception as e:  # noqa: BLE001
        logger.error(f"captions failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


GTM_ENGINES = {
    "committee": "buying_committee.json", "creative": "creative_optimizer.json", "battlecard": "sales_battlecard.json",
    "journey": "journey_sim.json", "pricing": "pricing_conjoint.json", "competitors": "competitor_intel.json",
    "teardown": "landing_teardown.json", "roleplay": "sales_roleplay.json", "whatif": "causal_whatif.json",
    "personalize": "segment_personalization.json", "thoughts": "thought_stream.json",
    "geo": "geo_visibility.json", "voc": "voc_grounding.json", "cascade": "dark_social.json",
}
RESULT_FILES.update({f"gtm-{k}": v for k, v in GTM_ENGINES.items()})
RESULT_FILES["gtm-suite"] = "gtm_suite.json"
LEGACY_GTM_ROUTES = {"buying-committee": "committee", "creative-optimizer": "creative", "sales-battlecard": "battlecard",
                     "journey": "journey", "pricing-conjoint": "pricing", "competitor-analysis": "competitors",
                     "landing-teardown": "teardown", "sales-roleplay": "roleplay", "whatif-simulator": "whatif",
                     "segment-personalizer": "personalize", "thought-stream": "thoughts",
                     "geo-audit": "geo", "voc-grounding": "voc", "dark-social": "cascade"}


def _num_arg(data: Dict[str, Any], key: str, kind=int, lo=None, hi=None):
    v = data.get(key)
    if v in (None, ""):
        return None
    try:
        v = kind(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if lo is not None and v < lo or hi is not None and v > hi:
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return v


def _run_data(sim_dir: str, data: Dict[str, Any], sid: str = "") -> Dict[str, Any]:
    """What the run already produced: feed test and pitch from the simulation folder, survey answers and research
    quotes from the request (the CLI keeps them in the run folder) or the simulation folder, else the project's
    voices.json from `research`."""
    out = {}
    for key, name in (("feed_test", "feed_test.json"), ("pitch", "pitch.json"), ("survey", "survey.json"), ("research", "research.json")):
        try:
            with open(os.path.join(sim_dir, name), encoding="utf-8") as f:
                out[key] = json.load(f)
        except (OSError, ValueError):
            pass
    if isinstance(data.get("survey"), dict):
        out["survey"] = data["survey"]
    if isinstance(data.get("research"), (dict, list)):
        out["research"] = data["research"]
    if "research" not in out and sid:
        voices = _voices(sid)
        if isinstance(voices, list) and voices:
            out["research"] = {"quotes": voices}
    return out


def _voc_reviews(data: Dict[str, Any]):
    """reviews / raw_reviews as a list of texts: a list as given, or a plain string split into lines of 20+ characters."""
    raw = data.get("raw_reviews") or data.get("reviews")
    if raw in (None, "", []):
        return None
    if isinstance(raw, str):
        texts = [s.strip() for s in raw.splitlines() if len(s.strip()) >= 20]
    elif isinstance(raw, list):
        texts = [x.strip() if isinstance(x, str) else str(x.get("text") or x.get("body") or "").strip()
                 for x in raw if isinstance(x, (str, dict))]
        texts = [t for t in texts if t]
    else:
        raise ValueError("reviews must be a list of texts or one text with a review per line")
    if not texts:
        raise ValueError("reviews has no usable text (one review per line, at least 20 characters each)")
    return texts


def _gtm_work(engine: str, sid: str, sim_dir: str, data: Dict[str, Any], people: List[Dict[str, Any]]):
    """Validate the request and return work(progress) for the background task."""
    from ..services import gtm_suite, cro_and_sparring, agent_thoughts
    profile = _profile(sid)
    rd = _run_data(sim_dir, data, sid)
    cohort = _num_arg(data, "cohort", int, 2, 1000)
    par = _num_arg(data, "parallel", int, 1, 32) or 8
    seed = _num_arg(data, "seed", int) or 19
    opts = {**data, "cohort": cohort, "parallel": par, "seed": seed,
            "spend": _num_arg(data, "spend", float, 0), "audience": _num_arg(data, "audience", int, 1),
            "price": _num_arg(data, "price", float, 0), "generations": _num_arg(data, "generations", int, 1, 5)}
    model = Config.LLM_MODEL_NAME
    if engine in gtm_suite.ENGINES:
        return lambda progress: gtm_suite.run_engine(engine, _client_for(people), model, people, opts, profile, rd, progress)
    if engine == "teardown":
        page = data.get("page") or data.get("url")
        if not page:
            raise ValueError("pass url (a public page) or page (its text)")
        return lambda progress: cro_and_sparring.run_landing_teardown(_client_for(people), model, page, people, seed=seed,
                                                                      cohort_size=cohort or 40, profile=profile,
                                                                      parallel=par, progress=progress)
    if engine == "roleplay":
        msgs = data.get("messages") or data.get("rep_messages")
        if not msgs:
            raise ValueError("pass messages: the rep's opener and up to three follow-ups")
        return lambda progress: cro_and_sparring.run_sales_roleplay(_client_for(people), model, people, offer=data.get("offer") or "",
                                                                    rep_messages=msgs, seed=seed, cohort_size=cohort or 20,
                                                                    profile=profile, parallel=par, progress=progress)
    if engine == "whatif":
        return lambda progress: cro_and_sparring.run_causal_whatif_model(
            people, seed=seed, client=_client_for(people), model=model, offer=data.get("offer") or "", attributes=data.get("attributes"),
            rounds=_num_arg(data, "rounds", int, 2, 6) or 4, cohort_size=cohort or 60, profile=profile, parallel=par, progress=progress)
    if engine == "personalize":
        return lambda progress: cro_and_sparring.run_segment_personalizer(
            _client_for(people), model, data.get("offer") or "", people, seed=seed, creative=data.get("creative"),
            segments=_num_arg(data, "segments", int, 1, 8) or 4, per_segment=cohort or 12, profile=profile, run_data=rd,
            parallel=par, progress=progress)
    if engine == "thoughts":
        stim = data.get("stimulus") or data.get("offer")
        if not stim:
            raise ValueError("stimulus is required")
        return lambda progress: agent_thoughts.run_thought_simulation(_client_for(people), model, stim, people, max_personas=cohort or 40,
                                                                      parallel=par, seed=seed, progress=progress)
    if engine in ("geo", "voc", "cascade"):
        from ..services import search_and_geo
        if engine == "geo":
            need = data.get("need") or ""
            if not isinstance(need, str):
                raise ValueError("need must be text: the need people have, without the product's name")
            gtm_suite.offer_dict(data.get("offer") or "", profile)
            return lambda progress: search_and_geo.run_geo_visibility_audit(
                _client_for(people), model, offer=data.get("offer") or "", people=people, need=need,
                competitors=data.get("competitors"), seed=seed, cohort_size=cohort or 30, profile=profile,
                parallel=par, progress=progress)
        if engine == "voc":
            from ..services.website_test import validate_url
            reviews = _voc_reviews(data)
            url = data.get("url")
            if url:
                if not isinstance(url, str):
                    raise ValueError("url must be text")
                validate_url(url, allow_loopback=False, resolve=False)
            classifier = str(data.get("classifier") or "model").strip().lower()
            if classifier not in search_and_geo.CLASSIFIERS:
                raise ValueError(f"classifier must be one of {', '.join(search_and_geo.CLASSIFIERS)}")
            if classifier == "jev" and not search_and_geo.jev.available():
                raise ValueError(f"classifier jev needs a Jev key: {search_and_geo.jev.settings()['reason']}")
            return lambda progress: search_and_geo.run_voc_grounding(
                _client_for(people), model, url=url, raw_reviews=reviews, run_data=rd, parallel=par, progress=progress,
                classifier=classifier)
        return lambda progress: search_and_geo.run_dark_social_cascade(
            _client_for(people), model, people=people, offer=data.get("offer") or "", seed=seed, cohort_size=cohort or 36,
            profile=profile, parallel=par, progress=progress)
    raise LookupError(f"unknown test: {engine} (choose from {', '.join(GTM_ENGINES)})")


def _start_gtm(engine: str, data: Dict[str, Any]):
    sid = str(data.get("simulation_id") or "").strip()
    try:
        sim_dir = _sim_dir(sid)
        people, _ = _people(sid)
        if not people:
            raise ValueError("no simulated people yet: prepare the simulation first")
        scope = _memory_scope(data)
        if scope:
            people = _with_history(people, sid, scope)
        work = _gtm_work(engine, sid, sim_dir, data, people)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    task_id = _start(f"gtm-{engine}", sid, work)
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "test": engine,
                                              "file": GTM_ENGINES[engine]}})


@simulation_bp.route('/gtm/<engine>', methods=['POST'])
def start_gtm_test(engine: str):
    """POST {simulation_id, offer?, cohort?, parallel?, seed?, ...test options} -> background task. Every test asks
    each person in its cohort; see docs/API.md for the options of each test."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "request body must be an object"}), 400
    return _start_gtm(engine, data)


@simulation_bp.route('/<simulation_id>/gtm/<engine>', methods=['GET'])
def get_gtm_test(simulation_id: str, engine: str):
    if engine not in GTM_ENGINES:
        return jsonify({"success": False, "error": f"unknown test: {engine}"}), 404
    try:
        path = os.path.join(_sim_dir(simulation_id), GTM_ENGINES[engine])
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if not os.path.exists(path):
        return jsonify({"success": False, "error": f"no {engine} result yet"}), 404
    with open(path, encoding="utf-8") as f:
        return jsonify({"success": True, "data": json.load(f)})


@simulation_bp.route('/gtm-suite', methods=['POST'])
def start_gtm_suite():
    """POST {simulation_id, engines?: [...], offer?, competitors?, ...} -> one background task running the tests in turn."""
    from ..services import gtm_suite
    data = request.get_json(silent=True) or {}
    sid = str(data.get("simulation_id") or "").strip()
    engines = [e for e in (data.get("engines") or gtm_suite.ENGINES) if e in gtm_suite.ENGINES]
    if not engines:
        return jsonify({"success": False, "error": f"engines must be some of {', '.join(gtm_suite.ENGINES)}"}), 400
    try:
        sim_dir = _sim_dir(sid)
        people, _ = _people(sid)
        if not people:
            raise ValueError("no simulated people yet: prepare the simulation first")
        rd = _run_data(sim_dir, data, sid)
        opts = {**data, "cohort": _num_arg(data, "cohort", int, 2, 1000), "parallel": _num_arg(data, "parallel", int, 1, 32) or 8,
                "spend": _num_arg(data, "spend", float, 0), "audience": _num_arg(data, "audience", int, 1),
                "price": _num_arg(data, "price", float, 0), "generations": _num_arg(data, "generations", int, 1, 5)}
        profile = _profile(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400

    def work(progress):
        return gtm_suite.run_full_gtm_suite(_client_for(people), Config.LLM_MODEL_NAME, people, offer=data.get("offer"),
                                            competitor=str(data.get("competitor") or ""), competitors=data.get("competitors"),
                                            run_dir=sim_dir, seed=_num_arg(data, "seed", int) or 19, engines=engines, opts=opts,
                                            profile=profile, run_data=rd, progress=progress)
    task_id = _start("gtm-suite", sid, work)
    return jsonify({"success": True, "data": {"task_id": task_id, "simulation_id": sid, "engines": engines}})


@simulation_bp.route('/<simulation_id>/gtm-suite', methods=['GET'])
def get_gtm_suite(simulation_id: str):
    try:
        path = os.path.join(_sim_dir(simulation_id), "gtm_suite.json")
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    if not os.path.exists(path):
        return jsonify({"success": False, "error": "no GTM results yet"}), 404
    with open(path, encoding="utf-8") as f:
        return jsonify({"success": True, "data": json.load(f)})


def _legacy_gtm(route: str):
    def view():
        data = request.get_json(silent=True) or {}
        return _start_gtm(LEGACY_GTM_ROUTES[route], data if isinstance(data, dict) else {})
    view.__name__ = "legacy_" + route.replace("-", "_")
    return view


for _route in LEGACY_GTM_ROUTES:
    simulation_bp.add_url_rule(f"/{_route}", view_func=_legacy_gtm(_route), methods=["POST"])


@simulation_bp.route('/<simulation_id>/thought-stream', methods=['GET'])
def get_thought_stream(simulation_id: str):
    """Text the simulated people wrote during the run (thoughts, things said, posts), by person and source."""
    from ..services import agent_thoughts
    try:
        root = _sim_dir(simulation_id)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    return jsonify({"success": True, "data": agent_thoughts.harvest_thoughts(root)})


@simulation_bp.route('/<simulation_id>/competitor-analysis', methods=['GET'])
def get_competitor_analysis(simulation_id: str):
    return get_gtm_test(simulation_id, "competitors")


def _search_index(sid: str, sim_dir: str, people, bundle=None):
    """The run's records; research quotes come from the bundle, the simulation folder or the project's voices.json."""
    from ..services import search_and_geo
    b = dict(bundle or {})
    if b.get("research") is None and not os.path.exists(os.path.join(sim_dir, "research.json")):
        voices = _voices(sid)
        if isinstance(voices, list) and voices:
            b["research"] = {"quotes": voices}
    return search_and_geo.build_search_index(people=people, sim_dir=sim_dir, bundle=b)


def _text_arg(data, key: str) -> str:
    v = data.get(key)
    if v in (None, ""):
        return ""
    if not isinstance(v, str):
        raise ValueError(f"{key} must be text")
    return v.strip()


@simulation_bp.route('/search', methods=['POST'])
def search_simulation():
    """POST {simulation_id, query, top_k?, type?, segment?, concept?, ask?: bool, bundle?} -> ranked records, or with
    ask a cited answer (answer_ok false and the error when the model call fails)."""
    from ..services import search_and_geo
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "request body must be an object"}), 400
    sid = str(data.get("simulation_id") or "").strip()
    try:
        sim_dir = _sim_dir(sid)
        query = _text_arg(data, "query") or _text_arg(data, "q")
        top_k = _num_arg(data, "top_k", int, 1, 100) or 12
        doc_type, segment, concept = _text_arg(data, "type"), _text_arg(data, "segment"), _text_arg(data, "concept")
        bundle = data.get("bundle")
        if bundle is not None and not isinstance(bundle, dict):
            raise ValueError("bundle must be an object (the run's files by name)")
        client = _client() if data.get("ask") else None
        people, _ = _people(sid)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    idx = _search_index(sid, sim_dir, people, bundle)
    if client is not None:
        res = search_and_geo.ask_market_copilot(query, idx, client=client, model=Config.LLM_MODEL_NAME, top_k=top_k)
    else:
        res = search_and_geo.search_market_evidence(query, idx, top_k=top_k, doc_type=doc_type or None, segment=segment or None,
                                                    concept=concept or None)
    return jsonify({"success": True, "data": res})


@simulation_bp.route('/<simulation_id>/search', methods=['GET'])
def get_simulation_search(simulation_id: str):
    from ..services import search_and_geo
    args = request.args
    try:
        sim_dir = _sim_dir(simulation_id)
        top_k = _num_arg(args, "top_k", int, 1, 100) or 12
        people, _ = _people(simulation_id)
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    idx = _search_index(simulation_id, sim_dir, people)
    res = search_and_geo.search_market_evidence(str(args.get("q") or args.get("query") or "").strip(), idx, top_k=top_k,
                                                doc_type=args.get("type") or None, segment=args.get("segment") or None,
                                                concept=args.get("concept") or None)
    return jsonify({"success": True, "data": res})


@simulation_bp.route('/spend-cap', methods=['GET', 'POST', 'DELETE'])
def spend_cap_route():
    """The run spend cap (estimated US dollars; see app/utils/spend_cap.py). POST {max_spend_usd, label?, replace?}
    arms it (409 while another run's cap is armed, unless replace), GET reads it (data null when none is armed),
    DELETE ?cap_id= lifts that cap only (without cap_id: whatever cap is armed) and returns its final state."""
    from ..utils import spend_cap
    if request.method == 'GET':
        return jsonify({"success": True, "data": spend_cap.status()})
    if request.method == 'DELETE':
        return jsonify({"success": True, "data": spend_cap.disarm(request.args.get("cap_id") or None)})
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "request body must be an object"}), 400
    try:
        state = spend_cap.arm(data.get("max_spend_usd"), str(data.get("label") or ""), replace=bool(data.get("replace")))
    except spend_cap.CapBusy as e:
        return jsonify({"success": False, "error": str(e), "cap_busy": True}), 409
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    return jsonify({"success": True, "data": state})


def _spend_cap_reached(e):
    return jsonify({"success": False, "error": str(e), "spend_cap_reached": True}), 409


def _register_spend_cap_handler():
    from ..utils.spend_cap import SpendCapReached
    simulation_bp.register_error_handler(SpendCapReached, _spend_cap_reached)


_register_spend_cap_handler()
