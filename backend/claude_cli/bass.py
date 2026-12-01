"""Bass diffusion launch curve from the simulated social rounds (simulated, a planning shape, not a sales forecast).

Adoption per round: the first round in which a simulated person did something positive about the launch. That means
posting, quoting or commenting with positive sentiment (`feed_story.json`), or liking or reposting a brand post
(`actions.json`). Rounds with no new adopters count as zeros, up to the last round in `timeline.json`. An
`adoption.json` in the run (`{"new_adopters": [..per round..]}`) or a `series` argument replaces that reading.

Fit: the Bass model (Bass 1969), cumulative F(t) = (1 - e^-(p+q)t) / (1 + (q/p) e^-(p+q)t) and new adopters per
period n_t = m (F(t) - F(t-1)). It is fitted by nonlinear least squares on n_t (Srinivasan & Mason 1986): m is solved
in closed form for each (p, q) and capped at the panel size, a log-spaced grid over (p, q) finds the start, and
Nelder-Mead polishes it. A wild bootstrap over rounds (seeded) gives 95% intervals for p, q, the adoption share
and the projected curve.

Projection: the adoption share m / panel size times `market_size` people, over `periods` periods, with one round read
as one period (an assumption the output states). The curve can be locked into the forecast ledger
(`forecast_ledger.py` format: bass_lock.json in the run, SHA-256, a `bass_lock` ledger row) and scored later against
real sales with `score`. Stdlib only, no model calls.
"""

from __future__ import annotations

import json
import math
import os
import random
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import forecast_ledger as fl

VERSION = 1
BOOTSTRAP = 200
SEED = 7
SIM_UNIT = "simulated people"
POSITIVE_ACTIONS = ("LIKE_POST", "REPOST")
LABEL = ("Simulated launch curve: fitted to how simulated people took up the product over the social rounds. It is a "
         "planning shape, not a sales forecast. One round is read as one period, which is an assumption.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: str) -> Optional[Any]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------
# the model
# --------------------------------------------------------------------------

def bass_F(t: float, p: float, q: float) -> float:
    """Cumulative share adopted by time t."""
    if t <= 0:
        return 0.0
    e = math.exp(-(p + q) * t)
    return (1 - e) / (1 + (q / p) * e)


def new_adopters(p: float, q: float, m: float, periods: int) -> List[float]:
    return [m * (bass_F(t, p, q) - bass_F(t - 1, p, q)) for t in range(1, periods + 1)]


def peak(p: float, q: float) -> Optional[float]:
    """Time of the sales peak, ln(q/p) / (p + q); None when q <= p (sales fall from the start)."""
    return math.log(q / p) / (p + q) if q > p else None


def _profile_m(y: Sequence[float], g: Sequence[float], lo: float, hi: Optional[float]) -> float:
    sg = sum(x * x for x in g)
    m = sum(a * b for a, b in zip(y, g)) / sg if sg > 0 else lo
    m = max(m, lo)
    return min(m, hi) if hi else m


def _sse(lp: float, lq: float, y: Sequence[float], m_lo: float, m_hi: Optional[float]) -> Tuple[float, float]:
    p, q = math.exp(lp), math.exp(lq)
    g = new_adopters(p, q, 1.0, len(y))
    m = _profile_m(y, g, m_lo, m_hi)
    return sum((a - m * b) ** 2 for a, b in zip(y, g)), m


def nelder_mead(f: Callable[[List[float]], float], x0: List[float], step: float = 0.3, iters: int = 400,
                tol: float = 1e-12) -> List[float]:
    """Plain Nelder-Mead (reflection 1, expansion 2, contraction 0.5, shrink 0.5)."""
    n = len(x0)
    pts = [list(x0)] + [[x0[j] + (step if j == i else 0.0) for j in range(n)] for i in range(n)]
    vals = [f(x) for x in pts]
    for _ in range(iters):
        order = sorted(range(n + 1), key=lambda i: vals[i])
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) <= tol * (abs(vals[0]) + tol):
            break
        c = [sum(p[j] for p in pts[:-1]) / n for j in range(n)]
        xr = [c[j] + (c[j] - pts[-1][j]) for j in range(n)]
        fr = f(xr)
        if fr < vals[0]:
            xe = [c[j] + 2 * (c[j] - pts[-1][j]) for j in range(n)]
            fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = [c[j] + 0.5 * (pts[-1][j] - c[j]) for j in range(n)]
            fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                for i in range(1, n + 1):
                    pts[i] = [pts[0][j] + 0.5 * (pts[i][j] - pts[0][j]) for j in range(n)]
                    vals[i] = f(pts[i])
    best = min(range(n + 1), key=lambda i: vals[i])
    return pts[best]


