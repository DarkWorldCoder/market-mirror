"""mmm_bridge.py - connect MarketMirror to a team's marketing mix model (MMM), both ways.

* export_priors: a verified real lift test (abtest.json from `abtest analyze`) becomes an ROI prior for Google
  Meridian. Incremental conversions = the variant-minus-control rate difference times the people in the variant arm
  (or --exposed), with its 95% interval; ROI = incremental value / spend; a LogNormal fitted to the ROI interval the
  way Meridian's `prior_distribution.lognormal_dist_from_range(low, high, mass_percent=0.95)` does (mu = mean of the
  log bounds, sigma = half the log width over z(0.975)). When the interval reaches zero (only with --allow-null) the
  fit uses `lognormal_dist_from_mean_std(mean, std)` instead (sigma^2 = ln(1 + std^2 / mean^2), mu = ln(mean) -
  sigma^2 / 2). Untrusted tests (sample ratio mismatch) are always refused; non-significant ones unless --allow-null.
  Source: https://developers.google.com/meridian/docs/advanced-modeling/roi-priors-and-calibration (LogNormal ROI
  priors from a mean and standard deviation or from a range, `PriorDistribution(roi_m=...)`, the estimand warning
  about marginal lift versus the MMM's zero-spend counterfactual) and the "Set custom ROI priors using past
  experiments" page (CalibrationBuilder reads a point estimate, standard error, spend and start and end dates).
* import_curves: response curves from the MMM, per channel either Hill saturation (ec, slope, max_response) with
  geometric adstock decay, or a table of spend -> response points. Saved to mirofish_runs/mmm_curves.json.
* budget: split a per-period budget across channels to maximise the total response under the imported curves by
  greedy marginal return (optimal for concave curves, up to the step size). The output says it is based on the
  imported MMM, not on the simulation.

Stdlib only, no model calls.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
from datetime import datetime, timezone
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = 1
MASS = 0.95
Z = NormalDist().inv_cdf(0.5 + MASS / 2)        # 1.959964
CURVES_FILE = "mmm_curves.json"
BUDGET_FILE = "mmm_budget.json"
ALIASES = {"ec": ("ec", "half_saturation", "inflexion", "gamma"), "slope": ("slope", "shape"),
           "max_response": ("max_response", "beta", "coef"), "decay": ("decay", "theta", "adstock_decay")}
ESTIMAND_NOTE = ("Use a test whose control saw none of this channel (a holdout or geo lift test). An A/B test of two "
                 "ads measures marginal lift, which is not the ROI against zero spend that Meridian estimates.")
REAL = "real (your A/B test, not simulated)"
IMPORTED = "imported MMM curves (your team's model fitted on real data), not simulated"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _r(x: Optional[float], nd: int = 6) -> Optional[float]:
    return None if x is None else round(float(x), nd)


def _pos(v: Any, what: str, allow_zero: bool = False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number, got {v!r}")
    if not math.isfinite(x) or x < 0 or (x == 0 and not allow_zero):
        raise ValueError(f"{what} must be {'zero or more' if allow_zero else 'more than zero'}, got {v!r}")
    return x


# --------------------------------------------------------------------------
# LogNormal fits (Meridian's two helpers)
# --------------------------------------------------------------------------

def lognormal_from_range(low: float, high: float, mass: float = MASS) -> Dict[str, float]:
    """mu, sigma so that [low, high] holds `mass` of the LogNormal (central interval)."""
    if not 0 < low < high:
        raise ValueError("a LogNormal range needs 0 < low < high")
    z = NormalDist().inv_cdf(0.5 + mass / 2)
    mu = (math.log(low) + math.log(high)) / 2
    sigma = (math.log(high) - math.log(low)) / (2 * z)
    return {"mu": mu, "sigma": sigma, **_moments(mu, sigma)}


def lognormal_from_mean_std(mean: float, std: float) -> Dict[str, float]:
    if mean <= 0 or std <= 0:
        raise ValueError("a LogNormal from mean and std needs both above zero")
    s2 = math.log(1 + std ** 2 / mean ** 2)
    mu = math.log(mean) - s2 / 2
    return {"mu": mu, "sigma": math.sqrt(s2), **_moments(mu, math.sqrt(s2))}


def _moments(mu: float, sigma: float) -> Dict[str, float]:
    mean = math.exp(mu + sigma ** 2 / 2)
    return {"mean": mean, "std": mean * math.sqrt(math.exp(sigma ** 2) - 1), "median": math.exp(mu)}


# --------------------------------------------------------------------------
# export priors
# --------------------------------------------------------------------------

def _comparison(res: Dict[str, Any], variant: Optional[str]) -> Dict[str, Any]:
    comps = res.get("comparisons") or []
    if variant:
        hit = [c for c in comps if str(c.get("variant")) == str(variant)]
        if not hit:
            raise ValueError(f"no comparison for variant {variant!r}; the test has "
                             + ", ".join(str(c.get("variant")) for c in comps))
        return hit[0]
    ship = (res.get("verdict") or {}).get("ship")
    if ship:
        return next(c for c in comps if c.get("variant") == ship)
    if not comps:
        raise ValueError("the abtest.json has no comparisons")
    return max(comps, key=lambda c: (c.get("diff_points") or {}).get("value") or -1e18)


def export_priors(res: Dict[str, Any], channel: str, spend: float, value_per_conversion: Optional[float] = None,
                  variant: Optional[str] = None, exposed: Optional[float] = None, allow_null: bool = False,
                  start: Optional[str] = None, end: Optional[str] = None, source: str = "") -> Dict[str, Any]:
    """One channel's Meridian ROI prior from a real lift test."""
    if not isinstance(res, dict) or not res.get("arms") or not res.get("comparisons"):
        raise ValueError("expected an abtest.json from `abtest analyze` (arms and comparisons)")
    if res.get("evidence") != "real":
        raise ValueError("only a real A/B test can become an ROI prior; this file is not marked real")
    if not (res.get("srm") or {}).get("trusted", True) or (res.get("verdict") or {}).get("decision") == "untrusted":
        raise ValueError("the test failed the sample ratio check, so it can't be trusted and is not exported "
                         "(--allow-null does not override this)")
    kind = (res.get("input") or {}).get("kind")
    if kind == "ratio":
        # a per-user ratio metric (clicks / impressions per user): its arms count users, not the ratio's
        # denominator, so rate difference x users is not a count of incremental conversions
        raise ValueError("this test measured a per-user ratio metric "
                         f"({(res.get('input') or {}).get('metric')}); an ROI prior needs a conversion rate per "
                         "person (rows of visitors and conversions, or one 0/1 row per person)")
    channel = str(channel or "").strip()
    if not channel:
        raise ValueError("--channel must name the media channel the test measured")
    spend = _pos(spend, "--spend")
    vpc = _pos(value_per_conversion, "--value-per-conversion") if value_per_conversion is not None else None
    c = _comparison(res, variant)
    d = c.get("diff_points") or {}
    if d.get("value") is None or d.get("lo") is None or d.get("hi") is None:
        raise ValueError(f"variant {c.get('variant')} has no difference interval to export")
    significant = bool(c.get("significant")) and c.get("direction") == "better"
    if not significant and not allow_null:
        raise ValueError(f"the lift of {c.get('variant')} over {res.get('control')} is not significant "
                         f"({d['lo']:+.3g} to {d['hi']:+.3g} points); pass --allow-null to export it anyway as a "
                         "wide prior")
    arm = next((a for a in res["arms"] if a.get("variant") == c.get("variant")), {})
    n = _pos(exposed, "--exposed") if exposed is not None else _pos(arm.get("n"), "people in the variant arm")
    inc = {k: d[k] / 100 * n for k in ("value", "lo", "hi")}
    per = vpc if vpc is not None else 1.0
    roi = {k: inc[k] * per / spend for k in inc}
    if roi["value"] <= 0:
        raise ValueError(f"the measured ROI is {roi['value']:.3g} (no positive lift), which a LogNormal ROI prior "
                         "cannot hold; leave this channel on Meridian's default prior")
    if roi["lo"] > 0:
        fit = lognormal_from_range(roi["lo"], roi["hi"])
        method = f"prior_distribution.lognormal_dist_from_range({roi['lo']:.6g}, {roi['hi']:.6g}, mass_percent={MASS})"
        how = "fitted to the 95% ROI interval"
    else:
        std = (roi["hi"] - roi["lo"]) / (2 * Z)
        fit = lognormal_from_mean_std(roi["value"], std)
        method = f"prior_distribution.lognormal_dist_from_mean_std({roi['value']:.6g}, {std:.6g})"
        how = ("the interval reaches zero, so fitted to the point estimate and the interval's standard error "
               "(--allow-null)")
    se_inc = (inc["hi"] - inc["lo"]) / (2 * Z)
    kpi = "revenue" if vpc is not None else "conversions"
    return {
        "channel": channel, "evidence": REAL, "significant": significant, "variant": c.get("variant"),
        "control": res.get("control"), "metric": (res.get("input") or {}).get("metric"),
        "exposed": n, "spend": spend, "value_per_conversion": vpc, "kpi": kpi,
        "incremental_conversions": {"value": _r(inc["value"], 3), "lo": _r(inc["lo"], 3), "hi": _r(inc["hi"], 3),
                                    "interval": MASS, "standard_error": _r(se_inc, 3)},
        "incremental_value": ({k: _r(v * vpc, 3) for k, v in inc.items()} if vpc is not None else None),
        "roi": {"value": _r(roi["value"]), "lo": _r(roi["lo"]), "hi": _r(roi["hi"]), "interval": MASS,
                "unit": ("revenue per unit of spend" if vpc is not None else "incremental conversions per unit of "
                         "spend (KPI ROI; set --value-per-conversion for revenue ROI)")},
        "prior": {"family": "LogNormal", "mu": _r(fit["mu"]), "sigma": _r(fit["sigma"]), "mean": _r(fit["mean"]),
                  "std": _r(fit["std"]), "median": _r(fit["median"]), "how": how, "meridian": method},
        # CalibrationBuilder wants the effect per unit of spend: revenue ROI, or incremental KPI per unit of spend
        "calibration_builder_inputs": {"point_estimate": _r(roi["value"], 6), "standard_error": _r(se_inc * per / spend, 6),
                                       "kpi_type": "revenue" if vpc is not None else "non_revenue",
                                       "unit": ("incremental revenue per unit of spend (ROI)" if vpc is not None else
                                                "incremental conversions per unit of spend"),
                                       "spend": spend, "start_date": start, "end_date": end,
                                       "note": "for CalibrationBuilder.with_incrementality_experiment_result; check "
                                               "the argument names in your Meridian version"},
        "source": source or None, "estimand_note": ESTIMAND_NOTE,
    }


