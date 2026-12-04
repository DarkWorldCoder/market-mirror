"""
flattery.py - flattery and wording controls for simulated answers (issue #923).

Simulated panels lean positive and can hand a brand the answer it hoped for (Pew Research Center 2026 silicon
samples methodology; Verasight's coffee test; arXiv 2310.13548 on sycophancy). Three controls:

1. Hypothesis blinding. Before a persona sees the brand's own notes (the question and the briefing seed documents),
   sentences that state the brand's hypothesis or the answer it wants ("we believe parents will love it", "the
   survey should confirm demand") are removed. Copy under test (offer, goal, messages, creatives, posts, emails,
   pitch) is never touched.
   `blind_text` is a pure function: a word list plus a sentence filter. What it removed goes to
   run_manifest.json (`blinding`), so a reader can see exactly what the people never saw.
2. Wording variants. The survey asks each key verdict question in more than one wording (marketing.PARAPHRASES);
   `wording_sensitivity` compares the answers between wordings.
3. Answer flags, read by the market report and the dashboard insight line:
   - positivity lean: the share answering yes or maybe sits far above a real benchmark (only when one exists);
   - near-uniform: one answer takes 90% or more, or the answers have very low entropy;
   - wording sensitivity: the verdict moves by more than `wording_points` between wordings.

All numbers are simulated. The flags say where to distrust them, not how real people would answer.
Stdlib only.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = 1

# --------------------------------------------------------------------------
# 1. Hypothesis blinding
# --------------------------------------------------------------------------

# Each pattern marks a sentence in the brand's own notes (the question and the briefing documents) that states what
# the test should find. A sentence that matches is removed whole. Only notes are blinded: offers, goals, messages,
# creatives, posts, emails and pitches are copy under test and never pass through here. The patterns stay narrow
# so a product fact in a brief ("Parents love that kids train with them", "You must confirm that you are 18+",
# "we know your mornings are busy") is kept: each one needs a belief about buyers or the result, or a test, survey
# or study that "should show" something.
_WHO = (r"(?:customers|people|buyers|users|consumers|shoppers|parents|students|the market|our (?:customers|buyers|users|"
        r"audience)|they|this|it|the (?:product|offer|ad|ads|campaign|launch|price|app))")
_TEST = r"(?:test|tests|survey|study|simulation|research|panel|experiment|results?|data|run|personas?)"
HYPOTHESIS_PATTERNS: Tuple[str, ...] = (
    r"\bwe (?:strongly |really |firmly )?(?:believe|expect|assume|are (?:confident|sure|certain)) (?:that )?" + _WHO + r"\b",
    r"\bour (?:hypothesis|bet|thesis|expectation|assumption)\b",
    r"\bthe hypothesis\b",
    r"\bwe hypothesi[sz]e\b",
    r"\bwe (?:hope|want|need|aim|intend|expect) to (?:prove|show|confirm|validate|demonstrate)\b",
    r"\bwe (?:hope|want) to (?:see|hear) that\b",
    r"\b" + _TEST + r"\s+(?:should|must|will|needs to|is meant to|has to)\s+(?:show|prove|confirm|validate|demonstrate|find)\b",
    r"\b(?:prove|demonstrate|show) that " + _WHO + r"\s+(?:love|loves|prefer|prefers|want|wants|choose|chooses|"
    r"will|would|are|is)\b",
    r"\b(?:desired|expected|hoped[- ]for) (?:answer|outcome|result|finding)\b",
    r"\bthe answer (?:should|must|will) be\b",
    r"\bwe predict\b",
)
_HYP = [re.compile(p, re.I) for p in HYPOTHESIS_PATTERNS]
_SENT = re.compile(r"(?<=[.!?])\s+(?=\S)")
_BULLET = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)")
TEXT_EXT = (".md", ".markdown", ".txt")


def hypothesis_sentence(sentence: str) -> bool:
    """True when the sentence states the brand's hypothesis or desired answer."""
    return any(p.search(sentence or "") for p in _HYP)


