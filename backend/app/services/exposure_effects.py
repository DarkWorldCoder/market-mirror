"""
exposure_effects.py - per-creative ad wear-out and Weibull dwell times for the feed test (issue #925).

Both are off by default. When on, they are multipliers on probabilities the feed test already has, and they draw
their random numbers from their own seeded streams, so every other draw of a run stays where it was.

Wear-out (`market_test` key `wearout`, or `wearout` on one creative to override it for that ad)
    The chance an ad is noticed on exposure k is multiplied by

        m(k) = (1 + build_up * min(e - 1, peak - 1) / (peak - 1)) * exp(-decay * max(0, e - peak))

    where e is the effective number of exposures. Without a gap e = k. A gap of g days between exposures lets
    earlier exposures fade, e_k = 1 + e_(k-1) * exp(-recovery * g), so a pause restores part of the response.
    m(1) = 1, so the first exposure is never changed. With wear-out off the feed test keeps its flat rule (each
    repeat multiplies the notice chance by 0.8).
    The shape follows Braun and Moe (2013, Marketing Science; SSRN 2335906), who model build-up, wear-out per
    creative and restoration with time since the last impression, and Naik, Mantrala and Sawyer (1998, Marketing
    Science), where repetition wears an ad out and a hiatus restores it. Both estimate these per campaign. The
    default sizes here (build-up 0.15 to a peak at the 2nd exposure, decay 0.3 per further exposure, recovery
    0.1 per day, one day between exposures) are assumptions with that shape, not their estimates: set your own
    from your frequency reports.

Dwell (`market_test` key `dwell`)
    Time on an ad in the feed and on the landing page is drawn from a Weibull distribution. Shape below 1 means
    "negative aging": most people leave fast and the longer someone stays the less likely they are to leave next
    (Liu, White and Dumais, SIGIR 2010, who found this on nearly all web pages). Defaults: feed shape 0.7, scale
    2.5 s (median about 1.5 s); landing shape 0.8, scale 60 s (median about 38 s). The scales are assumptions;
    set them from your analytics (for example GA4 average engagement time).
    - Feed: the share of the ad a person had time to take in is f = min(1, dwell / read time), read time =
      words in the ad / 4 per second (about 240 words a minute), at least 1 s. Someone who stays 0.6 s on a 3 s ad
      takes in a fifth of it. The stated chances to click, react, comment and share are multiplied by f, and each
      action the person took (click, reaction, comment, share, save) is kept with chance f, decided by a draw from
      the dwell's own stream, so real clicks, CTR and the landing funnel follow. "Stopped" becomes dwell >= 1.5 s.
      An action the person did not take is never added.
    - Landing page: a visitor who would finish the form still leaves when their time on the page is shorter than
      the form needs (10 s plus 6 s per field plus 5 s per extra step). That multiplies the chance of finishing by
      the Weibull survival at the needed time.

Every session a setting changed carries `exposure_effects` (what moved and by how much), like `emotion_effects`.
The numbers are simulated. Stdlib only.
"""

from __future__ import annotations

import hashlib
import math
import random
from typing import Any, Dict, List, Optional, Sequence

VERSION = 1
FLAT_WEAR_OUT = 0.8      # the feed test's rule when wear-out is off

WEAROUT_DEFAULTS: Dict[str, Any] = {"build_up": 0.15, "peak": 2, "decay": 0.3, "recovery": 0.1, "gap_days": 1.0}
DWELL_DEFAULTS: Dict[str, Any] = {
    "feed": {"shape": 0.7, "scale": 2.5},
    "landing": {"shape": 0.8, "scale": 60.0},
    "words_per_second": 4.0, "min_read_seconds": 1.0,
    "landing_base_seconds": 10.0, "seconds_per_field": 6.0, "seconds_per_step": 5.0,
}
SOURCES = {
    "wearout": ["Braun, M. and Moe, W. W. (2013). Online display advertising: modeling the effects of multiple "
                "creatives and individual impression histories. Marketing Science 32(5). SSRN 2335906.",
                "Naik, P. A., Mantrala, M. K. and Sawyer, A. G. (1998). Planning media schedules in the presence of "
                "dynamic advertising quality. Marketing Science 17(3)."],
    "dwell": ["Liu, C., White, R. W. and Dumais, S. (2010). Understanding web browsing behaviors through Weibull "
              "analysis of dwell time. SIGIR 2010."],
}


