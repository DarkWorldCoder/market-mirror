"""One twin per real customer, with held-out accuracy.

Twin mode of `intake`: every real respondent row (a survey export or a CRM row) becomes one simulated person
grounded only in that row's own answers, minus the questions held back. Each twin then answers the held-back
questions, and its answers are scored against what the real person said.

Why: grounding a persona in one person's own data roughly halves the error of a silicon sample but does not remove
it (Pew Research Center, "Silicon samples" methodology, September 2026; Twin-2K-500). Measuring it per person, on
questions the twin never saw, is the honest version.

Steps (all here except the model call, which is injected):
1. `question_columns` / `infer_type`: which columns are questions, and whether each is a scale (numbers, or a
   header such as "Q3 How likely [1-5]"), a choice (a few short distinct answers) or open text (not scored).
2. `choose_split`: hold back named questions (`--holdout-questions Q3,Q7`) or a seeded share of the scorable ones
   (`--holdout 0.3`), the same for everyone, so every question's accuracy uses all respondents.
3. `build_twins`: per row, the stated facts (segment, country, age ... from their own columns) and the kept answers,
   with contact details scrubbed by intake.scrub. The held-back answers stay on this machine for scoring and are
   never sent to the model.
4. `ask_prompt` / `parse_answers`: one call per twin with every held-back question. An answer that is not one of the
   options (or not a number in range) is left missing, never coerced.
5. `score`: exact match for choices, absolute error for scales, per person, per question and overall, with a
   bootstrap interval over people, the n, chance-like baselines (the real majority answer, the real mean) and every
   miss listed. `compare_plain` scores plain personas from a run on the same questions: a plain persona is not
   anyone's twin, so its score is the accuracy of a random persona from the run.

Stdlib only, so the CLI can load this file by path.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

VERSION = 1
MAX_PEOPLE = 200
MAX_OPTIONS = 12
MAX_OPTION_CHARS = 80
BOOT = 2000
LABEL = ("Twins are simulated people, each grounded only in one real respondent's other answers. Accuracy is measured "
         "on questions the twins never saw; it is a check of the method on this data, not a guarantee for new questions.")
SYSTEM = ("You are this person answering more questions in the same survey. Answer as yourself, consistent with your "
          "earlier answers and who you are. For a choice, copy one option exactly. For a scale, give one number in the "
          "range. Reply with JSON only.")

Complete = Callable[[str, str], Tuple[str, Dict[str, Any]]]

DEMOGRAPHIC = ("segment", "country", "city", "age", "gender", "occupation")
CONTACT = ("email", "e_mail", "phone", "phone_number", "mobile", "address", "ip", "ip_address")


def _intake():
    """The sibling intake module (scrubbing and field names): a package import in the app, by path in the CLI."""
    try:
        from . import intake  # type: ignore
        return intake
    except ImportError:
        import importlib.util
        import sys
        name = "mm_intake_for_twins"
        if name in sys.modules:
            return sys.modules[name]
        spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), "intake.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        return mod


def _key(col: str) -> str:
    return str(col).strip().lower().replace(" ", "_").replace("-", "_")


def _val(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _num(v: Any) -> Optional[float]:
    s = _val(v).replace(",", "")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", s):
        return None
    return float(s)


def norm_text(v: Any) -> str:
    return re.sub(r"\s+", " ", _val(v).strip().strip("\"'“”‘’.").casefold())


# --------------------------------------------------------------------------
# questions
# --------------------------------------------------------------------------

def _meta_keys(id_field: str = "", segment_field: str = "") -> Dict[str, str]:
    """lowered column key -> role (id, name, contact or a demographic field)."""
    it = _intake()
    roles: Dict[str, str] = {}
    for k in it.ID_FIELDS:
        roles[k] = "id"
    for k in it.NAME_FIELDS:
        roles[k] = "name"
    for k in CONTACT:
        roles[k] = "contact"
    for field in DEMOGRAPHIC:
        for k in it.META_FIELDS.get(field, ()):
            roles[k] = field
    for k in ("response_id", "respondent_id", "respondent", "record_id"):
        roles[k] = "id"
    for k in ("date", "created_at", "timestamp", "submitted_at", "start_date", "end_date", "ip"):
        roles.setdefault(k, "admin")
    if id_field:
        roles[_key(id_field)] = "id"
    if segment_field:
        roles[_key(segment_field)] = "segment"
    return roles


def question_columns(rows: List[Dict[str, Any]], id_field: str = "", segment_field: str = "") -> List[str]:
    """Columns that hold answers: not ids, names, contact details, demographics or bookkeeping, and answered by at
    least one person. Order kept from the file."""
    roles = _meta_keys(id_field, segment_field)
    cols: List[str] = []
    for r in rows:
        for c in r:
            if c not in cols and not str(c).startswith("_") and _key(c) not in roles:
                cols.append(c)
    return [c for c in cols if any(_val(r.get(c)) for r in rows)]


_RANGE = re.compile(r"\[\s*(\d+)\s*[-–to ]+\s*(\d+)\s*\]")


def infer_type(column: str, values: Sequence[Any]) -> Dict[str, Any]:
    """{type: scale, min, max} | {type: choice, options} | {type: open}."""
    vals = [_val(v) for v in values if _val(v)]
    m = _RANGE.search(str(column))
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo < hi:
            return {"type": "scale", "min": lo, "max": hi, "range_from": "header"}
    nums = [_num(v) for v in vals]
    if vals and all(n is not None for n in nums) and len(set(nums)) >= 3:
        return {"type": "scale", "min": min(nums), "max": max(nums), "range_from": "data"}
    distinct: Dict[str, Tuple[str, int]] = {}
    for v in vals:
        k = norm_text(v)
        text, n = distinct.get(k, (v, 0))
        distinct[k] = (text, n + 1)
    repeats = len(distinct) <= len(vals) / 2 or len(vals) < 6        # free text rarely repeats word for word
    if vals and 2 <= len(distinct) <= MAX_OPTIONS and max(len(v) for v in vals) <= MAX_OPTION_CHARS and repeats:
        opts = [t for t, _ in sorted(distinct.values(), key=lambda x: (-x[1], x[0]))]
        return {"type": "choice", "options": opts}
    return {"type": "open"}


def label(column: str) -> str:
    """The question as shown to a twin (a range annotation in the header is said in words instead)."""
    return _RANGE.sub("", str(column)).strip() or str(column)


def resolve(names: Sequence[str], columns: Sequence[str]) -> List[str]:
    """Question names from the command line -> columns: exact (any case), or a column that starts with the name
    followed by a separator ("Q3" -> "Q3. How likely ...")."""
    out = []
    for raw in names:
        name = str(raw).strip()
        if not name:
            continue
        exact = [c for c in columns if str(c).strip().casefold() == name.casefold()]
        prefix = [c for c in columns if re.match(rf"^{re.escape(name)}(?![A-Za-z0-9])", str(c).strip(), re.I)]
        hits = exact or prefix
        if len(hits) != 1:
            raise ValueError(f"holdout question {name!r} " + ("matches several columns: " + ", ".join(map(str, hits))
                                                              if hits else "is not a question column. Columns: " + ", ".join(map(str, columns))))
        if hits[0] not in out:
            out.append(hits[0])
    return out


def choose_split(columns: Sequence[str], types: Dict[str, Dict[str, Any]], holdout_questions: Optional[Sequence[str]] = None,
                 holdout: Optional[float] = None, seed: int = 7) -> Tuple[List[str], List[str]]:
    """(held, kept): the same held-out questions for everyone."""
    scorable = [c for c in columns if types[c]["type"] != "open"]
    if holdout_questions:
        held = resolve(holdout_questions, columns)
        bad = [c for c in held if types[c]["type"] == "open"]
        if bad:
            raise ValueError(f"open-text questions cannot be scored, so they cannot be held out: {', '.join(map(str, bad))}")
    elif holdout is not None:
        if not 0 < float(holdout) < 1:
            raise ValueError("--holdout must be a share between 0 and 1, e.g. 0.3")
        if not scorable:
            raise ValueError("no scorable question (a scale or a choice) to hold out")
        k = max(1, min(len(scorable), round(float(holdout) * len(scorable))))
        if k >= len(columns):
            k = len(columns) - 1
        rng = random.Random(f"twins:{seed}")
        picked = set(rng.sample(scorable, k)) if k > 0 else set()
        held = [c for c in columns if c in picked]
    else:
        raise ValueError("twins need --holdout-questions Q3,Q7 or --holdout 0.3")
    kept = [c for c in columns if c not in held]
    if not held:
        raise ValueError("nothing to hold out")
    if not kept:
        raise ValueError("every question is held out: keep at least one to ground the twins")
    return held, kept


def questions_for(held: Sequence[str], types: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"id": f"q{i + 1}", "column": c, "text": label(c), **types[c]} for i, c in enumerate(held)]


# --------------------------------------------------------------------------
# twins
# --------------------------------------------------------------------------

def build_twins(rows: List[Dict[str, Any]], held: Sequence[str], kept: Sequence[str], id_field: str = "",
                segment_field: str = "", max_people: int = MAX_PEOPLE, salt: Optional[str] = None
                ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """One twin per row with at least one kept and one held answer. Kept answers are scrubbed of contact details;
    held answers stay raw (local only, for scoring). Respondent ids become salted hashes (the salt is not stored)."""
    it = _intake()
    roles = _meta_keys(id_field, segment_field)
    salt = salt if salt is not None else secrets.token_hex(8)
    twins, counts = [], {"rows": len(rows), "no_kept_answers": 0, "no_held_answers": 0, "over_limit": 0, "scrubbed": 0}
    for idx, r in enumerate(rows):
        if len(twins) >= max_people:
            counts["over_limit"] += 1
            continue
        lowered = {_key(c): c for c in r}
        meta, rid, names = {}, "", []
        for k, c in lowered.items():
            role, v = roles.get(k), _val(r.get(c))
            if not v or not role:
                continue
            if role == "id" and not rid:
                rid = v
            if role == "name" and "@" not in v:
                names.append(v)
            if role in DEMOGRAPHIC and role not in meta:
                meta[role] = v[:80]
        answers = []
        for c in kept:
            v = _val(r.get(c))
            if v:
                clean, cnt = it.scrub(v, names)
                counts["scrubbed"] += sum(cnt.values())
                answers.append({"question": label(c), "column": c, "answer": clean[:600]})
        truth = {c: _val(r.get(c)) for c in held if _val(r.get(c))}
        if not answers:
            counts["no_kept_answers"] += 1
            continue
        if not truth:
            counts["no_held_answers"] += 1
            continue
        n = len(twins) + 1
        key = hashlib.sha256((salt + rid).encode()).hexdigest()[:12] if rid else f"row{idx + 1}"
        twins.append({"id": f"Twin {n}", "respondent": key, "source": str(r.get("_source") or ""), "meta": meta,
                      "kept": answers, "truth": truth})
    counts["twins"] = len(twins)
    return twins, counts


def profile_text(twin: Dict[str, Any]) -> str:
    facts = "; ".join(f"{k}: {v}" for k, v in twin["meta"].items())
    lines = "\n".join(f"- {a['question']}: {a['answer']}" for a in twin["kept"])
    return (f"A real survey respondent{f' ({facts})' if facts else ''}. Your own answers to earlier questions in this "
            f"survey:\n{lines}")


def twin_record(twin: Dict[str, Any], held: Sequence[str]) -> Dict[str, Any]:
    """A real_profiles record for the persona planner: grounded in the kept answers only."""
    rec: Dict[str, Any] = {"name": twin["id"], "excerpts": [f"{a['question']}: {a['answer']}" for a in twin["kept"]][:6],
                           "persona": f"A real respondent ({twin['meta'].get('segment') or 'customer'}), grounded in their own survey answers."}
    for k in ("segment", "occupation", "country", "city", "gender"):
        if twin["meta"].get(k):
            rec[k] = twin["meta"][k]
    age = _num(twin["meta"].get("age"))
    if age is not None and 13 <= age <= 100:
        rec["age"] = int(age)
    rec["twin"] = {"respondent": twin["respondent"], "grounded_on": [a["column"] for a in twin["kept"]],
                   "held_out": list(held)}
    rec["intake"] = {"engine": "twin", "rows": 1, **({"sources": [twin["source"]]} if twin.get("source") else {})}
    return rec


# --------------------------------------------------------------------------
# asking
# --------------------------------------------------------------------------

def ask_prompt(questions: List[Dict[str, Any]]) -> str:
    lines = []
    for q in questions:
        if q["type"] == "choice":
            how = "Options (copy one exactly): " + " | ".join(q["options"])
        else:
            lo, hi = q["min"], q["max"]
            how = f"Scale: one number from {lo:g} to {hi:g}"
        lines.append(f"{q['id']}. {q['text']}\n   {how}")
    schema = {"answers": {q["id"]: ("one option" if q["type"] == "choice" else 0) for q in questions}}
    return ("Answer these further questions from the same survey.\n\n" + "\n".join(lines)
            + "\n\nReply with only this JSON:\n" + json.dumps(schema))


def _json_block(text: str) -> Any:
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    a, b = text.find("{"), text.rfind("}")
    if a != -1 and b > a:
        try:
            return json.loads(text[a:b + 1])
        except ValueError:
            return None
    return None


def normalize_answer(value: Any, q: Dict[str, Any]) -> Any:
    """The option (as written in the data) or the number in range; None when it fits neither."""
    if value is None:
        return None
    if q["type"] == "choice":
        want = norm_text(value)
        for opt in q["options"]:
            if norm_text(opt) == want:
                return opt
        return None
    n = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if n is None:
        m = re.search(r"[+-]?\d+(?:\.\d+)?", _val(value))
        n = float(m.group(0)) if m else None
    if n is None or not q["min"] <= float(n) <= q["max"]:
        return None
    return float(n)


def parse_answers(text: str, questions: List[Dict[str, Any]]) -> Dict[str, Any]:
    d = _json_block(text)
    got = d.get("answers") if isinstance(d, dict) and isinstance(d.get("answers"), dict) else (d if isinstance(d, dict) else {})
    return {q["id"]: normalize_answer(got.get(q["id"]), q) for q in questions}


def answer_all(profiles: List[Dict[str, str]], questions: List[Dict[str, Any]], complete: Complete,
               parallel: int = 8) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    """profiles: [{id, profile}] -> ({id: {qid: answer or None}}, usage). One call per profile."""
    user = ask_prompt(questions)
    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def one(p):
        try:
            text, u = complete(SYSTEM + "\nWho you are: " + str(p.get("profile") or "")[:8000], user)
        except Exception:  # noqa: BLE001 - a failed person is left out
            return p["id"], None, {}
        return p["id"], parse_answers(text, questions), u or {}

    out: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        for pid, ans, u in pool.map(one, profiles):
            if ans is not None:
                usage["calls"] += 1
                for k in ("input_tokens", "output_tokens"):
                    usage[k] += int(u.get(k) or 0)
                out[pid] = ans
    return out, usage


def plain_profile(p: Dict[str, Any]) -> str:
    who = ", ".join(str(p[k]) for k in ("age", "gender", "occupation", "city", "country", "segment") if p.get(k))
    return f"{p.get('name') or 'A person'}{f' ({who})' if who else ''}. {str(p.get('persona') or '')[:1500]}"


# --------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------

def wilson(k: int, n: int, z: float = 1.96) -> Optional[List[float]]:
    if not n:
        return None
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, mid - half), 3), round(min(1.0, mid + half), 3)]


def _boot(groups: List[Tuple[float, int]], seed: int, reps: int = BOOT) -> Optional[List[float]]:
    """95% bootstrap interval over people of sum(x) / sum(n), groups = [(sum_x, n)] per person."""
    groups = [g for g in groups if g[1]]
    if len(groups) < 2:
        return None
    rng = random.Random(f"twins-boot:{seed}")
    stats = []
    for _ in range(reps):
        s = n = 0.0
        for _ in range(len(groups)):
            x, k = groups[rng.randrange(len(groups))]
            s += x
            n += k
        stats.append(s / n)
    stats.sort()
    return [round(stats[int(0.025 * reps)], 3), round(stats[min(reps - 1, int(0.975 * reps))], 3)]


def miss_threshold(q: Dict[str, Any]) -> float:
    """A scale answer counts as a miss when it is off by at least a quarter of the range (and at least 1 point)."""
    return max(1.0, 0.25 * (q["max"] - q["min"]))


def score(twins: List[Dict[str, Any]], answers: Dict[str, Dict[str, Any]], questions: List[Dict[str, Any]],
          seed: int = 7) -> Dict[str, Any]:
    """Per person, per question and overall accuracy of the twins on the held-out questions."""
    per_person, misses = [], []
    by_q: Dict[str, Dict[str, Any]] = {q["id"]: {"pairs": [], "real": [], "twin": []} for q in questions}
    cat_groups, sc_groups, nmae_groups = [], [], []
    unanswered = 0
    for t in twins:
        got = answers.get(t["id"])
        c_n = c_ok = 0
        s_n, s_err, s_nerr = 0, 0.0, 0.0
        t_un = 0
        for q in questions:
            real_raw = t["truth"].get(q["column"])
            if real_raw is None:
                continue
            real = normalize_answer(real_raw, q)
            if real is None:
                continue                      # a real answer outside the options or range is not scored
            by_q[q["id"]]["real"].append(real)
            mine = (got or {}).get(q["id"]) if got is not None else None
            if mine is None:
                t_un += 1
                continue
            by_q[q["id"]]["twin"].append(mine)
            if q["type"] == "choice":
                ok = norm_text(mine) == norm_text(real)
                c_n += 1
                c_ok += ok
                by_q[q["id"]]["pairs"].append(1.0 if ok else 0.0)
                if not ok:
                    misses.append({"twin": t["id"], "question": q["text"], "real": real, "twin_answer": mine})
            else:
                err = abs(float(mine) - float(real))
                s_n += 1
                s_err += err
                s_nerr += err / (q["max"] - q["min"]) if q["max"] > q["min"] else 0.0
                by_q[q["id"]]["pairs"].append(err)
                if err >= miss_threshold(q):
                    misses.append({"twin": t["id"], "question": q["text"], "real": real, "twin_answer": mine,
                                   "error": round(err, 2)})
        unanswered += t_un
        per_person.append({"twin": t["id"], "respondent": t["respondent"], "answered": got is not None,
                           "choice": {"n": c_n, "correct": c_ok, "accuracy": round(c_ok / c_n, 3) if c_n else None},
                           "scale": {"n": s_n, "mae": round(s_err / s_n, 3) if s_n else None}, "unanswered": t_un})
        cat_groups.append((float(c_ok), c_n))
        sc_groups.append((s_err, s_n))
        nmae_groups.append((s_nerr, s_n))
    per_question = []
    for q in questions:
        d = by_q[q["id"]]
        row: Dict[str, Any] = {"id": q["id"], "question": q["text"], "column": q["column"], "type": q["type"], "n": len(d["pairs"])}
        if q["type"] == "choice":
            k = int(sum(d["pairs"]))
            row.update(accuracy=round(k / len(d["pairs"]), 3) if d["pairs"] else None, ci=wilson(k, len(d["pairs"])))
            if d["real"]:
                counts: Dict[str, int] = {}
                for v in d["real"]:
                    counts[norm_text(v)] = counts.get(norm_text(v), 0) + 1
                row["majority_baseline"] = round(max(counts.values()) / len(d["real"]), 3)
                row["distance_to_real"] = tvd(d["real"], d["twin"])
        else:
            row.update(mae=round(sum(d["pairs"]) / len(d["pairs"]), 3) if d["pairs"] else None,
                       range=[q["min"], q["max"]])
            if d["real"]:
                mean = sum(d["real"]) / len(d["real"])
                row["mean_baseline_mae"] = round(sum(abs(v - mean) for v in d["real"]) / len(d["real"]), 3)
        per_question.append(row)
    c_n = sum(n for _, n in cat_groups)
    c_ok = sum(x for x, _ in cat_groups)
    s_n = sum(n for _, n in sc_groups)
    agg: Dict[str, Any] = {
        "twins": len(twins), "answered": sum(1 for p in per_person if p["answered"]), "unanswered_items": unanswered,
        "choice": {"n_answers": c_n, "people": sum(1 for _, n in cat_groups if n),
                   "accuracy": round(c_ok / c_n, 3) if c_n else None, "ci": _boot(cat_groups, seed),
                   "ci_method": "bootstrap over people (2000 resamples)", "wilson_pooled": wilson(int(c_ok), c_n)},
        "scale": {"n_answers": s_n, "people": sum(1 for _, n in sc_groups if n),
                  "mae": round(sum(x for x, _ in sc_groups) / s_n, 3) if s_n else None, "ci": _boot(sc_groups, seed + 1),
                  "normalized_mae": round(sum(x for x, _ in nmae_groups) / s_n, 3) if s_n else None,
                  "ci_method": "bootstrap over people (2000 resamples)"},
    }
    base_c = [(r["majority_baseline"], r["n"]) for r in per_question if r["type"] == "choice" and r.get("majority_baseline") is not None and r["n"]]
    base_s = [(r["mean_baseline_mae"], r["n"]) for r in per_question if r["type"] == "scale" and r.get("mean_baseline_mae") is not None and r["n"]]
    baselines = {"majority_answer_accuracy": round(sum(a * n for a, n in base_c) / sum(n for _, n in base_c), 3) if base_c else None,
                 "mean_answer_mae": round(sum(a * n for a, n in base_s) / sum(n for _, n in base_s), 3) if base_s else None,
                 "note": ("Everyone gives the real majority answer (choices) or the real mean (scales). It uses the real "
                          "held-out answers, so it is a high bar for a model that never saw them.")}
    return {"per_person": per_person, "per_question": per_question, "aggregate": agg, "baselines": baselines,
            "misses": misses, "miss_rule": "choices: any different option; scales: off by a quarter of the range or more (at least 1 point)"}


def tvd(a: Sequence[Any], b: Sequence[Any]) -> Optional[float]:
    """Total variation distance between two answer distributions (0 = same, 1 = no overlap)."""
    if not a or not b:
        return None
    ka: Dict[str, float] = {}
    kb: Dict[str, float] = {}
    for v in a:
        ka[norm_text(v)] = ka.get(norm_text(v), 0) + 1 / len(a)
    for v in b:
        kb[norm_text(v)] = kb.get(norm_text(v), 0) + 1 / len(b)
    return round(0.5 * sum(abs(ka.get(k, 0) - kb.get(k, 0)) for k in set(ka) | set(kb)), 3)


def compare_plain(twins: List[Dict[str, Any]], plain: List[Dict[str, Any]], questions: List[Dict[str, Any]],
                  twin_scores: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Plain personas from a run, asked the same held-out questions. Not matched to anyone, so each real answer is
    compared with every plain answer: the expected accuracy (or error) of a random persona from the run."""
    plain = [p for p in plain if isinstance(p, dict)]
    if not plain:
        return None
    c_hits = c_n = 0.0
    s_err = s_n = 0.0
    per_q = []
    for q in questions:
        pa = [p.get(q["id"]) for p in plain if p.get(q["id"]) is not None]
        real = [normalize_answer(t["truth"].get(q["column"]), q) for t in twins]
        real = [r for r in real if r is not None]
        row: Dict[str, Any] = {"id": q["id"], "question": q["text"], "plain_answers": len(pa)}
        if pa and real:
            if q["type"] == "choice":
                share = {}
                for v in pa:
                    share[norm_text(v)] = share.get(norm_text(v), 0) + 1 / len(pa)
                acc = sum(share.get(norm_text(r), 0) for r in real) / len(real)
                c_hits += acc * len(real)
                c_n += len(real)
                row.update(expected_accuracy=round(acc, 3), distance_to_real=tvd(real, pa))
            else:
                err = sum(abs(float(v) - float(r)) for r in real for v in pa) / (len(real) * len(pa))
                s_err += err * len(real)
                s_n += len(real)
                row["expected_mae"] = round(err, 3)
        per_q.append(row)
    agg = twin_scores["aggregate"]
    out = {"people": len(plain), "choice_accuracy": round(c_hits / c_n, 3) if c_n else None,
           "scale_mae": round(s_err / s_n, 3) if s_n else None, "per_question": per_q,
           "note": ("Plain personas are not twins of anyone, so each real answer is compared with every plain answer: "
                    "this is how a random persona from the run would score.")}
    tc, pc = agg["choice"]["accuracy"], out["choice_accuracy"]
    ts, ps = agg["scale"]["mae"], out["scale_mae"]
    parts = []
    if tc is not None and pc is not None:
        parts.append(f"choices: twins {100 * tc:.0f}% vs plain personas {100 * pc:.0f}%")
    if ts is not None and ps is not None:
        parts.append(f"scales: twins off by {ts:.2f} vs plain personas {ps:.2f} on average")
    out["reading"] = "; ".join(parts)
    return out


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

