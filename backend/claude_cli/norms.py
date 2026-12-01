"""Category norms: what a score usually looks like in past runs of the same category, platform and market.

`build` reads every saved run and collects, per run:

  * simulated CTR (feed test expected CTR, per platform),
  * simulated would-buy share (survey would-convert share),
  * simulated purchase intent mean (survey SSR purchase mean, 1-5),
  * simulated landing conversion after a click (feed test landing page, per platform),

grouped by category (product_profile.json), platform (the creative's platform) and main market (the country with
the most simulated people). Real results are kept as separate real norms and never mixed with simulated ones: CTR
from `ads-import` summaries (`past_ads*.json`, `*benchmark*.json`), normalized actuals (`*.normalized.json`) and the
real side of `backtest.json`, conversion after a click from ads-import, and the control's conversion rate from real
A/B tests (`abtest.json`).

`show` places one run's simulated scores as percentiles among the other runs' simulated scores (the run itself is
left out), using the most specific group that has at least MIN_RUNS runs. Under that, no norm is shown. Real norms
sit beside it as a median with n for reference; a simulated score is never ranked against real ones.

Writes norms.json / norms.md in the runs folder (build) and norms_position.json / .md in the run (show). Stdlib only.
"""

from __future__ import annotations

import json
import os
import statistics
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

VERSION = 1
MIN_RUNS = 5
ANY = "*"
METRICS = {
    "ctr": ("Click-through rate", "%"),
    "would_buy": ("Would buy (share of people)", "%"),
    "intent_mean": ("Purchase intent mean (1-5)", ""),
    "landing_conversion": ("Landing conversion after a click", "%"),
    "ab_conversion": ("Control conversion in real A/B tests", "%"),
}
SIM_METRICS = ("ctr", "would_buy", "intent_mean", "landing_conversion")
REAL_NAMES = ("backtest.json", "abtest.json")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if v == v and abs(v) != float("inf") else None


def _read(path: str, notes: List[str]) -> Optional[Any]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        notes.append(f"skipped {path}: cannot read it ({e.__class__.__name__})")
        return None


def _key(v: Any) -> str:
    s = " ".join(str(v or "").strip().lower().split())
    return s or "unknown"


def _mean(xs: Iterable[float]) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _is_real_name(name: str) -> bool:
    return (name in REAL_NAMES or (name.startswith("abtest_") and name.endswith(".json"))
            or (name.startswith("past_ads") and name.endswith(".json")) or ("benchmark" in name and name.endswith(".json"))
            or name.endswith(".normalized.json"))


# --------------------------------------------------------------------------
# reading runs
# --------------------------------------------------------------------------

def run_dims(run_dir: str, notes: List[str]) -> Dict[str, str]:
    """category and main market of a run."""
    profile = _read(os.path.join(run_dir, "product_profile.json"), notes) \
        if os.path.isfile(os.path.join(run_dir, "product_profile.json")) else None
    summary = _read(os.path.join(run_dir, "summary.json"), notes) \
        if os.path.isfile(os.path.join(run_dir, "summary.json")) else None
    profile = profile if isinstance(profile, dict) else {}
    summary = summary if isinstance(summary, dict) else {}
    mk = summary.get("marketing") if isinstance(summary.get("marketing"), dict) else {}
    category = profile.get("category") or mk.get("category") or summary.get("category")
    countries = [r for r in mk.get("by_country") or [] if isinstance(r, dict) and r.get("key")]
    market = max(countries, key=lambda r: _num(r.get("n")) or 0)["key"] if countries else None
    return {"category": _key(category), "market": _key(market)}


