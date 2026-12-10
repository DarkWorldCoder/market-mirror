"""
market_cli.py - MarketMirror commands for mirofish.py (stdlib + requests only).

    feedtest    put ads into simulated Facebook/Instagram/Reddit/TikTok/LinkedIn/X feeds
    panel       independent, anonymized analyst panel over everything a run produced
    ads-import  turn a Meta / Google Ads export (CSV or JSON) into a seed file + real benchmarks
    backtest    compare simulated creative rankings with real ad results
"""

from __future__ import annotations

import base64
import csv
import io
import json
import math
import mimetypes
import os
import re
import time
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Tuple

import marketing


def saved_step_usable(path: str, step: str) -> bool:
    """Reject failed saved outputs when resuming a study or copying a seed."""
    try:
        with open(os.path.join(path, step + ".json"), encoding="utf-8") as f:
            data = json.load(f)
        if step == "survey":
            return any(r.get("answer") for r in data.get("responses") or [])
        live = (data.get("realism") or {}).get("llm_feed_calls") or 0
        return not (live and (data.get("failed") or 0) >= live)
    except (OSError, ValueError, TypeError):
        return False


def prune_unrequested_study_artifacts(path: str, config: Dict[str, Any]) -> None:
    """A reused simulation may have results from a different earlier campaign.

    Remove those snapshots from this cell, preserving backend originals and
    the evidence/inputs. Only requested steps can contribute to its report.
    """
    for name, requested in {"analyst_panel": config.get("panel"), "pitch": config.get("pitch"),
                            "email_test": config.get("emails"), "market_report": config.get("report"),
                            "report": config.get("engine_report") or config.get("report") == "upstream",
                            "feed_test": config.get("creatives"), "survey": config.get("survey")}.items():
        artifact = os.path.join(path, name + ".json")
        if not requested and os.path.isfile(artifact):
            os.remove(artifact)


class ArgFileError(ValueError):
    """An @file argument that cannot be read; mirofish.main prints it as the JSON error."""


def read_arg_file(v: str) -> str:
    """The UTF-8 text of an @file argument (v includes the "@")."""
    path = v[1:]
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        reason = "file not found"
    except UnicodeDecodeError:
        reason = "the file is not UTF-8 text (save it as UTF-8)"
    except OSError as e:
        reason = e.strerror or str(e)
    raise ArgFileError(f"cannot read {v}: {reason} (paths are relative to the current folder, {os.getcwd()})")


def _load_json_arg(v: Optional[str]) -> Any:
    if not v:
        return None
    text = v
    if v.startswith("@"):
        text = read_arg_file(v)
    return json.loads(text)


def _scope(c) -> Dict[str, Any]:
    """The client's behaviour-memory scope as a request field ({} = server default)."""
    scope = getattr(c, "memory_scope", None)
    out: Dict[str, Any] = {"memory_scope": scope} if scope else {}
    emotions = getattr(c, "emotions", None)
    if emotions:
        out["emotions"] = emotions
    return out


def _image_data_uri(path: str, base_dir: str) -> Optional[str]:
    full = path if os.path.isabs(path) else os.path.join(base_dir, path)
    if not os.path.isfile(full) or os.path.getsize(full) > 4_000_000:
        return None
    mime = mimetypes.guess_type(full)[0] or "image/png"
    if not mime.startswith("image/"):
        return None
    with open(full, "rb") as f:
        return f"data:{mime};base64,{base64.b64encode(f.read()).decode()}"


def video_frames(path: str, base_dir: str, n: int = 4, width: int = 720) -> List[str]:
    """Keyframes of a local video as JPEG data URIs: 0 s, 1 s, 3 s and the middle (needs ffmpeg on PATH)."""
    import shutil
    import subprocess
    import tempfile
    full = path if os.path.isabs(path) else os.path.join(base_dir, path)
    if not os.path.isfile(full):
        raise ValueError(f"video not found: {path}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ValueError("video creatives need ffmpeg on PATH to take keyframes (or pass 'image' / 'frames' instead)")
    duration = 0.0
    probe = shutil.which("ffprobe")
    if probe:
        try:
            out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", full],
                                 capture_output=True, text=True, timeout=60).stdout.strip()
            duration = float(out or 0)
        except (ValueError, subprocess.SubprocessError, OSError):
            duration = 0.0
    stamps = [0.0, 1.0, 3.0] + ([duration / 2] if duration > 6 else [])
    stamps = [t for t in stamps if not duration or t < duration][:n]
    frames = []
    with tempfile.TemporaryDirectory() as tmp:
        for k, t in enumerate(stamps):
            dest = os.path.join(tmp, f"f{k}.jpg")
            subprocess.run([ffmpeg, "-v", "error", "-ss", f"{t:.2f}", "-i", full, "-frames:v", "1",
                            "-vf", f"scale='min({width},iw)':-2", "-q:v", "4", "-y", dest],
                           capture_output=True, timeout=120)
            if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                uri = _image_data_uri(dest, tmp)
                if uri:
                    frames.append(uri)
    if not frames:
        raise ValueError(f"ffmpeg could not read frames from {path}")
    return frames


def load_visuals(creatives: List[Dict[str, Any]], base_dir: str, log) -> Dict[str, str]:
    """Turn each creative's local image / video into data URIs in place (image, frames); returns {id: thumbnail}."""
    thumbs: Dict[str, str] = {}
    for i, cr in enumerate(creatives):
        cr.setdefault("id", f"ad{i + 1}")
        img = cr.get("image")
        if img and not str(img).startswith(("data:image/", "https://")):
            uri = _image_data_uri(str(img), base_dir)
            if uri:
                cr["image"] = uri
            else:
                cr.pop("image")
                log(f"image for {cr['id']} not found or too large (4 MB max), using the text description")
        video = cr.pop("video", None)
        if video and not cr.get("frames"):
            cr["frames"] = video_frames(str(video), base_dir)
            cr.setdefault("format", "video")
            log(f"{cr['id']}: {len(cr['frames'])} keyframes from {os.path.basename(str(video))}")
        thumb = cr.get("image") or (cr.get("frames") or [None])[0]
        if thumb:
            thumbs[cr["id"]] = thumb
    return thumbs


def creative_check(c, log, spec_arg: str, out: Optional[str] = None) -> Dict[str, Any]:
    """Pre-flight look at the real creatives (image or video keyframes): what they show, words on them, brand and
    CTA visibility, platform checks and measured aspect ratio. No simulated people needed."""
    spec = _load_json_arg(spec_arg)
    base_dir = os.path.dirname(os.path.abspath(spec_arg[1:])) if spec_arg.startswith("@") else os.getcwd()
    creatives = [dict(cr) for cr in ((spec.get("creatives") if isinstance(spec, dict) else spec) or [])]
    if not creatives:
        raise ValueError("--creatives must be a JSON list of ads or {creatives: [...]}")
    thumbs = load_visuals(creatives, base_dir, log)
    if not thumbs:
        raise ValueError("creative-check: no creative has an image, video or frames")
    data = c.data("POST", "/api/simulation/creative-check", json={"creatives": creatives}, timeout=900)
    path = out or "creative_check.json"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    sal = load_service("saliency")
    if sal.enabled():                         # optional attention heatmaps from the owner's saliency sidecar
        visuals = {cr.get("id"): cr.get("visual") for cr in data.get("creatives") or []}
        data["saliency"] = attention_maps(sal, [{**cr, "visual": visuals.get(cr["id"])} for cr in creatives],
                                          os.path.splitext(os.path.abspath(path))[0] + "_heatmaps", log)
        by_id = {r["id"]: r for r in data["saliency"].pop("creatives", [])}
        for cr in data.get("creatives") or []:
            r = by_id.get(cr.get("id"))
            if r:
                cr["saliency"] = r.get("saliency") or {"skipped": r.get("skipped")}
    for cr in data.get("creatives") or []:
        if cr.get("id") in thumbs:
            cr["image"] = thumbs[cr["id"]]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    summary = {cr.get("id"): {"first_glance": (cr.get("visual") or {}).get("first_glance"),
                              "failed_checks": (cr.get("visual") or {}).get("failed"),
                              **({"attention": {k: v.get("share") for k, v in (cr["saliency"].get("aoi") or {}).items()
                                                if not k.startswith("_")}} if (cr.get("saliency") or {}).get("aoi") else {})}
               for cr in data.get("creatives") or []}
    log(f"creative-check: {data.get('described')} creatives described -> {path}")
    return {"creative_check": os.path.abspath(path), "creatives": summary, "usage": data.get("usage"), "note": data.get("note"),
            **({"saliency": data["saliency"]} if data.get("saliency") else {})}