def blind_text(text: Optional[str], source: str = "") -> Tuple[str, List[Dict[str, str]]]:
    """(text without hypothesis sentences, [{source, text}] removed). Line structure is kept; a line left empty by
    the filter is dropped; everything else is byte-for-byte unchanged."""
    if not text:
        return text or "", []
    removed: List[Dict[str, str]] = []
    out_lines: List[str] = []
    for line in str(text).split("\n"):
        m = _BULLET.match(line)
        prefix, body = (m.group(1), line[m.end():]) if m else ("", line)
        parts = _SENT.split(body)
        keep = []
        for part in parts:
            if part.strip() and hypothesis_sentence(part):
                removed.append({"source": source, "text": part.strip()[:300]})
            else:
                keep.append(part)
        if len(keep) == len(parts):
            out_lines.append(line)
        elif any(k.strip() for k in keep):
            out_lines.append(prefix + " ".join(k.strip() for k in keep if k.strip()))
    return "\n".join(out_lines), removed


def blind_files(paths: Sequence[str], out_dir: str) -> Tuple[List[str], List[Dict[str, str]]]:
    """Seed documents a persona may read. Text files (.md, .markdown, .txt) with a hypothesis sentence are copied
    blinded into <out_dir>/blinded_seeds/ and that copy is uploaded instead; other files pass through."""
    new_paths: List[str] = []
    removed: List[Dict[str, str]] = []
    used: set = set()           # two seeds with the same file name get distinct blinded copies
    for p in paths:
        if not str(p).lower().endswith(TEXT_EXT) or not os.path.isfile(p):
            new_paths.append(p)
            continue
        try:
            with open(p, encoding="utf-8") as f:
                raw = f.read()
        except (OSError, UnicodeDecodeError):
            new_paths.append(p)
            continue
        clean, r = blind_text(raw, os.path.basename(p))
        if not r:
            new_paths.append(p)
            continue
        d = os.path.join(out_dir, "blinded_seeds")
        os.makedirs(d, exist_ok=True)
        name = os.path.basename(p)
        stem, ext = os.path.splitext(name)
        n = 1
        while name in used:
            name = f"{stem}_{n}{ext}"
            n += 1
        used.add(name)
        dst = os.path.join(d, name)
        with open(dst, "w", encoding="utf-8") as f:
            f.write(clean)
        new_paths.append(dst)
        removed += r
    return new_paths, removed


def blinding_record(removed: List[Dict[str, str]], enabled: bool = True) -> Dict[str, Any]:
    """What run_manifest.json keeps under `blinding`."""
    by_source = Counter(r.get("source") or "" for r in removed)
    return {"enabled": bool(enabled), "version": VERSION, "removed": removed[:100], "removed_count": len(removed),
            "by_source": dict(by_source),
            "note": ("Sentences stating the brand's hypothesis or hoped-for answer were removed from the question and "
                     "the briefing documents before any simulated person saw them. Copy under test was not changed."
                     if enabled else
                     "Hypothesis blinding was turned off (blind_hypothesis: false).")}


# --------------------------------------------------------------------------
# 2 and 3. Answer flags
# --------------------------------------------------------------------------

VERDICT_SCALE = ["No", "Probably not", "Maybe", "Probably yes", "Yes, definitely"]
_VERDICT_RE = re.compile(r"^\W*(yes,?\s*definitely|definitely(?: yes)?|probably yes|probably not|maybe|yes|no)\b", re.I)
_VERDICT_POS = {"yes definitely": 5, "definitely": 5, "definitely yes": 5, "yes": 5, "probably yes": 4,
                "maybe": 3, "probably not": 2, "no": 1}
DEFAULTS = {"lean_points": 20.0, "uniform_share": 0.9, "uniform_entropy": 0.3, "wording_points": 15.0,
            "min_n": 10}


