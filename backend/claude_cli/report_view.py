"""
report_view.py - the plain-language report section (with the download bar in its header) and the
People cards for the dashboard. Stdlib only.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

try:  # stdlib only
    import ui  # type: ignore
except ImportError:  # pragma: no cover - imported as a package
    from . import ui  # type: ignore

_e, _t, _pill = ui.esc, ui.trunc, ui.pill

DL_LABELS = {
    "market_report.md": "Report (Markdown)", "action_plan.json": "Action plan (JSON)",
    "report.md": "Engine report (Markdown)", "survey_answers.csv": "Survey answers (CSV)",
    "segments.csv": "Results by audience (CSV)", "feed_test_sessions.csv": "Feed sessions (CSV)",
    "feed_test_creatives.csv": "Creatives + ROI (CSV)", "leads.csv": "Lead scores (CSV)",
    "analyst_panel.json": "Analyst panel (JSON)", "feed_story.json": "Social feed (JSON)",
    "summary.json": "All numbers (JSON)",
    "real_check.md": "Check with real people (Markdown)", "real_check.csv": "Real answers sheet (CSV)",
}


def download_bar(files: Dict[str, str]) -> str:
    btns = ['<button type="button" data-dl="__page__">This page (HTML)</button>',
            '<button type="button" data-print-report>Print report / PDF</button>']
    btns += [f'<button type="button" data-dl="{_e(n)}">{_e(DL_LABELS.get(n, n))}</button>' for n in files]
    # packed (zlib + base64, see ui.deflate_b64): the files are a third of the page otherwise
    payload = json.dumps({"enc": "deflate+base64", "files": {n: ui.deflate_b64(t) for n, t in files.items()}}).replace("<", "\\u003c")
    return (f'<div class="dl" role="group" aria-label="Downloads">{"".join(btns)}</div>'
            f'<script type="application/json" id="mm-files">{payload}</script>')


def report_section(mr: Optional[Dict[str, Any]], files: Dict[str, str], markdown_to_html,
                   insight: Optional[str] = None) -> Tuple[str, str, str]:
    """The report, download bar first. Without a generated report it still shows the downloads and a hint."""
    downloads = '<details class="report-downloads"><summary>Export report and data</summary>' + download_bar(files) + '</details>'
    head = ui.section_head("Report", "Findings from this run's saved artifacts. Simulated people, not real customers.",
                           insight, aside=ui.Raw(downloads))
    if not mr or not (mr.get("markdown") or "").strip():
        return ("report", "Report", head + '<div class="callout">No report yet. Run <code>mirofish.py report --simulation '
                '&lt;id&gt;</code> (or let <code>market-test</code> finish) to get the plain-language report here.</div>')
    body, toc = enhance_report(markdown_to_html(mr["markdown"]))
    method = mr.get("method")
    note = ('<p class="muted small">Data-only report: the writing step failed, so this is the facts without narrative.</p>'
            if method == "fallback" else "")
    contents = ""
    if len(toc) >= 3:
        contents = ('<nav class="rp-toc" aria-label="Report contents"><p>Contents</p>'
                    + "".join(f'<a href="#{rid}"><span>{i + 1:02d}</span>{label}</a>' for i, (rid, label) in enumerate(toc))
                    + "</nav>")
    return ("report", "Report", head + note
            + f'<div class="rp-doc{" has-toc" if contents else ""}">{contents}<article class="report mm-report">'
            '<p class="report-basis">Exploratory simulation · validate with a real experiment</p>'
            f'{body}</article></div>')


_H2 = re.compile(r"<h2>(.*?)</h2>", re.S)
_EXAMPLES = re.compile(r"<ul>\s*((?:<li>\s*Example:.*?</li>\s*){2,})</ul>", re.S)
_EXAMPLE = re.compile(r"<li>\s*Example:\s*(.*?)</li>", re.S)
_LEAD = re.compile(r"<p>\s*<strong>\s*Decision:\s*([A-Za-z\- ]+?)\.?\s*</strong>\s*(.*?)</p>", re.S)


def enhance_report(html: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Report HTML -> (html, contents): ids on <h2>, the decision paragraph as a lead block with a verdict pill,
    runs of "Example: Name, age, ..." bullets as small person cards."""
    toc: List[Tuple[str, str]] = []
    used_ids: set[str] = set()
    next_suffix: dict[str, int] = {}

    def heading_stem(label: str, index: int) -> str:
        plain = re.sub(r"<[^>]+>", "", label).lower()
        return "rp-" + (re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or str(index))

    # Reserve unsuffixed IDs before assigning duplicates to preserve later headings.
    stems = [heading_stem(match.group(1), i) for i, match in enumerate(_H2.finditer(html))]
    reserved_ids = set(stems)

    def h2(m):
        label = m.group(1)
        stem = stems[len(toc)]
        rid = stem
        if rid in used_ids:
            suffix = next_suffix.get(stem, 2)
            while f"{stem}-{suffix}" in reserved_ids or f"{stem}-{suffix}" in used_ids:
                suffix += 1
            rid = f"{stem}-{suffix}"
            next_suffix[stem] = suffix + 1
        used_ids.add(rid)
        toc.append((rid, label))
        return f'<h2 id="{rid}">{label}</h2>'
    html = _H2.sub(h2, html)

    def lead(m):
        verdict = m.group(1).strip()
        tone = {"GO": "mint", "ITERATE": "accent", "NO-GO": "orchid", "NO GO": "orchid", "STOP": "orchid"}.get(verdict.upper(), "accent")
        return (f'<div class="rp-lead"><span class="pill {tone}">{verdict.upper()}</span><p>{m.group(2).strip()}</p></div>')
    html = _LEAD.sub(lead, html, count=1)

    def people(m):
        cards = []
        for item in _EXAMPLE.findall(m.group(1)):
            text = item.strip()
            name, _, rest = text.partition(",")
            cards.append(f'<div class="rp-person"><span class="pm-av">{name.strip()[:1]}</span>'
                         f'<div><b>{name.strip()}</b><p>{rest.strip().lstrip(", ")}</p></div></div>')
        return '<div class="rp-people">' + "".join(cards) + "</div>"
    html = _EXAMPLES.sub(people, html)
    return html, toc


def _listish(v: Any, n: int) -> str:
    items = v if isinstance(v, list) else [v] if v not in (None, "", []) else []
    return "; ".join(str(x) for x in items[:n] if str(x).strip())


_BDE_ROWS = (  # (section, field, label, list items shown; 0 = a single value)
    ("background", "who", "Who", 0), ("background", "believes", "Believes", 3),
    ("background", "says_vs_does", "Says vs does", 0),
    ("decision_procedure", "who_they_ask", "Asks", 0), ("decision_procedure", "triggers", "Acts on", 3),
    ("decision_procedure", "stoppers", "Stops at", 3),
    ("evaluation", "monthly_discretionary", "Spare money a month", 0), ("evaluation", "value_priorities", "Pays for value in", 3),
    ("evaluation", "never_pays_for", "Never pays for", 3), ("evaluation", "dealbreakers", "Dealbreakers", 4),
    ("evaluation", "trust_cues", "Trusts", 3),
)