def merge_priors(existing: Optional[Dict[str, Any]], entry: Dict[str, Any]) -> Dict[str, Any]:
    """priors.json holds one entry per channel; exporting a channel again replaces its entry."""
    chans = dict((existing or {}).get("channels") or {}) if (existing or {}).get("kind") == "meridian_roi_priors" else {}
    chans[entry["channel"]] = entry
    order = list(chans)
    mus = [chans[k]["prior"]["mu"] for k in order]
    sig = [chans[k]["prior"]["sigma"] for k in order]
    code = "\n".join([
        "import tensorflow_probability as tfp",
        "from meridian import constants",
        "from meridian.model import prior_distribution",
        "",
        f"# channel order must match the media channels in your InputData: {order}",
        f"roi_m = tfp.distributions.LogNormal({mus}, {sig}, name=constants.ROI_M)",
        "prior = prior_distribution.PriorDistribution(roi_m=roi_m)",
        "# channels without a test keep Meridian's default prior: put them in the lists with its values"])
    return {"kind": "meridian_roi_priors", "version": VERSION, "evidence": REAL, "updated_at": _now(),
            "channels": chans, "channel_order": order, "meridian_code": code, "estimand_note": ESTIMAND_NOTE,
            "docs": "https://developers.google.com/meridian/docs/advanced-modeling/roi-priors-and-calibration"}


