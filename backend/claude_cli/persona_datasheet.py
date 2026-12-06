"""Persona datasheet: who the simulated people are, where their facts came from, and how their mix compares with the
target population (persona_datasheet.json and persona_datasheet.md in every exported run).

Model-written persona detail adds bias (Li et al. 2025), so a reader needs to see how much of the panel is grounded in
real records, how much is written by a model, the target shares against the actual shares, the weights, and the
markets the models cover least. Everything is read from files the run already saved (config.json's persona_index,
persona_targets.json, research.json, and profiles for market coverage). Names and contact details are never written.

Stdlib only.
"""

from __future__ import annotations

import importlib.util
import math
import os
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

GAP_FLAG_POINTS = 5.0          # a cell this many points off its target is flagged
AGE_BANDS = ((18, 24), (25, 34), (35, 44), (45, 54), (55, 64))


def _band(age: Any) -> str:
    """Same age bands the persona planner rakes on."""
    try:
        a = int(age)
    except (TypeError, ValueError):
        return "?"
    for lo, hi in AGE_BANDS:
        if lo <= a <= hi:
            return f"{lo}-{hi}"
    return "65+" if a >= 65 else "<18"


def _grounded(r: Dict[str, Any]) -> bool:
    prov = r.get("provenance")
    demo = str((prov or {}).get("demographics") if isinstance(prov, dict) else "").strip().lower()
    return r.get("model_provider") == "grounded" or demo.startswith("real_intake")