def run_scores(run_dir: str, notes: List[str]) -> Dict[str, Dict[str, float]]:
    """{metric: {platform or '*': value}} for one run's simulated scores."""
    out: Dict[str, Dict[str, float]] = {}
    sp = os.path.join(run_dir, "summary.json")
    summary = _read(sp, notes) if os.path.isfile(sp) else None
    mk = (summary or {}).get("marketing") if isinstance(summary, dict) else None
    overall = (mk or {}).get("overall") if isinstance(mk, dict) else None
    if isinstance(overall, dict):
        wb = next((_num(overall.get(k)) for k in ("weighted_convert_yes", "expected_convert_yes", "convert_yes")
                   if _num(overall.get(k)) is not None), None)
        if wb is not None:
            out["would_buy"] = {ANY: wb}
        im = _num(((overall.get("ssr") or {}).get("purchase") or {}).get("mean"))
        if im is not None:
            out["intent_mean"] = {ANY: im}
    fp = os.path.join(run_dir, "feed_test.json")
    ft = _read(fp, notes) if os.path.isfile(fp) else None
    if isinstance(ft, dict):
        platform = {str(c.get("id")): _key(c.get("platform")) for c in ft.get("creatives") or [] if isinstance(c, dict)}
        per = ((ft.get("summary") or {}).get("per_creative") or {}) if isinstance(ft.get("summary"), dict) else {}
        ctr: Dict[str, List[float]] = {}
        land: Dict[str, List[float]] = {}
        for cid, row in per.items():
            if not isinstance(row, dict):
                continue
            p = platform.get(str(cid), "unknown")
            v = next((_num(row.get(k)) for k in ("expected_ctr", "ctr") if _num(row.get(k)) is not None), None)
            if v is not None:
                ctr.setdefault(p, []).append(v)
            lg = row.get("landing") if isinstance(row.get("landing"), dict) else {}
            if (_num(lg.get("clicks")) or 0) > 0:
                lv = next((_num(lg.get(k)) for k in ("conversion_after_click", "conversion_rate")
                           if _num(lg.get(k)) is not None), None)
                if lv is not None:
                    land.setdefault(p, []).append(lv)
        for name, d in (("ctr", ctr), ("landing_conversion", land)):
            if d:
                out[name] = {p: _mean(v) for p, v in d.items()}
                out[name][ANY] = _mean([x for v in d.values() for x in v])
    return out


def real_values(path: str, dims: Dict[str, str], creatives: Dict[str, str], notes: List[str]) -> List[Dict[str, Any]]:
    """Real observations from one file: [{metric, platform, value, source}]."""
    obj = _read(path, notes)
    name = os.path.basename(path)
    out: List[Dict[str, Any]] = []
    if not isinstance(obj, dict):
        return out

    def add(metric: str, platform: str, value: Optional[float], source: str) -> None:
        if value is not None:
            out.append({"metric": metric, "platform": _key(platform) if platform != ANY else ANY, "value": value,
                        "source": source, "file": path, **dims})
    if name == "backtest.json":
        by: Dict[str, List[float]] = {}
        for p in obj.get("pairs") or []:
            if isinstance(p, dict) and _num(p.get("real_ctr")) is not None:
                by.setdefault(creatives.get(str(p.get("creative")), "unknown"), []).append(_num(p["real_ctr"]))
        for plat, v in by.items():
            add("ctr", plat, _mean(v), "backtest (real ads)")
    elif isinstance(obj.get("arms"), list) and isinstance(obj.get("verdict"), dict) and obj.get("evidence") == "real":
        ctrl = next((a for a in obj["arms"] if isinstance(a, dict) and a.get("variant") == obj.get("control")), None)
        if ctrl and (obj.get("input") or {}).get("kind") != "ratio":
            add("ab_conversion", ANY, _num(ctrl.get("pct")), "real A/B test (control)")
    elif isinstance(obj.get("benchmarks"), dict):
        for plat, b in obj["benchmarks"].items():
            if isinstance(b, dict):
                p = ANY if plat == "default" else plat
                add("ctr", p, _num(b.get("ctr")), "ads-import")
                add("landing_conversion", p, _num(b.get("conv_rate")), "ads-import")
    elif obj.get("source_type") == "ads" and isinstance(obj.get("observations"), list):
        agg: Dict[str, List[float]] = {}
        for r in obj["observations"]:
            if isinstance(r, dict) and _num(r.get("impressions")) and _num(r.get("clicks")) is not None:
                for p in {_key(r.get("platform") or r.get("source")) if (r.get("platform") or r.get("source")) else ANY, ANY}:
                    a = agg.setdefault(p, [0.0, 0.0])
                    a[0] += _num(r["clicks"])
                    a[1] += _num(r["impressions"])
        for p, (c, i) in agg.items():
            add("ctr", p, 100 * c / i if i else None, "actuals (real ads)")
    return out


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def _groups(dims: Dict[str, str], platform: str) -> List[Tuple[str, str, str]]:
    cats, plats, mkts = (dims["category"], ANY), (platform, ANY) if platform != ANY else (ANY,), (dims["market"], ANY)
    return list(dict.fromkeys((c, p, m) for c in cats for p in plats for m in mkts))