def bde_card(r: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The persona's BDE card (persona_planner.clean_bde): {background, decision_procedure, evaluation}; {} if absent."""
    bde = (r or {}).get("bde")
    if not isinstance(bde, dict):
        return {}
    return {k: bde[k] for k in ("background", "decision_procedure", "evaluation") if isinstance(bde.get(k), dict)}


def person_budget(r: Dict[str, Any]) -> str:
    """Monthly spare money from the BDE card, else the income band; '' when neither was recorded."""
    disc = (bde_card(r).get("evaluation") or {}).get("monthly_discretionary")
    return str(disc or r.get("income_level") or r.get("income") or "").strip()


_EMO = None


def _emotion():
    """backend/app/services/emotion.py by path (stdlib only), or None when it is not there."""
    global _EMO
    if _EMO is None:
        try:
            import importlib.util
            import os
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", "emotion.py")
            spec = importlib.util.spec_from_file_location("mm_emotion_view", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            _EMO = mod
        except Exception:  # noqa: BLE001 - the dashboard renders without it
            _EMO = False
    return _EMO or None


def _sam(v: Any) -> Optional[float]:
    x = ui.num(v)
    return None if x is None else round(1 + 4 * (float(x) + 1), 1)


def _feeling_rows(state: Dict[str, Any], trajectory: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """'Feels now', 'Last feeling' and 'Feeling over time' for one person (simulated, on the 1-9 SAM scale)."""
    aff = state.get("affect") if isinstance(state.get("affect"), dict) else None
    if not aff:
        return []
    out: List[Tuple[str, str]] = []
    emo = _emotion()
    word = emo.mood_word(aff) if emo else ""
    v = _sam(aff.get("v"))
    if v is not None:
        out.append(("Feels now", (word or "nothing much") + f" · pleasantness {v}/9 (simulated)"))
    last = aff.get("last") if isinstance(aff.get("last"), dict) else {}
    if last.get("emotion") and last.get("emotion") != "neutral":
        out.append(("Last feeling", f'{last["emotion"]}' + (f' — “{last["words"]}”' if last.get("words") else "")
                    + (f' ({str(last.get("test") or "").replace("_", " ")})' if last.get("test") else "")))
    path = [_sam(t.get("valence")) for t in trajectory if t.get("valence") is not None]
    path = [x for x in path if x is not None]
    if len(path) >= 2:
        out.append(("Feeling over time", f"pleasantness {path[0]} → {path[-1]} /9 over {len(path)} events"))
    return out


_SERVICES: Dict[str, Any] = {}


def _service(name: str):
    """A stdlib-only backend service (backend/app/services/<name>.py) by path, or None when it cannot load."""
    if name not in _SERVICES:
        try:
            import importlib.util
            import os
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", f"{name}.py")
            spec = importlib.util.spec_from_file_location(f"mm_{name}_view", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            _SERVICES[name] = mod
        except Exception:  # noqa: BLE001 - the dashboard renders without it
            _SERVICES[name] = None
    return _SERVICES[name]


def evidence_section(bundle: Dict[str, Any], states: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, str]]:
    """'How sure is this': the run's A-D evidence grade with its reasons, and stated yeses next to what is left after
    the say-do rules (survey and pitch)."""
    ev_mod, emo = _service("evidence"), _emotion()
    if not ev_mod or not isinstance(bundle, dict):
        return None
    flags = (emo.summarize(states) or {}).get("flags") if emo and isinstance(states, dict) and states.get("scopes") else None
    ev = ev_mod.grade(bundle, flags)
    if not ev.get("reasons"):
        return None
    tone = {"A": "pos", "B": "mint", "C": "neu", "D": "neg"}.get(ev["grade"], "")
    rows = [[name, sd.get("n"), f'{sd.get("stated_yes_pct")}%', f'{sd.get("after_rules_yes_pct")}%',
             ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in (sd.get("dropped") or {}).items()) or "–"]
            for name, sd in (("Survey", (bundle.get("survey") or {}).get("say_do")), ("Sales pitch", (bundle.get("pitch") or {}).get("say_do")))
            if isinstance(sd, dict) and sd.get("n")]
    cov = ev.get("market_coverage") or {}
    market_note = (f'<p class="callout">{_pill("Market coverage", "neg" if cov.get("flagged") else "neu")} {_e(cov["note"])}</p>'
                   if cov.get("note") else "")
    body = (f'<p>{_pill("Evidence " + ev["grade"], tone)} {_e(ev["meaning"])}.</p>'
            + "<ul>" + "".join(f"<li>{_e(r)}</li>" for r in ev["reasons"]) + "</ul>" + market_note
            + (ui.table(["Test", "People", "Said yes", "After say-do rules", "Removed by"], rows) if rows else "")
            + ('<p class="muted small">"After say-do rules" applies fixed rules from each person\'s decision card (budget, '
               "dealbreakers, polite yes-sayers backing out at payment). It is an assumption, not a measurement.</p>" if rows else "")
            + '<p class="muted small">The grade adds up what this run can show (people, seeds, retest, real-data check, '
              "providers, feelings flags). A or B needs more than a simulation can give on its own.</p>")
    head = ui.section_head("How sure is this", "How much this run can carry, and what people said next to what they would "
                           "likely do.")
    return ("how-sure", "How sure is this", head + body)


def _couplings_moved(tests: List[Tuple[str, Optional[Dict[str, Any]]]]) -> List[List[Any]]:
    """Rows of the tests where emotions were "on": which couplings moved how many sessions, and by how much."""
    rows = []
    for name, t in tests:
        if not isinstance(t, dict) or (t.get("emotion") or {}).get("mode") != "on":
            continue
        moved: Dict[str, List[float]] = {}
        for srow in t.get("sessions") or []:
            for k, v in ((srow or {}).get("emotion_effects") or {}).items():
                if ui.num(v) is not None:
                    moved.setdefault(k, []).append(float(v))
        for k, vs in sorted(moved.items()):
            rows.append([name, k.replace("_", " "), len(vs), f"x{min(vs):.2f} to x{max(vs):.2f}"])
        if not moved:
            rows.append([name, "none", 0, "no stored mood yet (first test, or everyone near neutral)"])
    return rows


def emotion_section(states: Optional[Dict[str, Any]], feed_test: Optional[Dict[str, Any]] = None,
                    pitch: Optional[Dict[str, Any]] = None, insight: Optional[str] = None,
                    email: Optional[Dict[str, Any]] = None, focus_group: Optional[Dict[str, Any]] = None,
                    survey: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, str]]:
    """'How people felt (simulated)': emotion shares, pleasantness on the 1-9 SAM scale, feelings per ad, pitch
    resistance, quality flags for the known ways simulated feelings go wrong, whether the feelings' words agree with
    the stated pleasantness, the focus group's private vs in-the-room feelings, and (mode "on") what the couplings
    moved."""
    emo = _emotion()
    summ = emo.summarize(states) if emo and isinstance(states, dict) and states.get("scopes") else {}
    per = ((feed_test or {}).get("summary") or {}).get("per_creative") or {}
    ads = [(cid, m.get("feelings")) for cid, m in per.items() if isinstance(m, dict) and (m.get("feelings") or {}).get("n")]
    res = (pitch or {}).get("resistance") or {}
    fg = (focus_group or {}).get("affect") if isinstance(focus_group, dict) else None
    checks = [(name, ((t or {}).get("emotion") or {}).get("words_check") if isinstance(t, dict) else None)
              for name, t in (("Feed test", feed_test), ("Email", email), ("Pitch", pitch))]
    checks.append(("Survey", (((survey or {}).get("ssr") or {}).get("feelings") or {}).get("words_check")
                   if isinstance(survey, dict) else None))
    checks = [(n, c) for n, c in checks if isinstance(c, dict) and c.get("n")]
    moved = _couplings_moved([("Feed test", feed_test), ("Email", email)])
    if not summ.get("feelings") and not ads and not res and not fg and not checks:
        return None
    pct = lambda x: "–" if ui.num(x) is None else f"{100 * float(x):.0f}%"
    shares = summ.get("emotions") or {}
    top = next(((k, v) for k, v in shares.items() if k != "neutral"), None)
    val = summ.get("valence") or {}
    traj = summ.get("trajectory") or []
    tiles = [("Felt nothing much", pct(shares.get("neutral")), f'{summ.get("feelings", 0)} reactions recorded'),
             ("Most common feeling", top[0] if top else "–", pct(top[1]) if top else ""),
             ("Pleasantness now", val.get("sam9_mean", "–"), f'1-9 scale, range {val.get("sam9_p10", "–")}–{val.get("sam9_p90", "–")}'),
             ("Mood over the tests", f'{_sam(traj[0]["avg_valence"])} → {_sam(traj[-1]["avg_valence"])}' if len(traj) >= 2 else "–",
              "average pleasantness, 1-9")]
    if res:
        tiles.append(("Pushed back on the pitch", f'{res.get("resistance_pct", "–")}%',
                      "low for real buyers" if res.get("low_resistance_flag") else "said no or walked away"))
    flags = summ.get("flags") or {}
    pills = []
    for key, text in (("uniform", "Too uniform"), ("positive_skew", "Positive skew"), ("caricature", "Caricature risk")):
        if flags.get(key):
            pills.append(_pill(text, "orchid"))
    if summ.get("mismatch_rate") is not None:
        pills.append(_pill(f'Label mismatch {pct(summ["mismatch_rate"])}', ""))
    if moved:
        pills.append(_pill("Feelings steered behaviour (mode on): assumed sizes, not validated", "orchid"))
    else:
        pills.append(_pill("Behavioural effect: configured, not validated", ""))
    if any(c.get("low_agreement_flag") for _, c in checks):
        pills.append(_pill("Stated feelings disagree with their own words", "orchid"))
    if isinstance(fg, dict) and fg.get("masking_flag"):
        pills.append(_pill("Focus group: warmer in the room than in private", "orchid"))
    if isinstance(fg, dict) and fg.get("over_convergence_flag"):
        pills.append(_pill("Focus group: the room flattened their feelings", "orchid"))
    rows = [[cid, f.get("n"), pct(f.get("neutral_share")),
             ", ".join(f"{k} {pct(v)}" for k, v in list((f.get("emotions") or {}).items())[:3] if k != "neutral") or "–",
             "; ".join(f.get("words") or [])[:140]] for cid, f in ads]
    by_test = summ.get("by_test") or {}
    trows = [[t.replace("_", " "), r.get("n"), ", ".join(f"{k} {pct(v)}" for k, v in list((r.get("emotions") or {}).items())[:4])]
             for t, r in by_test.items()]
    body = ('<div class="kpis">' + "".join(ui.kpi(v, k, hint=h) for k, v, h in tiles) + "</div>"
            + f'<p>{" ".join(pills)}</p>'
            + (ui.table(["Ad", "Felt something", "Nothing much", "Top feelings", "In their words"], rows, sortable=True) if rows else "")
            + (ui.table(["Test", "Reactions", "Feelings"], trows, sortable=True) if trows else "")
            + (ui.table(["Test", "Feelings with words", "Words agree with stated pleasantness", "Correlation"],
                        [[n, c.get("n"), pct(c.get("sign_agreement")), c.get("corr") if c.get("corr") is not None else "–"]
                         for n, c in checks]) if checks else "")
            + (ui.table(["Focus group", "Value"],
                        [["In the room minus in private (valence, -1..1)", fg.get("mean_room_minus_private", "–")],
                         ["Spread in private / in the room", f'{fg.get("sd_private", "–")} / {fg.get("sd_in_the_room", "–")}']])
               if isinstance(fg, dict) and fg else "")
            + (ui.table(["Test", "What moved", "Sessions", "Range"], moved) if moved else "")
            + '<p class="muted small">Simulated feelings: the model appraised each ad, email, page and pitch, and fixed rules '
              'turned that into one feeling. They are not measured emotion. Use them to choose what to test with real people.</p>')
    head = ui.section_head("How people felt", "What the simulated people felt when they saw each ad, page, email and pitch, "
                           "and how their mood moved over the tests.", insight)
    return ("feelings", "How people felt", head + body)


def _bde_inspector_drawer(r: Dict[str, Any], st: Optional[Dict[str, Any]] = None) -> str:
    """The person's decision profile (the BDE card from persona_planner) and what the simulation did to them
    (one behavior_state.json record: {"state": {...}, "memory": [...], "trajectory": [...]}). Empty without real data."""
    bde = bde_card(r)
    rows: List[Tuple[str, str]] = []
    for section, field, label, n in _BDE_ROWS:
        v = (bde.get(section) or {}).get(field)
        text = _listish(v, n) if n else (str(v).strip() if v not in (None, "", []) else "")
        if text:
            rows.append((label, text))
    dp = bde.get("decision_procedure") or {}
    style = " · ".join(f"{k} {dp[k]}" for k in ("speed", "style", "risk", "patience") if str(dp.get(k) or "").strip())
    if style:
        at = next((i for i, (k, _) in enumerate(rows) if k in ("Asks", "Acts on", "Stops at")), len(rows))
        rows.insert(at, ("Decides", style))
    bg = bde.get("background") or {}
    bias = " · ".join(f"{k.replace('_', ' ')} {bg[k]}" for k in ("acquiescence", "social_desirability") if str(bg.get(k) or "").strip())
    if bias:
        rows.append(("Answer bias", bias))
    st = st if isinstance(st, dict) else {}
    state = st.get("state") if isinstance(st.get("state"), dict) else {}
    memory = [m for m in (st.get("memory") or []) if isinstance(m, dict) and str(m.get("text") or "").strip()]
    trajectory = [t for t in (st.get("trajectory") or []) if isinstance(t, dict)]
    live = [f"{label} {v:.0%}" for label, v in
            ((label, ui.num(state.get(key))) for key, label in (("trust", "trust"), ("familiarity", "familiarity"),
                                                                 ("fatigue", "ad fatigue"), ("energy", "energy"),
                                                                 ("wallet_pressure", "wallet pressure")))
            if v is not None]
    if str(state.get("mood") or "").strip():
        live.insert(0, str(state["mood"]))
    if live:
        rows.append(("After the tests", " · ".join(live)))
    trust_path = [v for v in (ui.num(t.get("trust")) for t in trajectory) if v is not None]
    if len(trust_path) >= 2:
        rows.append(("Trust over time", f"{trust_path[0]:.0%} → {trust_path[-1]:.0%} over {len(trust_path)} events"))
    felt = _feeling_rows(state, trajectory)
    rows += felt
    if not rows and not memory:
        return ""
    if r.get("payday_status"):
        rows.insert(0, ("Wallet", str(r["payday_status"]).replace("_", " ")))
    dl = ('<dl class="person-d">' + "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in rows) + "</dl>") if rows else ""
    mem_html = ""
    if memory:
        items = "".join(f'<li><span class="muted">{_e(str(m.get("test") or "").replace("_", " "))}</span> {_e(_t(m.get("text"), 160))}</li>'
                        for m in memory[-4:])
        mem_html = (f'<div class="bde-mem"><strong>What happened to them</strong> <span class="muted">(last {min(4, len(memory))} '
                    f'of {len(memory)})</span><ul>{items}</ul></div>')
    label = ("Decision profile, memory and feelings" if bde and felt else
             "Decision profile and memory" if bde and (memory or live) else "Decision profile" if bde
             else "Memory from the tests")
    return f'<details class="bde-drawer"><summary>{label}</summary>{dl}{mem_html}</details>'


def people_cards(index: List[Dict[str, Any]], activity: Dict[Any, int], survey_by_agent: Dict[Any, Dict[str, Any]],
                 leads: Dict[Any, int], limit: int = 150,
                 states_by_agent: Optional[Dict[Any, Dict[str, Any]]] = None) -> str:
    everyone = [r for r in index if r.get("kind") == "persona"]
    if len(everyone) > limit:            # big runs: the strongest leads first, the rest are in leads.csv
        everyone = sorted(everyone, key=lambda r: -(leads.get(r.get("agent_id")) if leads.get(r.get("agent_id")) is not None else -1))
    people = everyone[:limit]
    if not people:
        return ""
    states_by_agent = states_by_agent or {}
    any_model = any(ui.persona_provider(r) for r in people)     # the Model column only when providers were recorded
    cards = []
    crm_rows = []
    segments: Counter = Counter()
    countries: Counter = Counter()
    providers: Counter = Counter()
    provenances: Counter = Counter()
    for i, r in enumerate(people):
        aid = r.get("agent_id")
        sv = survey_by_agent.get(aid) or {}
        st = states_by_agent.get(str(aid)) or states_by_agent.get(aid) or {}
        verdict = sv.get("would_convert")
        vcls = {"yes": "mint", "maybe": "accent", "no": "orchid"}.get(verdict, "")
        who = ", ".join(str(x) for x in (r.get("age"), r.get("city"), r.get("country")) if x)
        traits = [r.get("upbringing"), r.get("education"), r.get("income_level") or r.get("income"), r.get("thinking_style")]
        prov = ui.persona_provider(r)
        provenance = ui.persona_provenance(r)
        if r.get("segment"):
            segments[str(r["segment"])] += 1
        if r.get("country"):
            countries[str(r["country"])] += 1
        if prov:
            providers[prov] += 1
        if provenance:
            provenances[provenance] += 1
        extra_attrs = f' data-provider="{_e(prov)}"' if prov else ""
        if provenance:
            extra_attrs += f' data-provenance="{provenance}"'
        lead = leads.get(aid) if aid in leads else None
        attrs = (f'data-item data-order="{i}" data-segment="{_e(r.get("segment") or "")}" data-country="{_e(r.get("country") or "")}" '
                 f'data-verdict="{_e(verdict or "none")}" data-lead="{_e(lead if lead is not None else "")}"{extra_attrs}')
        # "antigravity (played by claude)": the badge names the writer, a pill says who played them (keeps the card narrow)
        writer, _, played = prov.partition(" (played by ")
        prov_badge = (f'<span class="mm-provider-badge" data-prov="{_e(writer)}" title="{_e(r.get("model_name") or prov)}">{_e(writer)}</span>'
                      if prov else "")
        played_pill = _pill(f"played by {played.rstrip(')')}") if played else ""
        prov_pill = ('<span class="pill prov-pill-real" title="Built from real customer intake">Grounded</span>'
                     if provenance == "grounded" else "")
        life_pill = _pill(str(r["life_stage"]).replace("_", " ")) if r.get("life_stage") else ""
        drawer = _bde_inspector_drawer(r, st)
        cards.append(
            f'<div class="person" {attrs}><div class="person-h"><span class="pm-av">{_e(str(r.get("name") or "?")[:1])}</span>'
            f'<div><b>{_e(r.get("name"))}</b><div class="muted small">{_e(who)} · {_e(r.get("occupation") or "")}</div></div>'
            + prov_badge
            + (f'<span class="lead" title="Lead score 0-100">{_e(lead)}</span>' if lead is not None else "") + '</div>'
            f'<div class="person-pills">{_pill(r.get("segment"))}{played_pill}{prov_pill}{life_pill}'
            + "".join(_pill(l) for l in (r.get("languages") or [])[:2])
            + (_pill(f"would {verdict}", vcls) if verdict else "") + "</div>"
            + (f'<p class="person-q">“{_e(_t(r.get("interview_summary"), 320))}”</p>' if r.get("interview_summary") else "")
            + '<dl class="person-d">'
            + (f'<dt>Background</dt><dd>{_e("; ".join(str(t) for t in traits if t))}</dd>' if any(traits) else "")
            + (f'<dt>Phone</dt><dd>{_e(r.get("phone"))}{" · " + _e(r.get("data_plan")) if r.get("data_plan") else ""}</dd>' if r.get("phone") or r.get("data_plan") else "")
            + (f'<dt>Groups</dt><dd>{_e(", ".join(map(str, r.get("communities") or [])))}</dd>' if r.get("communities") else "")
            + (f'<dt>In the run</dt><dd>{activity.get(aid, 0)} actions</dd>' if activity else "")
            + (f'<dt>Objection</dt><dd>{_e(_t(sv.get("main_objection"), 140))}</dd>' if sv.get("main_objection") else "")
            + f'</dl>{drawer}</div>')
        crm_rows.append(
            f'<tr {attrs}>'
            f'<td><b>{_e(r.get("name"))}</b><div class="muted small">{_e(r.get("occupation") or "")}</div></td>'
            f'<td>{_pill(r.get("segment"))}{" " + prov_pill if prov_pill else ""}</td>'
            f'<td>{_e(who)}</td>'
            + (f'<td>{prov_badge or "–"}</td>' if any_model else "") +
            f'<td class="num">{_e(lead) if lead is not None else "–"}</td>'
            f'<td>{_pill(f"would {verdict}", vcls) if verdict else "–"}</td>'
            f'<td>{_e(person_budget(r) or "–")}</td>'
            f'<td class="small">{_e(_t(sv.get("main_objection") or r.get("interview_summary") or "", 110))}</td>'
            f'</tr>'
        )
    total = len([r for r in index if r.get("kind") == "persona"])
    note = (f'<p class="muted small">Showing the {len(people)} people with the highest lead scores of {total:,}. '
            'Everyone is in the leads.csv download.</p>' if total > len(people) else "")
    crm_table = (
        '<div data-panel="crm" data-panel-for="view" hidden>'
        '<div class="tbl tall"><table class="sortable crm-table"><thead><tr>'
        '<th data-sort="text" aria-sort="none" scope="col">Buyer</th>'
        '<th data-sort="text" aria-sort="none" scope="col">Segment</th>'
        '<th data-sort="text" aria-sort="none" scope="col">Location &amp; Age</th>'
        + ('<th data-sort="text" aria-sort="none" scope="col">Model</th>' if any_model else "")
        + '<th class="num" data-sort="num" aria-sort="none" scope="col">Lead score</th>'
        '<th data-sort="text" aria-sort="none" scope="col">Verdict</th>'
        '<th data-sort="text" aria-sort="none" scope="col">Budget / Income</th>'
        '<th data-sort="text" aria-sort="none" scope="col">Key Objection / Note</th>'
        f'</tr></thead><tbody>{"".join(crm_rows)}</tbody></table></div></div>'
    )
    return (people_filter_bar(segments, countries, bool(leads), any(survey_by_agent.values()), providers, provenances) + note
            + f'<div data-panel="cards" data-panel-for="view"><div class="people">{"".join(cards)}</div></div>'
            + crm_table + '</div>')


def people_filter_bar(segments: Dict[str, int], countries: Dict[str, int], has_leads: bool, has_survey: bool,
                      providers: Optional[Dict[str, int]] = None, provenances: Optional[Dict[str, int]] = None) -> str:
    """Opens the people filter root (closed by people_cards): view switcher, text search, segment, country, provider,
    provenance, verdict, lead score. Provider and provenance filters only list values that were recorded."""
    def opts(c: Dict[str, int]) -> str:
        return "".join(f'<option value="{_e(k)}">{_e(k)} ({n})</option>' for k, n in sorted(c.items(), key=lambda x: (-x[1], x[0])))
    bar = [
        '<div class="filter-bar" role="group" aria-label="Filter people">',
        '<div class="crm-view-switch" role="group" aria-label="People view mode">'
        '<button type="button" data-view-tab="cards" aria-pressed="true">Cards</button>'
        '<button type="button" data-view-tab="crm" aria-pressed="false">CRM Table</button></div>',
        '<input type="text" data-filter="q" data-filter-op="contains" placeholder="Search buyer, city, objection…" aria-label="Search people">',
    ]
    if segments:
        bar.append(f'<select data-filter="segment" aria-label="Segment"><option value="">All segments</option>{opts(segments)}</select>')
    if countries:
        bar.append(f'<select data-filter="country" aria-label="Country"><option value="">All countries</option>{opts(countries)}</select>')
    if providers and len(providers) >= 2:
        bar.append(f'<select data-filter="provider" aria-label="Model provider"><option value="">All AI models</option>{opts(providers)}</select>')
    provenances = provenances or {}
    if provenances.get("grounded"):
        labels = (("grounded", "Grounded in real intake"), ("synthetic", "Model-written"))
        bar.append('<select data-filter="provenance" aria-label="Provenance"><option value="">Any source</option>'
                   + "".join(f'<option value="{k}">{label} ({provenances[k]})</option>' for k, label in labels if provenances.get(k))
                   + '</select>')
    if has_survey:
        bar.append('<select data-filter="verdict" aria-label="Survey verdict"><option value="">Any verdict</option>'
                   '<option value="yes">Would say yes</option><option value="maybe">Maybe</option><option value="no">Would say no</option>'
                   '<option value="none">No answer</option></select>')
    if has_leads:
        bar.append('<label>Lead score ≥ <input type="range" min="0" max="100" step="5" value="0" data-filter="lead" data-filter-op="min" '
                   'aria-label="Minimum lead score"> <output data-filter-out="lead">0</output></label>')
    bar.append('<span data-filter-count aria-live="polite"></span></div>')
    return '<div class="people-root" data-filter-root data-filter-noun="people">' + "".join(bar)


def leads_csv(index: List[Dict[str, Any]], survey_by_agent: Dict[Any, Dict[str, Any]], leads: Dict[Any, int]) -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["agent_id", "name", "segment", "country", "city", "age", "occupation", "model_provider", "provenance",
                "provenance_profile", "lead_score", "would_convert", "interest", "trust", "main_objection", "languages", "communities"])
    for r in index:
        if r.get("kind") != "persona":
            continue
        aid = r.get("agent_id")
        sv = survey_by_agent.get(aid) or {}
        prov = r.get("provenance")
        profile = prov.get("profile") if isinstance(prov, dict) else prov if isinstance(prov, str) else ""
        w.writerow([aid, r.get("name"), r.get("segment"), r.get("country"), r.get("city"), r.get("age"), r.get("occupation"),
                    ui.persona_provider(r), ui.persona_provenance(r), profile or "",
                    leads.get(aid, ""), sv.get("would_convert", ""), sv.get("interest", ""), sv.get("trust", ""),
                    sv.get("main_objection", ""), " / ".join(map(str, r.get("languages") or [])),
                    " / ".join(map(str, r.get("communities") or []))])
    return buf.getvalue()


def person_lead_score(sv: Dict[str, Any]) -> Optional[int]:
    """Per-person lead score from their own survey answer (SSR purchase mean if present, else yes/maybe/no)."""
    if not isinstance(sv, dict) or not sv:
        return None
    ssr = (sv.get("ssr") or {}).get("purchase") if isinstance(sv.get("ssr"), dict) else None
    mean = ui.num((ssr or {}).get("mean")) if isinstance(ssr, dict) else None
    if mean is not None:
        intent = (mean - 1) / 4 * 60
    else:
        intent = {"yes": 60, "maybe": 30, "no": 0}.get(sv.get("would_convert"), 15)
    trust = ui.num(sv.get("trust"))
    trust_pts = trust / 10 * 25 if trust is not None else 10
    click = {"yes": 15, "maybe": 7}.get(sv.get("would_click"), 0)
    return int(round(max(0, min(100, intent + trust_pts + click))))


REPORT_CSS = """
#report{background:transparent;border:0;border-radius:0;padding:22px 0}
#report .section-head .dl{justify-content:flex-end;max-width:620px}
.report-downloads{max-width:100%;font-size:13px}
.report-downloads summary{cursor:pointer;font-weight:500;list-style:none;display:inline-flex;align-items:center;gap:8px;height:40px;padding:0 18px;
border-radius:999px;background:var(--text);color:var(--surface)}
.report-downloads summary::-webkit-details-marker{display:none}
.report-downloads summary::after{content:"↓";font-size:12px}
.report-downloads[open] summary{margin-bottom:12px}
.rp-doc{display:block;background:var(--surface);border-radius:28px;padding:36px 40px 40px}
.rp-doc.has-toc{display:grid;grid-template-columns:220px minmax(0,1fr);gap:40px;align-items:start}
.rp-toc{position:sticky;top:136px;display:flex;flex-direction:column;gap:2px;font-size:13px}
.rp-toc p{margin:0 0 8px;color:var(--muted);font-size:12px}
.rp-toc a{display:flex;gap:10px;align-items:baseline;padding:7px 12px;border-radius:999px;color:var(--text-2);text-decoration:none;line-height:1.3}
.rp-toc a span{font-variant-numeric:tabular-nums;color:var(--muted);font-size:11px}
.rp-toc a:hover{background:var(--surface-2);color:var(--text)}
.report-basis{font-size:12px;color:var(--muted);margin:0 0 14px}
.mm-report{background:transparent;border:0;border-radius:0;padding:0;max-width:none;font-size:15px;line-height:1.7;overflow-wrap:anywhere;color:var(--text-2)}
.mm-report h1{font-size:clamp(1.8rem,3.2vw,2.6rem);font-weight:500;line-height:1.05;letter-spacing:-.04em;margin:0 0 22px;max-width:24ch;color:var(--text)}
.mm-report h2{font-size:1.35rem;font-weight:500;line-height:1.3;letter-spacing:-.025em;margin:44px 0 14px;padding:24px 0 0;border:0;
border-top:1px solid var(--grid);color:var(--text);scroll-margin-top:136px}
.mm-report h3{font-size:1rem;font-weight:600;margin:26px 0 10px;color:var(--text)}
.mm-report p,.mm-report ul,.mm-report ol,.mm-report blockquote{max-width:74ch}
.mm-report p{margin:0 0 16px}.mm-report li{margin:6px 0}.mm-report strong{font-weight:600;color:var(--text)}
.mm-report ul{padding-left:20px}.mm-report li::marker{color:var(--muted)}
.rp-lead{display:flex;gap:14px;align-items:flex-start;background:var(--mm-accent-wash);border-radius:20px;padding:18px 20px;margin:0 0 22px;max-width:none}
.rp-lead .pill{flex:none;margin-top:2px}
.rp-lead p{margin:0;font-size:16px;line-height:1.55;color:var(--text);max-width:none}
.mm-report table{font-size:13.5px;line-height:1.5;width:100%;border-collapse:separate;border-spacing:0;margin:20px 0;
border:1px solid var(--grid);border-radius:18px;overflow:hidden}
.mm-report th{background:var(--surface-2);text-align:left;font-weight:500;font-size:12px;color:var(--muted);white-space:nowrap;border-bottom:1px solid var(--grid)}
.mm-report td,.mm-report th{padding:11px 16px;vertical-align:top}
.mm-report td{border-bottom:1px solid var(--grid);color:var(--text-2)}
.mm-report tr:last-child td{border-bottom:0}
.mm-report td:first-child{color:var(--text);font-weight:500}
.mm-report blockquote{border:0;border-radius:16px;background:var(--surface-2);padding:14px 18px;margin:22px 0;color:var(--text-2);font-style:normal}
.mm-report pre{max-width:100%;overflow:auto}.mm-report hr{border:0;border-top:1px solid var(--grid);margin:32px 0}
.rp-people{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px;margin:18px 0 8px}
.rp-person{display:flex;gap:12px;align-items:flex-start;background:var(--surface-2);border-radius:18px;padding:12px 14px}
.rp-person .pm-av{flex:none;display:grid;place-items:center;width:34px;height:34px;border-radius:50%;background:var(--surface);color:var(--text);font-weight:600;font-size:13px}
.rp-person b{display:block;font-size:13.5px;color:var(--text)}
.rp-person p{margin:2px 0 0;font-size:12.5px;line-height:1.45;color:var(--text-2);max-width:none}
@media(max-width:1000px){.rp-doc.has-toc{display:block}.rp-toc{display:none}}
@media(max-width:700px){.rp-doc{padding:22px 18px;border-radius:22px}}
@media(max-width:700px){#report .section-head .dl{justify-content:flex-start}.report-downloads summary{text-align:left}.mm-report{padding:4px 0}.mm-report table{display:block;overflow-x:auto}.mm-report td,.mm-report th{min-width:110px}}
@media print{body.print-report{background:#fff;color:#111}body.print-report .wrap>*:not(#report){display:none!important}body.print-report #report{display:block;break-inside:auto;margin:0;padding:0;--text:#111;--text-2:#333;--muted:#555;--border:#bbb;--grid:#ddd}#report .report-downloads{display:none}.mm-report{color:#111;background:transparent}.mm-report h2,.mm-report h3{break-after:avoid}.mm-report tr,.mm-report blockquote{break-inside:avoid}.mm-report table{display:table;font-size:9pt}}
.people{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:12px}
.person{background:var(--surface-2);border:1px solid var(--border);border-radius:var(--r-lg);padding:14px 16px}
.person-h{display:flex;gap:10px;align-items:center}.person-h>div{flex:1;min-width:0}
.person .pm-av{width:38px;height:38px;flex-basis:38px;background:var(--surface);border:1px solid var(--border);color:var(--text)}
.lead{font-weight:600;background:var(--mm-accent);color:var(--mm-accent-ink);border-radius:999px;padding:3px 10px;font-size:.85rem}
.person-pills{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.person-q{font-size:.9rem;color:var(--text-2);margin:6px 0 8px;line-height:1.45}
.person-d{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;font-size:.82rem;margin:0}
.person-d dt{color:var(--muted)}.person-d dd{margin:0}
.crm-view-switch{display:inline-flex;background:var(--surface-2);border:1px solid var(--border);border-radius:var(--r-pill);padding:2px}
.crm-view-switch button{font:inherit;font-size:.78rem;font-weight:550;border:0;background:transparent;color:var(--text-2);padding:4px 10px;border-radius:var(--r-pill);cursor:pointer}
.crm-view-switch button[aria-pressed="true"]{background:var(--text);color:var(--surface)}
.crm-table td{vertical-align:middle}
.bde-drawer{margin-top:8px;padding-top:8px;border-top:1px dashed var(--border)}
.bde-drawer summary{font-size:.78rem;font-weight:600;color:var(--text-2);cursor:pointer}
.bde-drawer .person-d{margin-top:6px}
.bde-mem{margin-top:6px;font-size:.78rem;color:var(--text-2)}
.bde-mem ul{margin:3px 0 0;padding-left:16px}
"""


# --------------------------------------------------------------------------
# Sales rehearsal (pitch.json) and test ideas (ideas.json)
# --------------------------------------------------------------------------

DL_LABELS.update({"pitch.json": "Sales rehearsal (JSON)", "ideas.md": "Test ideas (Markdown)",
                  "ideas.json": "Test ideas (JSON)", "thought_stream.json": "Agent mindstream (JSON)",
                  "gtm_suite.json": "Marketing & Sales GTM Suite (JSON)",
                  "competitor_intel.json": "Competitor Intelligence & AI Suggestions (JSON)",
                  "cro_lab.json": "CRO, What-If & Roleplay Lab (JSON)"})


def _mix_bar(m: Dict[str, Any]) -> str:
    m = m if isinstance(m, dict) else {}
    vals = [ui.num(m.get(k)) for k in ("yes", "maybe", "no")]
    if all(v is None for v in vals):
        return '<p class="muted small">Not recorded.</p>'
    y, mb, n = (max(0.0, min(100.0, v or 0.0)) for v in vals)
    label = " · ".join(f"{k} {ui.fnum(v, 'g', '%')}" for k, v in zip(("yes", "maybe", "no"), vals))
    return (f'<div class="mixbar" role="img" aria-label="{_e(label)}" title="{_e(label)}">'
            f'<span class="yes" style="width:{y:g}%"></span><span class="maybe" style="width:{mb:g}%"></span>'
            f'<span class="no" style="width:{n:g}%"></span></div>')


def pitch_section(p: Optional[Dict[str, Any]], chart=None, insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """'Sales rehearsal': how simulated buyers answered the pitch, which objections the rebuttals handled."""
    if not isinstance(p, dict) or not p.get("answered"):
        return None
    before = p.get("verdict_before") if isinstance(p.get("verdict_before"), dict) else {}
    after = p.get("verdict_after") if isinstance(p.get("verdict_after"), dict) else {}
    tiles = [("People pitched", p.get("answered")), ("Pitch score", ui.rawnum(p.get("pitch_score"), "/100")),
             ("Yes after rebuttals", ui.rawnum(after.get("yes"), "%")), ("Maybe", ui.rawnum(after.get("maybe"), "%")),
             ("Hot leads (55+)", len(p.get("hot_leads") or []))]
    tiles_html = "".join(ui.kpi(v, k, hl=(k == "Pitch score")) for k, v in tiles)
    f = ui.fnum
    obj_rows = "".join(
        f'<tr><td><b>{_e(o.get("type"))}</b><div class="small muted">'
        f'{_e(_t("; ".join(str(x.get("text") or "") for x in o.get("examples") or [] if isinstance(x, dict)), 220))}</div></td>'
        f'<td class="num">{_e(ui.rawnum(o.get("share"), "%"))}<div class="small muted">{_e(f(o.get("count")))}</div></td>'
        f'<td class="small">{_e(_t(o.get("rebuttal") or "no rebuttal given", 160))}</td>'
        f'<td class="num">{_e(ui.rawnum(o.get("rebuttal_success"), "%"))}'
        + (f'<div class="small muted">{_e(f(o.get("moved_yes")))} yes · {_e(f(o.get("moved_partly")))} partly · '
           f'{_e(f(o.get("moved_no")))} no</div>' if any(ui.num(o.get(k)) is not None for k in ("moved_yes", "moved_partly", "moved_no")) else "")
        + f'</td><td class="small">{_e(_t("; ".join(map(str, o.get("questions") or [])), 180))}</td></tr>'
        for o in p.get("objections") or [] if isinstance(o, dict) and o.get("type") != "none")
    seg_rows = "".join(
        f'<tr><td>{_e(s.get("segment"))}</td><td class="num">{_e(f(s.get("n")))}</td><td>{_mix_bar(s)}</td>'
        f'<td class="num">{_e(f(s.get("lead_score")))}</td><td>{_e(s.get("top_objection") or "–")}</td></tr>'
        for s in p.get("by_segment") or [] if isinstance(s, dict))
    hot = "".join(f'<tr><td><b>{_e(h.get("name"))}</b><div class="small muted">{_e(h.get("segment"))}</div></td><td class="num">{_e(f(h.get("lead_score")))}</td>'
                  f'<td>{_e(h.get("verdict"))}</td><td class="small">{_e(_t(h.get("next_step") or "", 80))}</td>'
                  f'<td class="small">{_e(_t(h.get("reach") or "", 100))}</td></tr>' for h in p.get("hot_leads") or [] if isinstance(h, dict))
    quotes = "".join(f'<blockquote class="voice"><p>{_e(q.get("text"))}</p><footer>{_e(q.get("name"))} · {_e(q.get("segment"))}</footer></blockquote>'
                     for q in (p.get("best_replies") or [])[:2] + (p.get("worst_replies") or [])[:2] if isinstance(q, dict))
    fixes = "".join(f"<li>{_e(x)}</li>" for x in p.get("fixes") or [])
    given = ui.num(p.get("rebuttals_given"))
    intro = ('Every simulated buyer heard the pitch' + (f" (as a {p.get('channel')})" if p.get("channel") else "")
             + '; those who hesitated heard the rebuttal written for their objection.'
             + (f' {given:g} rebuttals given.' if given is not None else "") + ' Scores are directions, not measurements.')
    html = (ui.section_head("Sales rehearsal", intro, insight)
            + f'<div class="kpis auto">{tiles_html}</div>'
            f'<div class="card"><h3>Before and after the rebuttals</h3><div class="mixbars"><div><div class="small muted">After the pitch</div>{_mix_bar(before)}</div>'
            f'<div><div class="small muted">After the rebuttals</div>{_mix_bar(after)}</div></div>'
            '<div class="legend"><span><i class="i-yes"></i>yes</span><span><i class="i-maybe"></i>maybe</span><span><i class="i-no"></i>no</span></div></div>'
            + (f'<div class="card"><h3>Fix in the pitch first</h3><ul>{fixes}</ul></div>' if fixes else "")
            + (f'<div class="card"><h3>Objections and how the rebuttals did</h3><div class="tbl"><table class="sortable"><thead><tr><th>Objection</th><th class="num">Share</th>'
               f'<th>Rebuttal used</th><th class="num">Moved them</th><th>Questions they asked back</th></tr></thead><tbody>{obj_rows}</tbody></table></div></div>' if obj_rows else "")
            + _objection_check_note(p.get("objection_check"))
            + (f'<div class="card"><h3>By audience</h3><div class="tbl"><table class="sortable"><thead><tr><th>Audience</th><th class="num">n</th><th>Yes / maybe / no</th>'
               f'<th class="num">Lead score</th><th>Top objection</th></tr></thead><tbody>{seg_rows}</tbody></table></div></div>' if seg_rows else "")
            + (f'<div class="card"><h3>Call these first</h3><div class="tbl"><table class="sortable"><thead><tr><th>Who</th><th class="num">Lead score</th><th>Verdict</th>'
               f'<th>Agreed to</th><th>Reach them</th></tr></thead><tbody>{hot}</tbody></table></div></div>' if hot else "")
            + (f'<div class="card"><h3>In their words</h3><div class="voices">{quotes}</div></div>' if quotes else "")
            + f'<details class="card"><summary>The pitch that was tested</summary><pre class="script">{_e(p.get("script") or "")}</pre></details>')
    return ("pitch", "Sales rehearsal", html)


def _objection_check_note(oc: Any) -> str:
    """One line: how often Jev, a model that did not play the buyers, gave the same objection type as their own tag."""
    ag = (oc or {}).get("agreement") if isinstance(oc, dict) else None
    if not isinstance(ag, dict) or not ag.get("n"):
        return ""
    pct = lambda x: "–" if ui.num(x) is None else f"{float(x):.0f}%"
    return (f'<p class="muted small">Check: the Jev decision model ({_e(oc.get("model") or "jev")}) gave the same objection '
            f'type as the buyer\'s own tag for {_e(pct(ag.get("pct")))} of {_e(ag["n"])} objections (95% range '
            f'{_e(pct(ag.get("lo")))}–{_e(pct(ag.get("hi")))})' + (f'; {_e(oc["failed"])} not labelled' if oc.get("failed") else "")
            + '. The buyer\'s own tag chose the rebuttal.</p>')


def ideas_section(ideas: Optional[Dict[str, Any]], insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """'Test ideas': the next experiments proposed from real ads and the run, each citing its evidence."""
    if not ideas or not ideas.get("ideas"):
        return None
    cards = []
    for i, idea in enumerate(ideas["ideas"], 1):
        how = idea.get("how_to_test") or {}
        cards.append(
            f'<div class="play idea"><div class="play-h"><strong>{i}. {_e(idea["title"])}</strong>'
            f'<span class="pill {"mint" if idea.get("priority") == "high" else ""}">{_e(idea.get("priority"))}</span><span class="pill">{_e(idea.get("type"))}</span></div>'
            f'<p><b>If</b> {_e(idea.get("hypothesis"))}</p><dl>'
            f'<dt>Make</dt><dd>{_e(idea.get("what_to_make"))}</dd>'
            f'<dt>Where</dt><dd>{_e(idea.get("audience") or "–")} · {_e(idea.get("platform") or "–")} · {_e(idea.get("budget") or "small budget")} · {_e(idea.get("duration") or "")}</dd>'
            f'<dt>Decide by</dt><dd>{_e(idea.get("metric") or "–")}: {_e(idea.get("success_looks_like") or "–")}</dd>'
            f'<dt>Evidence</dt><dd><ul class="small">{"".join(f"<li>{_e(e)}</li>" for e in idea.get("evidence") or [])}</ul></dd>'
            + (f'<dt>Simulate first</dt><dd class="small"><code>{_e(how.get("tool"))}</code> {_e(_t(json.dumps(how.get("config") or {}, ensure_ascii=False), 200))}</dd>' if how else "")
            + '</dl></div>')
    ev = ideas.get("evidence") or {}
    src = ", ".join(ev.get("sources") or [])
    intro = (f'{len(cards)} next tests proposed from {len(ev.get("signals") or [])} pieces of evidence'
             + (f' ({src})' if src else "") + '. Every idea cites the evidence it comes from; run the cheap simulation first, then spend.')
    html = ui.section_head("Test ideas", intro, insight) + f'<div class="plays">{"".join(cards)}</div>'
    return ("ideas", "Test ideas", html)


def choice_section(bundle: Dict[str, Any], insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """'Choice tests': MaxDiff ranking, conjoint importance and part-worths, Gabor-Granger demand curve."""
    md, cj, gg = (bundle.get(k) if isinstance(bundle.get(k), dict) else None
                  for k in ("choice_maxdiff", "choice_conjoint", "choice_gabor_granger"))
    if not (md or cj or gg):
        return None
    pct = lambda v: "–" if ui.num(v) is None else f"{100 * float(v):.0f}%"
    parts = []
    if md and md.get("ranking"):
        rows = [[r["item"], f'{100 * r["score"]:+.0f}',
                 f'{100 * r["ci"][0]:+.0f} to {100 * r["ci"][1]:+.0f}' if r.get("ci") else "–", r.get("best"), r.get("worst")]
                for r in md["ranking"]]
        parts.append(f'<div class="card"><h3>What matters most (MaxDiff, {md.get("answered")} people)</h3>'
                     + ui.table(["Item", "Best − worst", "95% interval", "Picked most", "Picked least"], rows, sortable=True)
                     + "</div>")
    if cj and cj.get("fit"):
        fit = cj["fit"]
        imp = [[a, pct(v)] for a, v in (fit.get("importance") or {}).items()]
        pw = [[a, lv, f"{u:+.2f}"] for a, lv_u in (fit.get("part_worths") or {}).items() for lv, u in lv_u.items()]
        wtp = cj.get("wtp") or {}
        wtp_txt = ""
        if wtp:
            wtp_txt = (f'<p class="small">Price direction: {"utility falls as price rises (expected)" if wtp.get("sign_ok") else "<b>utility does not fall with price: treat price results as unreliable</b>"}. '
                       f'{_e(wtp.get("note") or "")}</p>')
        parts.append(f'<div class="card"><h3>What drives the choice (conjoint, {cj.get("answered")} people, '
                     f'none chosen {pct(cj.get("none_share"))})</h3>' + ui.table(["Attribute", "Importance"], imp, sortable=True)
                     + wtp_txt + f'<details class="tv"><summary>Part-worths</summary>{ui.table(["Attribute", "Level", "Part-worth"], pw)}</details></div>')
    cc = bundle.get("calibration_conjoint") if isinstance(bundle.get("calibration_conjoint"), dict) else None
    if cc and cj and cc.get("conjoint_fingerprint") != _conjoint_fingerprint(cj):
        cc = None                      # made for another conjoint (an earlier design): never shown beside this one
    if cj and cc and cc.get("part_worths"):
        f2 = lambda v: "–" if ui.num(v) is None else f"{float(v):+.2f}"
        rows = [[a, lv, f2(v.get("simulated")), f2(v.get("estimate")),
                 "reference" if v.get("reference") else
                 "not identified by the real answers" if not v.get("ci") else f'{f2(v["ci"][0])} to {f2(v["ci"][1])}',
                 "–" if not v.get("real_only_ci") else f'{f2(v["real_only_ci"][0])} to {f2(v["real_only_ci"][1])}']
                for a, lvs in cc["part_worths"].items() for lv, v in lvs.items()]
        pr = cc.get("price") or {}
        price_txt = (f'<p class="small">Price sensitivity ({_e(pr.get("attribute"))}): {pr["utility_per_unit"]:+.4f} utility per unit, '
                     f'95% interval {pr["ci"][0]:+.4f} to {pr["ci"][1]:+.4f}'
                     + (" (falls with price)." if pr.get("falls_with_price") else " (not clearly falling with price).") + "</p>"
                     if pr.get("ci") else "")
        parts.append(f'<div class="card"><h3>Calibrated with {cc.get("n_real")} real choices (PPI++)</h3>'
                     f'<p class="small">{_e(cc.get("reading") or "")}</p>'
                     + ui.table(["Attribute", "Level", "Simulated", "Calibrated", "95% interval", "Real only"], rows)
                     + price_txt + f'<p class="small">{_e(cc.get("label") or "")}</p></div>')
    if gg and gg.get("curve"):
        rows = [[r["price"], r.get("n"), pct(r.get("share_buy")), r.get("revenue_index") if r.get("revenue_index") is not None else "–"]
                for r in gg["curve"]]
        parts.append(f'<div class="card"><h3>Demand at each price (Gabor-Granger, {gg.get("answered")} people)</h3>'
                     + ui.table(["Price", "People", "Would buy", "Revenue index"], rows)
                     + f'<p class="small">Highest revenue on this curve: <b>{_e(gg.get("revenue_max_price") or "–")}</b>.'
                     + (f' {gg["inconsistent_people"]} people said yes to a higher price after no to a lower one.' if gg.get("inconsistent_people") else "")
                     + f' {_e(gg.get("note") or "")}</p></div>')
    head = ui.section_head("Choice tests", "Ranking, trade-offs and price response from the simulated people: directions to "
                           "test with real buyers, not measured shares.", insight)
    return ("choice", "Choice tests", head + "".join(parts))


def _heat_grid(grid: Dict[str, Any], target: Optional[List[str]] = None) -> str:
    """A 3x3 first-click grid: each cell shaded by its share of first clicks; target cells outlined."""
    rows = []
    for names, shares, counts in zip(grid.get("rows") or [], grid.get("shares") or [], grid.get("counts") or []):
        cells = []
        for name, share, count in zip(names, shares, counts):
            pct = int(round(100 * float(share or 0)))
            edge = "outline:2px solid var(--text);outline-offset:-2px;" if target and name in target else ""
            cells.append(f'<td style="width:33%;height:44px;text-align:center;{edge}'
                         f'background:color-mix(in srgb,var(--text) {min(70, pct)}%,transparent)" title="{_e(name)}">'
                         f'<b>{pct}%</b><br><span class="small">{count}</span></td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return ('<table style="width:100%;max-width:360px;border-collapse:collapse;table-layout:fixed" '
            'aria-label="First clicks on a 3x3 grid of the page">' + "".join(rows) + "</table>")


def page_tests_section(bundle: Dict[str, Any], insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """'Page tests (simulated)': five-second recall, first-click heat grid and A/B preference on screenshots."""
    fs, fc, pf = (bundle.get(k) if isinstance(bundle.get(k), dict) else None
                  for k in ("page_five_second", "page_first_click", "page_preference"))
    if not (fs or fc or pf):
        return None
    pct = lambda v: "–" if ui.num(v) is None else f"{100 * float(v):.0f}%"
    ci = lambda c: f"{100 * c[0]:.0f}% to {100 * c[1]:.0f}%" if isinstance(c, list) and len(c) == 2 else "–"
    parts = []
    if fs:
        for p in fs.get("pages") or []:
            rows = [[x["point"], pct(x.get("recalled"))] for x in p.get("points") or []]
            parts.append(f'<div class="card"><h3>Five-second test: {_e(p.get("name"))} ({p.get("n")} simulated people)</h3>'
                         f'<p>Key points recalled on average: <b>{pct(p.get("recall_mean"))}</b> (95% interval {ci(p.get("recall_ci"))}).</p>'
                         + ui.table(["Key point", "Recalled by"], rows)
                         + (f'<details class="tv"><summary>What they would do next</summary><ul>'
                            + "".join(f"<li>{_e(t)}</li>" for t in p.get("next_steps") or []) + "</ul></details>" if p.get("next_steps") else "")
                         + f'<p class="small">{_e(fs.get("recall_rule") or "")}.</p></div>')
    if fc:
        task = (fc.get("spec") or {}).get("task") or ""
        for p in fc.get("pages") or []:
            tg = p.get("target") or {}
            hit = (f'<p>First clicks in the target ({_e(" ".join(tg.get("cells") or []))}): <b>{pct(tg.get("share"))}</b> '
                   f'(95% interval {ci(tg.get("ci"))}).</p>' if tg else "")
            el = [[e["element"], e["count"]] for e in p.get("elements") or []]
            grid = p.get("grid") or {}
            parts.append(f'<div class="card"><h3>First click: {_e(p.get("name"))} ({p.get("n")} simulated people)</h3>'
                         f'<p class="small">Task: {_e(task)}</p>' + hit + _heat_grid(grid, tg.get("cells"))
                         + (f'<p class="small">{grid.get("no_region")} answers named no region and are left out of the grid.</p>' if grid.get("no_region") else "")
                         + (ui.table(["What they would click", "People"], el, summary="Elements named") if el else "") + "</div>")
    if pf:
        rows = [[s.get("name") or pid, s.get("k"), pct(s.get("share")), ci(s.get("ci"))] for pid, s in (pf.get("shares") or {}).items()]
        pos = pf.get("position") or {}
        reasons = "".join(f'<details class="tv"><summary>Why people chose {_e(s.get("name") or pid)}</summary><ul>'
                          + "".join(f"<li>{_e(r)}</li>" for r in s.get("reasons") or []) + "</ul></details>"
                          for pid, s in (pf.get("shares") or {}).items() if s.get("reasons"))
        lead = (pf.get("shares") or {}).get(pf.get("leader") or "", {})
        verdict = (f'<b>{_e(lead.get("name"))}</b> leads and its interval stays above 50%.' if pf.get("clear") else
                   "No clear preference: the leader's interval reaches 50%.") if pf.get("leader") else "No answers."
        order = (f'Order check: {pct(pos.get("share"))} picked the design they saw first (95% interval {ci(pos.get("ci"))})'
                 + (". <b>That is more than chance: the order may have driven the choice.</b>" if pos.get("order_effect") else ", in line with chance."))
        parts.append(f'<div class="card"><h3>Preference test ({pf.get("n")} simulated people)</h3><p>{verdict}</p>'
                     + ui.table(["Design", "Chose it", "Share", "95% interval (Wilson)"], rows)
                     + f'<p class="small">{order} {_e(pf.get("order_note") or "")}</p>' + reasons + "</div>")
    head = ui.section_head("Page tests (simulated)", "Five-second, first-click and preference tests on page screenshots, "
                           "answered by simulated people. A cheap screen before a real panel (page_*_plan.csv sets up the "
                           "same test in Lyssna or Maze), not a measured result.", insight)
    return ("pagetests", "Page tests", head + "".join(parts))


def _conjoint_fingerprint(choice: Dict[str, Any]) -> str:
    """Same as ppi_regression.design_fingerprint (kept in step by test_ppi_regression)."""
    import hashlib
    fitd = choice.get("fit") or {}
    blob = json.dumps({"design": choice.get("design") or [], "part_worths": fitd.get("part_worths") or {},
                       "none": fitd.get("none")}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def focus_group_section(fg: Optional[Dict[str, Any]], insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """'Focus group': private verdicts before and after a moderated discussion, themes, and the transcript."""
    if not isinstance(fg, dict) or not fg.get("transcript"):
        return None
    scale = fg.get("verdict_scale") or ["No", "Probably not", "Maybe", "Probably yes", "Yes, definitely"]
    name = lambda v: scale[v - 1] if isinstance(v, int) and 1 <= v <= len(scale) else "–"
    sh = fg.get("shift") or {}
    tiles = [("People", len(fg.get("participants") or []), ", ".join(sorted({p.get("segment") or "" for p in fg.get("participants") or []}))[:80]),
             ("Private verdict before", sh.get("mean_pre") if sh.get("mean_pre") is not None else "–", "1 = No, 5 = Yes, definitely"),
             ("After the discussion", sh.get("mean_post") if sh.get("mean_post") is not None else "–",
              f'{sh.get("changed", 0)} of {sh.get("n", 0)} changed'),
             ("Group pull", "converged" if sh.get("conformity_flag") else "no convergence", sh.get("reading") or "")]
    rows = [[p.get("id"), p.get("segment"), name(p.get("pre")), name(p.get("post")), _t(p.get("post_text"), 140)]
            for p in fg.get("participants") or []]
    themes = "".join(
        f'<li><b>{_e(t.get("title"))}</b> {_pill(t.get("tone"), "mint" if t.get("tone") == "positive" else "orchid" if t.get("tone") == "negative" else "")}'
        f' <span class="muted small">{_e(", ".join(t.get("who") or []))}</span>'
        + (f'<br><span class="small">“{_e(t.get("quote"))}”</span>' if t.get("quote") else "") + "</li>"
        for t in fg.get("themes") or [])
    guide = fg.get("guide") or []
    lines = "".join(
        f'<p class="small"><b>{_e(t.get("speaker"))}</b>'
        + (f' <span class="muted">({_e(t.get("segment"))})</span>' if t.get("segment") else "") + f': {_e(t.get("text"))}</p>'
        for t in fg["transcript"])
    body = ('<div class="kpis">' + "".join(ui.kpi(v, k, hint=h) for k, v, h in tiles) + "</div>"
            + (f'<div class="card"><h3>Themes</h3><ul>{themes}</ul></div>' if themes else "")
            + ui.table(["Who", "Segment", "Private before", "Private after", "Why, after"], rows, sortable=True)
            + f'<details class="tv"><summary>Transcript ({len(guide)} questions)</summary>{lines}</details>'
            + f'<p class="muted small">{_e(fg.get("note") or "")}</p>')
    head = ui.section_head("Focus group", "Saved simulated people in a moderated discussion. Each gave a private verdict "
                           "before and after, so you can see how much the group moved them.", insight)
    return ("focusgroup", "Focus group", head + body)


_SPREAD_TONE = {"too alike": "neg", "too spread out": "neg", "similar": "pos"}
_SPREAD_LABEL = {"too alike": "Answers too alike", "too spread out": "Answers too spread out", "similar": "Spread like real answers",
                 "unclear": "Spread unclear", "not checked": "Spread not checked"}


def _spread_html(sp: Any) -> str:
    """The spread check under the real-sample tiles: a verdict pill, the reading, and the answer shares side by side."""
    if not isinstance(sp, dict) or not sp.get("verdict"):
        return ""
    v = str(sp["verdict"])
    ans = sp.get("answers") if isinstance(sp.get("answers"), dict) else {}
    names = {"0": "no", "0.5": "maybe", "1": "yes"}
    shares = ""
    ss, rs = ans.get("shares_simulated"), ans.get("shares_real")
    if isinstance(ss, dict) and isinstance(rs, dict) and set(ss) | set(rs) <= set(names):
        shares = ('<p class="muted small">Answer shares, simulated vs real: '
                  + ", ".join(f'{names[k]} {round(100 * float(ss.get(k) or 0))}% vs {round(100 * float(rs.get(k) or 0))}%'
                              for k in ("1", "0.5", "0") if k in ss or k in rs) + ".</p>")
    return (f'<p class="callout">{_pill(_SPREAD_LABEL.get(v, v), _SPREAD_TONE.get(v, "neu"))} {_e(sp.get("reading") or "")}</p>'
            + shares)


def _allocation_html(alloc: Any) -> str:
    """'Where to collect the next N real answers': the planned split by segment next to a split by audience share."""
    if not isinstance(alloc, dict) or not alloc.get("extra"):
        return ""
    rows = [r for r in alloc.get("by_stratum") or [] if isinstance(r, dict)]
    if not rows:
        return ""
    hw = lambda v: "–" if ui.num(v) is None else f"±{100 * float(v):.1f} pts"
    table = ui.table(["Segment", "Have", "Add", "If split by share", "Panel correlation", "Interval after"],
                     [[r.get("stratum"), r.get("n_real"), r.get("add"), r.get("add_proportional"),
                       r.get("correlation") if r.get("panel_used") else "not yet (under 10 real)", hw(r.get("halfwidth_after"))]
                      for r in rows], sortable=True)
    return (f'<h3>Where to collect the next {_e(alloc["extra"])} real answers</h3>'
            + (f'<p class="small">{_e(alloc.get("reading"))}</p>' if alloc.get("reading") else "") + table
            + '<p class="muted small">Planned from today\'s answers: more go where the simulated panel predicts least, and '
              'segments with fewer than 10 real answers are topped up first. A plan, not a guarantee.</p>')


def track_record_section(sc: Optional[Dict[str, Any]]) -> Optional[Tuple[str, str, str]]:
    """'Track record': scorecard.json next to the dashboard (built by `mirofish.py scorecard`). Earlier simulated
    results against real ones, with n on every rate and "too few to judge" where n is small."""
    if not isinstance(sc, dict) or not isinstance(sc.get("types"), dict):
        return None
    m = sc.get("misses") if isinstance(sc.get("misses"), dict) else None
    tiles = [("Comparisons", sc.get("n_comparisons", 0), f'{sc.get("n_runs", 0)} runs, {sc.get("preregistered", 0)} locked first'),
             ("Misses", f'{m["k"]} of {m["n"]}' if m else "–", "kept in the record")]
    rows = []
    for t in sc["types"].values():
        if not isinstance(t, dict):
            continue
        w = t.get("winner_hit") if isinstance(t.get("winner_hit"), dict) else None
        err = t.get("median_abs_error_points")
        rows.append([t.get("label"), t.get("n"),
                     (f'{w["k"]} of {w["n"]} ({w["lo"]:g}–{w["hi"]:g}%)' if w else "–") if t.get("judged") else t.get("reading"),
                     err if t.get("judged") and err is not None else "–"])
    bias = [b.get("reading") for b in (sc.get("bias") or {}).values() if isinstance(b, dict) and b.get("reading")]
    body = ('<div class="kpis">' + "".join(ui.kpi(v, k, hint=h) for k, v, h in tiles) + "</div>"
            + ui.table(["Test type", "Comparisons", "Simulated winner = real winner (95%)", "Median error, points"], rows,
                       sortable=False)
            + "".join(f'<p class="small">{_e(x)}</p>' for x in bias)
            + "".join(f'<p class="muted small">{_e(x)}</p>' for x in (sc.get("cannot_show") or [])[:3])
            + f'<p class="muted small">Scorecard made {_e(str(sc.get("made_at") or "")[:10])}.</p>')
    head = ui.section_head("Track record", "How earlier simulated results compared with real ones, misses included. "
                           "It covers earlier runs only.")
    return ("track-record", "Track record", head + body)


def norms_section(pos: Optional[Dict[str, Any]]) -> Optional[Tuple[str, str, str]]:
    """'Category norms': norms_position.json in the run (built by `mirofish.py norms show`). Each simulated score
    with a percentile badge among earlier runs' simulated scores, its n, and real norms beside it for reference."""
    if not isinstance(pos, dict) or not isinstance(pos.get("rows"), list) or not pos["rows"]:
        return None
    rows = []
    for r in pos["rows"]:
        if not isinstance(r, dict):
            continue
        unit = r.get("unit") or ""
        val = f'{r.get("value"):g}{unit}' if isinstance(r.get("value"), (int, float)) else "–"
        if r.get("shown") and isinstance(r.get("percentile"), (int, float)):
            p = r["percentile"]
            cls = "pos" if p >= 75 else "neg" if p <= 25 else "neutral"
            badge = ui.Raw(ui.pill(f"{int(round(p))}th percentile", cls) + f' <span class="muted small">n={r.get("n")}, '
                           f'{_e(r.get("group") or "")}</span>')
        else:
            badge = r.get("note") or "No norm yet"
        rn = r.get("real_norm") if isinstance(r.get("real_norm"), dict) else None
        real = f'median {rn["median"]:g}{unit}, n={rn["n"]}' if rn else "–"
        plat = r.get("platform")
        rows.append([r.get("label"), ui.PLATFORM_LABEL.get(plat, "All" if plat in ("*", None) else str(plat)), val,
                     badge, real])
    body = (ui.table(["Score (simulated)", "Platform", "This run", "Among earlier runs (simulated)",
                      "Real norm (reference)"], rows, sortable=False)
            + f'<p class="muted small">{_e(pos.get("label") or "")} A norm needs at least {pos.get("min_runs", 5)} '
              'earlier runs.</p>')
    head = ui.section_head("Category norms", "Where this run's simulated scores sit among earlier simulated runs of the "
                           "same category, platform and market.")
    return ("category-norms", "Category norms", head + body)


def calibration_section(cal: Optional[Dict[str, Any]], insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """'Real-sample check': the calibrate verdict, the AIPW-corrected rate, and the PPI++ interval with the
    effective sample size and how many more real answers a target precision needs."""
    if not isinstance(cal, dict) or not cal.get("verdict"):
        return None
    pct = lambda v: "–" if ui.num(v) is None else f"{100 * float(v):.1f}%"
    ppi = cal.get("ppi") if isinstance(cal.get("ppi"), dict) else {}
    ov = ppi.get("overall") if isinstance(ppi.get("overall"), dict) else {}
    plan = ppi.get("plan") if isinstance(ppi.get("plan"), dict) else {}
    corr = cal.get("corrected") if isinstance(cal.get("corrected"), dict) else {}
    tiles = [("Verdict", str(cal.get("verdict")), cal.get("reading") or ""),
             ("Real answers", cal.get("n_real"), f'vs {cal.get("n_synthetic")} simulated'),
             ("Audience rate (PPI++)", pct(ov.get("estimate")),
              f'95% {pct((ov.get("ci") or [None])[0])}–{pct((ov.get("ci") or [None, None])[1])}' if ov.get("ci") else "needs 10+ real answers"),
             ("Panel worth", f'+{ov.get("worth_extra_real"):.0f} real answers' if ui.num(ov.get("worth_extra_real")) is not None else "–",
              f'lambda {ov.get("lambda")}, correlation {ov.get("correlation")}' if ov.get("lambda") is not None else "")]
    rows = []
    for st, v in ((ppi.get("stratified") or {}).get("by_stratum") or {}).items():
        rows.append([st, v.get("n_real"), pct(v.get("estimate")), f'{pct(v["ci"][0])}–{pct(v["ci"][1])}' if v.get("ci") else "–",
                     f'{100 * float(v.get("share") or 0):.0f}%', v.get("lambda")])
    skipped = (ppi.get("stratified") or {}).get("skipped") or []
    plan_txt = ""
    if plan.get("halfwidth") is not None and (plan.get("more_with_panel") is not None or plan.get("more_alone") is not None):
        plan_txt = (f'<p class="small">For ±{100 * float(plan["halfwidth"]):.0f} points: '
                    + (f'<b>{plan["more_with_panel"]}</b> more real answers with this panel' if plan.get("more_with_panel") is not None else "the panel alone cannot get there")
                    + (f', {plan["more_alone"]} without it.' if plan.get("more_alone") is not None else ".") + "</p>")
    body = ('<div class="kpis">' + "".join(ui.kpi(v, k, hint=h) for k, v, h in tiles) + "</div>"
            + _spread_html(cal.get("spread"))
            + (f'<p class="small">{_e(ppi.get("reading"))}</p>' if ppi.get("reading") else "") + plan_txt
            + _allocation_html(ppi.get("allocation"))
            + (f'<p class="small">AIPW-corrected rate: {pct(corr.get("estimate"))} (simulated {pct(corr.get("naive_syn"))}, '
               f'real sample {pct(corr.get("real_mean"))}).</p>' if corr.get("estimate") is not None else "")
            + (ui.table(["Segment", "Real", "Rate", "95% interval", "Audience share", "Lambda"], rows, sortable=True) if rows else "")
            + (f'<p class="muted small">Not enough real answers (10+) for: {_e(", ".join(s["stratum"] for s in skipped))}.</p>' if skipped else "")
            + f'<p class="muted small">{_e(ppi.get("assumption") or "")}</p>')
    head = ui.section_head("Real-sample check", "Your real answers against the simulated panel: how far to trust it, whether "
                           "its answers are as varied as real ones, and an interval that stays valid however good or bad the "
                           "panel is (PPI++).", insight)
    return ("calibration", "Real-sample check", head + body)


def ad_patterns_section(ap: Optional[Dict[str, Any]], insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """'Ad patterns': real ads labelled on seven creative dimensions, which labels stay in market 60+ days, real
    results when the rows had metrics, and the run's simulated creatives on the same labels (kept apart)."""
    if not isinstance(ap, dict) or not isinstance(ap.get("longevity"), dict):
        return None
    lon, c = ap["longevity"], ap.get("counts") or {}
    sim = ap.get("simulated") if isinstance(ap.get("simulated"), dict) else None
    pct = lambda v: "–" if ui.num(v) is None else f"{round(100 * float(v))}%"
    ads = {a.get("id"): a for a in ap.get("ads") or [] if isinstance(a, dict)}
    tiles = [("Real ads labelled", f'{c.get("labelled", 0)} / {c.get("ads", 0)}', ap.get("engine")),
             ("Dated active ads", lon.get("dated_active"), "have a start date and are still running"),
             (f'Running {lon.get("min_age_days", 60)}+ days', pct(lon.get("baseline_share")), "library baseline"),
             ("Your simulated creatives", c.get("simulated_creatives") or "–", "same labels, simulated CTR")]
    tiles_html = "".join(ui.kpi(v, k, hint=h) for k, v, h in tiles)
    cards = []
    for f in ap.get("findings") or []:
        if not isinstance(f, dict):
            continue
        tag = "Real ads · longevity" if f.get("kind") == "real_longevity" else "Real ads · your account's results"
        ex = "".join(
            f'<li>{_e(ads[i].get("brand"))}: {_e(_t(ads[i].get("headline") or ads[i].get("text"), 120))}'
            + (f' <a href="{_e(ads[i]["url"])}" rel="noopener noreferrer" target="_blank">source</a>' if ads[i].get("url") else "")
            + "</li>" for i in f.get("example_ids") or [] if i in ads)
        cards.append(
            f'<div class="play idea"><div class="play-h"><strong>{_e(f.get("heading"))}</strong>{_pill(tag, "sky")}</div>'
            f'<p>{_e(f.get("observation"))}</p><dl>'
            + (f'<dt>Simulated</dt><dd>{_pill("Simulated", "orchid")} {_e(f["simulated_note"])}</dd>' if f.get("simulated_note") else "")
            + f'<dt>Next test</dt><dd>{_e(f.get("next_test"))}</dd>'
            + (f'<dt>Examples</dt><dd><ul class="small">{ex}</ul></dd>' if ex else "")
            + '</dl></div>')
    tables = []
    for dim in ("format", "hook", "angle", "offer", "proof", "objection", "cta"):
        rows = (lon.get("by_dimension") or {}).get(dim) or []
        if not rows:
            continue
        srows = {r.get("value"): r for r in ((sim or {}).get("by_dimension") or {}).get(dim) or []}
        body = "".join(
            f'<tr><td><b>{_e(str(r.get("value")).replace("_", " "))}</b>'
            + ("" if r.get("enough") else ' <span class="small muted">(small)</span>') + "</td>"
            f'<td class="num">{_e(ui.fnum(r.get("ads")))}</td><td class="num">{_e(ui.fnum(r.get("families")))}</td>'
            f'<td class="num">{_e(ui.fnum(r.get("dated_active")))}</td><td class="num">{_e(pct(r.get("share")))}</td>'
            f'<td class="num">{_e(r.get("ratio_to_baseline") if r.get("ratio_to_baseline") is not None else "–")}</td>'
            f'<td class="num">{_e(ui.fnum(r.get("median_age_days")))}</td>'
            + (f'<td class="small">{_e(", ".join(srows[r["value"]]["creatives"]) + (" · " + ui.rawnum(srows[r["value"]].get("expected_ctr"), "%") if srows[r["value"]].get("expected_ctr") is not None else ""))}</td>'
               if sim and r.get("value") in srows else ("<td>–</td>" if sim else ""))
            + "</tr>" for r in rows)
        only_sim = [v for v in srows if v not in {r.get("value") for r in rows}]
        if only_sim:
            body += "".join(f'<tr><td><b>{_e(v.replace("_", " "))}</b> <span class="small muted">(no real ads)</span></td>'
                            + '<td class="num">0</td>' * 2 + '<td class="num">0</td><td>–</td><td>–</td><td>–</td>'
                            f'<td class="small">{_e(", ".join(srows[v]["creatives"]))}</td></tr>' for v in only_sim)
        tables.append(
            f'<div class="card"><h3>{_e(dim.capitalize())}</h3><div class="tbl"><table class="sortable"><thead><tr>'
            f'<th>Label</th><th class="num">Ads</th><th class="num">Families</th><th class="num">Dated active</th>'
            f'<th class="num">{_e(lon.get("min_age_days", 60))}+ days</th><th class="num">× library</th><th class="num">Median age</th>'
            + ('<th>Your creatives (simulated CTR)</th>' if sim else "") + f'</tr></thead><tbody>{body}</tbody></table></div></div>')
    res = ap.get("results") if isinstance(ap.get("results"), dict) else None
    if res:
        rr = "".join(f'<tr><td><b>{_e(str(r.get("value")).replace("_", " "))}</b></td><td class="num">{_e(ui.fnum(r.get("ads")))}</td>'
                     f'<td class="num">{_e(ui.fnum(r.get("impressions")))}</td><td class="num">{_e(ui.rawnum(r.get("ctr"), "%"))}</td>'
                     f'<td class="num">{_e(ui.fnum(r.get("cpa")))}</td></tr>' for r in (res.get("by_dimension") or {}).get("hook") or [])
        tables.append(f'<div class="card"><h3>Hook · real results in your account</h3><div class="tbl"><table class="sortable"><thead><tr>'
                      f'<th>Hook</th><th class="num">Ads</th><th class="num">Impressions</th><th class="num">CTR</th>'
                      f'<th class="num">CPA</th></tr></thead><tbody>{rr}</tbody></table></div></div>')
    caveats = "".join(f"<li>{_e(x)}</li>" for x in ap.get("caveats") or [])
    intro = (f'Real ads labelled on seven creative dimensions. Real-ad patterns are observational: an ad still running after '
             f'{lon.get("min_age_days", 60)} days is not proven profitable. Groups need {lon.get("min_group")}+ dated ads to count.'
             + (" Your simulated creatives carry the same labels and are marked Simulated." if sim else ""))
    html = (ui.section_head("Ad patterns", intro, insight) + f'<div class="kpis auto">{tiles_html}</div>'
            + (f'<div class="plays">{"".join(cards)}</div>' if cards else "") + "".join(tables)
            + (f'<details class="small muted"><summary>How to read this</summary><ul>{caveats}</ul>'
               f'<p>{_e(ap.get("credit"))}</p></details>' if caveats else ""))
    return ("adpatterns", "Ad patterns", html)


REPORT_CSS += """
.mixbar{display:flex;height:14px;border-radius:7px;overflow:hidden;background:var(--line);margin:6px 0}
.mixbar span{display:block;height:100%}.mixbar .yes{background:var(--mm-yes)}.mixbar .maybe{background:var(--mm-maybe)}.mixbar .no{background:var(--mm-no)}
.mixbars{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:700px){.mixbars{grid-template-columns:1fr}}
pre.script{white-space:pre-wrap;font:13px/1.5 var(--mono);margin:8px 0 0}
.idea dl{margin:8px 0 0}.idea ul.small{margin:0;padding-left:18px}
"""