def attention_maps(sal, creatives: List[Dict[str, Any]], heat_dir: str, log) -> Dict[str, Any]:
    """Predicted attention for each creative with a local image (the saliency service's run, never raising)."""
    cv = load_service("creative_vision")
    try:
        res = sal.run(creatives, heat_dir, log=log, dims_of=cv.dimensions)
    except sal.SidecarError as e:
        log(f"attention maps skipped: {e}")
        return {"skipped": str(e), "label": sal.LABEL}
    log(f"attention maps: {res['checked']} images checked by {res.get('model') or 'the sidecar'} "
        f"({res.get('license') or 'license unknown'}); {res['skipped']} skipped")
    return res


def attention_map(log, spec_arg: str, check: Optional[str] = None, out: Optional[str] = None) -> Dict[str, Any]:
    """Standalone attention maps (no model provider, no backend): images from creatives.json, boxes from each
    creative's aoi or from an earlier creative_check.json -> attention_map.json and heatmap PNGs."""
    sal = load_service("saliency")
    if not sal.enabled():
        raise ValueError("attention maps are off: set MM_SALIENCY_URL (see backend/saliency_sidecar/README.md)")
    spec = _load_json_arg(spec_arg)
    base_dir = os.path.dirname(os.path.abspath(spec_arg[1:])) if spec_arg.startswith("@") else os.getcwd()
    creatives = [dict(cr) for cr in ((spec.get("creatives") if isinstance(spec, dict) else spec) or []) if isinstance(cr, dict)]
    if not creatives:
        raise ValueError("--creatives must be a JSON list of ads or {creatives: [...]}")
    for cr in creatives:
        cr.pop("video", None)                 # stills only: a video is not read here
    load_visuals(creatives, base_dir, log)
    if check:
        with open(check, encoding="utf-8") as f:
            prev = json.load(f)
        visuals = {cr.get("id"): cr.get("visual") for cr in prev.get("creatives") or [] if isinstance(cr, dict)}
        for cr in creatives:
            cr.setdefault("visual", visuals.get(cr["id"]))
    path = out or sal.FILE
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    res = sal.run(creatives, os.path.splitext(os.path.abspath(path))[0] + "_heatmaps", log=log,
                  dims_of=load_service("creative_vision").dimensions)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    log(f"attention-map: {res['checked']} images checked, {res['skipped']} skipped -> {path}")
    return {"attention_map": os.path.abspath(path), "checked": res["checked"], "skipped": res["skipped"],
            "model": res.get("model"), "license": res.get("license"), "label": res["label"],
            "creatives": {r["id"]: ({k: v.get("share") for k, v in (r["saliency"].get("aoi") or {}).items() if not k.startswith("_")}
                                    if r.get("saliency") else {"skipped": r.get("skipped")}) for r in res["creatives"]}}


def wait_task(c, task_id: str, label: str, log: Callable[[str], None], interval: float = 5,
              timeout: float = 6 * 3600, max_errors: int = 10) -> Dict[str, Any]:
    """Follow a backend task until it completes. Large markets take hours (a 3,000-person feed test or pitch is
    about an hour), so the default wait is six hours; a few failed status requests in a row are tolerated."""
    start, last, errors = time.time(), None, 0
    while True:
        try:
            st = c.data("POST", "/api/simulation/market-task/status", json={"task_id": task_id})
            errors = 0
        except Exception as e:  # noqa: BLE001 - a busy or restarting backend: try again a few times
            errors += 1
            if errors > max_errors:
                raise
            log(f"{label}: status not available ({str(e)[:80]}); trying again")
            time.sleep(interval * 2)
            continue
        msg = f"{st.get('status')} {st.get('progress', 0)}% {st.get('message') or ''}".strip()
        if msg != last:
            log(f"{label}: {msg}")
            last = msg
        if st.get("status") == "completed":
            return st
        if st.get("status") == "failed":
            raise RuntimeError(f"{label} failed: {st.get('error') or st.get('message')}")
        if time.time() - start > timeout:
            raise RuntimeError(f"{label} timed out; the task keeps running server-side ({task_id})")
        time.sleep(interval)


# --------------------------------------------------------------------------
# feedtest
# --------------------------------------------------------------------------

