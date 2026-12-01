"""Experiment library: one offline index of every simulated run, every real A/B test and every forecast-ledger row.

`index` reads the runs folder: per run the name, date, brand or product, category, the question, the test types
present, the decision, the top variant, the audiences and the messages and variants tested. Real A/B tests
(`abtest.json` from `abtest analyze`, anywhere in the folder) and ledger rows (`forecast_ledger.jsonl`,
`abtest_scores.jsonl`) are indexed beside them, each marked real or simulated.

`search` ranks entries by keyword over name, brand, question, messages, variants and audiences. No model, no network.

`stats` gives the go rate per simulated test type and the win rate of real A/B tests, each with n and a 95% Wilson
interval; how often simulated winners matched real ones (from `scorecard.py`); and the most-tested audiences and
messages. A simulated "go" is the run's own go / iterate / no-go call, not a measured win.

Writes library.json and library.md in the runs folder. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import scorecard

VERSION = 1
MIN_N = scorecard.MIN_N
# file in a run folder -> test type
TEST_FILES = [
    ("survey.json", "survey"), ("feed_test.json", "feed_test"), ("pitch.json", "pitch"),
    ("email_test.json", "email"), ("focus_group.json", "focus_group"), ("questionnaire.json", "questionnaire"),
    ("choice_maxdiff.json", "maxdiff"), ("choice_conjoint.json", "conjoint"),
    ("choice_gabor_granger.json", "gabor_granger"), ("experiment_result.json", "experiment"),
    ("analyst_panel.json", "analyst_panel"), ("study_summary.json", "study"), ("bass.json", "launch_curve"),
]
RUN_MARKERS = ("summary.json", "run_manifest.json", "simulation.json", "config.json")
LEDGERS = ("forecast_ledger.jsonl", "abtest_scores.jsonl")
_WORD = re.compile(r"[a-z0-9]+(?:[.'][a-z0-9]+)*")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: str, notes: List[str]) -> Optional[Any]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        notes.append(f"skipped {path}: cannot read it ({e.__class__.__name__})")
        return None


def _num(v: Any) -> Optional[float]:
    return scorecard._num(v)


def _mtime(path: str) -> str:
    try:
        return datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).date().isoformat()
    except OSError:
        return ""


def _rate(row: Dict[str, Any]) -> Optional[float]:
    for k in ("convert_yes_shrunk", "expected_convert_yes", "convert_yes"):
        x = _num(row.get(k))
        if x is not None:
            return x
    return None


def _is_run(path: str) -> bool:
    return any(os.path.isfile(os.path.join(path, f)) for f in RUN_MARKERS + tuple(f for f, _ in TEST_FILES))


def _is_abtest(obj: Any) -> bool:
    return isinstance(obj, dict) and isinstance(obj.get("arms"), list) and isinstance(obj.get("comparisons"), list) \
        and isinstance(obj.get("verdict"), dict)


# --------------------------------------------------------------------------
# entries
# --------------------------------------------------------------------------

def run_entry(path: str, notes: List[str]) -> Dict[str, Any]:
    """One simulated run."""
    name = os.path.basename(os.path.abspath(path))
    summary = _read(os.path.join(path, "summary.json"), notes) if os.path.isfile(os.path.join(path, "summary.json")) else {}
    summary = summary if isinstance(summary, dict) else {}
    pp_path = os.path.join(path, "product_profile.json")
    profile = _read(pp_path, notes) if os.path.isfile(pp_path) else {}
    profile = profile if isinstance(profile, dict) else {}
    mk = summary.get("marketing") if isinstance(summary.get("marketing"), dict) else {}
    answers = profile.get("quickstart_answers") if isinstance(profile.get("quickstart_answers"), dict) else {}
    product = profile.get("name") or answers.get("product") or summary.get("project_name") or ""
    brand = answers.get("brand") or profile.get("brand") or product
    types = [t for f, t in TEST_FILES if os.path.isfile(os.path.join(path, f))]
    if mk.get("split_test"):
        types.append("split_test")
    if mk.get("pricing"):
        types.append("price")
    if os.path.isfile(os.path.join(path, "abtest.json")):
        types.append("real_abtest")
    decision = summary.get("decision") if isinstance(summary.get("decision"), dict) else {}
    segs = [r for r in mk.get("by_segment") or [] if isinstance(r, dict) and r.get("key")]
    audience = [str(r["key"]) for r in segs]
    top_aud = max(segs, key=lambda r: _rate(r) if _rate(r) is not None else -1)["key"] if segs else None
    msgs = [m for m in mk.get("messages_ranked") or [] if isinstance(m, dict)]
    messages = [str(m.get("label") or m.get("key")) for m in msgs if m.get("label") or m.get("key")]
    variants = [str(m.get("key")) for m in msgs if m.get("key")]
    top_variant, top_source = None, None
    ranked = [m for m in msgs if _rate(m) is not None]
    if ranked:
        best = max(ranked, key=_rate)
        top_variant, top_source = str(best.get("label") or best.get("key")), "split test (simulated would-convert share)"
    ft_path = os.path.join(path, "feed_test.json")
    if os.path.isfile(ft_path):
        ft = _read(ft_path, notes) or {}
        creatives = [c for c in (ft.get("creatives") or []) if isinstance(c, dict)]
        variants += [str(c.get("id")) for c in creatives if c.get("id")]
        messages += [str(c.get("caption") or c.get("text") or "") for c in creatives if c.get("caption") or c.get("text")]
        ranked_ft = ((ft.get("summary") or {}).get("ranked") or []) if isinstance(ft.get("summary"), dict) else []
        if ranked_ft and top_variant is None:
            top_variant, top_source = str(ranked_ft[0]), "feed test (simulated expected CTR)"
    countries = [str(r.get("key")) for r in mk.get("by_country") or [] if isinstance(r, dict) and r.get("key")]
    overall = mk.get("overall") if isinstance(mk.get("overall"), dict) else {}
    return {
        "kind": "run", "evidence": "simulated", "name": name, "path": os.path.abspath(path),
        "date": str(summary.get("generated_at") or "")[:10] or _mtime(path),
        "brand": str(brand or ""), "product": str(product or ""), "category": str(profile.get("category") or ""),
        "question": str(summary.get("simulation_requirement") or "")[:600],
        "offer": str(mk.get("offer") or "")[:300],
        "test_types": sorted(set(types)), "decision": decision.get("decision"), "confidence": decision.get("confidence"),
        "top_variant": top_variant, "top_variant_source": top_source, "audience": audience, "top_audience": top_aud,
        "countries": countries, "messages": messages[:40], "variants": list(dict.fromkeys(variants))[:60],
        "people": overall.get("n") if isinstance(overall.get("n"), int) else summary.get("agents"),
        "would_convert_pct": _rate(overall)}


def abtest_entry(path: str, obj: Dict[str, Any], runs_dir: str) -> Dict[str, Any]:
    """One real A/B test (abtest.json)."""
    rel = os.path.relpath(path, runs_dir)
    parts = rel.split(os.sep)
    run = parts[0] if len(parts) > 1 and parts[0] != "abtests" else None
    v = obj.get("verdict") or {}
    winner = v.get("ship")
    lift = None
    for c in obj.get("comparisons") or []:
        if isinstance(c, dict) and c.get("variant") == winner:
            lift = (c.get("lift_pct") or {}).get("value")
    inp = obj.get("input") if isinstance(obj.get("input"), dict) else {}
    arms = [a for a in obj.get("arms") or [] if isinstance(a, dict)]
    return {"kind": "real_test", "evidence": "real", "name": rel, "path": os.path.abspath(path), "run": run,
            "date": _mtime(path), "metric": inp.get("metric"), "control": obj.get("control"),
            "variants": [str(a.get("variant")) for a in arms], "decision": v.get("decision"),
            "headline": v.get("headline"), "winner": winner, "winner_lift_pct": lift,
            "people": int(sum(a.get("n") or 0 for a in arms)), "test_types": ["real_abtest"],
            "segments": bool(obj.get("segments")), "guardrails": [g.get("metric") for g in obj.get("guardrails") or []
                                                                   if isinstance(g, dict)]}


REAL_LEDGER_KINDS = ("score", "abtest_score", "abtest", "bass_score")    # rows that carry a real outcome


def ledger_entries(path: str, runs_dir: str, notes: List[str]) -> List[Dict[str, Any]]:
    out = []
    for i, row in enumerate(scorecard._read_jsonl(path, notes), 1):
        kind = str(row.get("kind") or "?")
        date = str(row.get("locked_at") or row.get("scored_at") or "")[:10]
        what = {"lock": "forecast locked", "score": "forecast scored", "abtest_score": "simulated split scored against a "
                "real A/B test", "abtest": "A/B test score", "bass_lock": "launch curve locked",
                "bass_score": "launch curve scored against real sales"}.get(kind, kind)
        res = row.get("result") if isinstance(row.get("result"), dict) else {}
        hit = None
        w = res.get("winner") if isinstance(res.get("winner"), dict) else None
        if w and isinstance(w.get("match"), bool):
            hit = w["match"]
        out.append({"kind": "ledger", "evidence": "real" if kind in REAL_LEDGER_KINDS else "simulated",
                    "name": f"{os.path.relpath(path, runs_dir)}#{i}", "ledger_kind": kind, "run": row.get("run"),
                    "date": date, "what": what, "id": row.get("id"), "winner_hit": hit,
                    "prediction": row.get("prediction") if kind in ("lock", "bass_lock") else None})
    return out


def index(runs_dir: str = "mirofish_runs") -> Dict[str, Any]:
    notes: List[str] = []
    entries: List[Dict[str, Any]] = []
    if not os.path.isdir(runs_dir):
        notes.append(f"no runs folder at {runs_dir}")
        return {"version": VERSION, "made_at": _now(), "runs_dir": os.path.abspath(runs_dir), "entries": [],
                "counts": {"runs": 0, "real_tests": 0, "ledger_rows": 0}, "notes": notes}
    for name in sorted(os.listdir(runs_dir)):
        p = os.path.join(runs_dir, name)
        if os.path.isdir(p) and not os.path.islink(p) and name != "abtests" and _is_run(p):
            entries.append(run_entry(p, notes))
    for root, dirs, files in os.walk(runs_dir):
        depth = os.path.relpath(root, runs_dir).count(os.sep) + (0 if root == runs_dir else 1)
        dirs[:] = [d for d in sorted(dirs) if depth < 2 and not os.path.islink(os.path.join(root, d))]
        for f in sorted(files):
            full = os.path.join(root, f)
            if f == "abtest.json" or (f.startswith("abtest_") and f.endswith(".json")):
                obj = _read(full, notes)
                if _is_abtest(obj):
                    entries.append(abtest_entry(full, obj, runs_dir))
            elif f in LEDGERS:
                entries += ledger_entries(full, runs_dir, notes)
    counts = Counter(e["kind"] for e in entries)
    return {"version": VERSION, "made_at": _now(), "runs_dir": os.path.abspath(runs_dir), "entries": entries,
            "counts": {"runs": counts["run"], "real_tests": counts["real_test"], "ledger_rows": counts["ledger"]},
            "notes": notes}


# --------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------

def _words(text: str) -> List[str]:
    return _WORD.findall(str(text).lower())


FIELDS = (("name", 3), ("brand", 3), ("product", 3), ("category", 2), ("question", 1), ("offer", 1), ("messages", 1),
          ("variants", 2), ("audience", 2), ("countries", 1), ("test_types", 2), ("decision", 1), ("metric", 1),
          ("headline", 1), ("what", 1), ("run", 2), ("winner", 2), ("top_variant", 2), ("top_audience", 2))


def search(lib: Dict[str, Any], query: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Entries ranked by how many query words they contain, weighted by field (name and brand first)."""
    terms = [t for t in _words(query) if len(t) > 1]
    if not terms:
        return []
    hits = []
    for e in lib["entries"]:
        score, matched, found = 0, set(), set()
        for field, w in FIELDS:
            v = e.get(field)
            words = set(_words(" ".join(map(str, v)) if isinstance(v, list) else str(v or "")))
            for t in terms:
                # whole words; four letters or more also match the start of a word (price -> pricing)
                if t in words or (len(t) >= 4 and any(x.startswith(t) for x in words)):
                    score += w
                    matched.add(field)
                    found.add(t)
        if found:
            hits.append({"score": score + 5 * len(found), "terms_found": len(found), "of": len(terms),
                         "matched_fields": sorted(matched), **_card(e)})
    hits.sort(key=lambda h: (-h["terms_found"], -h["score"], h["name"]))
    return hits[:limit]