def _gkey(metric: str, c: str, p: str, m: str) -> str:
    return f"{metric}|{c}|{p}|{m}"


def build(runs_dir: str = "mirofish_runs", real_files: Iterable[str] = ()) -> Dict[str, Any]:
    notes: List[str] = []
    sim: Dict[str, List[Tuple[str, float]]] = {}
    real: Dict[str, List[Tuple[str, float, str]]] = {}
    runs: Dict[str, Dict[str, Any]] = {}
    names = sorted(d for d in os.listdir(runs_dir) if os.path.isdir(os.path.join(runs_dir, d))) \
        if os.path.isdir(runs_dir) else []
    if not os.path.isdir(runs_dir):
        notes.append(f"no runs folder at {runs_dir}")
    real_paths: List[Tuple[str, Dict[str, str], Dict[str, str], str]] = []
    for name in names:
        rd = os.path.join(runs_dir, name)
        dims = run_dims(rd, notes)
        scores = run_scores(rd, notes)
        creatives = {}
        if os.path.isfile(os.path.join(rd, "feed_test.json")):
            ft = _read(os.path.join(rd, "feed_test.json"), notes) or {}
            creatives = {str(c.get("id")): _key(c.get("platform")) for c in ft.get("creatives") or [] if isinstance(c, dict)}
        if scores:
            runs[name] = {**dims, "scores": scores}
            for metric, by_p in scores.items():
                for plat, v in by_p.items():
                    for c, p, m in _groups(dims, plat):
                        sim.setdefault(_gkey(metric, c, p, m), []).append((name, v))
        for f in sorted(os.listdir(rd)):
            if _is_real_name(f):
                real_paths.append((os.path.join(rd, f), dims, creatives, name))
    for f in sorted(os.listdir(runs_dir)) if os.path.isdir(runs_dir) else []:
        if _is_real_name(f) and os.path.isfile(os.path.join(runs_dir, f)):
            real_paths.append((os.path.join(runs_dir, f), {"category": "unknown", "market": "unknown"}, {}, ""))
    abt = os.path.join(runs_dir, "abtests")
    for f in sorted(os.listdir(abt)) if os.path.isdir(abt) else []:
        if _is_real_name(f):
            real_paths.append((os.path.join(abt, f), {"category": "unknown", "market": "unknown"}, {}, ""))
    for p in real_files:
        if not os.path.isfile(p):
            notes.append(f"skipped real file {p}: not found")
            continue
        real_paths.append((os.path.abspath(p), {"category": "unknown", "market": "unknown"}, {}, ""))
    n_real = 0
    for path, dims, creatives, run in real_paths:
        vals = real_values(path, dims, creatives, notes)
        n_real += 1 if vals else 0
        src_id = os.path.relpath(path, runs_dir) if os.path.isdir(runs_dir) else path
        for v in vals:
            for c, p, m in _groups(dims, v["platform"]):
                real.setdefault(_gkey(v["metric"], c, p, m), []).append((src_id, v["value"], v["source"]))

    def summarize(vals: List[float], n: int) -> Dict[str, Any]:
        s = sorted(vals)
        q = statistics.quantiles(s, n=4, method="inclusive") if len(s) >= 2 else [s[0]] * 3
        return {"n": n, "median": round(statistics.median(s), 3), "p25": round(q[0], 3), "p75": round(q[2], 3),
                "min": round(s[0], 3), "max": round(s[-1], 3), "shown": n >= MIN_RUNS}

    sim_norms = {}
    for k, rows in sim.items():
        per_run: Dict[str, List[float]] = {}
        for run, v in rows:
            per_run.setdefault(run, []).append(v)
        values = {run: _mean(v) for run, v in per_run.items()}
        sim_norms[k] = {**summarize(list(values.values()), len(values)), "values": values}
    real_norms = {}
    for k, rows in real.items():
        per_src: Dict[str, List[float]] = {}
        for src, v, _ in rows:
            per_src.setdefault(src, []).append(v)
        values = {src: _mean(v) for src, v in per_src.items()}
        real_norms[k] = {**summarize(list(values.values()), len(values)), "values": values,
                         "sources": sorted(Counter(s for _, _, s in rows))}
    return {"version": VERSION, "made_at": _now(), "runs_dir": os.path.abspath(runs_dir), "min_runs": MIN_RUNS,
            "metrics": {k: {"label": v[0], "unit": v[1]} for k, v in METRICS.items()},
            "runs": runs, "n_runs": len(runs), "n_real_sources": n_real,
            "simulated": sim_norms, "real": real_norms, "notes": notes,
            "label": ("Simulated norms come from simulated buyers in earlier runs. Real norms come from your imported "
                      "real results. They are kept apart and never mixed.")}