def fit(y: Sequence[float], cap: Optional[float] = None, grid: int = 25) -> Dict[str, float]:
    """Least-squares Bass fit to new adopters per period. cap: the most people who could adopt (the panel size)."""
    y = [float(v) for v in y]
    m_lo = sum(y)
    lps = [math.log(1e-4) + i * (math.log(0.9) - math.log(1e-4)) / (grid - 1) for i in range(grid)]
    lqs = [math.log(1e-3) + i * (math.log(3.0) - math.log(1e-3)) / (grid - 1) for i in range(grid)]
    best = min(((lp, lq) for lp in lps for lq in lqs), key=lambda x: _sse(x[0], x[1], y, m_lo, cap)[0])
    lp, lq = nelder_mead(lambda x: _sse(x[0], x[1], y, m_lo, cap)[0], list(best))
    sse, m = _sse(lp, lq, y, m_lo, cap)
    p, q = math.exp(lp), math.exp(lq)
    mean = sum(y) / len(y)
    sst = sum((v - mean) ** 2 for v in y)
    return {"p": p, "q": q, "m": m, "sse": sse, "r2": 1 - sse / sst if sst > 0 else None,
            "m_at_cap": bool(cap) and abs(m - cap) < 1e-9}


def _pct(xs: List[float], q: float) -> float:
    s = sorted(xs)
    k = (len(s) - 1) * q
    f = math.floor(k)
    return s[f] if f == len(s) - 1 else s[f] + (s[f + 1] - s[f]) * (k - f)


def bootstrap(y: Sequence[float], est: Dict[str, float], cap: Optional[float], reps: int = BOOTSTRAP,
              seed: int = SEED) -> List[Dict[str, float]]:
    """Wild bootstrap over rounds: each round keeps its own residual, with a random sign (Rademacher) and inflated by
    sqrt(T / (T - 3)) for the three fitted parameters, so rounds with more adopters keep their larger noise. The
    fitted adopters plus that residual (never below zero) are refitted each time."""
    fitted = new_adopters(est["p"], est["q"], est["m"], len(y))
    infl = math.sqrt(len(y) / (len(y) - 3)) if len(y) > 3 else 1.0
    res = [(a - b) * infl for a, b in zip(y, fitted)]
    rng = random.Random(seed)
    out = []
    for _ in range(reps):
        ys = [max(0.0, f + r * (1 if rng.random() < 0.5 else -1)) for f, r in zip(fitted, res)]
        if sum(ys) <= 0:
            continue
        out.append(fit(ys, cap, grid=12))
    return out


# --------------------------------------------------------------------------
# reading a run
# --------------------------------------------------------------------------