def priors_markdown(p: Dict[str, Any]) -> str:
    L = ["# Meridian ROI priors from real lift tests", "",
         "Each prior comes from a real A/B or lift test you ran. Nothing here is simulated.", "",
         "| channel | variant vs control | incremental conversions (95%) | ROI (95%) | LogNormal mu | sigma |",
         "|---|---|---|---|---|---|"]
    for ch, e in p["channels"].items():
        i, r = e["incremental_conversions"], e["roi"]
        L.append(f"| {ch} | {e['variant']} vs {e['control']} | {i['value']:g} ({i['lo']:g} to {i['hi']:g}) | "
                 f"{r['value']:.4g} ({r['lo']:.4g} to {r['hi']:.4g}) | {e['prior']['mu']:.4f} | {e['prior']['sigma']:.4f} |")
    L += ["", "```python", p["meridian_code"], "```", "", p["estimand_note"], ""]
    for ch, e in p["channels"].items():
        if not e["significant"]:
            L.append(f"- {ch}: the test was not significant; exported with --allow-null as a wide prior.")
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------
# response curves
# --------------------------------------------------------------------------

def hill(x: float, ec: float, slope: float) -> float:
    """Hill saturation x^s / (x^s + ec^s): 0 at no spend, one half at x = ec, towards 1 as spend grows."""
    if x <= 0:
        return 0.0
    return 1.0 / (1.0 + (ec / x) ** slope)