def _pct(v: Any) -> str:
    return "n/a" if v is None else f"{100 * float(v):.0f}%"


def _ci(ci: Any, pct: bool = True) -> str:
    if not isinstance(ci, list) or len(ci) != 2:
        return "n/a"
    return f"{_pct(ci[0])} to {_pct(ci[1])}" if pct else f"{ci[0]:.2f} to {ci[1]:.2f}"


def render_markdown(res: Dict[str, Any], max_misses: int = 200) -> str:
    agg, base = res["aggregate"], res["baselines"]
    ch, sc = agg["choice"], agg["scale"]
    sp = res["split"]
    lines = ["# Twins: one simulated twin per real respondent", "", res.get("label") or LABEL, "",
             f"{agg['twins']} twins from {res['counts']['rows']} rows. Held out (never shown to the twins): "
             + ", ".join(f"`{c}`" for c in sp["held_out"]) + ". Grounded on: " + ", ".join(f"`{c}`" for c in sp["kept"]) + ".", ""]
    if ch["n_answers"]:
        lines.append(f"- Choices: **{_pct(ch['accuracy'])}** exact match, 95% interval {_ci(ch['ci'])} "
                     f"(n = {ch['n_answers']} answers from {ch['people']} people; {ch['ci_method']}). "
                     f"Everyone giving the real majority answer: {_pct(base['majority_answer_accuracy'])}.")
    if sc["n_answers"]:
        lines.append(f"- Scales: off by **{sc['mae']:.2f}** points on average, 95% interval {_ci(sc['ci'], False)} "
                     f"(n = {sc['n_answers']} answers from {sc['people']} people; {_pct(sc['normalized_mae'])} of the range). "
                     f"Everyone giving the real mean: {base['mean_answer_mae'] if base['mean_answer_mae'] is not None else 'n/a'}.")
    if agg["unanswered_items"]:
        lines.append(f"- {agg['unanswered_items']} twin answers did not fit the options or range and were left missing.")
    pl = res.get("plain")
    if pl:
        lines += ["", f"Compared with {pl['people']} plain personas from the run: {pl.get('reading') or 'no overlap'}. {pl['note']}"]
    lines += ["", "## Per question", "", "| Question | Type | n | Twins | Baseline |", "|---|---|---|---|---|"]
    for q in res["per_question"]:
        if q["type"] == "choice":
            lines.append(f"| {q['question']} | choice | {q['n']} | {_pct(q.get('accuracy'))} match ({_ci(q.get('ci'))}) | "
                         f"majority {_pct(q.get('majority_baseline'))} |")
        else:
            lines.append(f"| {q['question']} | scale {q['range'][0]:g}-{q['range'][1]:g} | {q['n']} | "
                         f"off by {q['mae'] if q.get('mae') is not None else 'n/a'} | mean {q.get('mean_baseline_mae', 'n/a')} |")
    lines += ["", "## Per person", "", "| Twin | Choices right | Scale error | Missing |", "|---|---|---|---|"]
    for p in res["per_person"]:
        c, s = p["choice"], p["scale"]
        lines.append(f"| {p['twin']} | {c['correct']}/{c['n']} | {s['mae'] if s['mae'] is not None else 'n/a'} | "
                     f"{p['unanswered'] if p['answered'] else 'no answer'} |")
    lines += ["", f"## Misses ({len(res['misses'])})", "", res.get("miss_rule", ""), ""]
    for m in res["misses"][:max_misses]:
        lines.append(f"- {m['twin']}, {m['question']}: real `{m['real']}`, twin `{m['twin_answer']}`")
    if len(res["misses"]) > max_misses:
        lines.append(f"- ... {len(res['misses']) - max_misses} more in twins.json")
    lines += ["", f"Split saved in `{os.path.basename(res.get('split_file') or 'twins_split.json')}` (seed {sp['seed']}; "
              "respondent ids are salted hashes and the salt is not stored).", ""]
    return "\n".join(lines)


def split_record(held: Sequence[str], kept: Sequence[str], types: Dict[str, Dict[str, Any]], twins: List[Dict[str, Any]],
                 seed: int, holdout_questions: Optional[Sequence[str]], holdout: Optional[float]) -> Dict[str, Any]:
    return {"version": VERSION, "seed": seed, "holdout_questions": list(holdout_questions or []) or None,
            "holdout_share": holdout, "held_out": list(held), "kept": list(kept),
            "question_types": {c: types[c] for c in list(held) + list(kept)},
            "respondents": [{"twin": t["id"], "respondent": t["respondent"]} for t in twins],
            "note": "The held-out answers were never sent to the model. Respondent ids are salted hashes; the salt is not stored."}