def _card(e: Dict[str, Any]) -> Dict[str, Any]:
    keys = {"run": ("kind", "evidence", "name", "date", "brand", "product", "category", "test_types", "decision",
                    "top_variant", "top_audience", "question"),
            "real_test": ("kind", "evidence", "name", "date", "run", "metric", "control", "variants", "decision",
                          "headline", "winner", "winner_lift_pct", "people"),
            "ledger": ("kind", "evidence", "name", "date", "ledger_kind", "run", "what", "winner_hit")}[e["kind"]]
    return {k: e.get(k) for k in keys}


# --------------------------------------------------------------------------
# stats
# --------------------------------------------------------------------------

def stats(lib: Dict[str, Any], runs_dir: Optional[str] = None, ledger: Optional[str] = None) -> Dict[str, Any]:
    runs = [e for e in lib["entries"] if e["kind"] == "run"]
    real = [e for e in lib["entries"] if e["kind"] == "real_test"]
    by_type: Dict[str, List[Dict[str, Any]]] = {}
    for e in runs:
        if not e.get("decision"):
            continue
        for t in e["test_types"]:
            if t != "real_abtest":
                by_type.setdefault(t, []).append(e)
    rates = []
    for t, es in sorted(by_type.items()):
        k = sum(1 for e in es if e["decision"] == "go")
        w = scorecard.wilson(k, len(es))
        rates.append({"test_type": t, "evidence": "simulated", "measure": "share of runs the simulation called go",
                      **w, "judged": len(es) >= MIN_N,
                      "reading": (f"{t}: {k} of {len(es)} simulated runs were called go ({w['pct']:g}%, 95% interval "
                                  f"{w['lo']:g}-{w['hi']:g}%)." if len(es) >= MIN_N else
                                  f"{t}: too few to judge ({len(es)} run{'s' if len(es) != 1 else ''} with a decision; "
                                  f"{MIN_N} needed).")})
    if real:
        k = sum(1 for e in real if e.get("decision") == "ship")
        w = scorecard.wilson(k, len(real))
        rates.append({"test_type": "real_abtest", "evidence": "real", "measure": "share of real A/B tests where a "
                      "variant beat the control", **w, "judged": len(real) >= MIN_N,
                      "reading": (f"Real A/B tests: {k} of {len(real)} shipped a variant ({w['pct']:g}%, 95% interval "
                                  f"{w['lo']:g}-{w['hi']:g}%)." if len(real) >= MIN_N else
                                  f"Real A/B tests: too few to judge ({len(real)}; {MIN_N} needed).")})
    sc = scorecard.build(runs_dir or lib["runs_dir"], ledger)
    comps = [c for c in sc["comparisons"] if c.get("winner_hit") is not None]
    hit = scorecard.wilson(sum(1 for c in comps if c["winner_hit"]), len(comps)) if comps else None
    match = {"evidence": "simulated vs real", "n": len(comps), "winner_hit": hit,
             "by_type": {k: t["reading"] for k, t in sc["types"].items()},
             "reading": ("No simulated winner has been checked against a real one yet." if not comps else
                         f"Simulated winners matched the real winner in {hit['k']} of {hit['n']} checks "
                         f"({hit['pct']:g}%, 95% interval {hit['lo']:g}-{hit['hi']:g}%)"
                         + ("." if len(comps) >= MIN_N else f"; too few to judge ({MIN_N} needed)."))}
    aud = Counter(a for e in runs for a in dict.fromkeys(e["audience"]))
    msg = Counter()
    label = {}
    for e in runs:
        for m in dict.fromkeys(e["messages"]):
            key = " ".join(_words(m))[:120]
            if key:
                msg[key] += 1
                label.setdefault(key, m)
    return {"win_rates": rates, "simulated_vs_real": match,
            "top_audiences": [{"audience": a, "runs": n} for a, n in aud.most_common(10)],
            "top_messages": [{"message": label[m], "runs": n} for m, n in msg.most_common(10)],
            "counts": lib["counts"],
            "rules": {"min_n": MIN_N, "interval": "95% Wilson",
                      "simulated_go": "a run counts as go when its own decision was go; that is a simulated call, "
                                      "not a measured win"}}


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