def _field(row: Dict[str, Any], name: str) -> Any:
    low = {str(k).strip().lower(): v for k, v in row.items()}
    for a in ALIASES[name]:
        if low.get(a) not in (None, ""):
            return low[a]
    return None


def _hill_curve(ch: str, row: Dict[str, Any]) -> Dict[str, Any]:
    ec = _pos(_field(row, "ec"), f"{ch}: ec (spend at half saturation)")
    slope = _pos(_field(row, "slope"), f"{ch}: slope")
    mx = _field(row, "max_response")
    top = _pos(mx, f"{ch}: max_response") if mx is not None else 1.0
    dv = _field(row, "decay")
    decay = _pos(dv, f"{ch}: decay", allow_zero=True) if dv is not None else 0.0
    if decay >= 1:
        raise ValueError(f"{ch}: geometric adstock decay must be below 1, got {decay:g}")
    norm = str(row.get("adstock_normalized", row.get("normalized", True))).strip().lower() not in ("false", "0", "no")
    return {"type": "hill", "ec": ec, "slope": slope, "max_response": top, "decay": decay,
            "adstock_normalized": norm, "scale_given": mx is not None}


def _points_curve(ch: str, pts: Sequence[Sequence[Any]]) -> Dict[str, Any]:
    clean: Dict[float, float] = {}
    for p in pts:
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            raise ValueError(f"{ch}: each point is [spend, response]")
        x = _pos(p[0], f"{ch}: spend", allow_zero=True)
        try:
            y = float(p[1])
        except (TypeError, ValueError):
            raise ValueError(f"{ch}: response must be a number, got {p[1]!r}")
        if not math.isfinite(y):
            raise ValueError(f"{ch}: response must be finite")
        if x in clean and clean[x] != y:
            raise ValueError(f"{ch}: spend {x:g} appears twice with different responses")
        clean[x] = y
    xs = sorted(clean)
    if len(xs) < 2:
        raise ValueError(f"{ch}: a response table needs at least two spend levels")
    out = [[x, clean[x]] for x in xs]
    note = None
    if xs[0] > 0:
        out.insert(0, [0.0, 0.0])
        note = "no zero-spend point given: assumed zero response at zero spend"
    return {"type": "points", "points": out, "max_spend": xs[-1], "note": note}


