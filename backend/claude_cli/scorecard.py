"""Track record: every place a simulated result was compared with a real one, misses included.

Independent tests of LLM-simulated panels (Pew 2026 silicon samples; Kantar and Verasight) find they lean positive,
vary too little, miss on subgroups and pick false winners. This module reads every simulated-vs-real comparison the
runs folder holds and reports how the panel did, per test type and across runs, so the record can be shown as it is:

* the forecast ledger (`forecast_ledger.jsonl`, scored rows; locked before the real result existed),
* `backtest.json` in each run (simulated vs real CTR per creative),
* `calibration.json` in each run (survey rate, audience rates, spread verdict, PPI),
* A/B test scores (`abtest_scores.jsonl`, or ledger rows of kind `abtest`), read tolerantly: unknown shapes are
  skipped with a note.

Rules: every miss is kept, the largest are listed by run; a test type with fewer than MIN_N comparisons says "too few
to judge" instead of a rate; every rate carries its n. Stdlib only, no model calls.
"""

from __future__ import annotations

import json
import math
import os
import statistics
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import bench
import forecast_ledger as fl
import market_cli
import marketing

VERSION = 1
MIN_N = 5               # fewer comparisons than this: "too few to judge"
MISS_POINTS = 5.0       # default threshold for non-ledger rates and legacy forecast locks

TYPES = [
    ("survey_rate", "Survey rate (would convert)"),
    ("split_winner", "Split or creative winner"),
    ("price", "Price test"),
    ("ctr_ranking", "CTR ranking (feed test vs real ads)"),
    ("segment_winner", "Top audience"),
    ("decision", "Go / iterate / no-go decision"),
]
LABELS = dict(TYPES)
LEVEL_TYPES = ("survey_rate", "price")     # their signed errors feed the positivity lean


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _r(v: Optional[float], nd: int = 2) -> Optional[float]:
    return None if v is None else round(v, nd)


def wilson(k: int, n: int) -> Dict[str, Any]:
    """k of n in % with a 95% Wilson interval (marketing._wilson_pct)."""
    if not n:
        return {"k": k, "n": n, "pct": None, "lo": None, "hi": None}
    pct = 100.0 * k / n
    lo, hi = marketing._wilson_pct(pct, n)
    return {"k": k, "n": n, "pct": round(pct, 1), "lo": lo, "hi": hi}


def _read_json(path: str, notes: List[str]) -> Optional[Any]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        notes.append(f"skipped {path}: cannot read it ({e.__class__.__name__})")
        return None