def adoption(run_dir: str) -> Dict[str, Any]:
    """New simulated adopters per round, how they were counted, and the panel size."""
    summary = _read(os.path.join(run_dir, "summary.json")) or {}
    own = _read(os.path.join(run_dir, "adoption.json"))
    rounds_tl = []
    tl = _read(os.path.join(run_dir, "timeline.json"))
    if isinstance(tl, list):
        rounds_tl = [int(r["round_num"]) for r in tl if isinstance(r, dict) and isinstance(r.get("round_num"), int)]
    panel = summary.get("agents") if isinstance(summary.get("agents"), int) else None
    if isinstance(own, dict) and isinstance(own.get("new_adopters"), list):
        series = [float(x) for x in own["new_adopters"]]
        return {"series": series, "rounds": list(range(len(series))), "source": "adoption.json in the run",
                "panel": own.get("panel") or panel, "people": None}
    fs = _read(os.path.join(run_dir, "feed_story.json"))
    if not isinstance(fs, dict) or not isinstance(fs.get("platforms"), dict):
        raise ValueError("this run has no feed_story.json to read adoption from (run the social rounds and export "
                         "first, or put adoption.json in the run)")
    people = fs.get("people") if isinstance(fs.get("people"), dict) else {}
    personas = {str(k) for k, v in people.items() if isinstance(v, dict) and v.get("kind") == "persona"}
    first: Dict[str, int] = {}
    why: Dict[str, str] = {}
    brand_names, brand_ids = set(), set()

    def mark(agent: Any, rnd: Any, how: str) -> None:
        if agent is None or not isinstance(rnd, int):
            return
        a = str(agent)
        if personas and a not in personas:
            return
        if a not in first or rnd < first[a]:
            first[a], why[a] = rnd, how

    for plat in fs["platforms"].values():
        for post in (plat.get("posts") or []) if isinstance(plat, dict) else []:
            if not isinstance(post, dict):
                continue
            author = post.get("author") or {}
            if post.get("is_brand"):
                brand_names.add(author.get("name"))
                brand_ids.add(str(author.get("agent_id")))
            elif author.get("kind") == "persona" and post.get("sentiment") == "pos":
                mark(author.get("agent_id"), post.get("round"), "positive post")
            for c in post.get("comments") or []:
                ca = (c or {}).get("author") or {}
                if ca.get("kind") == "persona" and c.get("sentiment") == "pos":
                    mark(ca.get("agent_id"), c.get("round"), "positive comment")
    for b in fs.get("brand_posts") or []:
        if isinstance(b, dict):
            brand_names.add((b.get("author") or {}).get("name"))
    acts = _read(os.path.join(run_dir, "actions.json"))
    acts = acts.get("actions") if isinstance(acts, dict) else acts
    for a in acts if isinstance(acts, list) else []:
        if not isinstance(a, dict) or a.get("action_type") not in POSITIVE_ACTIONS or str(a.get("agent_id")) in brand_ids:
            continue
        args = a.get("action_args") or {}
        target = args.get("post_author_name") or args.get("original_author_name")
        if target and target in brand_names:
            mark(a.get("agent_id"), a.get("round_num"), "liked or reposted a brand post")
    seen = rounds_tl + list(first.values())                  # the real rounds; 0 only when there are none
    last = max(seen) if seen else 0
    start = min(seen) if seen else 0
    series = [0.0] * (last - start + 1)
    for r in first.values():
        series[r - start] += 1
    counts: Dict[str, int] = {}
    for h in why.values():
        counts[h] = counts.get(h, 0) + 1
    return {"series": series, "rounds": list(range(start, last + 1)),
            "source": "first positive act per simulated person (feed_story.json, actions.json)",
            "panel": panel or (len(personas) or None), "people": len(first), "how": counts}


# --------------------------------------------------------------------------
# the analysis
# --------------------------------------------------------------------------