def _coverage(bundle: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """evidence.market_coverage, loaded by path (the exporter is stdlib only)."""
    try:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", "evidence.py")
        spec = importlib.util.spec_from_file_location("mm_evidence_datasheet", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        return mod.market_coverage(bundle)
    except Exception:  # noqa: BLE001 - a missing module leaves the markets out, not the datasheet
        return None


def _w(r: Dict[str, Any]) -> float:
    """A person's raking weight; a person without one counts as 1.0 everywhere in this datasheet."""
    return float(r["weight"]) if r.get("weight") is not None else 1.0


def _weights(index: List[Dict[str, Any]]) -> Dict[str, Any]:
    ws = [_w(r) for r in index]
    total, sq = sum(ws), sum(w * w for w in ws)
    ws_sorted = sorted(ws)
    mid = len(ws_sorted) // 2
    median = ws_sorted[mid] if len(ws_sorted) % 2 else (ws_sorted[mid - 1] + ws_sorted[mid]) / 2
    explicit = sum(1 for r in index if r.get("weight") is not None)
    out = {"people": len(ws), "with_weight": explicit, "default_weight": len(ws) - explicit,
           "min": round(min(ws), 3), "median": round(median, 3), "max": round(max(ws), 3),
           "mean": round(total / len(ws), 3), "effective_people": round(total * total / sq, 1) if sq else 0.0}
    if not explicit:
        out["note"] = "No raking weights recorded: every person counts once."
    return out


def _shares(values: List[str], weights: List[float]) -> Dict[str, Dict[str, float]]:
    """Unweighted and weighted share of each category."""
    n = len(values) or 1
    wt = sum(weights) or 1.0
    counts, wsum = Counter(values), defaultdict(float)
    for v, w in zip(values, weights):
        wsum[v] += w
    return {c: {"actual": counts[c] / n, "weighted": wsum[c] / wt} for c in counts}


def _table(index: List[Dict[str, Any]], population: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One row per country, dimension and category: target share (from `population`), actual share, weighted share, gap."""
    by_country: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in index:
        by_country[str(r.get("country") or "").strip()].append(r)
    rows = []
    for country, group in sorted(by_country.items()):
        target = population.get(country) or population.get(country.lower()) or {}
        if not target:
            continue
        weights = [_w(r) for r in group]
        getters = {"age": lambda r: _band(r.get("age")), "gender": lambda r: str(r.get("gender") or "").strip().lower()}
        for dim, get in getters.items():
            raw = {str(k).lower(): float(v) for k, v in (target.get(dim) or {}).items()}
            if not raw:
                continue
            tot = sum(raw.values()) or 1.0
            tgt = {k: v / tot for k, v in raw.items()}
            shares = _shares([get(r) for r in group], weights)
            for cat in sorted(set(tgt) | set(shares)):
                actual = shares.get(cat, {}).get("actual", 0.0)
                weighted = shares.get(cat, {}).get("weighted", 0.0)
                t = tgt.get(cat, 0.0)
                gap = round(100 * (actual - t), 1)
                rows.append({"country": country, "dimension": dim, "category": cat, "people": len(group),
                             "target_pct": round(100 * t, 1), "actual_pct": round(100 * actual, 1),
                             "weighted_pct": round(100 * weighted, 1), "gap_points": gap,
                             "flag": abs(gap) >= GAP_FLAG_POINTS})
    return rows


def build(bundle: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The datasheet as a dict, or None when the run has no persona index."""
    cfg = bundle.get("config") or {}
    index = [r for r in cfg.get("persona_index") or [] if isinstance(r, dict) and r.get("kind", "persona") == "persona"]
    if not index:
        return None
    grounded = [r for r in index if _grounded(r)]
    n, g = len(index), len(grounded)
    sources = []
    if g:
        sources.append({"source": "customer records (intake, real_intake)", "people": g})
    research = bundle.get("research")
    voices = research.get("voices") if isinstance(research, dict) else None
    if isinstance(voices, list) and voices:
        sources.append({"source": "research voices (public posts and reviews)", "items": len(voices)})
    persona_targets = bundle.get("persona_targets") if isinstance(bundle.get("persona_targets"), dict) else {}
    an = persona_targets.get("analytics")
    if isinstance(an, dict) and an.get("segments"):
        labels = {str(s) for s in an["segments"]}
        from_analytics = sum(1 for r in index if str(r.get("segment") or "") in labels)
        src = str(an.get("source") or "")
        sources.append({"source": f"web analytics ({src or 'export'} segments)", "people": from_analytics})
    targets = persona_targets.get("population")
    targets = targets if isinstance(targets, dict) else {}
    table = _table(index, targets) if targets else []
    coverage = _coverage(bundle)
    notes = []
    if not targets:
        notes.append("No target population was recorded for this run, so there is no target-against-actual table.")
    if n - g and not g:
        notes.append("Every simulated person was written by a model; no real records were used.")
    if coverage and coverage.get("note"):
        notes.append(coverage["note"])
    return {
        "counts": {"people": n, "grounded": g, "derived": n - g,
                   "grounded_pct": round(100 * g / n, 1)},
        "sources": sources,
        "weights": _weights(index),
        "targets": {"available": bool(targets), "rows": table,
                    "flagged": sum(1 for r in table if r["flag"]), "gap_threshold_points": GAP_FLAG_POINTS},
        "markets": coverage,
        "notes": notes,
    }


def _pct(x: Any) -> str:
    return "–" if x is None else f"{x:g}%"


def markdown(ds: Dict[str, Any]) -> str:
    c = ds["counts"]
    lines = ["# Persona datasheet", "",
             "Who the simulated people are and how they compare with the target. Simulated people are not real "
             "people; read the numbers as directions.", "",
             "## Counts", "",
             f"- **People:** {c['people']}",
             f"- **Grounded in real records:** {c['grounded']} ({c['grounded_pct']}%)",
             f"- **Derived (written by a model):** {c['derived']}", "", "## Sources", ""]
    lines += [f"- {s['source']}: {s.get('people', s.get('items'))}" for s in ds["sources"]] or ["- None recorded."]
    w = ds["weights"]
    lines += ["", "## Weights", ""]
    lines += [f"- {w['people']} people ({w['with_weight']} with a raking weight, {w['default_weight']} counted as 1); "
              f"min {w['min']}, median {w['median']}, max {w['max']}, mean {w['mean']}; "
              f"effective people {w['effective_people']}."]
    if w.get("note"):
        lines += [f"- {w['note']}"]
    lines += ["", "## Target against actual", ""]
    t = ds["targets"]
    if t["rows"]:
        lines += ["| Country | Dimension | Category | Target | Actual | Weighted | Gap (pts) | Flag |",
                  "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {r['country']} | {r['dimension']} | {r['category']} | {_pct(r['target_pct'])} | "
                  f"{_pct(r['actual_pct'])} | {_pct(r['weighted_pct'])} | {r['gap_points']:+g} | "
                  f"{'off target' if r['flag'] else ''} |" for r in t["rows"]]
        lines += ["", f"{t['flagged']} cell(s) are at least {t['gap_threshold_points']:g} points off target."]
    else:
        lines += ["- No target population recorded."]
    lines += ["", "## Markets", ""]
    m = ds.get("markets")
    if m:
        lines += [f"- {m['people']} people with a country; {m['less_covered_pct']}% in markets the models represent "
                  f"less well" + (f" ({', '.join(m['markets'])})" if m.get("markets") else "") + "."]
    else:
        lines += ["- No countries recorded."]
    if ds.get("notes"):
        lines += ["", "## Notes", ""] + [f"- {x}" for x in ds["notes"]]
    return "\n".join(lines) + "\n"