def _read_jsonl(path: str, notes: List[str]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    notes.append(f"skipped line {i} of {path}: not JSON")
                    continue
                if isinstance(row, dict):
                    rows.append(row)
                else:
                    notes.append(f"skipped line {i} of {path}: not an object")
    except OSError as e:
        notes.append(f"skipped {path}: cannot read it ({e.__class__.__name__})")
    return rows


def _rate_points(v: Any) -> Optional[float]:
    """A rate in percentage points: 0-1 shares are scaled to 0-100."""
    x = _num(v)
    if x is None:
        return None
    return x * 100 if 0 <= x <= 1 else x


def _comparison(kind: str, run: str, source: str, preregistered: bool, what: str, **kw: Any) -> Dict[str, Any]:
    c = {"type": kind, "run": run, "source": source, "preregistered": preregistered, "what": what,
         "simulated": kw.get("simulated"), "real": kw.get("real"), "error_points": None, "ratio": None,
         "winner_hit": kw.get("winner_hit"), "spearman": kw.get("spearman"), "pair_errors": kw.get("pair_errors") or [],
         "pair_ratios": kw.get("pair_ratios") or []}
    sim, real = _num(kw.get("simulated")), _num(kw.get("real"))
    if sim is not None and real is not None:
        c["error_points"] = round(sim - real, 2)
        c["ratio"] = round(sim / real, 3) if real else None
        miss_points = _num(kw.get("miss_points"))
        if miss_points is None or miss_points <= 0:
            miss_points = MISS_POINTS
        c["miss_points"] = miss_points
    if c["winner_hit"] is not None:
        c["miss"] = not c["winner_hit"]
        rho = _num(c["spearman"])
        c["miss_size"] = round((1 - rho) / 2, 3) if (c["miss"] and rho is not None) else (0.5 if c["miss"] else 0.0)
    elif c["error_points"] is not None:
        c["miss"] = abs(sim - real) > miss_points
        c["miss_size"] = round(min(1.0, abs(c["error_points"]) / 20), 3)
    else:
        c["miss"], c["miss_size"] = None, None
    c["how_far"] = _how_far(c)
    return c


def _how_far(c: Dict[str, Any]) -> str:
    parts = []
    if c["error_points"] is not None:
        parts.append(f"simulated {c['simulated']:g} vs real {c['real']:g} ({c['error_points']:+g} points)")
    if c["winner_hit"] is not None and c["type"] == "decision":
        parts.append("the decision held" if c["winner_hit"] else "the decision did not hold")
    elif c["winner_hit"] is not None:
        parts.append("simulated winner was the real winner" if c["winner_hit"] else "simulated winner was not the real winner")
    if c["spearman"] is not None:
        parts.append(f"rank correlation {c['spearman']:g}")
    return "; ".join(parts) or "-"


# --------------------------------------------------------------------------
# sources
# --------------------------------------------------------------------------

def from_ledger(rows: List[Dict[str, Any]], notes: List[str]) -> Tuple[List[Dict[str, Any]], List[Tuple[str, Dict, Dict]], int]:
    """Scored forecasts -> comparisons, segment-rate pairs for the gap check, and how many locks are not scored yet."""
    locks = {r.get("sha256"): r for r in rows if r.get("kind") == "lock"}
    latest: Dict[Any, Dict[str, Any]] = {}
    for r in rows:                       # a lock scored more than once counts once: the latest score replaces the rest
        if r.get("kind") == "score":
            latest.pop(r.get("sha256"), None)
            latest[r.get("sha256")] = r
    scores = list(latest.values())
    repeats = sum(1 for r in rows if r.get("kind") == "score") - len(scores)
    if repeats:
        notes.append(f"kept the latest score of each locked forecast; {repeats} earlier score{'s' if repeats != 1 else ''} "
                     "of the same lock left out")
    scored = {r.get("sha256") for r in scores}
    pending = sum(1 for k in locks if k not in scored)
    out: List[Dict[str, Any]] = []
    seg_pairs: List[Tuple[str, Dict, Dict]] = []
    src = "forecast ledger (locked before the real result)"
    for s in scores:
        run = str(s.get("run") or "?")
        lock = locks.get(s.get("sha256")) or {}
        prediction = lock.get("prediction") if isinstance(lock.get("prediction"), dict) else {}
        tolerance = _num(prediction.get("tolerance_points"))
        if tolerance is None or tolerance <= 0:
            tolerance = MISS_POINTS
        res = s.get("result") if isinstance(s.get("result"), dict) else {}
        if not res:
            notes.append(f"skipped a ledger score for {run}: no result")
            continue
        rate = res.get("rate") if isinstance(res.get("rate"), dict) else None
        if rate and _num(rate.get("predicted")) is not None and _num(rate.get("actual")) is not None:
            out.append(_comparison("survey_rate", run, src, True, "overall would-convert rate",
                                   simulated=_num(rate["predicted"]), real=_num(rate["actual"]),
                                   miss_points=tolerance))
        for key, kind, what in (("segment_order", "segment_winner", "top audience"),
                                ("message_order", "split_winner", "message winner"),
                                ("creative_order", "split_winner", "creative winner")):
            o = res.get(key) if isinstance(res.get(key), dict) else None
            if o and isinstance(o.get("top_hit"), bool):
                out.append(_comparison(kind, run, src, True, what, winner_hit=o["top_hit"], spearman=_num(o.get("spearman")),
                                       simulated=None, real=None))
                out[-1]["simulated_order"], out[-1]["real_order"] = o.get("predicted"), o.get("actual")
        d = res.get("decision") if isinstance(res.get("decision"), dict) else None
        if d and isinstance(d.get("held"), bool):
            out.append(_comparison("decision", run, src, True, f"decision '{d.get('predicted')}' held", winner_hit=d["held"]))
        sim_seg = prediction.get("segment_rates")
        real_seg = (s.get("actual") or {}).get("segment_rates")
        if isinstance(sim_seg, dict) and isinstance(real_seg, dict):
            seg_pairs.append((run, sim_seg, real_seg))
    return out, seg_pairs, pending


def from_backtest(run: str, bt: Any, notes: List[str], path: str) -> List[Dict[str, Any]]:
    if not isinstance(bt, dict) or not isinstance(bt.get("pairs"), list):
        notes.append(f"skipped {path}: not a backtest result")
        return []
    pairs = [p for p in bt["pairs"] if isinstance(p, dict) and _num(p.get("sim_ctr")) is not None and _num(p.get("real_ctr")) is not None]
    if len(pairs) < 2 or not isinstance(bt.get("top1_match"), bool):
        notes.append(f"skipped {path}: fewer than 2 creatives mapped to real ads")
        return []
    errs = [round(float(p["sim_ctr"]) - float(p["real_ctr"]), 3) for p in pairs]
    ratios = [round(float(p["sim_ctr"]) / float(p["real_ctr"]), 3) for p in pairs if float(p["real_ctr"])]
    rho = _num(bt.get("spearman"))
    if rho is None:
        rho = market_cli.spearman([float(p["sim_ctr"]) for p in pairs], [float(p["real_ctr"]) for p in pairs])
    c = _comparison("ctr_ranking", run, "backtest.json (after the real result)", False,
                    f"{len(pairs)} creatives vs real ads", winner_hit=bt["top1_match"], spearman=rho,
                    pair_errors=errs, pair_ratios=ratios)
    c["simulated"], c["real"] = bt.get("top_sim"), bt.get("top_real")
    c["how_far"] = (f"simulated top {bt.get('top_sim')}, real top {bt.get('top_real')}"
                    + (f"; rank correlation {rho:g}" if rho is not None else ""))
    return [c]


def from_calibration(run: str, cal: Any, notes: List[str], path: str) -> Tuple[List[Dict[str, Any]], Optional[Tuple[str, Dict, Dict]], Optional[str]]:
    if not isinstance(cal, dict) or not (cal.get("verdict") or cal.get("ppi") or cal.get("calibration")):
        notes.append(f"skipped {path}: not a calibration result")
        return [], None, None
    src = "calibration.json (after the real result)"
    out: List[Dict[str, Any]] = []
    ov = ((cal.get("ppi") or {}).get("overall") or {}) if isinstance(cal.get("ppi"), dict) else {}
    corr = cal.get("corrected") if isinstance(cal.get("corrected"), dict) else {}
    sim = _rate_points(ov.get("panel_mean")) if ov.get("panel_mean") is not None else _rate_points(corr.get("naive_syn"))
    real = _rate_points((ov.get("real_only") or {}).get("estimate")) if ov.get("real_only") else _rate_points(corr.get("real_mean"))
    if sim is not None and real is not None:
        c = _comparison("survey_rate", run, src, False, "survey rate vs real answers", simulated=round(sim, 2), real=round(real, 2))
        c["n_real"] = cal.get("n_real") or ov.get("n_real")
        out.append(c)
    groups = ((cal.get("calibration") or {}).get("by_group") or {}) if isinstance(cal.get("calibration"), dict) else {}
    sim_seg = {g: _rate_points(v.get("mean_syn")) for g, v in groups.items() if isinstance(v, dict)}
    real_seg = {g: _rate_points(v.get("mean_real")) for g, v in groups.items() if isinstance(v, dict)}
    shared = [g for g in sim_seg if sim_seg[g] is not None and real_seg.get(g) is not None]
    seg_pair = None
    if len(shared) >= 2:
        so = fl._order_from_rates({g: sim_seg[g] for g in shared})
        ro = fl._order_from_rates({g: real_seg[g] for g in shared})
        c = _comparison("segment_winner", run, src, False, f"top audience of {len(shared)}", winner_hit=so[0] == ro[0],
                        spearman=fl.spearman(so, ro))
        c["simulated_order"], c["real_order"] = so, ro
        c["how_far"] = f"simulated top {so[0]}, real top {ro[0]}" + (f"; rank correlation {c['spearman']:g}" if c["spearman"] is not None else "")
        out.append(c)
        seg_pair = (run, {g: sim_seg[g] for g in shared}, {g: real_seg[g] for g in shared})
    spread = cal.get("spread") if isinstance(cal.get("spread"), dict) else {}
    return out, seg_pair, spread.get("verdict")


def _abtest_type(row: Dict[str, Any]) -> str:
    t = " ".join(str(row.get(k) or "") for k in ("test_type", "type", "variable", "metric")).lower()
    return "price" if "price" in t else "split_winner"


def _arm_val(arm: Dict[str, Any], side: str) -> Optional[float]:
    keys = {"sim": ("sim_rate", "simulated_rate", "simulated", "sim", "predicted"),
            "real": ("real_rate", "actual_rate", "real", "actual", "observed")}[side]
    for k in keys:
        if k in arm:
            if arm.get("unit") == "share":          # written by `abtest score`: always 0-1 shares, never points
                x = _num(arm[k])
                return None if x is None else x * 100
            return _rate_points(arm[k])
    return None


def _first(res: Dict[str, Any], *keys: str) -> Any:
    """The first key that is present with a value; 0.0 counts as a value."""
    return next((res[k] for k in keys if res.get(k) is not None), None)


def untrusted(row: Dict[str, Any]) -> bool:
    """An A/B score whose real result failed the sample ratio check (verdict 'untrusted')."""
    res = row.get("result") if isinstance(row.get("result"), dict) else {}
    w = res.get("winner") if isinstance(res.get("winner"), dict) else {}
    act = row.get("actual") if isinstance(row.get("actual"), dict) else {}
    return res.get("trusted") is False or "untrusted" in (act.get("decision"), w.get("real_decision"), row.get("decision"))


def dedupe_abtest(rows: List[Tuple[Dict[str, Any], str, str]]) -> Tuple[List[Tuple[Dict[str, Any], str, str]], int]:
    """`abtest score` appends a row on every call. Rows of kind abtest_score for the same run, lock and real result
    count once: the latest replaces the earlier ones. Other rows pass through."""
    latest: Dict[str, Tuple[str, int]] = {}
    for i, (r, _, _) in enumerate(rows):
        if r.get("kind") == "abtest_score":
            key = fl.sha({"run": r.get("run"), "lock": r.get("lock_sha256"), "actual": r.get("actual")})
            latest[key] = max(latest.get(key, ("", -1)), (str(r.get("scored_at") or ""), i))
    keep = {i for _, i in latest.values()}
    out = [x for i, x in enumerate(rows) if x[0].get("kind") != "abtest_score" or i in keep]
    return out, len(rows) - len(out)


def from_abtest(row: Dict[str, Any], run_hint: str, notes: List[str], where: str) -> Tuple[List[Dict[str, Any]], Optional[Tuple[str, Dict, Dict]]]:
    """A/B test scores from the abtest branch, whatever their exact shape: arms with simulated and real rates, a
    predicted and an actual winner, or one simulated and one real rate. Anything else is skipped with a note. A score
    against an untrusted real result (failed sample ratio check) is never a comparison; build() counts it apart."""
    run = str(row.get("run") or (row.get("run_dir") and os.path.basename(str(row["run_dir"]))) or run_hint or "?")
    if untrusted(row):
        notes.append(f"left out an A/B test score for {run} in {where}: the real result failed the sample ratio check")
        return [], None
    kind = _abtest_type(row)
    pre = bool(row.get("locked") or row.get("lock_sha256"))     # a ledger row's own sha256 is not a lock
    src = "A/B test score" + (" (locked before the real result)" if pre else "")
    res = row.get("result") if isinstance(row.get("result"), dict) else row
    arms = res.get("arms") or res.get("variants")
    out: List[Dict[str, Any]] = []
    if isinstance(arms, list) and len(arms) >= 2 and all(isinstance(a, dict) for a in arms):
        ids = [str(a.get("id") or a.get("key") or a.get("name") or i) for i, a in enumerate(arms)]
        sim = {i: _arm_val(a, "sim") for i, a in zip(ids, arms)}
        real = {i: _arm_val(a, "real") for i, a in zip(ids, arms)}
        both = [i for i in ids if sim[i] is not None and real[i] is not None]
        if len(both) >= 2:
            so = fl._order_from_rates({i: sim[i] for i in both})
            ro = fl._order_from_rates({i: real[i] for i in both})
            c = _comparison(kind, run, src, pre, f"winner of {len(both)} arms", winner_hit=so[0] == ro[0],
                            spearman=fl.spearman(so, ro) if len(both) >= 3 else None,
                            pair_errors=[round(sim[i] - real[i], 2) for i in both],
                            pair_ratios=[round(sim[i] / real[i], 3) for i in both if real[i]])
            c["simulated"], c["real"] = so[0], ro[0]
            c["how_far"] = f"simulated winner {so[0]}, real winner {ro[0]}"
            out.append(c)
            return out, (run, {i: sim[i] for i in both}, {i: real[i] for i in both})
    w = res.get("winner") if isinstance(res.get("winner"), dict) else {}
    pw = w.get("simulated") or res.get("predicted_winner") or res.get("sim_winner") or res.get("simulated_winner")
    aw = w.get("real") or res.get("actual_winner") or res.get("real_winner")
    hit = w.get("match") if isinstance(w.get("match"), bool) else (
        res.get("winner_hit") if isinstance(res.get("winner_hit"), bool) else (res.get("top_hit") if isinstance(res.get("top_hit"), bool) else None))
    if hit is None and pw and aw:
        hit = str(pw) == str(aw)
    if hit is not None:
        c = _comparison(kind, run, src, pre, "test winner", winner_hit=hit, spearman=_num(res.get("spearman")))
        c["simulated"], c["real"] = pw, aw
        c["how_far"] = f"simulated winner {pw}, real winner {aw}" if pw and aw else c["how_far"]
        out.append(c)
    s, r = _rate_points(_first(res, "sim_rate", "simulated_rate")), _rate_points(_first(res, "real_rate", "actual_rate"))
    if s is not None and r is not None:
        out.append(_comparison("price" if kind == "price" else "survey_rate", run, src, pre, "test rate", simulated=s, real=r))
    if not out:
        notes.append(f"skipped an A/B test row in {where}: unknown shape (keys {', '.join(sorted(row)[:8])})")
    return out, None


# --------------------------------------------------------------------------
# summaries
# --------------------------------------------------------------------------

def _median(xs: Iterable[Optional[float]]) -> Optional[float]:
    v = [float(x) for x in xs if x is not None]
    return round(statistics.median(v), 2) if v else None


def summarize_type(kind: str, comps: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(comps)
    out: Dict[str, Any] = {"type": kind, "label": LABELS[kind], "n": n, "runs": sorted({c["run"] for c in comps}),
                           "preregistered": sum(1 for c in comps if c["preregistered"])}
    if n < MIN_N:
        out.update(judged=False, reading=(f"too few to judge ({n} comparison{'s' if n != 1 else ''}; {MIN_N} needed)"
                                          if n else "no comparisons yet"),
                   winner_hit=None, median_abs_error_points=None, median_ratio=None, median_spearman=None, misses=None)
        return out
    winners = [c for c in comps if c["winner_hit"] is not None]
    errs = [abs(e) for c in comps for e in ([c["error_points"]] if c["error_points"] is not None else c["pair_errors"])]
    ratios = [x for c in comps for x in ([c["ratio"]] if c["ratio"] is not None else c["pair_ratios"])]
    rhos = [c["spearman"] for c in comps if c["spearman"] is not None]
    judged = [c for c in comps if c["miss"] is not None]
    misses = sum(1 for c in judged if c["miss"])
    out.update(judged=True,
               winner_hit=wilson(sum(1 for c in winners if c["winner_hit"]), len(winners)) if winners else None,
               median_abs_error_points=_median(errs), median_ratio=_median(ratios),
               median_spearman=_median(rhos), n_spearman=len(rhos),
               misses=wilson(misses, len(judged)) if judged else None)
    bits = []
    if out["winner_hit"]:
        w = out["winner_hit"]
        bits.append(f"the simulated winner was the real winner in {w['k']} of {w['n']} ({w['pct']:g}%, 95% interval "
                    f"{w['lo']:g}-{w['hi']:g}%)")
    if out["median_abs_error_points"] is not None:
        bits.append(f"simulated numbers were a median {out['median_abs_error_points']:g} points from real"
                    + (f" (simulated/real ratio {out['median_ratio']:g})" if out["median_ratio"] is not None else ""))
    if out["misses"]:
        bits.append(f"{out['misses']['k']} of {out['misses']['n']} were misses")
    out["reading"] = f"{LABELS[kind]}, {n} comparisons: " + "; ".join(bits) + "."
    return out


def positivity_lean(comps: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Mean signed error (simulated minus real, points) over rate comparisons. Positive: the panel was more positive
    than reality. Flagged when the 95% bootstrap interval excludes 0."""
    errs = [c["error_points"] for c in comps if c["type"] in LEVEL_TYPES and c["error_points"] is not None]
    errs += [e for c in comps if c["type"] in ("split_winner", "price") for e in c["pair_errors"]]
    n = len(errs)
    out: Dict[str, Any] = {"n": n, "unit": "percentage points, simulated minus real"}
    if n < MIN_N:
        out.update(judged=False, mean=None, ci95=None, flag=False,
                   reading=f"too few to judge ({n} rate comparison{'s' if n != 1 else ''}; {MIN_N} needed)")
        return out
    mean = sum(errs) / n
    ci = bench.bootstrap_ci(errs, salt="scorecard-lean")
    flag = bool(ci) and (ci[0] > 0 or ci[1] < 0)
    direction = "more positive" if mean > 0 else "less positive"
    out.update(judged=True, mean=round(mean, 2), ci95=ci, flag=flag,
               reading=(f"Across {n} rate comparisons the simulated panel was {abs(mean):.1f} points {direction} than real "
                        f"people on average (95% interval {ci[0]:+.1f} to {ci[1]:+.1f}). "
                        + ("The interval excludes 0: treat simulated rates as " + ("too high." if mean > 0 else "too low.")
                           if flag else "The interval includes 0: no clear lean yet.")))
    return out


def too_alike(verdicts: List[Tuple[str, str]]) -> Dict[str, Any]:
    checked = [(run, v) for run, v in verdicts if v and v != "not checked"]
    n = len(checked)
    k = sum(1 for _, v in checked if v == "too alike")
    out: Dict[str, Any] = {"n": n, "too_alike": k, "runs": [run for run, v in checked if v == "too alike"],
                           "verdicts": dict(checked)}
    if n < MIN_N:
        out.update(judged=False, share=None,
                   reading=f"too few to judge ({n} calibration{'s' if n != 1 else ''} with a spread verdict; {MIN_N} needed)")
        return out
    w = wilson(k, n)
    out.update(judged=True, share=w,
               reading=(f"{k} of {n} calibrations found simulated answers too alike ({w['pct']:g}%, 95% interval "
                        f"{w['lo']:g}-{w['hi']:g}%)."))
    return out


def subgroup_gap(pairs: List[Tuple[str, Dict, Dict]]) -> Dict[str, Any]:
    """Simulated / real spread (SD) of audience rates where both sides have two or more audiences. Above 1: the
    panel makes audiences look more different than they are."""
    rows = []
    for run, sim, real in pairs:
        keys = [k for k in sim if _num(sim.get(k)) is not None and _num(real.get(k)) is not None]
        if len(keys) < 2:
            continue
        sd_s = statistics.pstdev([float(sim[k]) for k in keys])
        sd_r = statistics.pstdev([float(real[k]) for k in keys])
        rows.append({"run": run, "audiences": len(keys), "sd_simulated": round(sd_s, 2), "sd_real": round(sd_r, 2),
                     "ratio": round(sd_s / sd_r, 3) if sd_r > 1e-9 else None})
    ratios = [r["ratio"] for r in rows if r["ratio"] is not None]
    out: Dict[str, Any] = {"n": len(ratios), "rows": rows}
    if len(ratios) < MIN_N:
        out.update(judged=False, median_ratio=None,
                   reading=f"too few to judge ({len(ratios)} run{'s' if len(ratios) != 1 else ''} with audience rates on both sides; {MIN_N} needed)")
        return out
    med = statistics.median(ratios)
    out.update(judged=True, median_ratio=round(med, 3), ci95=bench.bootstrap_ci(ratios, salt="scorecard-gap"),
               reading=(f"Across {len(ratios)} runs the gaps between simulated audiences were {med:.2f} times the real gaps"
                        + (" (the panel exaggerates audience differences)." if med > 1.2 else
                           " (the panel understates audience differences)." if med < 0.8 else " (about right).")))
    return out


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def build(runs_dir: str = "mirofish_runs", ledger: Optional[str] = None) -> Dict[str, Any]:
    notes: List[str] = []
    comps: List[Dict[str, Any]] = []
    seg_pairs: List[Tuple[str, Dict, Dict]] = []
    spreads: List[Tuple[str, str]] = []
    counts = {"ledger_scores": 0, "backtests": 0, "calibrations": 0, "abtests": 0, "abtests_untrusted": 0}
    ab_rows: List[Tuple[Dict[str, Any], str, str]] = []
    ledger = ledger or os.path.join(runs_dir, "forecast_ledger.jsonl")
    pending = 0
    if os.path.isfile(ledger):
        rows = _read_jsonl(ledger, notes)
        lc, lp, pending = from_ledger(rows, notes)
        bass_scored = {r.get("sha256") for r in rows if r.get("kind") == "bass_score"}
        pending += sum(1 for r in rows if r.get("kind") == "bass_lock" and r.get("sha256") not in bass_scored)
        comps += lc
        seg_pairs += lp
        counts["ledger_scores"] = len({r.get("sha256") for r in rows if r.get("kind") == "score"})
        for r in rows:
            if r.get("kind") in ("abtest", "abtest_score"):
                ab_rows.append((r, "", ledger))
            elif r.get("kind") in ("bass_lock", "bass_score"):
                pass                                  # launch curves are scored in bass.py, not counted here
            elif r.get("kind") not in ("lock", "score", "abtest", "abtest_score"):
                notes.append(f"skipped a ledger row of kind '{r.get('kind')}': unknown kind")
    else:
        notes.append(f"no forecast ledger at {ledger}")
    if not os.path.isdir(runs_dir):
        notes.append(f"no runs folder at {runs_dir}")
        names: List[str] = []
    else:
        names = sorted(d for d in os.listdir(runs_dir) if os.path.isdir(os.path.join(runs_dir, d)))
    ab_files = [(os.path.join(runs_dir, "abtest_scores.jsonl"), "")] + \
               [(os.path.join(runs_dir, d, "abtest_scores.jsonl"), d) for d in names]
    for run in names:
        base = os.path.join(runs_dir, run)
        p = os.path.join(base, "backtest.json")
        if os.path.isfile(p):
            bt = _read_json(p, notes)
            if bt is not None:
                got = from_backtest(run, bt, notes, p)
                comps += got
                counts["backtests"] += 1 if got else 0
        p = os.path.join(base, "calibration.json")
        if os.path.isfile(p):
            cal = _read_json(p, notes)
            if cal is not None:
                got, sp, verdict = from_calibration(run, cal, notes, p)
                comps += got
                if sp:
                    seg_pairs.append(sp)
                if verdict:
                    spreads.append((run, verdict))
                counts["calibrations"] += 1 if (got or verdict) else 0
    for path, hint in ab_files:
        if os.path.isfile(path):
            ab_rows += [(r, hint, path) for r in _read_jsonl(path, notes)]
    ab_rows, repeats = dedupe_abtest(ab_rows)
    if repeats:
        notes.append(f"kept the latest A/B test score per run and real result; {repeats} repeated "
                     f"score{'s' if repeats != 1 else ''} left out")
    for r, hint, where in ab_rows:
        if untrusted(r):                       # shown as a labelled count, never in a rate
            counts["abtests_untrusted"] += 1
            continue
        ac, _ = from_abtest(r, hint, notes, where)     # arm spreads are not audience spreads
        comps += ac
        counts["abtests"] += 1 if ac else 0

    types = {k: summarize_type(k, [c for c in comps if c["type"] == k]) for k, _ in TYPES}
    misses = sorted([c for c in comps if c.get("miss")], key=lambda c: -(c.get("miss_size") or 0))
    bias = {"positivity_lean": positivity_lean(comps), "too_alike": too_alike(spreads), "subgroup_gap": subgroup_gap(seg_pairs)}
    pre = sum(1 for c in comps if c["preregistered"])
    judged = [c for c in comps if c.get("miss") is not None]
    out = {
        "version": VERSION, "made_at": _now(), "runs_dir": os.path.abspath(runs_dir), "ledger": os.path.abspath(ledger),
        "label": "every number compares a simulated result with a real one",
        "n_comparisons": len(comps), "n_runs": len({c["run"] for c in comps}), "preregistered": pre,
        "misses": wilson(sum(1 for c in judged if c["miss"]), len(judged)) if judged else None,
        "pending_forecasts": pending, "sources": counts, "types": types, "bias": bias,
        "largest_misses": [{k: c.get(k) for k in ("run", "type", "what", "simulated", "real", "error_points", "spearman",
                                                     "how_far", "source", "miss_size")} for c in misses[:10]],
        "miss_size_rule": ("0-1: rate misses are |error| / 20 points (capped at 1); a wrong winner is (1 - rank "
                           "correlation) / 2, or 0.5 when there is no correlation"),
        "rules": {"min_n": MIN_N, "miss_points": MISS_POINTS,
                  "forecast_ledger_tolerance": "locked value; 5 points for legacy locks"},
        "comparisons": comps, "notes": notes,
    }
    out["shows"], out["cannot_show"] = _readings(out)
    return out


def _readings(sc: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    shows, cannot = [], []
    n = sc["n_comparisons"]
    if n:
        m = sc["misses"]
        shows.append(f"{n} simulated-vs-real comparisons across {sc['n_runs']} run{'s' if sc['n_runs'] != 1 else ''}"
                     + (f"; {m['k']} of {m['n']} were misses." if m else "."))
    for t in sc["types"].values():
        if t["judged"]:
            shows.append(t["reading"])
    for b in sc["bias"].values():
        if b.get("judged"):
            shows.append(b["reading"])
    if not shows:
        shows.append("Nothing yet: no run has been compared with real results.")
    too_few = [t["label"] for t in sc["types"].values() if not t["judged"]]
    if too_few:
        cannot.append("Too few to judge: " + ", ".join(too_few) + f" (each needs {MIN_N} comparisons).")
    for b, label in (("positivity_lean", "Positivity lean"), ("too_alike", "Too alike"), ("subgroup_gap", "Audience gap error")):
        if not sc["bias"][b].get("judged"):
            cannot.append(f"{label}: {sc['bias'][b]['reading'].rstrip('.')}.")
    post = [c for c in sc["comparisons"] if not c["preregistered"]]
    if post:
        kinds = sorted({c["source"].split(" (")[0] for c in post})
        cannot.append(f"{len(post)} of {n} comparisons were not locked before the real result was known ({', '.join(kinds)}). "
                      "Only locked forecasts rule out hindsight.")
    if sc["sources"].get("abtests_untrusted"):
        k = sc["sources"]["abtests_untrusted"]
        cannot.append(f"Untrusted A/B test scores: {k} (the real result failed the sample ratio check). They are left "
                      "out of every rate above.")
    if sc["pending_forecasts"]:
        cannot.append(f"{sc['pending_forecasts']} locked forecast{'s are' if sc['pending_forecasts'] != 1 else ' is'} "
                      "not scored yet.")
    cannot.append("A hit rate here describes these runs only. Read it with its n and interval, never as general accuracy.")
    return shows, cannot


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, list):
        return " > ".join(map(str, v[:4])) + (" ..." if len(v) > 4 else "")
    return str(v)


def markdown(sc: Dict[str, Any]) -> str:
    L = ["# Track record: simulated vs real", "",
         f"Made {sc['made_at'][:10]} from {sc['n_comparisons']} comparisons. Every number compares a simulated result "
         "with a real one. Misses stay in.", "", "## What the record shows", ""]
    L += [f"- {s}" for s in sc["shows"]]
    L += ["", "## What it can't show yet", ""] + [f"- {s}" for s in sc["cannot_show"]]
    L += ["", "## By test type", "",
          "| Test type | Comparisons | Simulated winner = real winner | Median error (points) | Median simulated/real | Median rank correlation | Misses |",
          "|---|---|---|---|---|---|---|"]
    for t in sc["types"].values():
        if not t["judged"]:
            L.append(f"| {t['label']} | {t['n']} | {t['reading']} | | | | |")
            continue
        w, m = t["winner_hit"], t["misses"]
        L.append(f"| {t['label']} | {t['n']} | "
                 + (f"{w['k']} of {w['n']} ({w['pct']:g}%, 95% {w['lo']:g}-{w['hi']:g}%)" if w else "-")
                 + f" | {_fmt(t['median_abs_error_points'])} | {_fmt(t['median_ratio'])} | {_fmt(t['median_spearman'])} | "
                 + (f"{m['k']} of {m['n']}" if m else "-") + " |")
    L += ["", "## Bias checks (simulated vs real)", ""]
    for key, label in (("positivity_lean", "Positivity lean"), ("too_alike", "Too alike"), ("subgroup_gap", "Audience gap error")):
        b = sc["bias"][key]
        L.append(f"- {label}: {b['reading'].rstrip('.')}." + (" Flagged." if b.get("flag") else ""))
    L += ["", "## Largest misses", ""]
    if sc["largest_misses"]:
        L += ["| Run | Test | What | How far off | Source |", "|---|---|---|---|---|"]
        for c in sc["largest_misses"]:
            L.append(f"| {c['run']} | {LABELS.get(c['type'], c['type'])} | {c['what']} | {c['how_far']} | {c['source']} |")
    else:
        L.append("No misses recorded" + (" yet." if not sc["n_comparisons"] else f" in {sc['n_comparisons']} comparisons."))
    L += ["", "## Every comparison", "", "| Run | Test | Simulated | Real | Result | Source |", "|---|---|---|---|---|---|"]
    for c in sc["comparisons"]:
        res = "miss" if c.get("miss") else "hit" if c.get("miss") is False else "-"
        L.append(f"| {c['run']} | {LABELS.get(c['type'], c['type'])} | {_fmt(c.get('simulated_order') or c['simulated'])} | "
                 f"{_fmt(c.get('real_order') or c['real'])} | {res} | {c['source']} |")
    if sc["notes"]:
        L += ["", "## Skipped", ""] + [f"- {x}" for x in sc["notes"]]
    L += ["", f"Rules: forecast-ledger rate misses exceed their locked tolerance (5 points for legacy locks); "
              f"other rate misses exceed {MISS_POINTS:g} points; a wrong winner is a miss; "
              f"fewer than {MIN_N} comparisons is too few to judge. Intervals are 95% (Wilson for shares, bootstrap for means)."]
    return "\n".join(L) + "\n"


def write(sc: Dict[str, Any], out: str) -> Dict[str, str]:
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(sc, f, ensure_ascii=False, indent=2)
    md = os.path.splitext(out)[0] + ".md"
    with open(md, "w", encoding="utf-8") as f:
        f.write(markdown(sc))
    return {"json": os.path.abspath(out), "markdown": os.path.abspath(md)}
