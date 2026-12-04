"""Geo-holdout test designer and reader (#920): pick test and control markets from real market history, estimate
power by injecting a lift into placebo periods, and read a finished test with a synthetic control.

Input: a CSV of a KPI per market per period. Long format (date, market, kpi columns) or wide format (a date column and
one numeric column per market). Daily data is summed into weeks. Every market needs a value in every period; a market
with gaps is left out and named.

Synthetic control: the treated markets are summed into one series. That series and each control market are divided by
their own pre-period mean, so a control's level does not matter, only its shape. Non-negative weights that sum to 1
are fitted on the pre-period by least squares with an active-set solver (Lawson-Hanson NNLS with the sum-to-one
constraint). The counterfactual is the weighted control index times the treated pre-period mean. Lift is
sum(actual) / sum(counterfactual) - 1 over the test weeks. This follows the synthetic-control reading in GeoLift and
CausalPy, kept small and stdlib only.

Intervals come from placebos, not from a model: placebo-in-time windows (the same design fitted only on the weeks
before a fake start inside the real pre-period) and placebo-in-space runs (each control market read as if it had been
treated). The error of each placebo on the log scale, log(1 + placebo lift), gives the interval half-width: the 95th
percentile of its absolute value with 20+ placebos, else 1.96 times its root mean square. That half-width covers bias
and noise together and is applied on the log scale, so the interval is lift = ratio x exp(+-h) - 1.

Power (plan): the planning lift is multiplied into the treated markets in a placebo window, the design is re-read, and
the test counts as detected when the lower end of its interval (with that window's own error left out of the
half-width) is above zero. Windows are drawn `sims` times with a seed. The minimum detectable lift is the smallest lift
with 80% power, and weeks needed is the shortest test with 80% power at the planning lift. A planning lift taken from
a run (`--run-dir`) is the simulated lift halved and labelled simulated; simulated gaps run 2-4x larger than real ones.

Stdlib only, no model calls.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import random
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

VERSION = 1
MIN_PRE = 8            # weeks of history a fit needs before a (placebo) start
MAX_CONTROLS = 10      # control markets the weights are fitted over (the most correlated)
TARGET_POWER = 0.8
PLANNING_SHARE = 0.5   # plan for half the simulated lift
Z95 = 1.959964
KPI_HINTS = ("sales", "revenue", "conversions", "orders", "purchases", "signups", "kpi", "y", "value")
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y%m%d", "%d-%m-%Y")


# --------------------------------------------------------------------------
# reading the history
# --------------------------------------------------------------------------

def _parse_date(v: Any) -> Optional[date]:
    s = str(v or "").strip()[:10]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _num(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip().replace(",", "").replace("$", "").replace("%", "")
    if not s:
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def _rows(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    if path.lower().endswith(".json") or text.lstrip().startswith(("[", "{")):
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("rows") or data.get("data") or []
        return [r for r in data if isinstance(r, dict)]
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return list(csv.DictReader(io.StringIO(text), dialect=dialect))


def _col(header: Sequence[str], name: str) -> Optional[str]:
    low = {h.strip().lower(): h for h in header if h}
    return low.get(name.strip().lower())


def read_history(path: str, kpi: Optional[str] = None, date_col: str = "date", market_col: str = "market",
                 anchor: Optional[date] = None) -> Dict[str, Any]:
    """{dates, markets, series {market: [values]}, kpi, grain, notes}. Weekly periods; daily rows are summed into
    weeks that start on `anchor` (default: the first date)."""
    rows = _rows(path)
    if not rows:
        raise ValueError(f"no rows in {path}")
    header = list(rows[0].keys())
    dcol = _col(header, date_col)
    if not dcol:
        raise ValueError(f"no date column '{date_col}' (columns: {', '.join(header)}); pass --date-col")
    mcol = _col(header, market_col)
    notes: List[str] = []
    cells: Dict[Tuple[str, date], float] = defaultdict(float)
    if mcol:                                                     # long format
        kcol = _col(header, kpi) if kpi else None
        if kpi and not kcol:
            raise ValueError(f"no KPI column '{kpi}' (columns: {', '.join(header)})")
        if not kcol:
            others = [h for h in header if h not in (dcol, mcol)]
            kcol = next((h for hint in KPI_HINTS for h in others if h.strip().lower() == hint), None) or \
                next((h for h in others if any(_num(r.get(h)) is not None for r in rows[:20])), None)
        if not kcol:
            raise ValueError("no numeric KPI column found; pass --kpi")
        for r in rows:
            d, m, v = _parse_date(r.get(dcol)), str(r.get(mcol) or "").strip(), _num(r.get(kcol))
            if d is None or not m or v is None:
                continue
            cells[(m, d)] += v
        kpi_name = kcol
    else:                                                        # wide format: one column per market
        markets = [h for h in header if h != dcol and any(_num(r.get(h)) is not None for r in rows[:20])]
        if len(markets) < 2:
            raise ValueError(f"no market column '{market_col}' and fewer than 2 numeric market columns; pass --market-col")
        for r in rows:
            d = _parse_date(r.get(dcol))
            if d is None:
                continue
            for m in markets:
                v = _num(r.get(m))
                if v is not None:
                    cells[(m.strip(), d)] += v
        kpi_name = kpi or "kpi"
        notes.append("wide format: one column per market")
    if not cells:
        raise ValueError(f"no rows with a readable date, market and number in {path}")
    days = sorted({d for _, d in cells})
    gaps = sorted((b - a).days for a, b in zip(days, days[1:]))
    grain = "week"
    if gaps and gaps[len(gaps) // 2] <= 2:                       # daily: sum into weeks from the anchor
        start = anchor or days[0]
        wk: Dict[Tuple[str, date], float] = defaultdict(float)
        count: Dict[Tuple[str, date], int] = defaultdict(int)
        for (m, d), v in cells.items():
            key = start + timedelta(days=7 * ((d - start).days // 7))
            wk[(m, key)] += v
            count[(m, key)] += 1
        full = max(count.values())
        weeks = sorted({k[1] for k in count})
        most = {w: max(c for (m, k), c in count.items() if k == w) for w in weeks}
        # weeks no market has in full sit at the edges of the data: left out for every market. A market short of
        # days in a week the others have in full is itself incomplete: it is left out and named, and the other
        # markets keep that week (removing it everywhere would make two weeks look consecutive)
        edge = set()
        for seq in (weeks, list(reversed(weeks))):
            for w in seq:
                if most[w] >= full:
                    break
                edge.add(w)
        if edge:
            notes.append(f"left out {len(edge)} partial week(s) at the edges of the daily data")
        short = sorted({m for (m, k), c in count.items() if k not in edge and c < most[k]})
        if short:
            notes.append(f"left out {len(short)} market(s) with missing days: {', '.join(short[:10])}"
                         + (" and more" if len(short) > 10 else ""))
        thin = sorted(w.isoformat() for w in weeks if w not in edge and most[w] < full)
        if thin:
            notes.append(f"{len(thin)} week(s) have fewer days in every market (kept): {', '.join(thin[:5])}")
        cells = {k: v for k, v in wk.items() if k[1] not in edge and k[0] not in short}
        grain = "day summed to week"
    dates = sorted({d for _, d in cells})
    steps = [(b - a).days for a, b in zip(dates, dates[1:])]
    if steps and sorted(steps)[len(steps) // 2] == 7:
        jump = next(((a, b) for a, b in zip(dates, dates[1:]) if (b - a).days > 7), None)
        if jump:                                  # the weeks are read as consecutive, so a hole would shift time
            raise ValueError(f"the history has no data for any market between {jump[0].isoformat()} and "
                             f"{jump[1].isoformat()}; fill the missing week(s) or use only the history after the gap")
    markets = sorted({m for m, _ in cells})
    series: Dict[str, List[float]] = {}
    dropped = []
    for m in markets:
        vals = [cells.get((m, d)) for d in dates]
        if any(v is None for v in vals):
            dropped.append(m)
            continue
        series[m] = [float(v) for v in vals]
    if dropped:
        notes.append(f"left out {len(dropped)} market(s) with missing weeks: {', '.join(dropped[:10])}"
                     + (" and more" if len(dropped) > 10 else ""))
    if len(series) < 3:
        raise ValueError("need at least 3 markets with a value in every week")
    return {"dates": [d.isoformat() for d in dates], "markets": sorted(series), "series": series, "kpi": kpi_name,
            "grain": grain, "notes": notes, "source": os.path.abspath(path)}


# --------------------------------------------------------------------------
# synthetic control
# --------------------------------------------------------------------------

def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _corr(a: Sequence[float], b: Sequence[float]) -> float:
    n = len(a)
    if n < 3:
        return 0.0
    ma, mb = _mean(a), _mean(b)
    sab = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    saa = sum((x - ma) ** 2 for x in a)
    sbb = sum((y - mb) ** 2 for y in b)
    return sab / math.sqrt(saa * sbb) if saa > 0 and sbb > 0 else 0.0


def solve(A: List[List[float]], rhs: List[float]) -> Optional[List[float]]:
    """Gaussian elimination with partial pivoting; None when the matrix is singular."""
    n = len(A)
    M = [list(row) + [r] for row, r in zip(A, rhs)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[piv][c]) < 1e-14:
            return None
        M[c], M[piv] = M[piv], M[c]
        for r in range(c + 1, n):
            f = M[r][c] / M[c][c]
            if f:
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (M[r][n] - sum(M[r][k] * x[k] for k in range(r + 1, n))) / M[r][r]
    return x


def _eq_solve(G: List[List[float]], b: List[float], S: List[int]) -> List[float]:
    """min 0.5 w'Gw - b'w over the support S with sum w = 1 (KKT system); a tiny ridge if the controls are collinear."""
    ridge = 0.0
    tr = sum(G[i][i] for i in S) / max(1, len(S))
    for _ in range(6):
        A = [[G[i][j] + (ridge if i == j else 0.0) for j in S] + [1.0] for i in S] + [[1.0] * len(S) + [0.0]]
        x = solve(A, [b[i] for i in S] + [1.0])
        if x is not None:
            return x[:-1]
        ridge = (ridge * 100) or 1e-10 * (tr or 1.0)
    return [1.0 / len(S)] * len(S)


def simplex_lsq(cols: List[List[float]], target: List[float], max_iter: int = 200) -> List[float]:
    """min ||target - sum_k w_k cols[k]||^2 with w >= 0 and sum w = 1: an active-set method (Lawson-Hanson NNLS with
    the sum-to-one constraint added to each inner solve). Exact in a finite number of steps; projected gradient was
    tried first and converged too slowly when control markets move together, which they usually do."""
    k = len(cols)
    if k == 1:
        return [1.0]
    G = [[sum(a * b for a, b in zip(cols[i], cols[j])) for j in range(k)] for i in range(k)]
    bv = [sum(a * b for a, b in zip(cols[i], target)) for i in range(k)]
    first = min(range(k), key=lambda i: 0.5 * G[i][i] - bv[i])
    w = [0.0] * k
    w[first] = 1.0
    S = [first]
    for _ in range(max_iter):
        g = [sum(G[i][j] * w[j] for j in range(k)) - bv[i] for i in range(k)]
        nu = -sum(g[i] for i in S) / len(S)
        mu = [(g[j] + nu, j) for j in range(k) if j not in S]
        if not mu:
            break
        m, j = min(mu)
        if m >= -1e-12 * (1 + abs(nu)):
            break
        S.append(j)
        for _ in range(k + 1):                                   # inner loop: stay feasible
            z = _eq_solve(G, bv, S)
            if all(x > 1e-15 for x in z):
                for i, x in zip(S, z):
                    w[i] = x
                break
            alpha = min(w[i] / (w[i] - x) for i, x in zip(S, z) if x <= 1e-15 and w[i] - x > 0) \
                if any(x <= 1e-15 and w[i] - x > 0 for i, x in zip(S, z)) else 0.0
            for i, x in zip(S, z):
                w[i] += alpha * (x - w[i])
            S = [i for i in S if w[i] > 1e-12]
            for i in range(k):
                if i not in S:
                    w[i] = 0.0
            if not S:
                S = [first]
                w = [0.0] * k
                w[first] = 1.0
                break
    tot = sum(w) or 1.0
    return [max(0.0, x) / tot for x in w]


class Design:
    """Treated markets, their control pool and the history, with fits cached by the week they end."""

    def __init__(self, hist: Dict[str, Any], treated: List[str], pool: List[str]):
        self.hist = hist
        self.treated = treated
        self.pool = pool
        self.T = len(hist["dates"])
        self.agg = [sum(hist["series"][m][t] for m in treated) for t in range(self.T)]
        self._fits: Dict[int, Dict[str, Any]] = {}

    def fit(self, end: int) -> Optional[Dict[str, Any]]:
        """Weights fitted on weeks [0, end)."""
        if end in self._fits:
            return self._fits[end]
        s = self.hist["series"]
        tmean = _mean(self.agg[:end])
        usable = [m for m in self.pool if _mean(s[m][:end]) > 0]
        if tmean <= 0 or not usable:
            self._fits[end] = None
            return None
        target = [x / tmean for x in self.agg[:end]]
        cols = [[x / _mean(s[m][:end]) for x in s[m][:end]] for m in usable]
        w = simplex_lsq(cols, target)
        scales = {m: _mean(s[m][:end]) for m in usable}

        live = [(wk, s[m], scales[m]) for wk, m in zip(w, usable) if wk > 0]
        cfv = [tmean * sum(wk * ser[t] / sc for wk, ser, sc in live) for t in range(self.T)]

        def cf(t: int) -> float:
            return cfv[t]
        pre = cfv[:end]
        err = [(a - b) / tmean for a, b in zip(self.agg[:end], pre)]
        res = {"weights": {m: wk for m, wk in zip(usable, w)}, "cf": cf, "tmean": tmean,
               "pre_rmse_pct": 100 * math.sqrt(_mean([e * e for e in err])),
               "pre_mape_pct": 100 * _mean([abs(a - b) / a for a, b in zip(self.agg[:end], pre) if a]),
               "pre_corr": _corr(self.agg[:end], pre)}
        self._fits[end] = res
        return res

    def read(self, start: int, stop: int, lift: float = 0.0) -> Optional[Dict[str, float]]:
        """Fit on [0, start), read weeks [start, stop); `lift` is multiplied into the treated actuals (injection)."""
        f = self.fit(start)
        if not f:
            return None
        actual = sum(self.agg[t] for t in range(start, stop)) * (1 + lift)
        cf = sum(f["cf"](t) for t in range(start, stop))
        if cf <= 0 or actual <= 0:
            return None
        return {"actual": actual, "counterfactual": cf, "ratio": actual / cf, "lift": actual / cf - 1,
                "incremental": actual - cf}


def rank_pool(hist: Dict[str, Any], treated: List[str], end: int, controls: int = MAX_CONTROLS,
              exclude: Sequence[str] = ()) -> List[Tuple[str, float]]:
    s = hist["series"]
    agg = [sum(s[m][t] for m in treated) for t in range(end)]
    cand = [m for m in hist["markets"] if m not in treated and m not in exclude]
    ranked = sorted(((m, _corr(agg, s[m][:end])) for m in cand), key=lambda x: (-x[1], x[0]))
    return ranked[:max(1, controls)]


def half_width(errors: Sequence[float]) -> Optional[float]:
    """Interval half-width on the log scale from placebo errors log(1 + lift)."""
    e = [abs(x) for x in errors if x is not None and math.isfinite(x)]
    if len(e) < 3:
        return None
    if len(e) >= 20:
        e.sort()
        pos = 0.95 * (len(e) - 1)
        lo = int(math.floor(pos))
        return e[lo] + (e[min(lo + 1, len(e) - 1)] - e[lo]) * (pos - lo)
    return Z95 * math.sqrt(_mean([x * x for x in e]))


def prefix_designs(hist: Dict[str, Any], treated: List[str], controls: int = MAX_CONTROLS) -> Callable[[int], Design]:
    """A Design per placebo start whose control pool is ranked on the weeks before that start only, so no placebo
    picks its donors with its own outcome weeks (outcome-informed selection makes placebos look better than the
    real test can be). Designs with the same pool are shared."""
    by_pool: Dict[Tuple[str, ...], Design] = {}

    def at(end: int) -> Design:
        pool = tuple(m for m, _ in rank_pool(hist, treated, end, controls))
        if pool not in by_pool:
            by_pool[pool] = Design(hist, treated, list(pool))
        return by_pool[pool]
    return at


def time_placebos(d: Design, length: int, last_end: int, min_pre: int = MIN_PRE,
                  designs: Optional[Callable[[int], Design]] = None) -> List[Dict[str, Any]]:
    """Fake starts inside the real pre-period. With `designs`, each fake start uses the design whose pool was ranked
    on the weeks before it (prefix_designs); without, the one design `d` for all."""
    out = []
    for s in range(min_pre, last_end - length + 1):
        r = (designs(s) if designs else d).read(s, s + length)
        if r:
            out.append({"start": s, "week": d.hist["dates"][s], "lift": r["lift"], "log_error": math.log(r["ratio"]),
                        "actual": r["actual"], "counterfactual": r["counterfactual"]})
    return out


# --------------------------------------------------------------------------
# choosing markets
# --------------------------------------------------------------------------

def choose_treatment(hist: Dict[str, Any], n_treat: int, max_share: float = 0.5) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Greedy: markets in order of how well other markets of a similar size track them (mean of the top 3
    correlations among markets within 3x in scale), skipping a pick that would put more than `max_share` of the KPI
    in the test group or leave fewer than 3 controls."""
    s = hist["series"]
    ms = hist["markets"]
    scale = {m: _mean(s[m]) for m in ms}
    total = sum(scale.values()) or 1.0
    score = {}
    for m in ms:
        cs = sorted((_corr(s[m], s[o]) for o in ms if o != m and scale[m] > 0 and scale[o] > 0
                     and 1 / 3 <= scale[o] / scale[m] <= 3), reverse=True)
        score[m] = _mean(cs[:3]) if cs else -1.0
    picked: List[str] = []
    for m in sorted(ms, key=lambda x: (-score[x], x)):
        if len(picked) >= n_treat:
            break
        if (sum(scale[p] for p in picked) + scale[m]) / total > max_share or len(ms) - len(picked) - 1 < 3:
            continue
        picked.append(m)
    if not picked:
        raise ValueError("could not pick a test group: every market is too large a share of the KPI")
    rows = [{"market": m, "matchability": round(score[m], 3), "share_of_kpi": round(scale[m] / total, 4)} for m in picked]
    return picked, rows