def verdict_of(text: Any) -> Optional[int]:
    """The 1-5 verdict at the start of a "Verdict: reason" answer, else None."""
    m = _VERDICT_RE.match(str(text or ""))
    if not m:
        return None
    key = re.sub(r"[,\s]+", " ", m.group(1).lower()).strip()
    return _VERDICT_POS.get(key)


def row_verdict(r: Dict[str, Any]) -> Tuple[Optional[int], str]:
    """(1-5 purchase verdict, where it came from). The English verdict at the start of the answer first; for an
    answer in another script (the survey allows Hindi in Devanagari, for example) the SSR rating saved with the
    answer, which comes from multilingual embeddings and so does not depend on the language; else None."""
    v = verdict_of((r.get("texts") or {}).get("purchase"))
    if v is not None:
        return v, "text"
    mean = ((r.get("ssr") or {}).get("purchase") or {}).get("mean")
    if isinstance(mean, (int, float)) and not isinstance(mean, bool) and 1 <= mean <= 5:
        return int(round(mean)), "ssr"
    return None, ""


def _verdicts(rows: List[Dict[str, Any]]) -> Tuple[List[Optional[int]], Dict[str, int]]:
    got = [row_verdict(r) for r in rows]
    has_text = [bool((r.get("texts") or {}).get("purchase")) for r in rows]
    counts = {"from_text": sum(1 for v, src in got if src == "text"), "from_ssr": sum(1 for v, src in got if src == "ssr"),
              "unread": sum(1 for (v, _), t in zip(got, has_text) if t and v is None)}
    return [v for v, _ in got], counts


def _unread_note(counts: Dict[str, int]) -> str:
    bits = []
    if counts.get("from_ssr"):
        bits.append(f"{counts['from_ssr']} purchase answer(s) not in English were read from their SSR rating")
    if counts.get("unread"):
        bits.append(f"{counts['unread']} purchase answer(s) could not be read (not in English and no SSR rating) "
                    "and were left out of the purchase checks")
    return ("; ".join(bits) + ".") if bits else ""


def _yes_maybe(rows: List[Dict[str, Any]]) -> Tuple[int, int]:
    got = [r.get("would_convert") for r in rows if r.get("would_convert") in ("yes", "maybe", "no")]
    return sum(1 for v in got if v in ("yes", "maybe")), len(got)


def _pct(k: int, n: int) -> Optional[float]:
    return round(100.0 * k / n, 1) if n else None


def norm_entropy(counts: Dict[Any, int], k: int) -> Optional[float]:
    """Shannon entropy over k possible answers, divided by log(k): 0 = everyone gave one answer, 1 = uniform."""
    n = sum(counts.values())
    if not n or k < 2:
        return None
    h = -sum((c / n) * math.log(c / n) for c in counts.values() if c)
    return round(h / math.log(k), 3)


def _benchmark_pct(benchmark: Any) -> Tuple[Optional[float], str]:
    """A real yes-or-maybe share in percent, from a number or {yes_maybe | rate, source}."""
    src = ""
    val = benchmark
    pct = False                 # yes_maybe_pct is always in percent; a rate field may be a fraction
    if isinstance(benchmark, dict):
        src = str(benchmark.get("source") or "")
        if benchmark.get("yes_maybe_pct") is not None:
            val, pct = benchmark.get("yes_maybe_pct"), True
        else:
            val = benchmark.get("yes_maybe", benchmark.get("rate"))
    try:
        v = float(val)
    except (TypeError, ValueError):
        return None, src
    return (v if pct or not 0 <= v <= 1 else v * 100), src