def _f(v: Any) -> str:
    if v is None or v == "":
        return "-"
    if isinstance(v, list):
        return ", ".join(map(str, v[:5])) + (" ..." if len(v) > 5 else "")
    return str(v)


def markdown(lib: Dict[str, Any], st: Dict[str, Any]) -> str:
    c = lib["counts"]
    L = ["# Experiment library", "",
         f"Made {lib['made_at'][:10]}: {c['runs']} simulated runs, {c['real_tests']} real A/B tests and "
         f"{c['ledger_rows']} ledger rows. Simulated rows come from simulated buyers; real rows come from tests on real "
         "people.", "", "## Win rates", "", "| Test type | Evidence | k of n | Rate | 95% interval |", "|---|---|---|---|---|"]
    for r in st["win_rates"]:
        rate = f"{r['pct']:g}%" if r["judged"] else "too few to judge"
        L.append(f"| {r['test_type']} | {r['evidence']} | {r['k']} of {r['n']} | {rate} | "
                 + (f"{r['lo']:g}-{r['hi']:g}%" if r["judged"] else "-") + " |")
    if not st["win_rates"]:
        L.append("| - | - | 0 of 0 | no runs with a decision yet | - |")
    L += ["", f"Simulated rows count the runs the simulation called go: {st['rules']['simulated_go']}.", "",
          "## Simulated vs real", "", st["simulated_vs_real"]["reading"], ""]
    L += [f"- {v}" for v in st["simulated_vs_real"]["by_type"].values()]
    L += ["", "## Most-tested audiences (simulated runs)", ""]
    L += [f"- {a['audience']}: {a['runs']} run{'s' if a['runs'] != 1 else ''}" for a in st["top_audiences"]] or ["- none yet"]
    L += ["", "## Most-tested messages (simulated runs)", ""]
    L += [f"- {m['message'][:140]}: {m['runs']} run{'s' if m['runs'] != 1 else ''}" for m in st["top_messages"]] or ["- none yet"]
    L += ["", "## Every entry", "", "| Entry | Evidence | Date | Brand or test | Types | Decision | Top variant or winner |",
          "|---|---|---|---|---|---|---|"]
    for e in lib["entries"]:
        if e["kind"] == "run":
            L.append(f"| {e['name']} | simulated | {_f(e['date'])} | {_f(e['brand'])} | {_f(e['test_types'])} | "
                     f"{_f(e['decision'])} | {_f(e['top_variant'])} |")
        elif e["kind"] == "real_test":
            L.append(f"| {e['name']} | real | {_f(e['date'])} | {_f(e['metric'])} ({e['people']:,} people) | real A/B test | "
                     f"{_f(e['decision'])} | {_f(e['winner'])} |")
        else:
            L.append(f"| {e['name']} | {e['evidence']} | {_f(e['date'])} | {_f(e['run'])} | {e['what']} | - | "
                     + ("-" if e["winner_hit"] is None else ("winner matched" if e["winner_hit"] else "winner missed"))
                     + " |")
    if lib["notes"]:
        L += ["", "## Skipped", ""] + [f"- {n}" for n in lib["notes"]]
    return "\n".join(L) + "\n"


def search_markdown(query: str, hits: List[Dict[str, Any]]) -> str:
    L = [f"# Library search: {query}", ""]
    if not hits:
        return "\n".join(L + ["Nothing matched."]) + "\n"
    for h in hits:
        L.append(f"- {h['name']} ({h['evidence']}, {h['kind'].replace('_', ' ')}, {_f(h.get('date'))}): "
                 f"{h['terms_found']} of {h['of']} words in {', '.join(h['matched_fields'])}")
    return "\n".join(L) + "\n"


def write(lib: Dict[str, Any], st: Dict[str, Any], runs_dir: str) -> Dict[str, str]:
    os.makedirs(runs_dir, exist_ok=True)
    out = os.path.join(runs_dir, "library.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({**lib, "stats": st}, f, ensure_ascii=False, indent=2)
    md = os.path.join(runs_dir, "library.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write(markdown(lib, st))
    return {"json": os.path.abspath(out), "markdown": os.path.abspath(md)}