def analyze(run_dir: Optional[str] = None, series: Optional[Sequence[float]] = None, panel: Optional[int] = None,
            market_size: Optional[float] = None, periods: int = 52, reps: int = BOOTSTRAP, seed: int = SEED) -> Dict[str, Any]:
    if series is None:
        if not run_dir:
            raise ValueError("give a run folder or a series of new adopters per round")
        a = adoption(run_dir)
    else:
        a = {"series": [float(x) for x in series], "rounds": list(range(len(series))), "source": "series you supplied",
             "panel": panel, "people": None}
    y = a["series"]
    cap = float(panel or a.get("panel") or 0) or None
    if len(y) < 4:
        raise ValueError(f"a Bass fit needs at least 4 rounds; this run has {len(y)}")
    if sum(y) < 3:
        raise ValueError(f"a Bass fit needs at least 3 simulated adopters; this run has {int(sum(y))}")
    if cap and sum(y) > cap:
        cap = None
    est = fit(y, cap)
    boots = bootstrap(y, est, cap, reps, seed)
    share = est["m"] / cap if cap else None
    scale = (market_size * share) if (market_size and share) else None
    unit = "people in the market" if scale else SIM_UNIT
    m_proj = scale or est["m"]

    def ci(key: str, f: Callable[[Dict[str, float]], Optional[float]] = None) -> Optional[List[float]]:
        vals = [f(b) if f else b[key] for b in boots]
        vals = [v for v in vals if v is not None]
        return [round(_pct(vals, 0.025), 6), round(_pct(vals, 0.975), 6)] if len(vals) >= 20 else None

    curve = []
    band_new = [[] for _ in range(periods)]
    band_cum = [[] for _ in range(periods)]
    for b in boots:
        mb = (market_size * b["m"] / cap) if scale else b["m"]
        cum = 0.0
        for i, n in enumerate(new_adopters(b["p"], b["q"], mb, periods)):
            cum += n
            band_new[i].append(n)
            band_cum[i].append(cum)
    cum = 0.0
    for i, n in enumerate(new_adopters(est["p"], est["q"], m_proj, periods)):
        cum += n
        row = {"period": i + 1, "new": round(n, 2), "cumulative": round(cum, 2)}
        if len(band_cum[i]) >= 20:
            row["new_95"] = [round(_pct(band_new[i], 0.025), 2), round(_pct(band_new[i], 0.975), 2)]
            row["cumulative_95"] = [round(_pct(band_cum[i], 0.025), 2), round(_pct(band_cum[i], 0.975), 2)]
        curve.append(row)
    pk = peak(est["p"], est["q"])
    fitted = new_adopters(est["p"], est["q"], est["m"], len(y))
    return {
        "version": VERSION, "evidence": "simulated", "label": LABEL, "made_at": _now(),
        "run": os.path.basename(os.path.abspath(run_dir)) if run_dir else None,
        "adoption": {"source": a["source"], "rounds": a["rounds"], "new_adopters": y,
                     "cumulative": [sum(y[:i + 1]) for i in range(len(y))], "people": a.get("people"),
                     "panel": int(cap) if cap else None, "how": a.get("how"),
                     "fitted_new": [round(v, 3) for v in fitted]},
        "fit": {"p": round(est["p"], 6), "q": round(est["q"], 6), "m": round(est["m"], 3),
                "adoption_share": round(share, 4) if share is not None else None, "r2": round(est["r2"], 4)
                if est["r2"] is not None else None, "m_at_panel_size": est["m_at_cap"],
                "method": ("nonlinear least squares on new adopters per round: m in closed form, capped at the panel; "
                           "log grid over p and q, then Nelder-Mead"),
                "p_95": ci("p"), "q_95": ci("q"),
                "adoption_share_95": ci("m", (lambda b: b["m"] / cap) if cap else None) if cap else None,
                "bootstrap": {"reps": len(boots), "seed": seed, "kind": "wild bootstrap over rounds"},
                "peak_period": round(pk, 2) if pk is not None else None},
        "projection": {"market_size": market_size, "periods": periods, "unit": unit, "ultimate_adopters": round(m_proj, 2),
                       "round_is_one_period": True, "curve": curve,
                       "note": ("Scaled by the simulated adoption share times your market size." if scale else
                                "In simulated people: give market_size to scale it (needs the panel size).")},
        "does_not_show": [
            "It does not forecast sales: simulated people over a few rounds are not a market over months.",
            "The time scale is assumed: one simulated round is read as one period.",
            "p (outside influence) and q (word of mouth) come from simulated posts and likes, which run more social "
            "than real buyers; treat q as an upper end.",
            "Few rounds make wide intervals; read the bootstrap band, not the line."]}