def positivity_lean(rows: List[Dict[str, Any]], benchmark: Any = None, lean_points: float = DEFAULTS["lean_points"],
                    min_n: int = DEFAULTS["min_n"]) -> Dict[str, Any]:
    k, n = _yes_maybe(rows)
    sim = _pct(k, n)
    bench, src = _benchmark_pct(benchmark)
    out: Dict[str, Any] = {"simulated_yes_maybe_pct": sim, "n": n, "benchmark_pct": bench, "benchmark_source": src,
                           "threshold_points": lean_points, "flag": False}
    if bench is None:
        out.update(judged=False, reading="No real benchmark for the yes-or-maybe share, so the lean is not judged.")
        return out
    if n < min_n or sim is None:
        out.update(judged=False, reading=f"Too few answers to judge the lean ({n}; {min_n} needed).")
        return out
    gap = round(sim - bench, 1)
    out.update(judged=True, gap_points=gap, flag=gap > lean_points,
               reading=(f"{sim:g}% of simulated people said yes or maybe, against {bench:g}% in the real benchmark"
                        + (f" ({src})" if src else "") + f": {abs(gap):g} points {'above' if gap >= 0 else 'below'}."
                        + (" Treat the simulated share as too positive." if gap > lean_points else "")))
    return out


def near_uniform(rows: List[Dict[str, Any]], share: float = DEFAULTS["uniform_share"],
                 entropy: float = DEFAULTS["uniform_entropy"], min_n: int = DEFAULTS["min_n"]) -> Dict[str, Any]:
    """Would-convert (3 answers) and the purchase verdict (5 answers): one answer at `share` or more, or a
    normalised entropy under `entropy`."""
    checks = []
    conv = Counter(r.get("would_convert") for r in rows if r.get("would_convert") in ("yes", "maybe", "no"))
    verdicts, vcounts = _verdicts(rows)
    verd = Counter(v for v in verdicts if v)
    for name, counts, k, labels in (("would_convert", conv, 3, None), ("purchase_verdict", verd, 5, VERDICT_SCALE)):
        n = sum(counts.values())
        if n < min_n:
            continue
        top, top_n = counts.most_common(1)[0]
        h = norm_entropy(counts, k)
        flag = top_n / n >= share or (h is not None and h < entropy)
        checks.append({"question": name, "n": n, "top_answer": labels[top - 1] if labels else top,
                       "top_share_pct": _pct(top_n, n), "entropy": h, "flag": flag})
    flagged = [c for c in checks if c["flag"]]
    reading = ("; ".join(f"{c['question'].replace('_', ' ')}: {c['top_share_pct']:g}% answered "
                         f"\"{c['top_answer']}\" (entropy {c['entropy']})" for c in flagged)
               + ". Answers this alike carry little signal." if flagged else
               ("Answers are spread enough." if checks else f"Too few answers to judge ({min_n} needed)."))
    note = _unread_note(vcounts)
    if note:
        reading += " " + note
    return {"checks": checks, "flag": bool(flagged), "judged": bool(checks), "purchase_verdicts": vcounts,
            "thresholds": {"top_share": share, "entropy": entropy}, "reading": reading}


def _shift(groups: Dict[Any, List[int]], min_n: int) -> Optional[Dict[str, Any]]:
    """groups: wording -> list of 0/1 (positive answer). Largest gap in points between wordings with min_n each."""
    rates = {g: (_pct(sum(v), len(v)), len(v)) for g, v in groups.items() if len(v) >= min_n}
    if len(rates) < 2:
        return None
    hi = max(rates, key=lambda g: rates[g][0])
    lo = min(rates, key=lambda g: rates[g][0])
    return {"by_wording": {str(g): {"positive_pct": r, "n": n} for g, (r, n) in sorted(rates.items(), key=lambda kv: str(kv[0]))},
            "shift_points": round(rates[hi][0] - rates[lo][0], 1), "highest": str(hi), "lowest": str(lo)}