def greedy_pairs(hist: Dict[str, Any], treated: List[str], candidates: List[str]) -> List[Dict[str, Any]]:
    """One distinct control per treated market: the most correlated one within 3x in scale (greedy)."""
    s = hist["series"]
    scale = {m: _mean(s[m]) for m in hist["markets"]}
    pairs = []
    for t, c in sorted(((t, c) for t in treated for c in candidates),
                       key=lambda tc: -_corr(s[tc[0]], s[tc[1]])):
        if any(p["treated"] == t or p["control"] == c for p in pairs):
            continue
        ratio = scale[c] / scale[t] if scale[t] else 0
        if not 1 / 3 <= ratio <= 3:
            continue
        pairs.append({"treated": t, "control": c, "correlation": round(_corr(s[t], s[c]), 3), "scale_ratio": round(ratio, 2)})
    return sorted(pairs, key=lambda p: p["treated"])


# --------------------------------------------------------------------------
# plan
# --------------------------------------------------------------------------

def _loo_half_widths(errors: List[float]) -> List[Optional[float]]:
    return [half_width(errors[:i] + errors[i + 1:]) for i in range(len(errors))]


def power_at(windows: List[Dict[str, Any]], d: Design, length: int, lift: float, draws: List[int]) -> Optional[float]:
    """Share of drawn placebo windows in which the injected lift is detected (lower end of the interval above 0).
    The weights only see the weeks before a window, so multiplying the treated actuals by (1 + lift) and re-reading
    is the same as scaling the window's saved actual total, which is what this does."""
    if not windows:
        return None
    hit = 0
    for i in draws:
        w = windows[i]
        h = w["h"]
        if h is not None and math.log(w["actual"] * (1 + lift) / w["counterfactual"]) - h > 0:
            hit += 1
    return hit / len(draws)