# --------------------------------------------------------------------------
# show
# --------------------------------------------------------------------------

def percentile(value: float, others: List[float]) -> float:
    """Share of the other values below this one, ties counted half, in %."""
    below = sum(1 for x in others if x < value)
    ties = sum(1 for x in others if x == value)
    return round(100.0 * (below + 0.5 * ties) / len(others), 1)


def _label(c: str, p: str, m: str) -> str:
    fixed = [n for n, v in (("category", c), ("platform", p), ("market", m)) if v != ANY]
    if not fixed:
        return "all runs"
    return "same " + (fixed[0] if len(fixed) == 1 else ", ".join(fixed[:-1]) + " and " + fixed[-1])


def _order(c: str, p: str, m: str) -> List[Tuple[str, str, str, str]]:
    """Most specific group first, then wider ones. A per-platform score keeps its platform: CTR and landing
    conversion differ too much between platforms to borrow a norm from another one."""
    order = [(c, p, m), (c, p, ANY), (ANY, p, m), (ANY, p, ANY)]
    if p == ANY:
        order = [(c, ANY, m), (c, ANY, ANY), (ANY, ANY, m), (ANY, ANY, ANY)]
    return [(c2, p2, m2, _label(c2, p2, m2)) for c2, p2, m2 in dict.fromkeys(order)]


def show(norms: Dict[str, Any], run_dir: str, category: Optional[str] = None, platform: Optional[str] = None,
         market: Optional[str] = None) -> Dict[str, Any]:
    notes: List[str] = []
    name = os.path.basename(os.path.abspath(run_dir))
    dims = run_dims(run_dir, notes)
    if category:
        dims["category"] = _key(category)
    if market:
        dims["market"] = _key(market)
    scores = run_scores(run_dir, notes)
    rows = []
    for metric in SIM_METRICS:
        by_p = scores.get(metric) or {}
        plats = [p for p in by_p if p != ANY] if metric in ("ctr", "landing_conversion") else [ANY]
        if platform:
            plats = [p for p in plats if p == _key(platform)] or ([ANY] if ANY in by_p else [])
        for plat in plats or ([ANY] if ANY in by_p else []):
            value = by_p.get(plat)
            if value is None:
                continue
            row: Dict[str, Any] = {"metric": metric, "label": METRICS[metric][0], "unit": METRICS[metric][1],
                                   "platform": plat, "value": round(value, 3), "evidence": "simulated",
                                   "percentile": None, "n": None, "group": None, "shown": False}
            for c, p, m, label in _order(dims["category"], plat, dims["market"]):
                g = norms["simulated"].get(_gkey(metric, c, p, m))
                if not g:
                    continue
                others = [v for r, v in g["values"].items() if r != name]
                if len(others) >= MIN_RUNS:
                    row.update(percentile=percentile(value, others), n=len(others), group=label,
                               median=round(statistics.median(others), 3), shown=True,
                               group_key={"category": c, "platform": p, "market": m})
                    break
            if not row["shown"]:
                best = max((len([r for r in (norms["simulated"].get(_gkey(metric, c, p, m)) or {}).get("values", {})
                                 if r != name]) for c, p, m, _ in _order(dims["category"], plat, dims["market"])),
                           default=0)
                row["note"] = (f"No norm yet: at most {best} other run{'s' if best != 1 else ''} with this score "
                               f"({MIN_RUNS} needed).")
            real_ref = None
            for c, p, m, label in _order(dims["category"], plat, dims["market"]):
                g = norms["real"].get(_gkey(metric, c, p, m))
                if g and g["n"] >= MIN_RUNS:
                    real_ref = {"median": g["median"], "p25": g["p25"], "p75": g["p75"], "n": g["n"], "group": label,
                                "sources": g["sources"], "evidence": "real"}
                    break
            row["real_norm"] = real_ref
            rows.append(row)
    return {"version": VERSION, "made_at": _now(), "run": name, "dims": dims, "min_runs": MIN_RUNS,
            "norms_made_at": norms.get("made_at"), "rows": rows, "notes": notes,
            "label": ("Percentiles place this run's simulated scores among other runs' simulated scores (this run left "
                      "out). Real norms are shown beside them for reference only; a simulated score is never ranked "
                      "against real results.")}


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

