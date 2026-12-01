"""Variant triage: use a simulated split test or feed test to pick which variants deserve a real test.

Simulated panels pick false winners and their gaps run 2-4x larger than real ones, so the simulated ranking is used
only to narrow the field: variants whose interval sits clearly below the leader's are dropped, the ones that cannot be
separated from the leader in simulation are candidates, and the top k plus the current control go to a real test. The
real test is sized for half the simulated lift. Stdlib only, no model calls.

Two-proportion sample size per arm (two-sided alpha, power 1 - beta):

    n = (z_{1-alpha/2} * sqrt(2 * pbar * (1 - pbar)) + z_{1-beta} * sqrt(p1 * (1 - p1) + p2 * (1 - p2)))^2 / (p2 - p1)^2
    pbar = (p1 + p2) / 2

Kept self-contained on purpose (a parallel `abtest plan` has its own copy).
"""

from __future__ import annotations

import json
import math
import os
from statistics import NormalDist
from typing import Any, Dict, List, Optional

import marketing

VERSION = 1
SHRINK = marketing.SPLIT_SHRINK_PRIOR      # 0.55: simulated effects run larger than real ones (Hewitt et al. 2024)
PLANNING_SHARE = 0.5                       # plan the real test for half the simulated lift (gaps run 2-4x too large)