def _num(v: Any, name: str, lo: float, hi: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(x) or not lo <= x <= hi:
        raise ValueError(f"{name} must be between {lo:g} and {hi:g}")
    return x


def _on(raw: Any) -> bool:
    return raw is True or (isinstance(raw, str) and raw.lower() in ("on", "true", "yes", "1")) or isinstance(raw, dict)


def parse_wearout(raw: Any, name: str = "wearout") -> Optional[Dict[str, Any]]:
    """None (off) for None / False / "off"; the defaults for True / "on"; defaults overridden by a dict."""
    if not _on(raw):
        if raw not in (None, False) and not (isinstance(raw, str) and raw.lower() in ("off", "false", "no", "0", "")):
            raise ValueError(f"{name} must be true, false or an object")
        return None
    d = raw if isinstance(raw, dict) else {}
    if d.get("enabled") is False:
        return None
    out = dict(WEAROUT_DEFAULTS)
    if "build_up" in d:
        out["build_up"] = _num(d["build_up"], f"{name}.build_up", 0, 2)
    if "peak" in d:
        out["peak"] = int(_num(d["peak"], f"{name}.peak", 1, 6))
    if "decay" in d:
        out["decay"] = _num(d["decay"], f"{name}.decay", 0, 3)
    if "recovery" in d:
        out["recovery"] = _num(d["recovery"], f"{name}.recovery", 0, 5)
    if "gap_days" in d:
        g = d["gap_days"]
        out["gap_days"] = ([_num(x, f"{name}.gap_days", 0, 365) for x in g] if isinstance(g, list)
                           else _num(g, f"{name}.gap_days", 0, 365))
    return out


def creative_params(base: Optional[Dict[str, Any]], creative: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The run's wear-out settings with the creative's own `wearout` object on top (per-creative wear-out).
    A creative can also switch it on for itself when the run has it off."""
    own = creative.get("wearout") if isinstance(creative.get("wearout"), dict) else None
    if own is None:
        return base
    if own.get("enabled") is False:
        return None
    return parse_wearout({**(base or {}), **own}, f"creative {creative.get('id')} wearout")


def _gap(params: Dict[str, Any], k: int) -> float:
    """Days between exposure k-1 and exposure k."""
    g = params.get("gap_days", 0)
    if isinstance(g, list):
        return float(g[k - 2]) if k - 2 < len(g) else (float(g[-1]) if g else 0.0)
    return float(g or 0)


def effective_exposures(k: int, params: Dict[str, Any]) -> float:
    e = 0.0
    for j in range(1, int(k) + 1):
        e = 1.0 if j == 1 else 1.0 + e * math.exp(-float(params.get("recovery", 0)) * _gap(params, j))
    return e


def wearout_multiplier(k: int, params: Dict[str, Any]) -> float:
    """m(k) as in the module docstring; m(1) = 1."""
    e = effective_exposures(k, params)
    peak = max(1, int(params.get("peak", 1)))
    build = 1.0 if peak == 1 else 1.0 + float(params.get("build_up", 0)) * min(e - 1.0, peak - 1.0) / (peak - 1.0)
    return build * math.exp(-float(params.get("decay", 0)) * max(0.0, e - peak))


def flat_multiplier(k: int) -> float:
    return FLAT_WEAR_OUT ** (int(k) - 1)


def curve(params: Optional[Dict[str, Any]], exposures: int) -> List[Dict[str, Any]]:
    """The model's multiplier for exposures 1..n next to the flat rule, for the frequency curve."""
    return [{"exposure": k, "multiplier": round(wearout_multiplier(k, params), 3) if params else round(flat_multiplier(k), 3),
             "effective_exposures": round(effective_exposures(k, params), 3) if params else float(k),
             "flat_multiplier": round(flat_multiplier(k), 3)} for k in range(1, int(exposures) + 1)]


def parse_dwell(raw: Any) -> Optional[Dict[str, Any]]:
    """None (off), the defaults (True / "on"), or the defaults with {feed: {shape, scale}, landing: {...}, ...}."""
    if not _on(raw):
        if raw not in (None, False) and not (isinstance(raw, str) and raw.lower() in ("off", "false", "no", "0", "")):
            raise ValueError("dwell must be true, false or an object")
        return None
    d = raw if isinstance(raw, dict) else {}
    if d.get("enabled") is False:
        return None
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DWELL_DEFAULTS.items()}
    for where in ("feed", "landing"):
        if isinstance(d.get(where), dict):
            if "shape" in d[where]:
                out[where]["shape"] = _num(d[where]["shape"], f"dwell.{where}.shape", 0.1, 5)
            if "scale" in d[where]:
                out[where]["scale"] = _num(d[where]["scale"], f"dwell.{where}.scale", 0.1, 3600)
    for k, hi in (("words_per_second", 20), ("min_read_seconds", 60), ("landing_base_seconds", 600),
                  ("seconds_per_field", 120), ("seconds_per_step", 300)):
        if k in d:
            out[k] = _num(d[k], f"dwell.{k}", 0 if k != "words_per_second" else 0.5, hi)
    return out


def stream(*keys: Any) -> random.Random:
    """A random stream of its own for one decision, from a stable hash of its keys (seed, place, person, ad,
    exposure), so the draw does not depend on thread order or on any other draw."""
    h = hashlib.sha256("|".join(str(k) for k in keys).encode("utf-8")).digest()
    return random.Random(int.from_bytes(h[:8], "big"))


def weibull(rng: random.Random, shape: float, scale: float) -> float:
    return rng.weibullvariate(scale, shape)


def survival(t: float, shape: float, scale: float) -> float:
    """Share still there after t seconds."""
    return math.exp(-((max(0.0, t) / scale) ** shape))


def median(shape: float, scale: float) -> float:
    return scale * math.log(2) ** (1.0 / shape)


def read_seconds(creative: Dict[str, Any], params: Dict[str, Any]) -> float:
    words = len(" ".join(str(creative.get(k) or "") for k in ("headline", "text", "cta")).split())
    return round(max(float(params["min_read_seconds"]), words / float(params["words_per_second"])), 2)


def landing_need_seconds(landing: Dict[str, Any], params: Dict[str, Any]) -> float:
    fields = len(landing.get("form_fields") or [])
    steps = int(landing.get("steps") or 1)
    return round(float(params["landing_base_seconds"]) + float(params["seconds_per_field"]) * fields
                 + float(params["seconds_per_step"]) * max(0, steps - 1), 1)


def feed_dwell(params: Dict[str, Any], creative: Dict[str, Any], seed: Any, agent_id: Any, exposure: int) -> Dict[str, Any]:
    """One noticed impression: the sampled dwell, the ad's read time and the multiplier on the stated chances."""
    f = params["feed"]
    d = weibull(stream(seed, "feed", agent_id, creative.get("id"), exposure), f["shape"], f["scale"])
    need = read_seconds(creative, params)
    return {"dwell_seconds": round(d, 2), "read_seconds": need, "multiplier": round(min(1.0, d / need), 3)}


STOP_SECONDS = 1.5        # the feed test's thumb-stop line
THINNED = ("click", "reaction", "comment", "share", "save")


def _outcome(a: Dict[str, Any]) -> Dict[str, Any]:
    return {"stopped": bool(a.get("stopped")), "click": bool(a.get("click")), "reaction": a.get("reaction"),
            "comment": bool(a.get("comment")), "share": a.get("share"), "save": bool(a.get("save")),
            **{k: a.get(k) for k in ("p_click", "p_react", "p_comment", "p_share")}}


def apply_feed_dwell(ad_act: Dict[str, Any], dw: Dict[str, Any], seed: Any, agent_id: Any, creative_id: Any,
                     exposure: int) -> Dict[str, Any]:
    """Make the sampled dwell change what happened (in place): the dwell time replaces the stated one, stopped is
    dwell >= STOP_SECONDS, the stated chances are scaled by f, and each action taken is kept with chance f. One
    draw per action from a stream of its own, always drawn in the same order. Returns the effect record with the
    outcome before and after."""
    rng = stream(seed, "feed-act", agent_id, creative_id, exposure)
    draws = {a: rng.random() for a in THINNED}
    f = float(dw["multiplier"])
    before = _outcome(ad_act)
    ad_act["dwell_stated"] = ad_act.get("dwell")
    ad_act["stopped_stated"] = bool(ad_act.get("stopped"))       # the person's own call, kept for reference
    ad_act["dwell"] = round(float(dw["dwell_seconds"]), 1)
    ad_act["stopped"] = float(dw["dwell_seconds"]) >= STOP_SECONDS
    for k in ("p_click", "p_react", "p_comment", "p_share"):
        ad_act[k] = round(float(ad_act.get(k) or 0) * f, 3)
    if ad_act.get("click") and draws["click"] >= f:
        ad_act["click"] = False
    if ad_act.get("reaction", "none") != "none" and draws["reaction"] >= f:
        ad_act["reaction"] = "none"
    if ad_act.get("comment") and draws["comment"] >= f:
        ad_act["comment"] = ""
    if ad_act.get("share", "none") != "none" and draws["share"] >= f:
        ad_act["share"] = "none"
    if ad_act.get("save") and draws["save"] >= f:
        ad_act["save"] = False
    after = _outcome(ad_act)
    return {**dw, "before": before, "after": after,
            "changed": sorted(k for k in before if before[k] != after[k] and not k.startswith("p_"))}


def landing_dwell(params: Dict[str, Any], landing: Dict[str, Any], seed: Any, agent_id: Any, creative_id: Any,
                  exposure: Any) -> Dict[str, Any]:
    f = params["landing"]
    t = weibull(stream(seed, "landing", agent_id, creative_id, exposure), f["shape"], f["scale"])
    need = landing_need_seconds(landing, params)
    return {"time_on_page": round(t, 1), "needed_seconds": need, "stayed_long_enough": t >= need,
            "finish_multiplier": round(survival(need, f["shape"], f["scale"]), 3)}


def info(wearout: Optional[Dict[str, Any]], dwell: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What feed_test.json keeps under realism.exposure_effects."""
    out: Dict[str, Any] = {"version": VERSION, "wearout": wearout, "dwell": dwell}
    if dwell:
        out["dwell_medians_seconds"] = {w: round(median(dwell[w]["shape"], dwell[w]["scale"]), 2) for w in ("feed", "landing")}
    out["sources"] = {k: v for k, v in SOURCES.items() if (k == "wearout" and wearout) or (k == "dwell" and dwell)}
    out["note"] = ("Defaults are assumptions with the shape the sources report, not their estimates. Simulated."
                   if (wearout or dwell) else "Off: the flat wear-out rule and the people's stated dwell are used.")
    return out


def response_index(rows: Sequence[Dict[str, Any]], key: str = "expected_ctr") -> None:
    """Adds `response_index` (rate at exposure k / rate at exposure 1) to frequency-curve rows in place."""
    first = next((r.get(key) for r in rows if r.get("exposure") == 1), None)
    for r in rows:
        v = r.get(key)
        r["response_index"] = round(v / first, 3) if first and v is not None else None