def _windows(d: Design, length: int, last_end: int,
             designs: Optional[Callable[[int], Design]] = None) -> List[Dict[str, Any]]:
    ws = time_placebos(d, length, last_end, designs=designs)
    hs = _loo_half_widths([w["log_error"] for w in ws])
    for w, h in zip(ws, hs):
        w["h"] = h
    return ws


def _mde(windows, d, length, draws, target=TARGET_POWER) -> Optional[float]:
    top = power_at(windows, d, length, 1.0, draws)
    if top is None or top < target:
        return None
    lo, hi = 0.0, 1.0
    for _ in range(30):
        mid = (lo + hi) / 2
        if power_at(windows, d, length, mid, draws) >= target:
            hi = mid
        else:
            lo = mid
    return hi


def simulated_lift(run_dir: str) -> Dict[str, Any]:
    """The run's best simulated relative lift over its control (split test, feed test or experiment, via triage),
    halved for planning."""
    import triage as tr
    data = tr.load(run_dir)
    t = tr.triage(data)
    lifts = [p["simulated_relative_lift"] for p in t["plan"]["per_candidate"] if (p.get("simulated_relative_lift") or 0) > 0]
    if not lifts:
        raise ValueError(f"no simulated lift over the control in {run_dir}, so there is no planning lift")
    sim = max(lifts)
    return {"simulated_lift": round(sim, 4), "planning_lift": round(PLANNING_SHARE * sim, 4), "source": t["source"],
            "metric": t["metric"], "label": "simulated, halved: simulated gaps run 2-4x larger than real ones"}


