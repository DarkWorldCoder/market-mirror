"""The guardrail rule in the go / iterate / no-go decision.

A real A/B test can win on its main metric and still fail a guardrail: a non-inferiority margin on refunds or
retention that the data do not rule out crossing, or a guardrail that got significantly worse. `abtest analyze` then
says "hold" (Schultzberg, Ankargren & Franberg 2024: ship only when the primary metric wins and every guardrail
passes). When the run folder holds such a real abtest.json, the run's decision must not be "go": the dashboard's
decision card and the market report both drop a "go" to "iterate" and add one plain line naming the guardrail.

Pure functions on saved JSON, stdlib only, so the CLI exporter and the Flask report can both call them.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional

SIGNAL = "Real A/B test guardrail"


def _failed(g: Dict[str, Any]) -> bool:
    return not g.get("passed", not g.get("harmed"))


def _blocked_variant(res: Dict[str, Any]) -> Optional[str]:
    """The winner a guardrail held back: the best significant improvement, as abtest's verdict picks it."""
    wins = [c for c in res.get("comparisons") or [] if isinstance(c, dict) and c.get("significant")
            and c.get("direction") == "better"]
    if wins:
        return max(wins, key=lambda c: (c.get("diff_points") or {}).get("value") or 0).get("variant")
    rev = (res.get("revenue") or {}).get("comparisons") or {}
    good = [(nm, r) for nm, r in rev.items() if isinstance(r, dict) and r.get("significant")
            and ((r.get("cuped") or r.get("raw") or {}).get("diff") or 0) > 0]
    return max(good, key=lambda x: (x[1].get("cuped") or x[1].get("raw") or {}).get("diff") or 0)[0] if good else None


def hold(res: Any) -> Optional[Dict[str, Any]]:
    """{variant, guardrails, non_inferiority, line} when a real abtest.json says hold because of a guardrail."""
    if not isinstance(res, dict) or res.get("evidence") != "real":
        return None
    if (res.get("verdict") or {}).get("decision") != "hold":
        return None
    variant = _blocked_variant(res)
    rows = [g for g in res.get("guardrails") or [] if isinstance(g, dict) and _failed(g)]
    if variant is not None and any(g.get("variant") == variant for g in rows):
        rows = [g for g in rows if g.get("variant") == variant]
    if not rows:
        return None
    variant = variant or rows[0].get("variant")
    ni = [g for g in rows if g.get("margin")]
    hurt = [g for g in rows if not g.get("margin")]
    names: List[str] = []
    for g in rows:
        nm = str(g.get("metric"))
        if nm not in names:
            names.append(nm)
    parts = []
    if ni:
        parts.append(", ".join(f"{g['metric']} (margin {g['margin']})" for g in ni) + " did not pass non-inferiority")
    if hurt:
        parts.append(", ".join(str(g["metric"]) for g in hurt) + " got significantly worse")
    word = "guardrail" if len(names) == 1 else "guardrails"
    line = (f"Not a go: in the real A/B test {variant} won on {(res.get('input') or {}).get('metric') or 'the main metric'}"
            f", but the {word} {' and '.join(parts)}. Fix that and retest before scaling.")
    n = sum(int(a.get("n") or 0) for a in res.get("arms") or [] if isinstance(a, dict))
    return {"variant": variant, "guardrails": names, "non_inferiority": bool(ni), "line": line, "people": n,
            "evidence": "real"}


def apply(decision: Any, res: Any) -> Any:
    """The run's decision card with the rule applied: a "go" becomes "iterate", and a signal names the guardrail.
    Returns the decision unchanged when there is no held real test."""
    h = hold(res)
    if not h or not isinstance(decision, dict):
        return decision
    out = copy.deepcopy(decision)
    signals = [s for s in out.get("signals") or [] if s.get("name") != SIGNAL]
    signals.append({"name": SIGNAL, "vote": "iterate", "detail": h["line"], "n": h["people"]})
    out["signals"] = signals
    if out.get("decision") == "go":
        out["decision"] = "iterate"
        out["capped_from"] = "go"
        out["summary"] = "A guardrail failed in the real A/B test: fix it and retest before spending at scale."
    fixes = [f for f in out.get("fixes") or [] if not str(f).startswith("Guardrail: ")]
    out["fixes"] = ["Guardrail: " + ", ".join(h["guardrails"])] + fixes
    out["guardrail_hold"] = h
    return out


def cap_report(sections: Any, material: Any) -> None:
    """The market report's executive summary may not say go when the decision carries a guardrail hold; the line
    goes first in its bullets."""
    h = ((material or {}).get("decision") or {}).get("guardrail_hold") if isinstance(material, dict) else None
    ex = sections.get("executive_summary") if isinstance(sections, dict) else None
    if not h or not isinstance(ex, dict):
        return
    if str(ex.get("decision") or "").lower() == "go":
        ex["decision"] = "iterate"
    bullets = [b for b in ex.get("bullets") or [] if b != h["line"]] if isinstance(ex.get("bullets"), list) else []
    ex["bullets"] = [h["line"]] + bullets


_DECISION_LINE = re.compile(r"^\*\*Decision: ([A-Za-z\- ]*)\.\*\*", re.M)


def cap_saved_report(report: Any, decision: Any) -> Any:
    """A market report saved before the hold (market_report.json) is republished by the dashboard and its download:
    with a hold, a copy gets the capped executive summary and Markdown (go -> iterate, the line as the first
    bullet). Without a hold, or without a report, it is returned unchanged."""
    h = decision.get("guardrail_hold") if isinstance(decision, dict) else None
    if not h or not isinstance(report, dict):
        return report
    out = copy.deepcopy(report)
    if isinstance(out.get("sections"), dict):
        cap_report(out["sections"], {"decision": decision})
    md = out.get("markdown")
    if isinstance(md, str) and md.strip():
        m = _DECISION_LINE.search(md)
        if m and m.group(1).strip().lower() == "go":
            md = md[:m.start(1)] + "ITERATE" + md[m.end(1):]
            m = _DECISION_LINE.search(md)
        if h["line"] not in md:
            bullet = f"- {h['line']}\n"
            if m:
                end = md.find("\n", m.end())
                end = len(md) if end < 0 else end + 1
                if md[end:end + 1] == "\n":                  # the blank line before the bullets
                    end += 1
                md = md[:end] + bullet + md[end:]
            else:
                md = bullet + "\n" + md
        out["markdown"] = md
    return out