def feedtest(c, simulation_id: str, spec_arg: str, out_dir: str, log, landing_arg: Optional[str] = None,
             bench_arg: Optional[str] = None, waves: int = 3, organic: int = 5, limit: Optional[int] = None,
             parallel: int = 8, exposures: int = 2, attention_gate: bool = True, seeds: int = 1, seed: int = 5,
             competitor_arg: Optional[str] = None, generic_baseline: Optional[bool] = None,
             vision: Optional[str] = None, wearout: Any = None, dwell: Any = None) -> Dict[str, Any]:
    """seeds > 1 repeats the test with different seeds and reports each creative's mean and min-max range; seed = the base seed.
    competitor_arg: @competitor.json or inline JSON {name, offer|text|headline, price?} shown in the same feeds (price
    shock); generic_baseline: also score the ads with one zero-persona generic reader. Both can also come from the
    creatives spec ({creatives, competitor, generic_baseline}).
    wearout / dwell: per-creative wear-out and Weibull dwell times (app/services/exposure_effects.py); None = off,
    True / "on" = documented defaults, an object = defaults with those values. Also read from the creatives spec."""
    spec = _load_json_arg(spec_arg)
    base_dir = os.path.dirname(os.path.abspath(spec_arg[1:])) if spec_arg.startswith("@") else os.getcwd()
    if isinstance(spec, list):
        spec = {"creatives": spec}
    if not isinstance(spec, dict) or not spec.get("creatives"):
        raise ValueError("--creatives must be a JSON list of ads or {creatives, landing?, benchmarks?}")
    creatives = [dict(cr) for cr in spec["creatives"]]
    images = load_visuals(creatives, base_dir, lambda m: log("feedtest: " + m))
    vision = (vision or spec.get("vision") or "describe").lower()
    if vision == "off":
        for cr in creatives:                     # the backend never sees the pictures; thumbnails stay
            cr.pop("image", None)
            cr.pop("frames", None)
    landing = _load_json_arg(landing_arg) if landing_arg else spec.get("landing")
    bench = _load_json_arg(bench_arg) if bench_arg else spec.get("benchmarks")
    if isinstance(bench, dict) and "benchmarks" in bench:
        bench = bench["benchmarks"]
    competitor = _load_json_arg(competitor_arg) if competitor_arg else spec.get("competitor")
    if competitor is not None and not isinstance(competitor, dict):
        raise ValueError("--competitor must be a JSON object {name, offer|text|headline, price?}")
    if generic_baseline is None:
        generic_baseline = bool(spec.get("generic_baseline") or spec.get("include_generic_baseline"))
    payload = {"simulation_id": simulation_id, "creatives": creatives, "waves": waves, "organic_per_feed": organic,
               "exposures": exposures, "attention_gate": attention_gate, "seeds": max(1, int(seeds or 1)), "seed": int(seed or 5),
               "parallel": parallel, "vision": vision, **({"landing": landing} if landing else {}),
               **({"benchmarks": bench} if bench else {}), **({"max_personas": limit} if limit else {}),
               **({"competitor": competitor} if competitor else {}),
               **({"include_generic_baseline": True} if generic_baseline else {})}
    for key, val in (("wearout", wearout), ("dwell", dwell)):
        val = val if val is not None else spec.get(key)
        if val not in (None, False, "off"):
            payload[key] = val
    started = c.data("POST", "/api/simulation/feed-test", json={**payload, **_scope(c)}, timeout=120)
    log(f"feedtest: {started.get('feeds')} person-platform pairs x {exposures} exposures, {started.get('personas')} personas, "
        f"{started.get('creatives')} creatives, {waves} waves. Only exposures that catch the eye call Claude"
        + (", plus one call per click for the landing page" if landing else "")
        + (f". Repeated with {seeds} seeds: about {seeds}x the calls of one run" if seeds > 1 else "")
        + (f". Vision {vision}: {len(images)} creatives with a picture" if images and vision != "off" else ""))
    wait_task(c, started["task_id"], "feedtest", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/feed-test")
    log_cost(result, log)
    for cr in result.get("creatives") or []:
        if cr["id"] in images:
            cr["image"] = images[cr["id"]]
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "feed_test.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    vp = result.get("vision_pass") or {}
    if vp.get("failed"):
        log(f"feedtest: no vision description for {', '.join(map(str, vp['failed']))}; those used their text")
    out = {"feed_test": os.path.join(os.path.abspath(out_dir), "feed_test.json"),
           "personas": result.get("personas_tested"), "feeds": result.get("feeds"), "failed": result.get("failed"),
           "ranked": (result.get("summary") or {}).get("ranked"), "usage": result.get("usage")}
    ms = result.get("multi_seed")
    if ms:
        out["seeds"] = ms.get("seeds")
        out["winner_agreement"] = ms.get("winner_agreement")
        out["ranges"] = {cid: {k: [v["min"], v["max"]] for k, v in sp.items()
                               if v and k in ("expected_ctr", "thumb_stop", "engagement_rate")}
                         for cid, sp in (ms.get("spread") or {}).items()}
    return out


def _usage_txt(u: Dict[str, Any], by_provider: Optional[Dict[str, Any]] = None) -> str:
    split = ", ".join(f"{k} {int((v or {}).get('calls') or 0)}" for k, v in (by_provider or {}).items()
                      if isinstance(v, dict))
    return (f"{u.get('calls', 0)} model calls{f' ({split})' if split else ''}, {u.get('input_tokens', 0):,} input / "
            f"{u.get('output_tokens', 0):,} output tokens")


def log_cost(result: Dict[str, Any], log) -> None:
    """One log line per seed plus the total, so the spend of a multi-seed run stays visible."""
    ms = result.get("multi_seed") or {}
    for i, ps in enumerate(ms.get("per_seed") or []):
        log(f"feedtest: seed {ps.get('seed')} ({i + 1}/{ms.get('n')}): {_usage_txt(ps.get('usage') or {})}")
    if result.get("usage"):
        log(f"feedtest: total cost {_usage_txt(result['usage'], result.get('usage_by_provider'))}")
    if ms.get("winner_agreement") is not None:
        top = ((result.get("summary") or {}).get("ranked") or ["?"])[0]
        log(f"feedtest: {top} ranked first in {ms['winner_agreement']}% of {ms.get('n')} seeds")


# --------------------------------------------------------------------------
# panel
# --------------------------------------------------------------------------

def _rows(bundle: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    v = bundle.get(key)
    return v if isinstance(v, list) else []


def build_material(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """Anonymized: segment labels and text only, never persona names."""
    meta = marketing.agent_meta(bundle)

    def seg(uid) -> str:
        try:
            m = meta.get(int(uid)) or {}
        except (TypeError, ValueError):
            m = {}
        if m.get("kind") in ("graph", "community"):
            return "organisation or group account"
        return m.get("segment") or "unknown"

    def prov(uid) -> str:
        try:
            return str((meta.get(int(uid)) or {}).get("model_provider") or "")
        except (TypeError, ValueError):
            return ""

    material: Dict[str, Any] = {"posts": [], "comments": [], "feed_comments": [], "survey": []}
    for plat in ("reddit", "twitter"):
        for p in _rows(bundle, f"posts_{plat}"):
            if p.get("content"):
                material["posts"].append({"segment": seg(p.get("user_id")), "text": p["content"], "_by": prov(p.get("user_id")),
                                          "extra": f"{plat}, {p.get('num_likes', 0)} likes"})
        for cm in _rows(bundle, f"comments_{plat}"):
            if cm.get("content"):
                material["comments"].append({"segment": seg(cm.get("user_id")), "text": cm["content"],
                                             "_by": prov(cm.get("user_id"))})
    ft = bundle.get("feed_test") or {}
    for s in ft.get("sessions") or []:
        ad = s.get("ad") or {}
        if ad.get("comment") or ad.get("thought"):
            material["feed_comments"].append({
                "segment": s.get("segment") or "unknown", "_by": prov(s.get("agent_id")),
                "text": ad.get("comment") or f"(thought) {ad.get('thought')}",
                "extra": f"{s.get('platform')} ad {s.get('creative_id')}: "
                         + ", ".join(k for k in ("stopped", "click", "hide") if ad.get(k))})
    for r in (bundle.get("survey") or {}).get("responses") or []:
        a = r.get("answer") or {}
        if not a:
            continue
        m = meta.get(int(r.get("agent_id", -1))) or {}
        text = " ".join(t for t in (a.get("quote"), (a.get("texts") or {}).get("purchase")) if t) or a.get("main_objection")
        intent = ((a.get("ssr") or {}).get("purchase") or {}).get("mean")
        if text:
            material["survey"].append({"segment": m.get("segment") or "unknown", "text": text, "_by": prov(r.get("agent_id")),
                                       "extra": (f"purchase intent {intent:.1f}/5" if intent is not None
                                                 else f"would convert: {a.get('would_convert')}")
                                                + f"; objection: {a.get('objection_type')}"})
    # people are numbered segment by segment and provider by provider, and the panel reads only the first few
    # hundred rows of each kind: deal the rows round-robin across (segment, provider) so every group is in that part
    for k in ("posts", "comments", "feed_comments", "survey"):
        material[k] = _interleave(material[k])
    req = (bundle.get("project") or {}).get("simulation_requirement") or ""
    material["context"] = req[:3000]
    return material


def _interleave(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r.get("segment"), r.pop("_by", "")), []).append(r)
    queues = list(groups.values())
    return [q[i] for i in range(max((len(q) for q in queues), default=0)) for q in queues if i < len(q)]


def panel(c, simulation_id: str, run_dir: str, log, analysts: int = 5, brief: str = "",
          load_bundle: Callable[[str], Dict[str, Any]] = None) -> Dict[str, Any]:
    bundle = load_bundle(run_dir)
    material = build_material(bundle)
    counts = {k: len(v) for k, v in material.items() if isinstance(v, list)}
    if not sum(counts.values()):
        raise ValueError("nothing to analyse yet: run rounds, a survey or a feed test first")
    log(f"panel: {analysts} independent analysts reading {counts}")
    started = c.data("POST", "/api/simulation/analyst-panel",
                     json={"simulation_id": simulation_id, "material": material, "analysts": analysts, "brief": brief},
                     timeout=120)
    wait_task(c, started["task_id"], "panel", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/analyst-panel")
    with open(os.path.join(run_dir, "analyst_panel.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return {"analyst_panel": os.path.join(os.path.abspath(run_dir), "analyst_panel.json"),
            "consensus": (result.get("consensus") or {}).get("consensus"),
            "best_audience": ((result.get("consensus") or {}).get("best_audience") or {}).get("winner")}


# --------------------------------------------------------------------------
# report (plain-language, marketing-aware)
# --------------------------------------------------------------------------

def compact_material(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """Stdlib mirror of market_report.compact_material's inputs: the CLI sends the bundle's relevant parts and
    lets the backend compact them, so the two never drift."""
    keep = {}
    for k in ("summary", "project", "config", "feed_test", "survey", "analyst_panel", "feed_story", "research",
              "email_test", "calibration", "pitch", "abtest"):
        v = bundle.get(k)
        if v:
            keep[k] = v
    # the report reads the pitch's totals and objections, not its per-person rows (megabytes for a large market)
    if isinstance(keep.get("pitch"), dict):
        keep["pitch"] = {k: v for k, v in keep["pitch"].items() if k not in ("people", "memory", "best_replies",
                                                                            "worst_replies")}
    # large markets: the per-person rows are tens of MB and the fact sheet uses only these fields of them
    cfg = keep.get("config")
    if isinstance(cfg, dict) and isinstance(cfg.get("persona_index"), list):
        fields = ("agent_id", "kind", "segment", "country", "name", "age", "city", "occupation", "interview_summary",
                  "model_provider")
        keep["config"] = {**{k: v for k, v in cfg.items() if k != "persona_index"},
                          "persona_index": [{f: r.get(f) for f in fields if r.get(f) is not None}
                                            for r in cfg["persona_index"] if isinstance(r, dict)]}
    # simulated feelings: send the population summary, not every person's memory (the backend reads only this)
    bs = bundle.get("behavior_state")
    if isinstance(bs, dict) and bs.get("scopes"):
        try:
            summ = load_service("emotion").summarize(bs)
            if summ.get("feelings"):
                keep["emotion_summary"] = summ
        except Exception:  # noqa: BLE001 - feelings are optional in the report
            pass
    if "summary" not in keep:
        try:
            with open(os.path.join(bundle.get("_run_dir", ""), "summary.json"), encoding="utf-8") as f:
                keep["summary"] = json.load(f)
        except (OSError, ValueError):
            pass
    return keep


def report(c, simulation_id: str, run_dir: str, log, load_bundle: Callable[[str], Dict[str, Any]] = None,
           brand: str = "") -> Dict[str, Any]:
    bundle = load_bundle(run_dir)
    bundle["_run_dir"] = run_dir
    material = compact_material(bundle)
    if "summary" not in material:
        raise ValueError("no summary.json yet: export the run first (or run a survey / feed test)")
    log("report: writing the plain-language report (one Claude call)")
    started = c.data("POST", "/api/simulation/market-report",
                     json={"simulation_id": simulation_id, "material": material, "brand": brand}, timeout=120)
    wait_task(c, started["task_id"], "report", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/market-report")
    with open(os.path.join(run_dir, "market_report.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(run_dir, "market_report.md"), "w", encoding="utf-8") as f:
        f.write(result.get("markdown") or "")
    return {"market_report": os.path.join(os.path.abspath(run_dir), "market_report.md"),
            "method": result.get("method"), "decision": ((result.get("sections") or {}).get("executive_summary") or {}).get("decision"),
            "action_plan": result.get("action_plan")}


# --------------------------------------------------------------------------
# ads-import
# --------------------------------------------------------------------------

COLUMNS = {  # canonical -> header spellings in Meta Ads Manager / Google Ads exports (lowercased)
    "ad": ["ad name", "ad", "ad_name", "name", "headline"],
    "ad_set": ["ad set name", "ad group", "ad group name", "adset_name", "ad set"],
    "campaign": ["campaign name", "campaign", "campaign_name"],
    "platform": ["platform", "publisher platform", "network", "network (with search partners)"],
    "country": ["country", "region", "location"],
    "age": ["age"], "gender": ["gender"],
    "spend": ["amount spent", "amount spent (usd)", "cost", "spend", "amount_spent"],
    "impressions": ["impressions", "impr.", "impr"],
    "reach": ["reach"],
    "clicks": ["link clicks", "clicks", "link_click", "clicks (all)"],
    "lpv": ["landing page views", "website landing page views", "landing_page_view", "omni_landing_page_view"],
    "conversions": ["results", "conversions", "registrations completed", "omni_complete_registration",
                    "purchases", "leads", "all conv."],
}


def _num(v: Any) -> float:
    if v is None:
        return 0.0
    if isinstance(v, dict):
        v = v.get("value")
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d.\-]", "", str(v).replace(",", ""))
    try:
        return float(s) if s not in ("", "-", ".") else 0.0
    except ValueError:
        return 0.0


def _canon(row: Dict[str, Any]) -> Dict[str, Any]:
    low = {str(k).strip().lower(): v for k, v in row.items()}
    out = {}
    for key, names in COLUMNS.items():
        for n in names:
            if n in low and low[n] not in (None, ""):
                out[key] = low[n]
                break
        if key not in out:
            for k, v in low.items():
                if k.startswith(names[0]) and v not in (None, ""):
                    out[key] = v
                    break
    for k in ("spend", "impressions", "reach", "clicks", "lpv", "conversions"):
        out[k] = _num(out.get(k))
    for k in ("ad", "ad_set", "campaign", "platform", "country", "age", "gender"):
        if k in out:
            out[k] = str(out[k]).strip()
    return out


def read_rows(path: str) -> List[Dict[str, Any]]:
    """Raw rows of a CSV / TSV / JSON export (a list, or {ad_entities|data|rows|ads: [...]})."""
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    if path.lower().endswith(".json") or text.lstrip().startswith(("[", "{")):
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("ad_entities") or data.get("data") or data.get("rows") or data.get("ads") or []
            if isinstance(data, str):
                data = json.loads(data)
        rows = data
    else:
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    return [r for r in rows if isinstance(r, dict)]


def read_ads(path: str) -> List[Dict[str, Any]]:
    out = [_canon(r) for r in read_rows(path)]
    return [r for r in out if r["impressions"] or r["spend"] or r["clicks"]]


def _agg(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    s = {k: sum(r[k] for r in rows) for k in ("spend", "impressions", "clicks", "lpv", "conversions")}
    s["ctr"] = round(100 * s["clicks"] / s["impressions"], 2) if s["impressions"] else None
    s["cpm"] = round(1000 * s["spend"] / s["impressions"], 2) if s["impressions"] else None
    s["cpc"] = round(s["spend"] / s["clicks"], 3) if s["clicks"] else None
    s["lpv_rate"] = round(100 * s["lpv"] / s["clicks"], 1) if s["clicks"] and s["lpv"] else None
    s["conv_rate"] = round(100 * s["conversions"] / s["clicks"], 2) if s["clicks"] else None
    s["cpa"] = round(s["spend"] / s["conversions"], 2) if s["conversions"] else None
    return s


def summarize_ads(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    by: Dict[str, Dict[str, List[Dict[str, Any]]]] = {k: defaultdict(list) for k in ("ad", "ad_set", "campaign", "country", "platform")}
    for r in rows:
        for k in by:
            if r.get(k):
                by[k][r[k]].append(r)
    tables = {k: sorted([{"key": name, **_agg(rs)} for name, rs in groups.items()],
                        key=lambda x: (-(x["conversions"] or 0), x["cpa"] or 1e9))
              for k, groups in by.items() if groups}
    total = _agg(rows)
    bench = {"default": {"cpm": total["cpm"], "ctr": total["ctr"], "lpv_rate": total["lpv_rate"],
                         "conv_rate": total["conv_rate"]}}
    for p in tables.get("platform", []):
        bench[p["key"].lower()] = {"cpm": p["cpm"], "ctr": p["ctr"], "lpv_rate": p["lpv_rate"], "conv_rate": p["conv_rate"]}
    return {"total": total, "tables": tables, "benchmarks": bench, "rows": len(rows)}


def ads_markdown(summary: Dict[str, Any], title: str = "Past ad results") -> str:
    t = summary["total"]

    def f(v, suffix=""):
        return "–" if v is None else f"{v:,.2f}{suffix}" if isinstance(v, float) else f"{v}{suffix}"

    lines = [f"# {title}", "", "Real results imported from an ads export. Use them as ground truth for how each "
             "audience behaved, and as benchmarks for projections.", "",
             "| Spend | Impressions | Link clicks | CTR | CPM | Landing page views | Conversions | Cost per conversion |",
             "|---|---|---|---|---|---|---|---|",
             f"| {f(t['spend'])} | {int(t['impressions']):,} | {int(t['clicks']):,} | {f(t['ctr'], '%')} | {f(t['cpm'])} | "
             f"{int(t['lpv']):,} | {int(t['conversions'])} | {f(t['cpa'])} |", ""]
    if t.get("lpv_rate") is not None:
        lines += [f"Only {t['lpv_rate']:.0f}% of link clicks became a landing page view.", ""]
    labels = {"ad_set": "By ad set / audience", "ad": "By ad", "country": "By country", "platform": "By platform",
              "campaign": "By campaign"}
    for key in ("ad_set", "ad", "country", "platform", "campaign"):
        rows = summary["tables"].get(key) or []
        if len(rows) < 2 and key != "ad_set":
            continue
        lines += [f"## {labels[key]}", "", "| Name | Spend | Clicks | CTR | Conversions | Cost per conversion | Conv. per click |",
                  "|---|---|---|---|---|---|---|"]
        for r in rows[:25]:
            lines.append(f"| {r['key']} | {f(r['spend'])} | {int(r['clicks']):,} | {f(r['ctr'], '%')} | {int(r['conversions'])} | "
                         f"{f(r['cpa'])} | {f(r['conv_rate'], '%')} |")
        lines.append("")
    rows = [r for r in summary["tables"].get("ad_set") or summary["tables"].get("ad") or [] if r["clicks"] >= 20]
    if rows:
        best = min((r for r in rows if r["cpa"]), key=lambda r: r["cpa"], default=None)
        worst = max(rows, key=lambda r: (r["spend"] if not r["conversions"] else 0))
        lines += ["## What the data says", ""]
        if best:
            lines.append(f"- Cheapest conversions: **{best['key']}** at {f(best['cpa'])} each ({int(best['conversions'])} conversions).")
        if worst and not worst["conversions"]:
            lines.append(f"- Spent {f(worst['spend'])} on **{worst['key']}** with no conversions.")
        lines.append(f"- Total: {int(t['conversions'])} conversions from {int(t['clicks']):,} clicks. Small samples: treat as directions to test.")
    return "\n".join(lines) + "\n"


def ads_import(path: str, out_md: str, out_json: Optional[str] = None, title: str = "Past ad results") -> Dict[str, Any]:
    rows = read_ads(path)
    if not rows:
        raise ValueError(f"no ad rows with impressions, spend or clicks found in {path}")
    summary = summarize_ads(rows)
    os.makedirs(os.path.dirname(os.path.abspath(out_md)), exist_ok=True)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(ads_markdown(summary, title))
    out_json = out_json or os.path.splitext(out_md)[0] + ".json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    res = {"seed": os.path.abspath(out_md), "json": os.path.abspath(out_json), "rows": summary["rows"],
           "benchmarks": summary["benchmarks"]}
    try:                                       # per-creative hook, hold, CTR, CPA and fatigue when the export allows
        import creative_metrics as cmx
        cm_out = cmx.analyze([path])
        # named after the seed, so two imports in one folder keep their own metrics and neither overwrites the seed
        cm_json = os.path.splitext(os.path.abspath(out_md))[0] + ".creative_metrics.json"
        cm_md = os.path.splitext(cm_json)[0] + ".md"
        taken = {os.path.realpath(p) for p in (out_md, out_json, path)}
        if os.path.realpath(cm_json) in taken or os.path.realpath(cm_md) in taken:
            raise ValueError(f"the creative metrics would overwrite {out_md} or {out_json}")
        res["creative_metrics"] = cmx.write(cm_out, cm_json)["json"]
        res["fatigued"] = cm_out["fatigued"]
    except ValueError as e:                    # not a per-creative export (no ad names), or dates to clarify
        res["creative_metrics_note"] = str(e)
    except Exception as e:  # noqa: BLE001 - the import itself must not fail on the optional extra
        res["creative_metrics_error"] = str(e)
    return res


# --------------------------------------------------------------------------
# backtest
# --------------------------------------------------------------------------

def _ranks(xs: List[float]) -> List[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(a: List[float], b: List[float]) -> Optional[float]:
    if len(a) < 3:
        return None
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return round(num / den, 2) if den else None


def kendall(a: List[float], b: List[float]) -> Optional[float]:
    n = len(a)
    if n < 3:
        return None
    conc = disc = 0
    for i in range(n):
        for j in range(i + 1, n):
            s = (a[i] - a[j]) * (b[i] - b[j])
            conc += s > 0
            disc += s < 0
    return round((conc - disc) / (n * (n - 1) / 2), 2)


def backtest(feed: Dict[str, Any], actual: Dict[str, Any], mapping: Dict[str, str]) -> Dict[str, Any]:
    """Compare simulated CTR per creative with the real CTR of the ad each creative mirrors."""
    per = (feed.get("summary") or {}).get("per_creative") or {}
    real_rows = {r["key"]: r for r in (actual.get("tables") or {}).get("ad", []) + (actual.get("tables") or {}).get("ad_set", [])}
    pairs = []
    for cr in feed.get("creatives") or []:
        real_name = mapping.get(cr["id"]) or cr.get("real_ad")
        if not real_name or real_name not in real_rows or cr["id"] not in per:
            continue
        r = real_rows[real_name]
        pairs.append({"creative": cr["id"], "real_ad": real_name, "sim_ctr": per[cr["id"]]["ctr"] or 0,
                      "real_ctr": r["ctr"] or 0, "sim_conv": ((per[cr["id"]].get("landing") or {}).get("conversion_rate")),
                      "real_conv_rate": r.get("conv_rate"), "real_clicks": int(r["clicks"]), "real_conversions": int(r["conversions"]),
                      "sources": r.get("sources") or [], "markets": r.get("markets") or [], "dates": r.get("dates") or [],
                      "quality": actual.get("quality") or "legacy_import_unverified"})
    if len(pairs) < 2:
        return {"pairs": pairs, "note": "need at least 2 creatives mapped to real ads (creative 'real_ad' field or --map id=Ad name)"}
    sim, real = [p["sim_ctr"] for p in pairs], [p["real_ctr"] for p in pairs]
    top_sim = max(pairs, key=lambda p: p["sim_ctr"])["creative"]
    top_real = max(pairs, key=lambda p: p["real_ctr"])["creative"]
    calib = round(sum(real) / sum(sim), 3) if sum(sim) else None
    small = [p["real_ad"] for p in pairs if p["real_clicks"] < 100]
    return {"pairs": pairs, "n": len(pairs), "spearman": spearman(sim, real), "kendall_tau": kendall(sim, real),
            "top1_match": top_sim == top_real, "top_sim": top_sim, "top_real": top_real, "ctr_calibration": calib,
            "warnings": ([f"real ads with under 100 clicks are noisy: {', '.join(small)}"] if small else [])
            + (["fewer than 5 pairs: rank agreement is only indicative"] if len(pairs) < 5 else [])}


# --------------------------------------------------------------------------
# pitch (sales rehearsal) and ideas (next tests from real ads + runs)
# --------------------------------------------------------------------------

def pitch(c, simulation_id: str, run_dir: str, log, script: str, rebuttals: Any = None, product: str = "",
          channel: str = "message", segment: Optional[str] = None, agents: Optional[List[int]] = None,
          batch: int = 120) -> Dict[str, Any]:
    """Pitch every simulated buyer (needs a live simulation environment), then answer their objections."""
    if not str(script or "").strip():
        raise ValueError("pitch: the script is empty")
    body = {"simulation_id": simulation_id, "script": script, "rebuttals": rebuttals, "product": product,
            "channel": channel, "batch": batch}
    if segment:
        body["segment"] = segment
    if agents:
        body["agents"] = agents
    started = c.data("POST", "/api/simulation/pitch", json={**body, **_scope(c)}, timeout=120)
    log(f"pitch: {started.get('people')} people, rebuttals for {started.get('rebuttals') or 'nothing'}")
    wait_task(c, started["task_id"], "pitch", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/pitch")
    with open(os.path.join(run_dir, "pitch.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return {"pitch": os.path.join(os.path.abspath(run_dir), "pitch.json"), "answered": result.get("answered"),
            "pitch_score": result.get("pitch_score"), "verdict_after": result.get("verdict_after"),
            "fixes": result.get("fixes"), "hot_leads": len(result.get("hot_leads") or [])}


def ideas(c, run_dir: Optional[str], log, ads_path: Optional[str] = None, ads_rows: Optional[List[Dict[str, Any]]] = None,
          brand: str = "", brief: str = "", n: int = 8, out: Optional[str] = None,
          profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Next tests from real ad results (export file or rows from a connected ads tool) and a run's summary."""
    rows = list(ads_rows or [])
    if ads_path:
        rows += read_ads(ads_path)
    run_summary: Dict[str, Any] = {}
    if run_dir:
        try:
            with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as f:
                run_summary = json.load(f)
        except (OSError, ValueError):
            log(f"ideas: no summary.json in {run_dir}; using the ads only")
        try:
            with open(os.path.join(run_dir, "feed_test.json"), encoding="utf-8") as f:
                ft = json.load(f)
            try:
                with open(os.path.join(run_dir, "research.json"), encoding="utf-8") as f:
                    run_summary["research"] = {"summary": (json.load(f).get("summary") or {})}
            except (OSError, ValueError):
                pass
            run_summary["feed_test"] = {"per_creative": {k: {kk: v.get(kk) for kk in ("expected_ctr", "hide_rate", "projection")}
                                                         for k, v in ((ft.get("summary") or {}).get("per_creative") or {}).items()}}
        except (OSError, ValueError):
            pass
    if not rows and not run_summary:
        raise ValueError("ideas: give --ads (export file), --rows (JSON) or --run-dir with a summary.json")
    log(f"ideas: {len(rows)} ad rows, run summary {'yes' if run_summary else 'no'}")
    data = c.data("POST", "/api/simulation/ideas",
                  json={"brand": brand or (profile or {}).get("name") or "", "brief": brief, "ads": rows[:2000],
                        "run_summary": run_summary, "n": n, "profile": profile}, timeout=300)
    out_json = out or os.path.join(run_dir or ".", "ideas.json")
    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    out_md = os.path.splitext(out_json)[0] + ".md"
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(data.get("markdown") or "")
    return {"ideas": os.path.abspath(out_json), "markdown": os.path.abspath(out_md), "method": data.get("method"),
            "count": len(data.get("ideas") or []),
            "titles": [f"{i.get('title')} ({i.get('type')}, {i.get('priority')})" for i in data.get("ideas") or []]}


# --------------------------------------------------------------------------
# ad patterns
# --------------------------------------------------------------------------

def load_service(name: str):
    """backend/app/services/<name>.py by path, for the stdlib-only services (jev, ad_patterns), so a command works
    without the backend's packages."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"mm_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def ad_patterns(c, log, ads_path: Optional[str] = None, ads_rows: Optional[List[Dict[str, Any]]] = None,
                run_dir: Optional[str] = None, out: Optional[str] = None, engine: str = "auto", brand: str = "",
                max_ads: int = 300, now: Optional[str] = None, vision: bool = False) -> Dict[str, Any]:
    """Label a library of real ads on seven creative dimensions and find the patterns (ad_patterns.json/.md/.csv).
    engine 'supplied' uses labels already in the rows and runs offline; the others call the backend.
    vision: rows with an image / video (local path, data URI or https URL) are described first and the
    description becomes their visual_notes, so the labels read the picture, not only the copy."""
    rows = list(ads_rows or [])
    if ads_path:
        rows += read_rows(ads_path)
    if not rows:
        raise ValueError("ad-patterns: give --ads (CSV/JSON of ads) or --rows (JSON list)")
    if vision:
        if c is None:
            raise ValueError("ad-patterns --vision needs the backend (start_server.sh)")
        base_dir = os.path.dirname(os.path.abspath(ads_path)) if ads_path else os.getcwd()
        _describe_ad_rows(c, log, rows[:max_ads], base_dir)
    feed = None
    if run_dir:
        try:
            with open(os.path.join(run_dir, "feed_test.json"), encoding="utf-8") as f:
                ft = json.load(f)
            feed = {"creatives": [{k: cr.get(k) for k in ("id", "page", "text", "headline", "cta", "media", "platform")}
                                  for cr in ft.get("creatives") or [] if isinstance(cr, dict)],
                    "summary": {"per_creative": (ft.get("summary") or {}).get("per_creative") or {}}}
        except (OSError, ValueError):
            log(f"ad-patterns: no feed_test.json in {run_dir}; real ads only")
    log(f"ad-patterns: {len(rows)} rows, engine {engine}" + (f", {len(feed['creatives'])} simulated creatives" if feed else ""))
    if engine == "supplied":
        ap = load_service("ad_patterns")
        ads = ap.normalize_ads(rows, now=now, limit=max_ads)
        if not ads:
            raise ValueError("ad-patterns: no ads with text, headline or visual_notes")
        sims = ap.creatives_from_feed_test(feed or {})
        if sims:                                     # feed-test creatives carry no labels; skip them offline
            log(f"ad-patterns: skipping {len(sims)} simulated creatives: --engine supplied cannot label them "
                "(use --engine llm or jev with the backend running)")
        unlabelled = sum(1 for a in ads if a["status"] == "pending")
        if unlabelled:
            log(f"ad-patterns: {unlabelled} rows have no labels and are left out (--engine supplied)")
        data = ap.analyse(ads, "supplied", {"brand": brand})
        csv_text = ap.to_csv(data)
    else:
        if c is None:
            raise ValueError("ad-patterns: labelling needs the backend (start_server.sh), or use --engine supplied "
                             "with rows that already carry labels")
        data = c.data("POST", "/api/simulation/ad-patterns",
                      json={"ads": rows[:max_ads], "feed_test": feed, "engine": engine, "brand": brand, "now": now,
                            "max_ads": max_ads}, timeout=1800)
        csv_text = load_service("ad_patterns").to_csv(data)
    out_json = out or os.path.join(run_dir or ".", "ad_patterns.json")
    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    base = os.path.splitext(out_json)[0]
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(data.get("markdown") or "")
    with open(base + ".csv", "w", encoding="utf-8", newline="") as f:
        f.write(csv_text)
    counts = data.get("counts") or {}
    log(f"ad-patterns: {counts.get('labelled')} of {counts.get('ads')} ads labelled, {counts.get('failed')} failed")
    return {"ad_patterns": os.path.abspath(out_json), "markdown": os.path.abspath(base + ".md"),
            "csv": os.path.abspath(base + ".csv"), "engine": data.get("engine"), "counts": counts,
            "findings": [f"{f.get('heading')} [{f.get('kind')}]" for f in data.get("findings") or []],
            "usage": data.get("usage")}


# --------------------------------------------------------------------------
# customer intake
# --------------------------------------------------------------------------

def intake(c, log, files: Optional[List[str]] = None, rows: Optional[List[Dict[str, Any]]] = None,
           out: Optional[str] = None, base: Optional[str] = None, engine: str = "llm", context: str = "",
           id_field: str = "", segment_field: str = "", text_field: str = "", segment: str = "",
           max_people: int = 200, replace: bool = False) -> Dict[str, Any]:
    """Customer material (transcripts, reviews, NPS/survey verbatims, CRM notes) -> grounded personas in a persona
    spec (real_profiles), plus intake.json / intake.md next to it. 'supplied' runs offline without a model."""
    svc = load_service("intake")
    raw = list(rows or [])
    if files:
        raw += svc.read_sources(files)
    if not raw:
        raise ValueError("intake: give --files (CSV/JSON exports, txt/md/vtt transcripts) or --rows")
    log(f"intake: {len(raw)} rows from {len(files or [])} files, engine {engine}")
    kw = {"id_field": id_field, "segment_field": segment_field, "text_field": text_field, "segment": segment,
          "max_people": max_people}
    if engine == "supplied":
        data = svc.run(raw, engine="supplied", **kw)
    else:
        if c is None:
            raise ValueError("intake: engine llm needs the backend (start_server.sh), or use --engine supplied")
        people, local = svc.prepare(raw, **kw)     # scrub here, so contact details never leave this process
        scrubbed_rows = [{"id": f"p{p['n']}", "text": p["material"], "_source": ", ".join(p["sources"]), **p["meta"]}
                         for p in people]
        data = c.data("POST", "/api/simulation/intake",
                      json={"rows": scrubbed_rows, "engine": "llm", "context": context, "id_field": "id",
                            "max_people": max_people}, timeout=1800)
        data.setdefault("counts", {}).update({k: local[k] for k in ("rows", "rows_with_text", "scrubbed")})
    out_spec = out or "personas.json"
    spec: Dict[str, Any] = {}
    for path in (base, out_spec):
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                spec = json.load(f)
            break
    spec = svc.merge_into_spec(data.get("records") or [], spec, replace=replace)
    os.makedirs(os.path.dirname(os.path.abspath(out_spec)), exist_ok=True)
    with open(out_spec, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    report = os.path.join(os.path.dirname(os.path.abspath(out_spec)), "intake.json")
    with open(report, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    with open(os.path.splitext(report)[0] + ".md", "w", encoding="utf-8") as f:
        f.write(svc.render_markdown(data))
    counts = data.get("counts") or {}
    log(f"intake: {counts.get('records')} grounded records from {counts.get('people')} people; "
        f"{counts.get('excerpts_dropped', 0)} quotes dropped (not in the source); personas -> {out_spec}")
    return {"personas": os.path.abspath(out_spec), "intake": report, "markdown": os.path.splitext(report)[0] + ".md",
            "engine": data.get("engine"), "counts": counts, "usage": data.get("usage"),
            "real_profiles": len(spec.get("real_profiles") or []), "note": data.get("note")}



def intake_twins(c, log, files: Optional[List[str]] = None, rows: Optional[List[Dict[str, Any]]] = None,
                 out: Optional[str] = None, base: Optional[str] = None, holdout_questions: Optional[List[str]] = None,
                 holdout: Optional[float] = None, seed: int = 7, id_field: str = "", segment_field: str = "",
                 max_people: int = 200, simulation_id: str = "", plain_people: int = 0, segment: str = "",
                 replace: bool = False) -> Dict[str, Any]:
    """Twin mode of intake: one simulated twin per real respondent row, grounded only in that row's kept answers,
    asked the held-out questions; per-person and overall accuracy -> twins.json, twins.md and twins_split.json next
    to the persona spec, and the twins added to it as real_profiles. The held-out answers never leave this process."""
    tw = load_service("twins")
    svc = load_service("intake")
    raw = list(rows or [])
    if files:
        raw += svc.read_sources(files)
    raw = [r for r in raw if isinstance(r, dict) and not r.get("_transcript")]
    if not raw:
        raise ValueError("intake --twins: give --files (a survey or CRM export, one row per person) or --rows")
    if c is None:
        raise ValueError("intake --twins needs the backend (start_server.sh): the twins answer through the model")
    cols = tw.question_columns(raw, id_field, segment_field)
    types = {col: tw.infer_type(col, [r.get(col) for r in raw]) for col in cols}
    held, kept = tw.choose_split(cols, types, holdout_questions, holdout, seed)
    twins, counts = tw.build_twins(raw, held, kept, id_field, segment_field, max_people)
    if not twins:
        raise ValueError("intake --twins: no row has both a kept and a held-out answer")
    questions = tw.questions_for(held, types)
    log(f"intake --twins: {len(twins)} twins from {len(raw)} rows; holding out {', '.join(map(str, held))} "
        f"({len(kept)} questions kept to ground them)")
    body = {"mode": "twins", "twins": [{"id": t["id"], "profile": tw.profile_text(t)} for t in twins],
            "questions": [{k: q[k] for k in ("id", "text", "type", "options", "min", "max") if k in q} for q in questions]}
    if simulation_id and plain_people:
        body.update(simulation_id=simulation_id, plain_people=plain_people, segment=segment)
    data = c.data("POST", "/api/simulation/intake", json=body, timeout=3600)
    answers = data.get("answers") or {}
    res = tw.score(twins, answers, questions, seed)
    plain = tw.compare_plain(twins, data.get("plain") or [], questions, res) if data.get("plain") else None
    out_spec = out or "personas.json"
    folder = os.path.dirname(os.path.abspath(out_spec))
    os.makedirs(folder, exist_ok=True)
    split = tw.split_record(held, kept, types, twins, seed, holdout_questions, holdout)
    split_path = os.path.join(folder, "twins_split.json")
    with open(split_path, "w", encoding="utf-8") as f:
        json.dump(split, f, ensure_ascii=False, indent=2)
    result = {"version": tw.VERSION, "label": tw.LABEL, "simulated": True, "counts": counts, "split": split,
              "split_file": split_path, "questions": questions, **res, "plain": plain,
              "usage": data.get("usage"), "model": data.get("model")}
    path = os.path.join(folder, "twins.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(folder, "twins.md"), "w", encoding="utf-8") as f:
        f.write(tw.render_markdown(result))
    spec: Dict[str, Any] = {}
    for p in (base, out_spec):
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                spec = json.load(f)
            break
    if replace:
        spec["real_profiles"] = [r for r in spec.get("real_profiles") or [] if not (isinstance(r, dict) and r.get("twin"))]
    spec = svc.merge_into_spec([tw.twin_record(t, held) for t in twins], spec)
    with open(out_spec, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    agg = res["aggregate"]
    log("intake --twins: choices " + (f"{100 * agg['choice']['accuracy']:.0f}% exact" if agg["choice"]["accuracy"] is not None else "n/a")
        + ", scales off by " + (f"{agg['scale']['mae']:.2f}" if agg["scale"]["mae"] is not None else "n/a")
        + f"; {len(res['misses'])} misses -> {path}")
    return {"twins": path, "markdown": os.path.join(folder, "twins.md"), "split": split_path,
            "personas": os.path.abspath(out_spec), "aggregate": agg, "baselines": res["baselines"],
            "plain": {k: plain[k] for k in ("people", "choice_accuracy", "scale_mae", "reading")} if plain else None,
            "misses": len(res["misses"]), "usage": data.get("usage"), "label": tw.LABEL}


# --------------------------------------------------------------------------
# audience from web analytics (GA4, PostHog)
# --------------------------------------------------------------------------

def analytics_audience(log, files: Optional[List[str]] = None, rows: Optional[List[Dict[str, Any]]] = None,
                       out: Optional[str] = None, base: Optional[str] = None, field_map: Optional[Dict[str, str]] = None,
                       people: int = 24, segment_by: str = "country", min_share: float = 0.05, max_segments: int = 6,
                       role: str = "", period: str = "", replace: bool = False,
                       population_only: bool = False) -> Dict[str, Any]:
    """GA4 / PostHog aggregates -> persona segments sized by share of users, and per-country age / gender shares
    for raking, merged into a persona spec, plus analytics_audience.json / .md next to it. No model, offline."""
    svc = load_service("analytics_audience")
    raw: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    if files:
        got, meta = svc.read_sources(files)
        raw += got
    if rows:
        got, m = svc.rows_from_json(rows, "rows")
        raw += got
        for k, v in m.items():
            meta.setdefault(k, v)
    if not raw:
        raise ValueError("analytics-audience: give --files (GA4 or PostHog CSV/JSON exports) or --rows")
    data = svc.run(raw, meta, field_map, people, segment_by, min_share, max_segments, role, period)
    out_spec = out or "personas.json"
    spec: Dict[str, Any] = {}
    for path in (base, out_spec):
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                spec = json.load(f)
            break
    spec = svc.merge_into_spec(data, spec, replace=replace, population_only=population_only)
    os.makedirs(os.path.dirname(os.path.abspath(out_spec)), exist_ok=True)
    with open(out_spec, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    report = os.path.join(os.path.dirname(os.path.abspath(out_spec)), "analytics_audience.json")
    with open(report, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    with open(os.path.splitext(report)[0] + ".md", "w", encoding="utf-8") as f:
        f.write(svc.render_markdown(data))
    a = data["analysis"]
    log(f"analytics-audience: {a['source_name']}, {a['rows']} rows in {a['tables']} tables -> "
        f"{len(data['segments'])} segments, population for {len(data['population'])} countries; personas -> {out_spec}")
    return {"personas": os.path.abspath(out_spec), "report": report, "markdown": os.path.splitext(report)[0] + ".md",
            "source": a["source_name"], "period": a.get("period"), "users": a.get("users"), "weight": a.get("weight"),
            "segments": [{k: s.get(k) for k in ("label", "count", "country", "age_min", "age_max", "gender_mix")}
                         for s in data["segments"]] if not population_only else [],
            "population": sorted(data["population"]), "left_out_share": data.get("left_out_share"),
            "caveats": data.get("caveats")}

# --------------------------------------------------------------------------
# emailtest
# --------------------------------------------------------------------------

def choice_test(c, simulation_id: str, kind: str, spec: Dict[str, Any], out_dir: str, log, limit: Optional[int] = None,
                segment: str = "") -> Dict[str, Any]:
    """MaxDiff, choice-based conjoint or Gabor-Granger on the simulated people -> choice_<kind>.json."""
    body = {"simulation_id": simulation_id, "kind": kind, "spec": spec, "segment": segment,
            **({"max_personas": limit} if limit else {})}
    started = c.data("POST", "/api/simulation/choice-test", json=body, timeout=120)
    log(f"choice-test: {kind} with {started.get('people')} people (one call each)")
    wait_task(c, started["task_id"], "choice-test", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/choice-test")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"choice_{kind}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    if kind == "conjoint":                  # a calibration of the conjoint this one replaces no longer applies
        for old in ("calibration_conjoint.json", "calibration_conjoint.md"):
            try:
                os.remove(os.path.join(out_dir, old))
            except FileNotFoundError:
                pass
    top = ([r["item"] for r in result.get("ranking") or []][:3] if kind == "maxdiff" else
           list((result.get("fit") or {}).get("importance") or {})[:3] if kind == "conjoint" else
           result.get("revenue_max_price"))
    log(f"choice-test: {result.get('answered')}/{result.get('people')} answered; top: {top}")
    return {"choice_test": os.path.abspath(path), "kind": kind, "answered": result.get("answered"), "top": top,
            "usage": result.get("usage")}


def page_test(c, simulation_id: str, kind: str, spec: Dict[str, Any], out_dir: str, log, limit: Optional[int] = None,
              segment: str = "", base_dir: str = ".") -> Dict[str, Any]:
    """Five-second, first-click or preference test of page screenshots on the simulated people -> page_<kind>.json,
    plus page_<kind>_plan.csv (the same test block by block for Lyssna or Maze) and page_<kind>_answers.csv (the
    simulated answers, one row per person)."""
    svc = load_service("page_tests")
    spec = dict(spec)
    pages = []
    for i, p in enumerate(spec.get("pages") or spec.get("variants") or []):
        p = dict(p) if isinstance(p, dict) else {"image": str(p)}
        img = p.get("image")
        if isinstance(img, str) and img and not img.startswith(("data:image/", "https://")):
            uri = _image_data_uri(img, base_dir)
            if not uri:
                raise ValueError(f"page {p.get('id') or i + 1}: screenshot not found, not an image or over 4 MB: {img}")
            p["source"] = os.path.basename(img)
            p["image"] = uri
        pages.append(p)
    spec["pages"] = pages
    spec.pop("variants", None)
    svc.normalize(kind, spec)                       # fail here, before the backend is asked
    body = {"simulation_id": simulation_id, "kind": kind, "spec": spec, "segment": segment,
            **({"max_personas": limit} if limit else {})}
    started = c.data("POST", "/api/simulation/page-test", json=body, timeout=300)
    log(f"page-test: {kind} with {started.get('people')} simulated people (one vision call each)")
    wait_task(c, started["task_id"], "page-test", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/page-test")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, svc.FILE[kind])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    stem = os.path.splitext(path)[0]
    with open(stem + "_plan.csv", "w", encoding="utf-8", newline="") as f:
        f.write(svc.panel_plan_csv(kind, svc.normalize(kind, spec)))
    with open(stem + "_answers.csv", "w", encoding="utf-8", newline="") as f:
        f.write(svc.answers_csv(result))
    log(f"page-test: {result.get('answered')}/{result.get('people')} answered (simulated) -> {path}")
    return {"page_test": os.path.abspath(path), "kind": kind, "answered": result.get("answered"),
            "panel_plan_csv": os.path.abspath(stem + "_plan.csv"), "answers_csv": os.path.abspath(stem + "_answers.csv"),
            "usage": result.get("usage"), "label": result.get("label")}


def focus_group(c, simulation_id: str, guide: List[str], out_dir: str, log, people: int = 6, segment: str = "",
                offer: str = "", goal: str = "", rounds: int = 1, agent_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """A moderated focus group of saved personas: private verdict, discussion, private verdict, themes."""
    body = {"simulation_id": simulation_id, "guide": guide, "people": people, "segment": segment, "offer": offer,
            "goal": goal, "rounds": rounds, **({"agent_ids": agent_ids} if agent_ids else {})}
    started = c.data("POST", "/api/simulation/focus-group", json={**body, **_scope(c)}, timeout=120)
    log(f"focus-group: {started.get('people')} people, {started.get('questions')} questions "
        f"(about {started.get('people', 0) * (started.get('questions', 0) * max(1, rounds) + 2) + 1} calls)")
    wait_task(c, started["task_id"], "focus-group", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/focus-group")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "focus_group.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    sh = result.get("shift") or {}
    log(f"focus-group: private verdict mean {sh.get('mean_pre')} -> {sh.get('mean_post')} "
        f"({sh.get('changed')} of {sh.get('n')} changed{'; opinions converged' if sh.get('conformity_flag') else ''})")
    return {"focus_group": os.path.abspath(path), "shift": sh, "themes": [t.get("title") for t in result.get("themes") or []],
            "usage": result.get("usage")}


def questionnaire(c, simulation_id: str, questions: Any, out_dir: str, log, people: int = 0, segment: str = "",
                  seed: int = 7, agent_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """Your own questions answered by the saved personas -> questionnaire.json, .csv (one row per person) and .md."""
    body = {"simulation_id": simulation_id, "questions": questions, "people": people, "segment": segment, "seed": seed,
            **({"agent_ids": agent_ids} if agent_ids else {})}
    started = c.data("POST", "/api/simulation/questionnaire", json={**body, **_scope(c)}, timeout=120)
    log(f"questionnaire: {started.get('people')} people, {started.get('questions')} questions "
        f"(about {started.get('people')} calls)")
    wait_task(c, started["task_id"], "questionnaire", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/questionnaire")
    os.makedirs(out_dir, exist_ok=True)
    paths = {k: os.path.join(out_dir, "questionnaire." + k) for k in ("json", "csv", "md")}
    rows = result.pop("csv_rows", None) or []
    markdown = result.pop("markdown", "") or ""
    with open(paths["json"], "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(paths["csv"], "w", encoding="utf-8", newline="") as f:
        if rows:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    with open(paths["md"], "w", encoding="utf-8") as f:
        f.write(markdown)
    flagged = result.get("too_alike") or []
    log(f"questionnaire: {result.get('answered')} of {result.get('people')} answered"
        + (f"; answers barely vary on {', '.join(flagged)}" if flagged else ""))
    return {"questionnaire": os.path.abspath(paths["json"]), "csv": os.path.abspath(paths["csv"]),
            "markdown": os.path.abspath(paths["md"]), "answered": result.get("answered"), "too_alike": flagged,
            "position_check": result.get("position_check"), "usage": result.get("usage")}


def _describe_ad_rows(c, log, rows: List[Dict[str, Any]], base_dir: str, batch: int = 8) -> None:
    """Fill visual_notes from the picture for rows that carry image / image_url / video (in place)."""
    todo = []
    for i, r in enumerate(rows):
        img = r.get("image") or r.get("image_url") or r.get("thumbnail_url")
        if not (img or r.get("video")) or r.get("visual_notes"):
            continue
        todo.append((r, {"id": f"row{i}", "platform": str(r.get("platform") or "facebook").lower(),
                         "text": str(r.get("text") or r.get("body") or r.get("ad_creative_body") or "(image only)")[:2000],
                         "headline": str(r.get("headline") or r.get("title") or "")[:300],
                         **({"image": img} if img else {}), **({"video": r["video"]} if r.get("video") else {})}))
    if not todo:
        log("ad-patterns: --vision found no rows with an image or video")
        return
    for cr in [cr for _, cr in todo]:
        if cr["platform"] not in ("facebook", "instagram", "reddit", "tiktok", "linkedin", "x"):
            cr["platform"] = "facebook"
    load_visuals([cr for _, cr in todo], base_dir, lambda m: log("ad-patterns: " + m))
    described = 0
    for k in range(0, len(todo), batch):
        chunk = [(r, cr) for r, cr in todo[k:k + batch] if cr.get("image") or cr.get("frames")]
        if not chunk:
            continue
        data = c.data("POST", "/api/simulation/creative-check", json={"creatives": [cr for _, cr in chunk]}, timeout=900)
        by_id = {d.get("id"): d.get("visual") for d in data.get("creatives") or []}
        for r, cr in chunk:
            v = by_id.get(cr["id"])
            if isinstance(v, dict) and v.get("description"):
                r["visual_notes"] = (v["description"] + (f' Words on it: "{v["on_image_text"]}".' if v.get("on_image_text") else ""))[:700]
                described += 1
    log(f"ad-patterns: described {described} of {len(todo)} ads with pictures")


def emailtest(c, simulation_id: str, spec_arg: str, run_dir: str, log, seed: int = 5, parallel: int = 8,
              list_size: Optional[int] = None, limit: Optional[int] = None) -> Dict[str, Any]:
    """Subject lines, senders, send times and sequences in the simulated people's inboxes."""
    spec = _load_json_arg(spec_arg)
    body: Dict[str, Any] = {"simulation_id": simulation_id, "emails": spec, "seed": seed, "parallel": parallel}
    if list_size:
        body["list_size"] = list_size
    if limit:
        body["max_personas"] = limit
    started = c.data("POST", "/api/simulation/email-test", json={**body, **_scope(c)}, timeout=120)
    log(f"emailtest: {started.get('emails')} emails to {started.get('people')} inboxes; only opened mail calls Claude")
    wait_task(c, started["task_id"], "emailtest", log)
    result = c.data("GET", f"/api/simulation/{simulation_id}/email-test")
    with open(os.path.join(run_dir, "email_test.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    summ = result.get("summary") or {}
    log_cost(result, log)
    return {"email_test": os.path.join(os.path.abspath(run_dir), "email_test.json"), "ranked": summ.get("ranked"),
            "subject_lines": summ.get("subject_lines"), "lost_to_unsubscribe_or_spam": summ.get("lost_to_unsubscribe_or_spam"),
            "warnings": {k: v.get("warnings") for k, v in (summ.get("per_email") or {}).items() if v.get("warnings")}}