def parse_curves(data: Any) -> Dict[str, Dict[str, Any]]:
    """{channel: curve} from {channels: {...}}, a list of rows, or CSV rows."""
    rows: List[Dict[str, Any]] = []
    chans: Dict[str, Dict[str, Any]] = {}
    if isinstance(data, dict) and isinstance(data.get("channels"), dict):
        for ch, spec in data["channels"].items():
            if not isinstance(spec, dict):
                raise ValueError(f"{ch}: a curve must be an object")
            spec = {**spec, **(spec.get("hill") if isinstance(spec.get("hill"), dict) else {}),
                    **(spec.get("adstock") if isinstance(spec.get("adstock"), dict) else {})}
            if spec.get("points") is not None:
                chans[str(ch)] = _points_curve(str(ch), spec["points"])
            else:
                chans[str(ch)] = _hill_curve(str(ch), spec)
    elif isinstance(data, list):
        rows = [r for r in data if isinstance(r, dict)]
    else:
        raise ValueError("curves must be {\"channels\": {...}} or rows with channel and spend/response or ec/slope")
    table: Dict[str, List[Tuple[Any, Any]]] = {}
    for r in rows:
        low = {str(k).strip().lower(): v for k, v in r.items()}
        ch = str(low.get("channel") or "").strip()
        if not ch:
            raise ValueError("every row needs a channel")
        if low.get("spend") not in (None, "") and low.get("response") not in (None, ""):
            table.setdefault(ch, []).append((low["spend"], low["response"]))
        elif _field(low, "ec") is not None:
            if ch in chans:
                raise ValueError(f"{ch}: two Hill rows for one channel")
            chans[ch] = _hill_curve(ch, low)
        else:
            raise ValueError(f"{ch}: a row needs spend and response, or ec and slope")
    for ch, pts in table.items():
        if ch in chans:
            raise ValueError(f"{ch}: given both as a Hill curve and as a table")
        chans[ch] = _points_curve(ch, pts)
    if not chans:
        raise ValueError("no channels found in the curves file")
    return chans


def read_curves_file(path: str) -> Any:
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    if path.lower().endswith(".csv") or (text.lstrip()[:1] not in "[{"):
        return list(csv.DictReader(io.StringIO(text)))
    return json.loads(text)


def response(curve: Dict[str, Any], spend: float) -> float:
    """Response per period at a steady per-period spend. Geometric adstock: with Meridian's normalised weights the
    steady state carries the same spend; unnormalised (Robyn style) it carries spend / (1 - decay)."""
    if spend <= 0:
        return 0.0 if curve["type"] == "hill" else float(curve["points"][0][1]) if curve["points"][0][0] == 0 else 0.0
    if curve["type"] == "hill":
        carry = 1.0 if curve.get("adstock_normalized", True) else 1.0 / (1.0 - curve.get("decay", 0.0))
        return curve["max_response"] * hill(spend * carry, curve["ec"], curve["slope"])
    pts = curve["points"]
    if spend >= pts[-1][0]:
        return float(pts[-1][1])                     # no extrapolation past the table
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= spend <= x1:
            return y0 + (y1 - y0) * (spend - x0) / (x1 - x0)
    return float(pts[0][1])


def describe(ch: str, c: Dict[str, Any]) -> str:
    if c["type"] == "hill":
        ad = (f", geometric adstock decay {c['decay']:g}" + ("" if c.get("adstock_normalized", True) else
                                                            " (unnormalised: steady state spend / (1 - decay))")
              if c.get("decay") else "")
        return (f"{ch}: Hill curve, half saturation at {c['ec']:g} spend per period, slope {c['slope']:g}, "
                f"max response {c['max_response']:g}{ad}")
    return f"{ch}: response table with {len(c['points'])} points up to {c['max_spend']:g} spend per period"


def import_curves(path: str, out: str, source: str = "", period: str = "week") -> Dict[str, Any]:
    chans = parse_curves(read_curves_file(path))
    doc = {"kind": "mmm_curves", "version": VERSION, "evidence": IMPORTED, "source": source or os.path.basename(path),
           "file": os.path.abspath(path), "imported_at": _now(), "period": period, "channels": chans,
           "described": [describe(ch, c) for ch, c in chans.items()]}
    if any(not c.get("scale_given", True) for c in chans.values() if c["type"] == "hill"):
        doc["note"] = ("A Hill curve without max_response is on a 0-1 scale, so budget splits are comparable only "
                       "across channels that share that scale.")
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    return {**doc, "saved": os.path.abspath(out)}


# --------------------------------------------------------------------------
# budget
# --------------------------------------------------------------------------

MAX_STEPS = 1_000_000