def wording_sensitivity(rows: List[Dict[str, Any]], points: float = DEFAULTS["wording_points"],
                        min_n: int = DEFAULTS["min_n"]) -> Dict[str, Any]:
    """Each row carries `wording` = {"purchase": i, "convert": j, "verdict_order": ...} (set by the survey). The
    positive share (yes or maybe) is compared across the wordings of each question and across the two verdict
    orders. Different wordings went to different people, so part of a shift can be who they are."""
    questions: Dict[str, Dict[Any, List[int]]] = defaultdict(lambda: defaultdict(list))
    verdicts, _ = _verdicts(rows)
    for r, v in zip(rows, verdicts):
        w = r.get("wording") if isinstance(r.get("wording"), dict) else {}
        if v is not None and w.get("purchase") is not None:
            questions["purchase"][w["purchase"]].append(int(v >= 3))
        if r.get("would_click") in ("yes", "maybe", "no") and w.get("convert") is not None:
            # would-click is asked in the same two wordings as would-convert (marketing.wording_for)
            questions["would_click"][w["convert"]].append(int(r["would_click"] in ("yes", "maybe")))
        if r.get("would_convert") in ("yes", "maybe", "no"):
            pos = int(r["would_convert"] in ("yes", "maybe"))
            if w.get("convert") is not None:
                questions["would_convert"][w["convert"]].append(pos)
            if w.get("verdict_order"):
                questions["verdict_order"][w["verdict_order"]].append(pos)
    out: Dict[str, Any] = {"threshold_points": points, "min_n_per_wording": min_n, "questions": {}}
    for q, groups in questions.items():
        s = _shift(groups, min_n)
        if s:
            s["flag"] = s["shift_points"] > points
            out["questions"][q] = s
    judged = out["questions"]
    out["judged"] = bool(judged)
    out["flag"] = any(s["flag"] for s in judged.values())
    if not judged:
        out["reading"] = (f"Not judged: fewer than {min_n} answers per wording, or the survey did not record wordings.")
    else:
        worst = max(judged, key=lambda q: judged[q]["shift_points"])
        s = judged[worst]
        label = {"purchase": "the purchase question", "would_convert": "the would-convert question",
                 "would_click": "the would-click question",
                 "verdict_order": "the order of the answer options"}.get(worst, worst)
        out["worst"] = worst
        out["reading"] = (f"Changing {label} moved the yes-or-maybe share by {s['shift_points']:g} points"
                          + (f", more than the {points:g}-point limit: the verdict depends on wording." if s["flag"]
                             else f" (under the {points:g}-point limit)."))
    return out


def answer_flags(rows: List[Dict[str, Any]], benchmark: Any = None, cfg: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """All three checks for the survey rows (marketing.analyze rows). cfg overrides DEFAULTS
    (lean_points, uniform_share, uniform_entropy, wording_points, min_n)."""
    if not rows:
        return None
    c = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k in DEFAULTS and isinstance(v, (int, float))}}
    min_n = int(c["min_n"])
    res = {"positivity_lean": positivity_lean(rows, benchmark, float(c["lean_points"]), min_n),
           "near_uniform": near_uniform(rows, float(c["uniform_share"]), float(c["uniform_entropy"]), min_n),
           "wording_sensitivity": wording_sensitivity(rows, float(c["wording_points"]), min_n)}
    flagged = [k for k, v in res.items() if v.get("flag")]
    return {**res, "version": VERSION, "flagged": flagged, "lines": flag_lines(res)}


FLAG_LABELS = {"positivity_lean": "Positivity lean", "near_uniform": "Near-uniform answers",
               "wording_sensitivity": "Wording sensitivity"}


def flag_lines(flags: Dict[str, Any]) -> List[str]:
    """One plain sentence per raised flag, for the report and the dashboard."""
    return [f"{FLAG_LABELS[k]}: {flags[k]['reading']}" for k in FLAG_LABELS if (flags.get(k) or {}).get("flag")]


def insight_suffix(flags: Optional[Dict[str, Any]]) -> str:
    """Short text appended to the dashboard's results insight line when a flag is raised."""
    raised = [FLAG_LABELS[k].lower() for k in FLAG_LABELS if ((flags or {}).get(k) or {}).get("flag")]
    if not raised:
        return ""
    return " Answer check: " + ", ".join(raised) + " (see the report's limits)."
