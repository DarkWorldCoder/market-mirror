"""
overview.py - the dashboard top: the coloured KPI strip ("At a glance") and the one-page brief that sits next
to the decision card. Everything is read from the run bundle, the marketing analysis (marketing.analyze) and
market_report.json; nothing is computed twice. Stdlib only.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse
from typing import Any, Dict, List, Optional, Tuple

try:  # stdlib only
    import ui  # type: ignore
    import marketing  # type: ignore
except ImportError:  # pragma: no cover - imported as a package
    from . import ui  # type: ignore
    from . import marketing  # type: ignore

_e, _t = ui.esc, ui.trunc
_LEAD_NUM = re.compile(r"^\s*\d+[.)]\s*")   # "1. Fix ..." inside an <ol> would read "1. 1. Fix ..."


def _pct(v: Any) -> str:
    return ui.fnum(v, ".0f", "%")


def _num(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{int(f):,}" if f == int(f) else f"{f:,.2f}"


def feed_best(bundle: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The winning creative of the feed test with its metrics, seed spread and organic baseline."""
    ft = bundle.get("feed_test") or {}
    s = ft.get("summary") or {}
    per = s.get("per_creative") or {}
    if not per:
        return None
    ranked = [c for c in s.get("ranked") or list(per) if c in per]
    cid = ranked[0]
    cr = next((c for c in ft.get("creatives") or [] if c.get("id") == cid), {})
    ms = ft.get("multi_seed") or {}
    seeds = ms.get("n") or 1
    spread = ((ms.get("spread") or {}).get(cid) or {}).get("expected_ctr") if seeds > 1 else None
    return {"id": cid, "platform": cr.get("platform"), "m": per[cid], "spread": spread, "seeds": seeds,
            "base": (s.get("organic_baseline") or {}).get(cr.get("platform")) or {}}