# --------------------------------------------------------------------------
# lock and score (forecast ledger)
# --------------------------------------------------------------------------

def lock(res: Dict[str, Any], run_dir: str, ledger: str, note: str = "", outcome_due: str = "") -> Dict[str, Any]:
    """bass_lock.json in the run (SHA-256 over canonical JSON) and a bass_lock row in the ledger. Once per run."""
    path = os.path.join(run_dir, "bass_lock.json")
    if os.path.exists(path):
        raise ValueError(f"{path} already exists: a launch curve is locked once. Score it, or copy the run to lock again.")
    proj = res["projection"]
    pred = {"evidence": "simulated", "p": res["fit"]["p"], "q": res["fit"]["q"],
            "adoption_share": res["fit"]["adoption_share"], "market_size": proj["market_size"], "unit": proj["unit"],
            "periods": proj["periods"], "cumulative": [r["cumulative"] for r in proj["curve"]],
            "cumulative_95": [r.get("cumulative_95") for r in proj["curve"]]}
    body = {"version": VERSION, "kind": "bass", "run": res.get("run") or os.path.basename(os.path.abspath(run_dir)),
            "locked_at": _now(), "note": note[:500], "outcome_due": outcome_due[:40], "prediction": pred}
    digest = fl.sha(body)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({**body, "sha256": digest}, f, ensure_ascii=False, indent=2)
    entry = {"kind": "bass_lock", "id": digest[:12], "sha256": digest, "run": body["run"], "locked_at": body["locked_at"],
             "outcome_due": body["outcome_due"], "prediction": {k: pred[k] for k in ("p", "q", "adoption_share",
                                                                                      "market_size", "unit", "periods")}}
    fl._append(ledger, entry)
    return {**entry, "file": os.path.abspath(path), "ledger": os.path.abspath(ledger)}


def score(run_dir: str, actual: Dict[str, Any], ledger: str, source: str = "") -> Dict[str, Any]:
    """Real adopters or sales per period ({cumulative: [...]} or {per_period: [...]}) against the locked curve:
    error per period, mean absolute percentage error of the cumulative and whether it stayed inside the band."""
    path = os.path.join(run_dir, "bass_lock.json")
    locked = _read(path)
    if not isinstance(locked, dict):
        raise ValueError(f"no bass_lock.json in {run_dir}: lock the curve first")
    digest = locked.pop("sha256", None)
    if fl.sha(locked) != digest:
        raise ValueError("bass_lock.json no longer matches its hash: it was edited after locking")
    lp = locked.get("prediction") or {}
    unit = lp.get("unit") or ("people in the market" if lp.get("market_size") else SIM_UNIT)
    if unit == SIM_UNIT:
        raise ValueError("this curve was locked in simulated people (no market size), so it cannot be scored against "
                         "real sales: the counts are on different scales. Lock a curve with --market-size (copy the "
                         "run if this one is already locked) and score that one.")
    if isinstance(actual.get("cumulative"), list):
        real = [float(x) for x in actual["cumulative"]]
    elif isinstance(actual.get("per_period"), list):
        real, c = [], 0.0
        for x in actual["per_period"]:
            c += float(x)
            real.append(c)
    else:
        raise ValueError("actual needs cumulative: [...] or per_period: [...] real adopters per period")
    pred = locked["prediction"]["cumulative"][:len(real)]
    band = locked["prediction"].get("cumulative_95") or []
    rows, apes = [], []
    for i, (p, r) in enumerate(zip(pred, real)):
        b = band[i] if i < len(band) else None
        rows.append({"period": i + 1, "predicted": p, "real": r, "error": round(p - r, 2),
                     "inside_band": bool(b) and b[0] <= r <= b[1]})
        if r > 0:
            apes.append(abs(p - r) / r)
    result = {"periods": len(rows), "mape_cumulative": round(100 * sum(apes) / len(apes), 2) if apes else None,
              "ratio_at_last": round(pred[len(rows) - 1] / real[len(rows) - 1], 3) if rows and real[len(rows) - 1] else None,
              "inside_band": sum(1 for r in rows if r["inside_band"]), "rows": rows}
    entry = {"kind": "bass_score", "id": digest[:12], "sha256": digest, "run": locked.get("run"), "scored_at": _now(),
             "source": str(source)[:300], "result": {k: result[k] for k in ("periods", "mape_cumulative", "ratio_at_last",
                                                                            "inside_band")}}
    fl._append(ledger, entry)
    return {**entry, "rows": rows, "evidence": {"predicted": "simulated (locked)", "actual": "real"}}


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