def plan(hist: Dict[str, Any], treat: int = 3, weeks: int = 4, lift: Optional[float] = None, sims: int = 500,
         seed: int = 7, treated: Optional[List[str]] = None, controls: int = MAX_CONTROLS,
         lift_info: Optional[Dict[str, Any]] = None, max_share: float = 0.5) -> Dict[str, Any]:
    T = len(hist["dates"])
    if weeks < 1:
        raise ValueError("--weeks must be 1 or more")
    if T < MIN_PRE + weeks + 5:
        raise ValueError(f"need at least {MIN_PRE + weeks + 5} weeks of history for a {weeks}-week test "
                         f"({T} found)")
    if treated:
        missing = [m for m in treated if m not in hist["series"]]
        if missing:
            raise ValueError(f"unknown market(s): {', '.join(missing)}")
        picks = [{"market": m, "share_of_kpi": None, "matchability": None} for m in treated]
        basis = "given"
    else:
        treated, picks = choose_treatment(hist, treat, max_share)
        basis = "greedy: markets that similar-sized markets track best"
    ranked = rank_pool(hist, treated, T, controls)
    pool = [m for m, _ in ranked]
    d = Design(hist, treated, pool)
    full = d.fit(T)
    rng = random.Random(seed)
    designs = prefix_designs(hist, treated, controls)            # each placebo's donors from its own pre-period
    windows = _windows(d, weeks, T, designs)
    if len(windows) < 5:
        raise ValueError(f"only {len(windows)} placebo windows fit in the history; use fewer --weeks or more history")
    draws = [rng.randrange(len(windows)) for _ in range(max(1, sims))]
    mde = _mde(windows, d, weeks, draws)
    pw = power_at(windows, d, weeks, lift, draws) if lift is not None else None
    curve = []
    for L in sorted({0.01, 0.02, 0.03, 0.05, 0.075, 0.1, 0.15, 0.2, *( [round(lift, 4)] if lift else [])}):
        curve.append({"lift": L, "power": round(power_at(windows, d, weeks, L, draws), 3)})
    by_weeks = []
    max_w = min(13, T - MIN_PRE - 5)
    needed = None
    for wl in range(1, max_w + 1):
        ws = windows if wl == weeks else _windows(d, wl, T, designs)
        if len(ws) < 5:
            break
        if wl == weeks:
            dr = draws
        else:
            r_wl = random.Random(f"{seed}:{wl}")
            dr = [r_wl.randrange(len(ws)) for _ in range(max(1, sims))]
        row = {"weeks": wl, "windows": len(ws), "mde": _round(_mde(ws, d, wl, dr))}
        if lift is not None:
            row["power"] = round(power_at(ws, d, wl, lift, dr), 3)
            if needed is None and row["power"] >= TARGET_POWER:
                needed = wl
        by_weeks.append(row)
    test_share = sum(_mean(hist["series"][m]) for m in treated) / (sum(_mean(v) for v in hist["series"].values()) or 1)
    out = {
        "version": VERSION, "kind": "geo_plan", "kpi": hist["kpi"], "grain": hist["grain"], "weeks_of_history": T,
        "history_from": hist["dates"][0], "history_to": hist["dates"][-1], "markets": len(hist["markets"]),
        "treated": treated, "treated_basis": basis, "treated_detail": picks, "test_share_of_kpi": round(test_share, 4),
        "controls": [{"market": m, "correlation": round(c, 3), "weight": round(full["weights"].get(m, 0.0), 4)}
                     for m, c in ranked],
        "pairs": greedy_pairs(hist, treated, [m for m in hist["markets"] if m not in treated]),
        "fit": {"pre_rmse_pct": round(full["pre_rmse_pct"], 2), "pre_mape_pct": round(full["pre_mape_pct"], 2),
                "pre_corr": round(full["pre_corr"], 4)},
        "test_weeks": weeks, "placebo_windows": len(windows), "sims": len(draws), "seed": seed,
        "planning_lift": lift, "planning_lift_info": lift_info or ({"label": "given with --lift"} if lift is not None else None),
        "power": _round(pw, 3), "mde": _round(mde), "weeks_needed": needed, "target_power": TARGET_POWER,
        "power_curve": curve, "by_weeks": by_weeks,
        "evidence": "real history" + ("; planning lift simulated" if lift_info and "simulated" in str(lift_info.get("label")) else ""),
        "method": ("synthetic control on pre-period-normalized series (non-negative weights summing to 1, projected "
                   "gradient); power by injecting the lift into placebo windows of the real history and re-reading, "
                   "detected when the lower end of the 95% placebo interval is above 0"),
        "notes": list(hist.get("notes") or []),
    }
    if full["pre_mape_pct"] > 10:
        out["notes"].append(f"the control tracks the test markets loosely before the test (MAPE {full['pre_mape_pct']:.1f}%); "
                            "consider other test markets")
    if len(windows) < 20:
        out["notes"].append(f"only {len(windows)} placebo windows: the interval uses 1.96 x RMS of placebo errors")
    out["reading"] = _plan_reading(out)
    return out