def _f(v: Any, unit: str = "") -> str:
    if v is None:
        return "-"
    return f"{v:g}{unit}" if isinstance(v, (int, float)) else str(v)


def markdown(norms: Dict[str, Any]) -> str:
    L = ["# Category norms", "", f"Made {norms['made_at'][:10]} from {norms['n_runs']} runs and "
         f"{norms['n_real_sources']} real sources. {norms['label']} A norm is shown only with at least "
         f"{norms['min_runs']} runs (or real sources).", ""]
    for title, kind in (("Simulated norms", "simulated"), ("Real norms", "real")):
        L += [f"## {title}", "", "| Metric | Category | Platform | Market | n | Median | Middle half |",
              "|---|---|---|---|---|---|---|"]
        rows = sorted(norms[kind].items(), key=lambda kv: (-kv[1]["n"], kv[0]))
        shown = [(k, g) for k, g in rows if g["shown"]]
        for k, g in shown[:60]:
            metric, c, p, m = k.split("|")
            unit = METRICS[metric][1]
            L.append(f"| {METRICS[metric][0]} | {'any' if c == ANY else c} | {'any' if p == ANY else p} | "
                     f"{'any' if m == ANY else m} | {g['n']} | {_f(g['median'], unit)} | {_f(g['p25'], unit)} to "
                     f"{_f(g['p75'], unit)} |")
        if not shown:
            L.append(f"| none yet | | | | | fewer than {norms['min_runs']} in every group | |")
        L.append("")
    if norms["notes"]:
        L += ["## Skipped", ""] + [f"- {n}" for n in norms["notes"]]
    return "\n".join(L) + "\n"


def _ordinal(p: float) -> str:
    n = int(round(p))
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix} percentile"


def position_markdown(pos: Dict[str, Any]) -> str:
    d = pos["dims"]
    L = [f"# Norms for {pos['run']}", "", pos["label"], "",
         f"Category {d['category']}, market {d['market']}. Minimum {pos['min_runs']} runs per norm.", "",
         "| Score (simulated) | Platform | Value | Percentile | Compared with | Real norm (reference) |",
         "|---|---|---|---|---|---|"]
    for r in pos["rows"]:
        unit = r["unit"]
        pct = f"{_ordinal(r['percentile'])} (n={r['n']})" if r["shown"] else r.get("note", "-")
        real = (f"median {_f(r['real_norm']['median'], unit)}, n={r['real_norm']['n']} (real)" if r["real_norm"]
                else "-")
        L.append(f"| {r['label']} | {'all' if r['platform'] == ANY else r['platform']} | {_f(r['value'], unit)} | "
                 f"{pct} | {r['group'] or '-'} | {real} |")
    if not pos["rows"]:
        L.append("| no scores in this run | | | | | |")
    return "\n".join(L) + "\n"


def write(obj: Dict[str, Any], path: str, md: str) -> Dict[str, str]:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    mdp = os.path.splitext(path)[0] + ".md"
    with open(mdp, "w", encoding="utf-8") as f:
        f.write(md)
    return {"json": os.path.abspath(path), "markdown": os.path.abspath(mdp)}