def markdown(res: Dict[str, Any]) -> str:
    f, a, pr = res["fit"], res["adoption"], res["projection"]

    def iv(x: Optional[List[float]], nd: int = 3) -> str:
        return f" (95% {x[0]:.{nd}g} to {x[1]:.{nd}g})" if x else ""
    L = [f"# Launch curve (simulated){': ' + res['run'] if res.get('run') else ''}", "", res["label"], "",
         "## Simulated adoption by round", "", f"Counted as: {a['source']}."
         + (f" {a['people']} of {a['panel']} simulated people adopted." if a.get("people") is not None and a.get("panel") else ""),
         "", "| Round | New adopters | Cumulative | Fitted |", "|---|---|---|---|"]
    for r, n, c, fv in zip(a["rounds"], a["new_adopters"], a["cumulative"], a["fitted_new"]):
        L.append(f"| {r} | {n:g} | {c:g} | {fv:.2f} |")
    L += ["", "## Bass fit (simulated)", "",
          f"- p (outside influence): {f['p']:.4g}{iv(f['p_95'])}",
          f"- q (word of mouth): {f['q']:.4g}{iv(f['q_95'])}",
          f"- m: {f['m']:.4g} simulated people"
          + (f", {100 * f['adoption_share']:.3g}% of the panel{iv([100 * x for x in f['adoption_share_95']]) if f.get('adoption_share_95') else ''}"
             if f.get("adoption_share") is not None else "")
          + (" (at the panel size: everyone could adopt)" if f["m_at_panel_size"] else ""),
          f"- Fit: R squared {f['r2']}" if f["r2"] is not None else "- Fit: R squared not defined (flat series)",
          f"- Peak period: {f['peak_period']}" if f["peak_period"] is not None else "- No peak: q is below p, so new "
          "adoption falls from the start",
          f"- Interval: {f['bootstrap']['kind']}, {f['bootstrap']['reps']} refits, seed {f['bootstrap']['seed']}.",
          "", f"## Projected launch curve (simulated), {pr['periods']} periods", "", pr["note"], "",
          f"| Period | New ({pr['unit']}) | Cumulative | Cumulative 95% band |", "|---|---|---|---|"]
    step = max(1, pr["periods"] // 13)
    for r in pr["curve"]:
        if r["period"] == 1 or r["period"] % step == 0 or r["period"] == pr["periods"]:
            band = r.get("cumulative_95")
            L.append(f"| {r['period']} | {r['new']:,.1f} | {r['cumulative']:,.1f} | "
                     + (f"{band[0]:,.1f} to {band[1]:,.1f}" if band else "-") + " |")
    if res.get("lock"):
        lk = res["lock"]
        L += ["", f"Locked in the forecast ledger as {lk['id']} (SHA-256 {lk['sha256'][:16]}...). Score it later with "
                  "`bass --score @real.json`."]
    L += ["", "## What this curve does not show", ""] + [f"- {x}" for x in res["does_not_show"]]
    return "\n".join(L) + "\n"


def write(res: Dict[str, Any], run_dir: str, out: Optional[str] = None) -> Dict[str, str]:
    path = out or os.path.join(run_dir, "bass.json")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    md = os.path.splitext(path)[0] + ".md"
    with open(md, "w", encoding="utf-8") as f:
        f.write(markdown(res))
    return {"json": os.path.abspath(path), "markdown": os.path.abspath(md)}