def allocate(curves: Dict[str, Dict[str, Any]], total: float, step: Optional[float] = None) -> Dict[str, float]:
    """Greedy marginal return: each step of budget goes to the channel whose response rises most from it."""
    total = _pos(total, "--total")
    step = _pos(step, "--step") if step else total / 1000.0
    if total - min(step, total) == total or total / step > MAX_STEPS:
        # a step this small next to the total either never reduces what is left (floating point) or takes too long
        raise ValueError(f"--step {step:g} is too small for a total of {total:g}; use at least "
                         f"{total / MAX_STEPS:g}")
    alloc = {ch: 0.0 for ch in curves}
    left = total
    while left > 1e-9:
        s = min(step, left)
        best, gain = None, -math.inf
        for ch, c in curves.items():
            g = response(c, alloc[ch] + s) - response(c, alloc[ch])
            if g > gain + 1e-12:
                best, gain = ch, g
        alloc[best] += s                             # ties go to the first channel listed
        left -= s
    return alloc


def budget(doc: Dict[str, Any], total: float, step: Optional[float] = None) -> Dict[str, Any]:
    curves = doc.get("channels") or {}
    if not curves:
        raise ValueError("no imported curves: run `mmm import-curves --file curves.json` first")
    alloc = allocate(curves, total, step)
    eq = {ch: total / len(curves) for ch in curves}
    unit = (step or total / 1000.0)
    rows = []
    for ch, c in curves.items():
        x = alloc[ch]
        marg = (response(c, x + unit) - response(c, x)) / unit
        row = {"channel": ch, "spend": round(x, 2), "share_pct": round(100 * x / total, 1),
               "response": round(response(c, x), 4), "marginal_response_per_unit": round(marg, 6),
               "curve": describe(ch, c)}
        if c["type"] == "points" and x >= c["max_spend"]:
            row["note"] = "at the top of its table: the curve is held flat past the last point"
        rows.append(row)
    tot = sum(r["response"] for r in rows)
    tot_eq = sum(response(c, eq[ch]) for ch, c in curves.items())
    notes = ["Based on the imported MMM curves (" + str(doc.get("source") or "your model") + "), not simulated. "
             "The split is only as good as the model behind the curves."]
    if any(c["type"] == "hill" and c["slope"] > 1 for c in curves.values()):
        notes.append("Some curves are S-shaped (slope above 1). Greedy steps can stall below the bend, so compare "
                     "with the equal split and try a larger --step.")
    if doc.get("note"):
        notes.append(doc["note"])
    return {"kind": "mmm_budget", "version": VERSION, "evidence": IMPORTED, "source": doc.get("source"),
            "curves_file": doc.get("file"), "period": doc.get("period") or "week", "total": total,
            "step": round(unit, 6), "method": "greedy marginal return", "allocation": rows,
            "total_response": round(tot, 4), "equal_split_response": round(tot_eq, 4),
            "gain_over_equal_split_pct": round(100 * (tot - tot_eq) / tot_eq, 2) if tot_eq > 0 else None,
            "notes": notes, "created_at": _now()}


def budget_markdown(b: Dict[str, Any]) -> str:
    L = [f"# Budget split under the imported MMM curves", "",
         f"Total {b['total']:g} per {b['period']}, split by greedy marginal return (steps of {b['step']:g}).", "",
         "| channel | spend | share | response | next unit returns |", "|---|---|---|---|---|"]
    for r in b["allocation"]:
        L.append(f"| {r['channel']} | {r['spend']:g} | {r['share_pct']:g}% | {r['response']:g} | "
                 f"{r['marginal_response_per_unit']:.4g} |")
    L += ["", f"Total response {b['total_response']:g} against {b['equal_split_response']:g} for an equal split.", ""]
    L += [f"- {n}" for n in b["notes"]]
    L += ["", "Curves used:", ""] + [f"- {r['curve']}" for r in b["allocation"]]
    return "\n".join(L) + "\n"


def write(doc: Dict[str, Any], out: str, md: str) -> Dict[str, str]:
    out = os.path.abspath(out)
    mdp = os.path.splitext(out)[0] + ".md"
    if mdp == out:
        raise ValueError("--out must end in .json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    with open(mdp, "w", encoding="utf-8") as f:
        f.write(md)
    return {"json": out, "markdown": mdp}