def email_best(bundle: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    et = bundle.get("email_test") or {}
    s = et.get("summary") if isinstance(et.get("summary"), dict) else et
    per = (s or {}).get("per_email") or {}
    if not per:
        return None
    ranked = [c for c in s.get("ranked") or list(per) if c in per]
    return {"id": ranked[0], **per[ranked[0]]}


def active_providers(bundle: Dict[str, Any]) -> List[str]:
    """Ordered list of distinct LLM providers recorded across personas, feed test, and analyst panel."""
    seen: List[str] = []

    def _add(p: Any) -> None:
        s = str(p or "").strip().lower()
        if s and s not in seen:
            seen.append(s)

    def _d(v: Any) -> Dict[str, Any]:
        return v if isinstance(v, dict) else {}

    for r in _personas(bundle):
        _add(ui.persona_provider(r))
    for k in _d(_d(_d(bundle.get("feed_test")).get("summary")).get("by_provider")):
        _add(k)
    panel = _d(bundle.get("analyst_panel"))
    for k in _d(_d(panel.get("consensus")).get("by_provider")):
        _add(k)
    for a in panel.get("analysts") or [] if isinstance(panel.get("analysts"), list) else []:
        if isinstance(a, dict):
            _add(a.get("provider"))
    return [p for p in seen if p not in ("grounded", "real_intake")]


def _personas(bundle: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [r for r in ((bundle.get("config") or {}).get("persona_index") or [])
            if isinstance(r, dict) and r.get("kind") == "persona"]


def kpi_strip(bundle: Dict[str, Any], mk: Dict[str, Any]) -> str:
    """Coloured tiles for whatever exists: people, would convert, expected converts, trust, best ad CTR,
    pitch score, email click rate, cost per lead, and multi-model ensemble."""
    tiles: List[str] = []
    people = int(mk.get("people") or 0)
    o = mk.get("overall") or {}
    ssr = o.get("ssr") or {}
    has = bool(mk.get("has_survey"))
    answered = int(mk.get("answered") or 0)
    engaged = int(mk.get("engaged") or 0)
    grounded = sum(1 for r in _personas(bundle) if ui.persona_provenance(r) == "grounded")
    if people:
        hint = (f"{answered} surveyed · {engaged} joined the conversation" if has else f"{engaged} joined the conversation")
        if grounded:
            hint += f" · {grounded} grounded"
        tiles.append(ui.kpi(f"{people:,}", "Simulated people", hint, color=1, bar=100 * engaged / people))
    goal = marketing._goal_verb(mk.get("goal"))
    if has and o.get("convert_yes") is not None:
        tiles.append(ui.kpi(_pct(o["convert_yes"]), f"Would {goal}",
                            f'+{_pct(o.get("convert_maybe"))} maybe · simulated answers',
                            color=3, bar=o["convert_yes"]))
        fn = mk.get("funnel") or []
        if len(fn) >= 4:
            exp = fn[3][1]
            tiles.append(ui.kpi(_num(exp), "Simulated likely converts", f"of {answered} surveyed: would click, then {goal}",
                                color=6, bar=(100 * float(exp) / answered) if answered else None))
        tr = ssr.get("trust") if isinstance(ssr.get("trust"), dict) else {}
        if ui.num(tr.get("mean")) is not None:
            tiles.append(ui.kpi(ui.fnum(tr["mean"], ".1f", "/5"), "Trust",
                                f'±{ui.fnum(tr.get("sd"), ".1f")} spread, from free text' if ui.num(tr.get("sd")) is not None
                                else "from free text", color=7, bar=(ui.num(tr["mean"]) - 1) / 4 * 100))
        elif ui.num(o.get("trust")) is not None:
            tiles.append(ui.kpi(f'{ui.fnum(o["trust"])}/10', "Trust", "stated, average", color=7, bar=ui.num(o["trust"]) * 10))
    fb = feed_best(bundle)
    v = None
    if fb:
        v = ui.num((fb["spread"] or {}).get("mean")) if isinstance(fb["spread"], dict) else None
        v = v if v is not None else ui.num(fb["m"].get("expected_ctr"))
    if fb and v is not None:
        hint = f'{fb["id"]} · {ui.PLATFORM_LABEL.get(fb["platform"], fb["platform"] or "")}'.rstrip(" ·")
        delta, bar = None, None
        base_ctr = ui.num((fb["base"] or {}).get("ctr"))
        if isinstance(fb["spread"], dict) and ui.num(fb["spread"].get("min")) is not None:
            delta = f'range {fb["spread"]["min"]}–{fb["spread"].get("max")}% over {fb["seeds"]} seeds'
        elif base_ctr is not None:
            delta = f'{v - base_ctr:+.1f} pt vs organic posts'
        else:
            bar = min(100.0, v / 5 * 100)
        tiles.append(ui.kpi(f"{v:g}%", "Best ad, simulated CTR", hint, delta, color=2, bar=bar))
    pitch = bundle.get("pitch") or {}
    if pitch.get("pitch_score") is not None:
        before, after = pitch.get("verdict_before") or {}, pitch.get("verdict_after") or {}
        d = float(after.get("yes") or 0) - float(before.get("yes") or 0)
        tiles.append(ui.kpi(f'{pitch["pitch_score"]}/100', "Pitch score",
                            f'{after.get("yes", 0)}% say yes · {len(pitch.get("hot_leads") or [])} hot leads',
                            f"{d:+.0f} pt after rebuttals" if d else None, color=4, bar=float(pitch["pitch_score"])))
    eb = email_best(bundle)
    if eb and eb.get("click_rate") is not None:
        tiles.append(ui.kpi(_pct(eb["click_rate"]), "Email click rate", f'{eb["id"]} · opens {_pct(eb.get("open_rate"))}',
                            color=5, bar=float(eb["click_rate"])))
    if fb:
        pr = fb["m"].get("projection") or {}
        cpl = pr.get("cpl") if pr.get("cpl") is not None else pr.get("cost_per_conversion")
        if cpl is not None:
            cur = pr.get("currency") or ""
            delta = None
            if pr.get("break_even_cpl"):
                be = float(pr["break_even_cpl"])
                delta = (f"+{be - float(cpl):g} {cur} under break-even" if float(cpl) <= be
                         else f"-{float(cpl) - be:g} {cur} over break-even")
            tiles.append(ui.kpi(f"{_num(cpl)} {cur}".strip(), "Cost per lead",
                                f'at a {_num(pr.get("budget"))} {cur} budget'.replace("  ", " "), delta, color=8))
    # "antigravity (played by claude)" is antigravity's people, not another model
    provs = list(dict.fromkeys(p.partition(" (played by ")[0] for p in active_providers(bundle)))
    if len(provs) >= 2:
        tiles.append(ui.kpi(f"{len(provs)} models", "Multi-AI ensemble", " · ".join(p.upper() for p in provs[:4]), color=7, bar=100.0))
    if not tiles:
        return ""
    return '<div class="kpi-strip">' + "".join(tiles) + "</div>"


_MONEY = re.compile(r"\d[\d,]*(?:\.\d+)?")
# three capitals are a currency code, except the words a budget is often written with
_CODE = r"\b(?!(?:CPA|CPC|CPL|CPM|MAX|MIN|PER)\b)([A-Z]{3})\b"
_CUR = re.compile(rf"{_CODE}|([$€£₹])")
_CUR_BEFORE = re.compile(rf"(?:{_CODE}\s*)?([$€£₹])?\s*$")
_CUR_AFTER = re.compile(rf"\s*(?:{_CODE}|([$€£₹]))")


def _budget_amount(budget: str) -> Optional[Tuple[str, float]]:
    """Currency and amount of one budget: the first number written next to a currency ("Q3 budget $500" is $500),
    else the first number."""
    numbers = list(_MONEY.finditer(budget))
    if not numbers:
        return None
    number, cur = numbers[0], _CUR.search(budget)
    for m in numbers:
        if budget[:m.start()][-1:].isalpha():  # the 3 in "Q3"
            continue
        near = _CUR_BEFORE.search(budget[:m.start()])
        if not (near and any(near.groups())):
            near = _CUR_AFTER.match(budget[m.end():])
        if near:
            number, cur = m, near
            break
    # "500,50" has a decimal comma, "1,500" does not
    value = float(re.sub(r",(\d{1,2})$", r".\1", number.group()).replace(",", ""))
    return (cur.group(1) or cur.group(2)) if cur else "", value


def _budget_total(ads: List[Dict[str, Any]]) -> str:
    """The ad budgets added up per currency as written, in order of appearance: "$500 + EUR 300" (#303)."""
    totals: Dict[str, float] = {}
    for ad in ads:
        found = _budget_amount(str(ad.get("budget") or ""))
        if found:
            totals[found[0]] = totals.get(found[0], 0.0) + found[1]
    return " + ".join(f"{cur} {_num(total)}" if len(cur) == 3 else f"{cur}{_num(total)}"
                      for cur, total in totals.items() if total)


def brief_card(bundle: Dict[str, Any], mk: Dict[str, Any], decision: Optional[Dict[str, Any]]) -> str:
    """The one-page brief: three numbers, three actions, the next test, the budget plan and the 30-day plan
    when the report has them (market_report.json: action_plan, sections.budget_plan, sections.thirty_day_plan)."""
    mr = bundle.get("market_report") or {}
    sec = mr.get("sections") or {}
    ap = mr.get("action_plan") or sec.get("action_plan") or {}
    o = mk.get("overall") or {}
    ssr = o.get("ssr") or {}
    goal = marketing._goal_verb(mk.get("goal"))
    numbers: List[Tuple[str, str]] = []
    if mk.get("has_survey") and o.get("convert_yes") is not None:
        numbers.append((ui.pct_ci(o["convert_yes"], int(mk.get("answered") or 0)), f"would {goal}"))
        if ssr.get("purchase"):
            numbers.append((f'{ssr["purchase"]["mean"]:.1f}/5', "purchase intent"))
        elif ui.num((ssr.get("trust") or {}).get("mean")) is not None:
            # same source as the At a glance tile (kpi_strip): the free-text mean on 1-5 when saved (#668)
            numbers.append((f'{ui.fnum(ssr["trust"]["mean"], ".1f", "/5")}', "trust, from free text"))
        elif o.get("trust") is not None:
            numbers.append((f'{o["trust"]}/10', "trust, stated"))
    fb = feed_best(bundle)
    if fb and fb["m"].get("expected_ctr") is not None:
        numbers.append((f'{fb["m"]["expected_ctr"]:g}%', f'expected CTR, {fb["id"]}'))
    pitch = bundle.get("pitch") or {}
    if len(numbers) < 3 and pitch.get("pitch_score") is not None:
        numbers.append((f'{pitch["pitch_score"]}/100', "pitch score"))
    if len(numbers) < 3 and mk.get("people"):
        numbers.append((_num(mk["people"]), "simulated people"))
    numbers = numbers[:3]

    actions = [_t(f, 150) for f in (ap.get("fixes") or []) if f][:3]
    if not actions and decision:
        actions = [f"Answer the {str(f).lower()} objection before scaling" for f in decision.get("fixes") or []][:3]
    if not actions:
        for p in (mk.get("playbook") or [])[:3]:
            if p.get("lead_with"):
                actions.append(f'{p["segment"]}: lead with “{_t(p["lead_with"], 90)}”')

    rt = ap.get("retest") or {}
    next_test: Optional[Tuple[str, Optional[str], Optional[str]]] = None
    if rt.get("what"):
        next_test = (_t(rt["what"], 240), rt.get("success_looks_like"), rt.get("when"))
    else:
        ideas = (bundle.get("ideas") or {}).get("ideas") or []
        if ideas:
            i0 = ideas[0]
            next_test = (i0.get("title") or "", i0.get("success_looks_like"), i0.get("duration"))

    budget_html = ""
    bp = sec.get("budget_plan") or {}
    if bp.get("lines"):
        rows = [[l.get("where") or "–", f'{l.get("share_pct")}%' if l.get("share_pct") is not None else "–",
                 l.get("amount") or "–", l.get("expected_cpl") or "–"] for l in bp["lines"]]
        budget_html = (f'<h4>Budget plan{" · " + _e(bp.get("total")) if bp.get("total") else ""}</h4>'
                       + ui.table(["Where", "Share", "Amount", "Expected CPL"], rows, sortable=False)
                       + (f'<p class="muted small">Hold back: {_e(bp["hold_back"])}</p>' if bp.get("hold_back") else ""))
    elif ap.get("ads"):
        total = _budget_total(ap["ads"])
        items = "".join(
            f'<li><b>{_e(ad.get("audience") or "–")}</b> · {_e(ad.get("creative_id") or "")} · '
            f'{_e(", ".join(str(p).title() for p in ad.get("platforms") or []))} · {_e(ad.get("budget") or "")}'
            + (f' · {_e(ad.get("duration"))}' if ad.get("duration") else "") + "</li>" for ad in ap["ads"][:6])
        budget_html = f'<h4>Budget plan{" · " + _e(total) if total else ""}</h4><ul>{items}</ul>'

    plan_html = ""
    tp = sec.get("thirty_day_plan") or []
    if tp:
        rows = [[f'Week {w.get("week")}' if w.get("week") is not None else "–", _t(w.get("do"), 140),
                 w.get("owner") or "–", _t(w.get("measure"), 90)] for w in tp if isinstance(w, dict)]
        plan_html = "<h4>The next 30 days</h4>" + ui.table(["Week", "Do", "Owner", "Measure"], rows, sortable=False)

    if not (numbers or actions or next_test or budget_html or plan_html):
        return ""
    html = ['<div class="card brief"><h3>One-page brief</h3>']
    if numbers:
        html.append('<h4>Three numbers</h4><div class="kpis three">' + "".join(ui.kpi(v, k, cls="sm") for v, k in numbers) + "</div>")
    if actions:
        html.append("<h4>Three actions</h4><ol>" + "".join(f"<li>{_e(_LEAD_NUM.sub('', str(a)))}</li>" for a in actions) + "</ol>")
    if next_test:
        what, success, when = next_test
        html.append(f"<h4>Next test</h4><p>{_e(what)}</p>"
                    + (f'<p class="muted small">Success looks like: {_e(_t(success, 200))}</p>' if success else "")
                    + (f'<p class="muted small">When: {_e(when)}</p>' if when else ""))
    html.append(budget_html + plan_html + "</div>")
    return "".join(html)


def decision_row(decision_html: str, brief_html: str) -> str:
    """Two columns: the decision card and the brief (one column on phones)."""
    return f'<div class="dash-row">{decision_html}{brief_html}</div>'


def funnel_waterfall_card(bundle: Dict[str, Any], mk: Dict[str, Any]) -> str:
    """Conversion waterfall card: survey funnel and/or winning ad post-click funnel."""
    """Every step's bar and percentage are a share of the first step, so the numbers read one way only."""
    raw: List[Tuple[str, float]] = []
    fn = [x for x in (mk.get("funnel") or []) if isinstance(x, (list, tuple)) and len(x) >= 2]
    if len(fn) >= 2:
        raw = [(str(label), v) for label, v in ((x[0], ui.num(x[1])) for x in fn) if v is not None]
    else:
        fb = feed_best(bundle)
        m = fb["m"] if fb else {}
        imp = ui.num(m.get("impressions"))
        if imp:
            raw = [("Impressions", imp)]
            ts = ui.num(m.get("thumb_stop"))
            if ts is not None:
                raw.append(("Thumb-stopped", float(round(imp * ts / 100.0))))
            if ui.num(m.get("clicks")) is not None:
                raw.append(("Clicked ad", ui.num(m.get("clicks"))))
            lf = m.get("landing") if isinstance(m.get("landing"), dict) else {}
            if ui.num(lf.get("clicks")):
                raw += [(label, ui.num(lf.get(key))) for label, key in (("Page loaded", "page_loaded"),
                        ("Started form", "form_started"), ("Converted", "converted")) if ui.num(lf.get(key)) is not None]
    if len(raw) < 2 or not raw[0][1]:
        return ""
    top_label, top_v = raw[0]
    rows = "".join(
        f'<div class="wf-step"><span class="wf-label" title="{_e(lbl)}">{_e(lbl)}</span>'
        f'<span class="wf-meta">{_e(_num(v))} <span class="wf-drop">{100.0 * v / top_v:.0f}%</span></span>'
        f'<span class="wf-track"><span class="wf-fill" style="width:{max(1.0, min(100.0, 100.0 * v / top_v)):.1f}%"></span></span></div>'
        for lbl, v in raw)
    fb = feed_best(bundle)
    lf = (fb["m"].get("landing") or {}) if fb else {}
    lf = lf if isinstance(lf, dict) else {}
    bits = [f'{_num(lf[k])} {label}' for k, label in (("price_blocked", "blocked by their wallet cap"),
                                                       ("dealbreaker_blocked", "blocked by a dealbreaker"),
                                                       ("say_do_gap", "said yes but dropped (say-vs-do gap)"))
            if ui.num(lf.get(k))]
    friction_note = (f'<p class="muted small wf-note"><strong>After the click:</strong> {_e(" · ".join(bits))}.</p>' if bits else "")
    return (
        '<div class="card wf-card"><div class="card-hd"><h3>Conversion waterfall</h3>'
        f'<span class="card-eyebrow">% of {_e(top_label.lower())}</span></div>'
        f'<div class="funnel-wf">{rows}</div>{friction_note}</div>'
    )


def _writer_and_player(label: str) -> Tuple[str, str]:
    """"antigravity (played by claude)" -> ("antigravity", "claude"); a plain provider writes and plays its people."""
    m = re.match(r"^(.*?)\s*\(played by (.+)\)$", label)
    return (m.group(1).strip(), m.group(2).strip()) if m else (label, label)


def ensemble_card(bundle: Dict[str, Any], mk: Dict[str, Any]) -> str:
    """Which LLM providers wrote and played the people (and analysts), and where the people came from. Only what the
    run recorded: without a recorded provider (older runs, single-model runs that do not tag people) there is no card.
    One row per writer: a stand-in ("antigravity (played by claude)") is the same people as the writer's feed-test and
    analyst rows, so it is never counted twice."""
    index = _personas(bundle)
    people: Dict[str, int] = {}
    players: Dict[str, List[str]] = {}
    for r in index:
        p = ui.persona_provider(r)
        if not p:
            continue
        writer, player = _writer_and_player(p)
        people[writer] = people.get(writer, 0) + 1
        if player not in players.setdefault(writer, []):
            players[writer].append(player)
    ft_prov = ((bundle.get("feed_test") or {}).get("summary") or {}).get("by_provider") or {}
    ap_prov = (((bundle.get("analyst_panel") or {}).get("consensus") or {}).get("by_provider") or {})
    ft_prov = {_writer_and_player(str(k).lower())[0]: v for k, v in ft_prov.items()} if isinstance(ft_prov, dict) else {}
    ap_prov = {_writer_and_player(str(k).lower())[0]: v for k, v in ap_prov.items()} if isinstance(ap_prov, dict) else {}
    writers = [p for p in dict.fromkeys(list(people) + list(ft_prov) + list(ap_prov)) if p and p not in ("grounded", "real_intake")]
    if not writers:
        return ""
    sources = {"grounded": 0, "synthetic": 0}
    for r in index:
        kind = ui.persona_provenance(r)
        if kind:
            sources[kind] += 1

    def badge(p: str) -> str:
        return f'<span class="mm-provider-badge" data-prov="{_e(p)}">{_e(p)}</span>'

    rows, answering = [], []
    for w in writers:
        ft = ft_prov.get(w) if isinstance(ft_prov.get(w), dict) else {}
        ap = ap_prov.get(w) if isinstance(ap_prov.get(w), dict) else {}
        played = players.get(w) or [w]
        answering += [p for p in played if p not in answering]
        n_pers = people.get(w) or ui.num(ft.get("personas"))
        ctr = ui.num(ft.get("expected_ctr")) if ui.num(ft.get("expected_ctr")) is not None else ui.num(ft.get("ctr"))
        sig = (f"CTR {ctr:g}%" if ctr is not None else f"Analysts: {ap['winner']}" if ap.get("winner") else "–")
        rows.append([ui.Raw(badge(w)), ui.Raw(" ".join(badge(p) for p in played)), _num(n_pers) if n_pers else "–", sig])
    known = sources["grounded"] + sources["synthetic"]
    prov_pills = "".join(
        f'<span class="pill {cls}">{n:,} {label}</span>'
        for n, label, cls in ((sources["grounded"], "grounded in real intake", "prov-pill-real"),
                              (sources["synthetic"], "model-written", "prov-pill-synth")) if n)
    if prov_pills and known < len(index):
        prov_pills += f'<span class="pill prov-pill-synth">{len(index) - known:,} not recorded</span>'
    if answering == writers:
        eyebrow = f'{len(writers)} provider{"s" if len(writers) != 1 else ""}'
    else:
        eyebrow = (f'{len(writers)} writer{"s" if len(writers) != 1 else ""} · '
                   f'{len(answering)} answering model{"s" if len(answering) != 1 else ""}')
    return (
        '<div class="card ens-card"><div class="card-hd"><h3>Models and sources</h3>'
        f'<span class="card-eyebrow">{_e(eyebrow)}</span></div>'
        + ui.table(["Written by", "Played by", "People", "Signal"], rows, sortable=False)
        + (f'<div class="ens-pills">{prov_pills}</div>' if prov_pills else "") + "</div>"
    )


def cockpit_bento(bundle: Dict[str, Any], mk: Dict[str, Any], decision: Optional[Dict[str, Any]], decision_html: str) -> str:
    """The decision, the brief and the side cards (conversion waterfall, models and sources). On wide screens the
    side cards are a third column; below 1400px they drop into a full-width row under the two (tokens.py .bento-side)."""
    brief = brief_card(bundle, mk, decision)
    wf = funnel_waterfall_card(bundle, mk)
    ens = ensemble_card(bundle, mk)
    side = [x for x in (wf, ens) if x]
    if side and brief:
        return (
            '<div class="bento cockpit">'
            f'<div class="span-5 bento-dec">{decision_html}</div>'
            f'<div class="span-4 bento-brief">{brief}</div>'
            f'<div class="span-3 bento-side">{"".join(side)}</div>'
            '</div>'
        )
    return decision_row(decision_html, brief + "".join(side))


def evidence_section(research: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """Cited public feedback, with provenance and blocked-source notes visible."""
    if not isinstance(research, dict):
        return None
    quotes = [q for q in research.get("quotes") or [] if isinstance(q, dict) and q.get("url")]
    notes = (research.get("summary") or {}).get("notes") or []
    if not quotes and not notes:
        return None
    rows = []
    for q in quotes[:20]:
        url = str(q["url"])
        link = f'<a href="{_e(url)}" rel="noopener noreferrer" target="_blank">Source</a>' if urlparse(url).scheme in ("http", "https") else _e(url)
        rows.append(f'<tr><td>{_e(_t(q.get("text"), 220))}</td><td>{link}</td>'
                    f'<td>{_e(q.get("date") or "Unknown")}</td><td>{_e(q.get("market") or "Unspecified")}</td>'
                    f'<td>{_e(q.get("quality") or "Unverified")}</td></tr>')
    note_html = "".join(f'<li>{_e(n)}</li>' for n in notes)
    html = ui.section_head("Public-source findings", "Source dates and markets are shown only where the source supplies them; feedback remains unverified.")
    if note_html:
        html += f'<div class="callout"><strong>Source limitations</strong><ul>{note_html}</ul></div>'
    if rows:
        html += '<div class="card tbl"><table><thead><tr><th>Finding</th><th>Link</th><th>Date</th><th>Market</th><th>Quality</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>'
    return ("evidence", "Evidence", html)


def campaign_section(plan: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if not isinstance(plan, dict) or not plan.get("test_specs"):
        return None
    budget = plan.get("budget") or {}
    rows = []
    for spec in plan["test_specs"]:
        amount = (spec.get("budget") or {}).get("amount")
        rows.append([spec.get("type"), spec.get("exposure_context"), spec.get("actual_outcome_metric"),
                     f'{_num(amount)} {budget.get("currency") or ""}' if amount is not None else "–",
                     spec.get("next_real_world_test")])
    html = ui.section_head("Campaign plan", "Draft channel assumptions and next controlled tests. Nothing has been sent or purchased.")
    html += f'<p><strong>Goal:</strong> {_e(plan.get("goal"))} · <strong>Budget:</strong> {_e(_num(budget.get("amount")))} {_e(budget.get("currency"))}</p>'
    html += ui.table(["Test", "Exposure", "Real outcome", "Draft budget", "Next real test"], rows, sortable=False)
    if plan.get("unknowns"):
        html += '<div class="callout"><strong>Evidence gaps</strong><ul>' + "".join(f'<li>{_e(x)}</li>' for x in plan["unknowns"]) + '</ul></div>'
    return ("campaign", "Campaign", html)


def prediction_section(data: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if not isinstance(data, dict) or not data.get("predictions"):
        return None
    rows = [[p.get("what"), p.get("simulated"), p.get("predicted") if p.get("predicted") is not None else "Directional only",
             p.get("basis"), p.get("status")] for p in data["predictions"]]
    return ("predictions", "Predictions", ui.section_head("Prediction evidence", data.get("note"))
            + ui.table(["Outcome", "Simulation", "Calibrated estimate", "Basis", "Status"], rows, sortable=False))


def study_section(study: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    scenarios = (study or {}).get("scenarios") or []
    if not scenarios:
        return None
    labels = study.get("metric_labels") or {}
    keys = [key for key in labels if any((s.get("metrics") or {}).get(key) for s in scenarios)]
    rows = []
    for key in keys:
        row = [labels[key]]
        for scenario in scenarios:
            metric = (scenario.get("metrics") or {}).get(key) or {}
            value = metric.get("mean")
            observed = f' (seed range {metric["min"]}–{metric["max"]})' if metric.get("min") is not None and metric.get("max") is not None else ""
            row.append("–" if value is None else str(value) + observed)
        rows.append(row)
    conclusion = study.get("conclusion") or {}
    html = ui.section_head("Scenario comparison", "Same simulated people and seed assignments across scenarios; uncertainty reflects seed-to-seed spread.")
    stability = conclusion.get("stability_pct")
    stability_text = f"{stability}%" if stability is not None else "–"
    html += '<div class="card"><p><strong>Directional winner:</strong> ' + _e(conclusion.get("best_scenario") or "Unclear") + \
            ' · <strong>Stability:</strong> ' + _e(stability_text) + '</p>'
    chart_keys = [key for key in keys if any(isinstance(((s.get("metrics") or {}).get(key) or {}).get("mean"), (int, float)) for s in scenarios)]
    if chart_keys:
        preferred = conclusion.get("headline_metric")
        if preferred in chart_keys:
            chart_keys.remove(preferred)
            chart_keys.insert(0, preferred)
        html += '<p class="muted small">Dots show the mean; whiskers show the observed minimum and maximum across simulated seeds. These ranges describe simulation variation.</p>'
        html += '<div class="seg-tabs" aria-label="Scenario metric">' + ''.join(
            f'<button type="button" data-panel="study-{_e(key)}" aria-pressed="{"true" if i == 0 else "false"}">{_e(labels[key])}</button>'
            for i, key in enumerate(chart_keys)) + '</div>'
        for i, key in enumerate(chart_keys):
            measured = [(s, (s.get("metrics") or {}).get(key) or {}) for s in scenarios]
            measured = [(s, m) for s, m in measured if isinstance(m.get("mean"), (int, float))]
            spec = {"cats": [s.get("name") or "Scenario" for s, _ in measured],
                    "points": [[idx, m["mean"], m.get("min") if m.get("min") is not None else m["mean"],
                                m.get("max") if m.get("max") is not None else m["mean"]] for idx, (_, m) in enumerate(measured)],
                    "metric": labels[key]}
            html += f'<div class="seg-panel" data-panel="study-{_e(key)}"{" hidden" if i else ""}>' + \
                marketing.chart("scenario_ranges", spec, max(180, 55 * len(measured)), f'{labels[key]} by scenario, with observed seed ranges') + '</div>'
    if rows:
        html += ui.table(["Metric"] + [s.get("name") or "Scenario" for s in scenarios], rows, sortable=False)
    html += '</div>'
    return ("scenarios", "Scenarios", html)


def run_health(bundle: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    state = bundle.get("run_status") or {}
    manifest = bundle.get("run_manifest") or {}
    if not state and not manifest:
        return None
    status = state.get("runner_status") or manifest.get("runner_status") or "not started"
    completed_platforms = [p for p in ("twitter", "reddit") if state.get(p + "_completed")]
    rounds_complete = bool(completed_platforms) and not any(state.get(p + "_running") for p in ("twitter", "reddit"))
    social_label = "Rounds complete; interviews available" if rounds_complete and status == "running" else str(status).replace("_", " ")
    survey = bundle.get("survey") or {}
    responses = survey.get("responses") or []
    usable = sum(bool(r.get("answer")) for r in responses if isinstance(r, dict))
    ft = bundle.get("feed_test") or {}
    rows = [["Social simulation", social_label, f'{state.get("current_round", 0)}/{state.get("total_rounds", "?")} rounds; {state.get("total_actions_count", 0)} recorded actions'],
            ["Feed test", "Complete" if ft.get("summary") else "No result", f'{ft.get("personas_tested", "–")} simulated people'],
            ["Buyer survey", "Complete" if responses else "No result", f'{usable}/{len(responses)} usable answers' if responses else "Not collected"],
            ["Pipeline artifacts", "Complete" if manifest.get("finished_at") else "In progress" if manifest.get("started_at") else "Not recorded",
             manifest.get("finished_at") or manifest.get("started_at") or "–"]]
    html = ui.section_head("Run health", "Execution status and collected evidence. Completed social rounds can keep an interview environment open.")
    html += '<div class="card">' + ui.table(["Stage", "Status", "Measured evidence"], rows, sortable=False)
    if state.get("error") or manifest.get("error"):
        html += '<p class="callout" role="status">' + _e(state.get("error") or manifest.get("error")) + '</p>'
    html += '</div>'
    return ("run-health", "Run health", html)


OVERVIEW_JS = r"""
window.MM.charts.scenario_ranges=function(s,t){
 return {animation:!matchMedia('(prefers-reduced-motion: reduce)').matches,aria:{enabled:true},
 textStyle:{fontFamily:t.font,color:t.ink},grid:{left:12,right:32,top:16,bottom:30,containLabel:true},
 tooltip:{trigger:'item',renderMode:'richText',formatter:function(p){var d=p.data;return s.cats[d[0]]+'\nMean: '+d[1]+'\nObserved seed range: '+d[2]+'–'+d[3];}},
 xAxis:{type:'value',name:s.metric,nameLocation:'middle',nameGap:26,axisLabel:{color:t.muted},splitLine:{lineStyle:{color:t.grid}}},
 yAxis:{type:'category',inverse:true,data:s.cats,axisTick:{show:false},axisLine:{show:false},axisLabel:{color:t.ink2,width:130,overflow:'truncate'}},
 series:[{type:'custom',data:s.points,encode:{x:[1,2,3],y:0},renderItem:function(p,a){var m=a.coord([a.value(1),a.value(0)]),lo=a.coord([a.value(2),a.value(0)]),hi=a.coord([a.value(3),a.value(0)]);return {type:'group',children:[
 {type:'line',shape:{x1:lo[0],y1:lo[1],x2:hi[0],y2:hi[1]},style:{stroke:t.bar,lineWidth:3}},
 {type:'line',shape:{x1:lo[0],y1:lo[1]-6,x2:lo[0],y2:lo[1]+6},style:{stroke:t.bar,lineWidth:2}},
 {type:'line',shape:{x1:hi[0],y1:hi[1]-6,x2:hi[0],y2:hi[1]+6},style:{stroke:t.bar,lineWidth:2}},
 {type:'circle',shape:{cx:m[0],cy:m[1],r:6},style:{fill:t.ink,stroke:t.card,lineWidth:2}}]};}}]};
};
"""