def _round(v: Optional[float], nd: int = 4) -> Optional[float]:
    return None if v is None else round(v, nd)


def _pct(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{100 * v:.1f}%"


def _plan_reading(p: Dict[str, Any]) -> str:
    s = (f"Test in {', '.join(p['treated'])} ({_pct(p['test_share_of_kpi'])} of {p['kpi']}) for {p['test_weeks']} weeks, "
         f"against a weighted control of {sum(1 for c in p['controls'] if c['weight'] > 0.001)} markets. "
         f"Smallest lift with {int(100 * p['target_power'])}% power: {_pct(p['mde'])}.")
    if p.get("planning_lift") is not None:
        lab = " (simulated, halved)" if "simulated" in str((p.get("planning_lift_info") or {}).get("label")) else ""
        s += (f" Power for a {_pct(p['planning_lift'])} lift{lab}: {_pct(p['power'])}"
              + (f"; {p['weeks_needed']} weeks reach {int(100 * p['target_power'])}%." if p.get("weeks_needed")
                 else "; no test length up to the history allows reaches 80%."))
    return s


# --------------------------------------------------------------------------
# analyze
# --------------------------------------------------------------------------

def _interval(ratio: float, h: Optional[float]) -> Optional[List[float]]:
    if h is None:
        return None
    return [round(ratio * math.exp(-h) - 1, 4), round(ratio * math.exp(h) - 1, 4)]


def analyze(hist: Dict[str, Any], treated: List[str], start: str, end: Optional[str] = None,
            controls: int = MAX_CONTROLS) -> Dict[str, Any]:
    missing = [m for m in treated if m not in hist["series"]]
    if missing:
        raise ValueError(f"unknown market(s): {', '.join(missing)} (markets: {', '.join(hist['markets'][:20])})")
    sd = _parse_date(start)
    if sd is None:
        raise ValueError(f"--start must be a date like 2026-11-01 (got {start})")
    ed = _parse_date(end) if end else None
    if end and ed is None:
        raise ValueError(f"--end must be a date like 2026-11-30 (got {end})")
    dates = [date.fromisoformat(x) for x in hist["dates"]]
    s_idx = next((i for i, x in enumerate(dates) if x >= sd), None)
    if s_idx is None:
        raise ValueError(f"no weeks on or after {start} in the history")
    e_idx = next((i for i, x in enumerate(dates) if x > ed), len(dates)) if ed else len(dates)
    if s_idx < MIN_PRE:
        raise ValueError(f"need at least {MIN_PRE} weeks before {start} ({s_idx} found)")
    if e_idx <= s_idx:
        raise ValueError("the test period is empty")
    length = e_idx - s_idx
    ranked = rank_pool(hist, treated, s_idx, controls)
    pool = [m for m, _ in ranked]
    d = Design(hist, treated, pool)
    main = d.read(s_idx, e_idx)
    if not main:
        raise ValueError("the counterfactual is not positive; check the KPI")
    f = d.fit(s_idx)
    tp = time_placebos(d, length, s_idx, designs=prefix_designs(hist, treated, controls))
    sp = []
    others = [m for m in hist["markets"] if m not in treated]
    for c in others:
        rk = rank_pool(hist, [c], s_idx, controls, exclude=treated)
        if not rk:
            continue
        dc = Design(hist, [c], [m for m, _ in rk])
        r = dc.read(s_idx, e_idx)
        if r:
            sp.append({"market": c, "lift": r["lift"], "log_error": math.log(r["ratio"])})
    h_time = half_width([x["log_error"] for x in tp])
    h_space = half_width([x["log_error"] for x in sp])
    if len(tp) >= 8 and h_time is not None:
        h, basis = h_time, "placebo in time"
    elif h_space is not None:
        h, basis = h_space, "placebo in space"
    else:
        h, basis = h_time, "placebo in time"
    log_est = math.log(main["ratio"])

    def pval(errs):
        e = [abs(x["log_error"]) for x in errs]
        return round((1 + sum(1 for x in e if x >= abs(log_est))) / (1 + len(e)), 4) if e else None
    ci = _interval(main["ratio"], h)
    weekly = []
    for t in range(max(0, s_idx - 8), e_idx):
        weekly.append({"week": hist["dates"][t], "actual": round(d.agg[t], 4), "counterfactual": round(f["cf"](t), 4),
                       "test": t >= s_idx})
    out = {
        "version": VERSION, "kind": "geo_analysis", "evidence": "real", "kpi": hist["kpi"], "grain": hist["grain"],
        "treated": treated, "start": hist["dates"][s_idx], "end": hist["dates"][e_idx - 1], "test_weeks": length,
        "pre_weeks": s_idx,
        "controls": [{"market": m, "correlation": round(c, 3), "weight": round(f["weights"].get(m, 0.0), 4)} for m, c in ranked],
        "fit": {"pre_rmse_pct": round(f["pre_rmse_pct"], 2), "pre_mape_pct": round(f["pre_mape_pct"], 2),
                "pre_corr": round(f["pre_corr"], 4)},
        "actual": round(main["actual"], 4), "counterfactual": round(main["counterfactual"], 4),
        "incremental": round(main["incremental"], 4), "lift": round(main["lift"], 4), "ci": ci,
        "incremental_ci": ([round(main["counterfactual"] * x, 4) for x in ci] if ci else None),
        "interval_basis": basis, "placebo_in_time": {"windows": len(tp), "interval": _interval(main["ratio"], h_time),
                                                     "p_value": pval(tp)},
        "placebo_in_space": {"markets": len(sp), "interval": _interval(main["ratio"], h_space), "p_value": pval(sp)},
        "significant": bool(ci and (ci[0] > 0 or ci[1] < 0)), "weekly": weekly,
        "method": ("synthetic control on pre-period-normalized series (non-negative weights summing to 1); 95% interval "
                   "from placebo errors on the log scale"),
        "notes": list(hist.get("notes") or []),
    }
    if f["pre_mape_pct"] > 10:
        out["notes"].append(f"the control tracked the test markets loosely before the test (MAPE {f['pre_mape_pct']:.1f}%), "
                            "so read the lift with care")
    if len(tp) + len(sp) < 10:
        out["notes"].append("few placebos: the interval is rough")
    side = "above" if out["lift"] >= 0 else "below"
    out["reading"] = (f"Real incrementality: {', '.join(treated)} came in {_pct(abs(out['lift']))} {side} the synthetic "
                      f"control over {length} weeks ({out['incremental']:+,.0f} {hist['kpi']})"
                      + (f", 95% interval {_pct(ci[0])} to {_pct(ci[1])} ({basis})" if ci else ", no interval (too few placebos)")
                      + (". The interval excludes zero." if out["significant"] else ". The interval includes zero."))
    return out


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

def markdown(res: Dict[str, Any]) -> str:
    if res.get("kind") == "geo_plan":
        L = ["# Geo-holdout plan", "", res["reading"], "",
             f"History: {res['weeks_of_history']} weeks of real {res['kpi']} ({res['history_from']} to {res['history_to']}), "
             f"{res['markets']} markets.", ""]
        info = res.get("planning_lift_info") or {}
        if res.get("planning_lift") is not None:
            L += [f"Planning lift: {_pct(res['planning_lift'])} ({info.get('label', '')}"
                  + (f"; simulated lift {_pct(info['simulated_lift'])}" if info.get("simulated_lift") is not None else "")
                  + ").", ""]
        L += ["## Test markets", "", "| Market | Share of KPI |", "|---|---|"]
        L += [f"| {p['market']} | {_pct(p.get('share_of_kpi'))} |" for p in res["treated_detail"]]
        L += ["", "## Control (synthetic, fitted on all history)", "", "| Market | Correlation | Weight |", "|---|---|---|"]
        L += [f"| {c['market']} | {c['correlation']} | {c['weight']} |" for c in res["controls"]]
        if res.get("pairs"):
            L += ["", "Matched pairs (greedy, for a simple paired read): "
                  + "; ".join(f"{p['treated']} with {p['control']} (r {p['correlation']})" for p in res["pairs"])]
        L += ["", f"Fit before the test: MAPE {res['fit']['pre_mape_pct']}%, correlation {res['fit']['pre_corr']}.", "",
              "## Power", "", "| Lift | Power |", "|---|---|"]
        L += [f"| {_pct(r['lift'])} | {_pct(r['power'])} |" for r in res["power_curve"]]
        L += ["", "| Weeks | Smallest lift with 80% power" + (" | Power at planning lift |" if res.get("planning_lift") is not None else " |"),
              "|---|---|" + ("---|" if res.get("planning_lift") is not None else "")]
        for r in res["by_weeks"]:
            L.append(f"| {r['weeks']} | {_pct(r['mde'])} |" + (f" {_pct(r.get('power'))} |" if res.get("planning_lift") is not None else ""))
        L += ["", f"Method: {res['method']}. {res['placebo_windows']} placebo windows, {res['sims']} draws, seed {res['seed']}."]
    else:
        L = ["# Geo-holdout result (real)", "", res["reading"], "",
             "| | Value |", "|---|---|",
             f"| Actual {res['kpi']} | {res['actual']:,.0f} |", f"| Synthetic control | {res['counterfactual']:,.0f} |",
             f"| Incremental | {res['incremental']:,.0f} |", f"| Lift | {_pct(res['lift'])} |",
             f"| 95% interval | {(_pct(res['ci'][0]) + ' to ' + _pct(res['ci'][1])) if res.get('ci') else 'n/a'} |",
             f"| Placebo in time | {res['placebo_in_time']['windows']} windows, p {res['placebo_in_time']['p_value']} |",
             f"| Placebo in space | {res['placebo_in_space']['markets']} markets, p {res['placebo_in_space']['p_value']} |", "",
             "## Control weights", "", "| Market | Correlation | Weight |", "|---|---|---|"]
        L += [f"| {c['market']} | {c['correlation']} | {c['weight']} |" for c in res["controls"]]
        L += ["", f"Fit before the test: MAPE {res['fit']['pre_mape_pct']}%, correlation {res['fit']['pre_corr']}.", "",
              f"Method: {res['method']}."]
    if res.get("notes"):
        L += ["", "## Notes", ""] + [f"- {n}" for n in res["notes"]]
    return "\n".join(L) + "\n"


def write(res: Dict[str, Any], out: str) -> Dict[str, str]:
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    md = os.path.splitext(out)[0] + ".md"
    with open(md, "w", encoding="utf-8") as f:
        f.write(markdown(res))
    return {"json": os.path.abspath(out), "markdown": os.path.abspath(md)}