def sample_size(p1: float, p2: float, alpha: float = 0.05, power: float = 0.8) -> Optional[int]:
    """People (or impressions) per arm to tell p1 from p2 with a two-sided two-proportion z-test."""
    if not (0 < p1 < 1 and 0 < p2 < 1) or p1 == p2:
        return None
    za = NormalDist().inv_cdf(1 - alpha / 2)
    zb = NormalDist().inv_cdf(power)
    pbar = (p1 + p2) / 2
    num = (za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2
    return math.ceil(num / (p2 - p1) ** 2)


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _read(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------
# variants from the run's files
# --------------------------------------------------------------------------

def from_split(summary: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    mk = summary.get("marketing") or {}
    if not mk.get("split_test"):
        return None
    rows = []
    for m in mk.get("messages_ranked") or []:
        rate, n = _num(m.get("convert_yes")), int(m.get("votes") or m.get("n") or 0)
        if rate is None or not n:
            continue
        rows.append({"id": str(m.get("key")), "label": str(m.get("label") or m.get("key"))[:120], "rate": rate, "n": n,
                     "order": int(str(m.get("key")).lstrip("#")) if str(m.get("key")).lstrip("#").isdigit() else 999})
    factor = _num((mk.get("split_shrink") or {}).get("factor")) or SHRINK
    return {"source": "split", "metric": "would convert (%), each simulated person saw one message", "variants": rows,
            "shrink": factor} if len(rows) >= 2 else None


def from_feed(ft: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    per = (ft.get("summary") or {}).get("per_creative") or {}
    order = {c.get("id"): i for i, c in enumerate(ft.get("creatives") or []) if isinstance(c, dict)}
    names = {c.get("id"): c.get("name") or c.get("headline") or str(c.get("text") or "")[:60]
             for c in ft.get("creatives") or [] if isinstance(c, dict)}
    rows = []
    for cid, m in per.items():
        if not isinstance(m, dict):
            continue
        rate = _num(m.get("expected_ctr")) if m.get("expected_ctr") is not None else _num(m.get("ctr"))
        n = int(m.get("impressions") or 0)
        if rate is None or not n:
            continue
        rows.append({"id": str(cid), "label": str(names.get(cid) or cid)[:120], "rate": rate, "n": n,
                     "order": order.get(cid, 999)})
    return {"source": "feed", "metric": "expected CTR (%) in simulated feeds", "variants": rows,
            "shrink": SHRINK} if len(rows) >= 2 else None


def from_experiment(ex: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rows = []
    for i, v in enumerate(ex.get("variants") or []):
        if not isinstance(v, dict) or (v.get("unit") or "%") != "%":
            continue
        rate, n = _num(v.get("value")), int(v.get("n") or 0)
        if rate is None or not n:
            continue
        rows.append({"id": str(v.get("id")), "label": str(v.get("label") or v.get("id"))[:120], "rate": rate, "n": n,
                     "order": i, "control": bool(v.get("control"))})
    return {"source": "experiment", "metric": f"{ex.get('metric') or 'rate'} (%) from the simulated {ex.get('type') or 'test'}",
            "variants": rows, "shrink": SHRINK} if len(rows) >= 2 else None


def load(run_dir: str, source: str = "auto") -> Dict[str, Any]:
    readers = {"split": (from_split, "summary.json"), "feed": (from_feed, "feed_test.json"),
               "experiment": (from_experiment, "experiment_result.json")}
    found: Dict[str, Optional[Dict[str, Any]]] = {}
    errors: Dict[str, str] = {}
    for key, (fn, name) in readers.items():      # one malformed file does not block the others
        try:
            found[key] = fn(_read(os.path.join(run_dir, name)) or {})
        except (TypeError, ValueError, AttributeError) as e:
            found[key], errors[key] = None, f"{name} could not be read as a test ({e})"
    available = [k for k, v in found.items() if v]
    if source != "auto":
        if source in errors:
            raise ValueError(f"triage: {errors[source]}")
        if not found.get(source):
            raise ValueError(f"triage: no {source} test with 2+ variants in {run_dir} (found: {', '.join(available) or 'none'})")
        pick = source
    elif available:
        pick = available[0]
    else:
        raise ValueError(f"triage: {run_dir} has no split test (summary.json), feed test (feed_test.json) or "
                         "experiment_result.json with 2+ variants" + ("; " + "; ".join(errors.values()) if errors else ""))
    return {**found[pick], "available": available, **({"read_errors": errors} if errors else {})}


# --------------------------------------------------------------------------
# triage
# --------------------------------------------------------------------------

def _wilson(pct: float, n: int, z: float = 1.96) -> List[float]:
    lo, hi = marketing._wilson_pct(pct, n, z)
    return [lo, hi]


def triage(data: Dict[str, Any], top: int = 2, baseline: Optional[float] = None, daily: Optional[float] = None,
           control: Optional[str] = None, alpha: float = 0.05, power: float = 0.8) -> Dict[str, Any]:
    if daily is not None and (not math.isfinite(daily) or daily <= 0):
        raise ValueError("triage: --daily must be a positive number (visitors or impressions per day)")
    if baseline is not None and (not math.isfinite(baseline) or baseline <= 0 or baseline >= 100):
        raise ValueError("triage: --baseline must be a rate above 0 and below 1 (0.03) or below 100 (3 = 3%)")
    vs = [dict(v) for v in data["variants"]]
    k = float(data.get("shrink") or SHRINK)
    base = sum(v["rate"] for v in vs) / len(vs)
    exact: Dict[int, Any] = {}                  # unrounded values decide the order and the groups
    for v in vs:
        lo, hi = _wilson(v["rate"], v["n"])
        sh, ilo, ihi = base + k * (v["rate"] - base), base + k * (lo - base), base + k * (hi - base)
        exact[id(v)] = (sh, ilo, ihi)
        v["shrunk"] = round(sh, 2)
        v["interval"] = [round(ilo, 2), round(ihi, 2)]   # the 95% Wilson limits, shrunk the same way as the rate
    vs.sort(key=lambda v: (-exact[id(v)][0], v["order"]))
    leader = vs[0]
    for v in vs:
        v["group"] = "leader" if v is leader else ("cannot separate" if exact[id(v)][2] >= exact[id(leader)][1] else "drop")

    if control:
        ctrl = next((v for v in vs if v["id"] == control), None)
        if ctrl is None:
            raise ValueError(f"triage: no variant '{control}' (variants: {', '.join(v['id'] for v in vs)})")
        basis = "--control"
    else:
        ctrl = next((v for v in vs if v.get("control")), None)
        basis = "marked as control in the test spec"
        if ctrl is None:
            ctrl = min(vs, key=lambda v: v["order"])
            basis = "first variant listed; pass --control to change"
    ctrl["is_control"] = True
    picks = [v for v in vs if v is not ctrl and v["group"] != "drop"][:max(1, top)]

    if baseline is not None and baseline >= 1:
        baseline = baseline / 100                     # given in percent
    p1 = baseline if baseline is not None else ctrl["rate"] / 100
    plans = []
    for v in picks:
        sim_rel = (v["rate"] - ctrl["rate"]) / ctrl["rate"] if ctrl["rate"] else None
        row = {"id": v["id"], "simulated_rate": v["rate"], "control_simulated_rate": ctrl["rate"],
               "simulated_relative_lift": round(sim_rel, 4) if sim_rel is not None else None}
        if sim_rel is None or sim_rel <= 0:
            row.update(planning_relative_lift=None, n_per_arm=None,
                       reason="no simulated lift over the control, so there is no effect to plan for")
        else:
            plan_rel = PLANNING_SHARE * sim_rel
            p2 = min(0.999, p1 * (1 + plan_rel))
            n = sample_size(p1, p2, alpha, power)
            row.update(planning_relative_lift=round(plan_rel, 4), p1=round(p1, 5), p2=round(p2, 5), n_per_arm=n)
            if n is None:
                row["reason"] = (f"can't size it: the baseline {p1:.2%} and the target {p2:.2%} must both be between 0% "
                                 "and 100% and differ")
        plans.append(row)
    sized = [p["n_per_arm"] for p in plans if p.get("n_per_arm")]
    arms = 1 + len(picks)
    n_arm = max(sized) if sized else None
    total = n_arm * arms if n_arm else None
    days = math.ceil(total / daily) if (total and daily) else None

    out = {
        "version": VERSION, "source": data["source"], "metric": data["metric"], "available_sources": data.get("available"),
        "simulated": True, "label": "This ranking comes from simulated people, so use it only to pick what to test for real.",
        "shrink_factor": k, "variants": vs,
        "leader": leader["id"], "cannot_separate": [v["id"] for v in vs if v["group"] == "cannot separate"],
        "drop": [v["id"] for v in vs if v["group"] == "drop" and v is not ctrl],
        "control": {"id": ctrl["id"], "basis": basis},
        "test_for_real": [ctrl["id"]] + [v["id"] for v in picks],
        "plan": {"alpha": alpha, "power": power, "two_sided": True, "planning_share_of_simulated_lift": PLANNING_SHARE,
                 "baseline": round(p1, 5), "baseline_is_simulated": baseline is None, "arms": arms,
                 "per_candidate": plans, "n_per_arm": n_arm, "total": total, "daily": daily, "days": days,
                 "formula": ("n = (z(1-a/2) * sqrt(2 pbar (1 - pbar)) + z(1-b) * sqrt(p1 (1 - p1) + p2 (1 - p2)))^2 / (p2 - p1)^2, "
                             "pbar = (p1 + p2) / 2; p2 = baseline x (1 + half the simulated relative lift)")},
    }
    out["warnings"] = _warnings(out, vs)
    return out


def _warnings(t: Dict[str, Any], vs: List[Dict[str, Any]]) -> List[str]:
    w = []
    if t["plan"]["baseline_is_simulated"]:
        w.append("No --baseline given: the plan uses the control's simulated rate. Simulated rates run high; pass your "
                 "real rate for a usable sample size.")
    if t["plan"]["n_per_arm"] and not t["plan"]["daily"]:
        w.append("Pass --daily (visitors or impressions per day across the whole test) to get the test length.")
    if any(v["group"] == "drop" for v in vs) and len(vs) - len(t["drop"]) <= 2:
        w.append("Most variants were dropped on simulated evidence alone. If a dropped one matters to you, test it anyway.")
    thin = [v["id"] for v in vs if v["n"] < 30]
    if thin:
        w.append(f"Fewer than 30 simulated people or impressions behind {', '.join(thin)}: wide intervals.")
    w.append(f"Tests against the control use alpha {t['plan']['alpha']:g} each, with no correction for several arms.")
    return w


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def markdown(t: Dict[str, Any], run_name: str = "") -> str:
    vs = {v["id"]: v for v in t["variants"]}
    p = t["plan"]

    def line(vid: str) -> str:
        v = vs[vid]
        return (f"{vid} ({v['label']}): simulated {v['rate']:g}%, shrunk {v['shrunk']:g}%, 95% Wilson limits shrunk the "
                f"same way {v['interval'][0]:g}-{v['interval'][1]:g}% from {v['n']} simulated "
                + ("people" if t["source"] != "feed" else "impressions"))
    L = [f"# Variant triage{': ' + run_name if run_name else ''} (simulated ranking)", "",
         t["label"] + f" Metric: {t['metric']}. Rates are pulled {100 * (1 - t['shrink_factor']):.0f}% toward the "
         "average because simulated gaps run larger than real ones.", "", "## Test these for real", ""]
    L.append(f"- Control: {line(t['control']['id'])} ({t['control']['basis']}).")
    L += [f"- {line(vid)}." for vid in t["test_for_real"][1:]]
    L += ["", "## Drop these", ""]
    L += ([f"- {line(vid)}. Its simulated interval sits below the leader's." for vid in t["drop"]]
          or ["- None. Every variant overlaps the leader in simulation."])
    others = [vid for vid in t["cannot_separate"] if vid not in t["test_for_real"]]
    L += ["", "## Can't separate in simulation", "",
          f"These overlap the leader ({t['leader']}). The simulation cannot tell them apart; the top {len(t['test_for_real']) - 1} "
          "by shrunk rate go to the real test.", ""]
    L += [f"- {line(vid)}." for vid in others] or ["- No others."]
    L += ["", "## How long the real test takes", ""]
    for c in p["per_candidate"]:
        if c.get("n_per_arm"):
            L.append(f"- {c['id']} vs control: simulated lift {100 * c['simulated_relative_lift']:.1f}% (relative), planned "
                     f"for half of it, {100 * c['planning_relative_lift']:.1f}%: {c['p1']:.2%} vs {c['p2']:.2%} needs "
                     f"{c['n_per_arm']:,} per arm.")
        else:
            L.append(f"- {c['id']} vs control: {c['reason']}.")
    if p["n_per_arm"]:
        L.append(f"- Whole test: {p['arms']} arms x {p['n_per_arm']:,} = {p['total']:,}"
                 + (f", about {p['days']} days at {p['daily']:,.0f} a day." if p["days"] else "."))
    L += ["", f"Real baseline: {p['baseline']:.2%}" + (" (the control's simulated rate, no --baseline given)" if p["baseline_is_simulated"] else "")
          + f". Two-sided alpha {p['alpha']}, power {p['power']}.", "",
          "Formula per arm: n = (z(1-a/2) x sqrt(2 pbar (1 - pbar)) + z(1-b) x sqrt(p1 (1 - p1) + p2 (1 - p2)))^2 / (p2 - p1)^2, "
          "with pbar = (p1 + p2) / 2 and p2 = baseline x (1 + half the simulated relative lift).", "",
          "## All variants (simulated)", "", "| Variant | Simulated | Shrunk | 95% Wilson limits, shrunk | n | Group |",
          "|---|---|---|---|---|---|"]
    for v in t["variants"]:
        L.append(f"| {v['id']}{' (control)' if v.get('is_control') else ''} | {v['rate']:g}% | {v['shrunk']:g}% | "
                 f"{v['interval'][0]:g}-{v['interval'][1]:g}% | {v['n']} | {v['group']} |")
    if t["warnings"]:
        L += ["", "## Read with care", ""] + [f"- {x}" for x in t["warnings"]]
    return "\n".join(L) + "\n"


def write(t: Dict[str, Any], run_dir: str, out: Optional[str] = None) -> Dict[str, str]:
    path = out or os.path.join(run_dir, "triage.json")
    md = os.path.splitext(path)[0] + ".md"
    if os.path.normcase(os.path.abspath(md)) == os.path.normcase(os.path.abspath(path)):
        raise ValueError(f"triage: --out must not end in .md: the JSON and the Markdown would both be {path}")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(t, f, ensure_ascii=False, indent=2)
    with open(md, "w", encoding="utf-8") as f:
        f.write(markdown(t, os.path.basename(os.path.abspath(run_dir))))
    return {"json": os.path.abspath(path), "markdown": os.path.abspath(md)}
