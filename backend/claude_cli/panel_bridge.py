"""panel_bridge.py - field a run's real-check questions with a human panel provider, and read the answers back.

Every exported run writes real_check.md and real_check.csv (claude_cli/real_check.py): the few questions that decided
the verdict and a blank answer sheet whose columns `calibrate --real` reads. This turns them into a survey file a
panel provider can import, and validates the answers that come back.

* export: Qualtrics TXT in the Advanced format ([[AdvancedFormat]], [[Block:...]], [[Question:MC:SingleAnswer]],
  [[Question:TE:Essay]], [[ID:...]] so each answer's column name is the sheet's column), or a generic CSV with one row
  per question (id, question, type, choices) for any other provider. Short "about you" questions (audience, country,
  gender, age) come first so calibrate can compare like with like. The simulated answers are never put in the survey:
  real people answer before they see them.
* import: reads the provider's answer CSV (a Qualtrics export with its two extra header rows, choice text or choice
  numbers, or a plain one row per person CSV), drops previews, unfinished responses and duplicates, checks every answer
  against the question's choices, removes email addresses and phone numbers from free text, replaces respondent ids
  with salted hashes, and writes real_answers.csv in the run (the columns calibrate reads) with panel_import.json/.md.
  It prints the exact calibrate command.

No connectors and no spend: fielding the survey, and paying for it, happens in the provider's own tool. Every answer
read here is real and labelled real. Stdlib only.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import secrets
import shlex
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

VERSION = 1
BASE_COLS = ("respondent", "segment", "country", "gender", "age")
FORMATS = ("qualtrics", "csv")
YES_NO = {"yes": "yes", "y": "yes", "1": "yes", "true": "yes", "maybe": "maybe", "not sure": "maybe",
          "no": "no", "n": "no", "0": "no", "false": "no"}
NONE_OF_THESE = "None of these"
GENDERS = ["Woman", "Man", "Another gender", "Prefer not to say"]
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d ()./-]{6,}\d(?!\w)")
_AGE = re.compile(r"^\d{1,3}(?:\s*-\s*\d{1,3}|\+)?$")
MAX_TEXT = 1000
CALIBRATE = ["python", "backend/claude_cli/mirofish.py", "calibrate", "--run-dir", "{run}", "--real", "{real}"]
# Qualtrics Status: 1 preview, 2 test, 8 spam, 9 preview spam, 12 imported spam, 16/17 offline (preview),
# 256 synthetic (a Qualtrics synthetic panel response, not a person)
NOT_A_PERSON = {"1", "2", "8", "9", "12", "17", "256"}


def calibrate_command(run: str, real: str, extra: Optional[List[str]] = None) -> str:
    """The calibrate command as one shell line, every argument quoted (a folder such as "My Runs" stays one)."""
    return shlex.join([a.format(run=run, real=real) for a in CALIBRATE] + list(extra or []))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# the run's questions
# --------------------------------------------------------------------------

def _choices(answers: str) -> Optional[List[str]]:
    a = str(answers or "").strip()
    if not a or "free text" in a.lower():
        return None
    out = [p.strip() for p in a.split("/") if p.strip()]
    return [p[:1].upper() + p[1:] for p in out] if len(out) >= 2 else None


def parse_markdown(md: str) -> List[Dict[str, Any]]:
    """The numbered questions under '## Questions' in real_check.md, with their answer scales."""
    out: List[Dict[str, Any]] = []
    inside = False
    for line in md.splitlines():
        if line.startswith("## "):
            inside = line.strip().lower() == "## questions"
            continue
        if not inside:
            continue
        m = re.match(r"^\d+\.\s+(.+)$", line)
        if m:
            out.append({"question": m.group(1).strip(), "answers": ""})
            continue
        m = re.match(r"^\s+-\s+Answers:\s*(.+)$", line)
        if m and out:
            out[-1]["answers"] = m.group(1).strip()
    return out


def load_questions(run_dir: str) -> Dict[str, Any]:
    """Questions from real_check.md matched to the answer columns of real_check.csv, plus the run's audiences."""
    md_path, csv_path = os.path.join(run_dir, "real_check.md"), os.path.join(run_dir, "real_check.csv")
    if not os.path.isfile(md_path) or not os.path.isfile(csv_path):
        raise ValueError(f"no real_check.md and real_check.csv in {run_dir}: export the run first (export --run-dir)")
    with open(md_path, encoding="utf-8") as f:
        qs = parse_markdown(f.read())
    with open(csv_path, encoding="utf-8-sig") as f:
        header = next(csv.reader(f), [])
    cols = [c.strip() for c in header if c.strip() and c.strip() not in BASE_COLS]
    if not qs or len(qs) != len(cols):
        raise ValueError(f"real_check.md has {len(qs)} questions but real_check.csv has {len(cols)} answer columns; "
                         "re-export the run so they match")
    questions = []
    for col, q in zip(cols, qs):
        ch = _choices(q["answers"])
        questions.append({"column": col, "question": q["question"], "type": "single_choice" if ch else "text",
                          "choices": ch})
    segments: List[str] = []
    try:
        with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as f:
            mk = (json.load(f) or {}).get("marketing") or {}
        segments = [str(s["key"]) for s in mk.get("by_segment") or []
                    if isinstance(s, dict) and s.get("key") and s.get("key") != "Unassigned"][:12]
    except (OSError, ValueError):
        segments = []
    return {"run": os.path.basename(os.path.abspath(run_dir)), "questions": questions, "segments": segments}


def _about_you(segments: List[str]) -> List[Dict[str, Any]]:
    seg = ({"column": "segment", "question": "Which of these best describes you?", "type": "single_choice",
            "choices": segments + [NONE_OF_THESE]} if segments else
           {"column": "segment", "question": "In a few words, how would you describe yourself as a buyer?",
            "type": "text_short", "choices": None})
    return [seg,
            {"column": "country", "question": "Which country do you live in?", "type": "text_short", "choices": None},
            {"column": "gender", "question": "What is your gender?", "type": "single_choice", "choices": GENDERS},
            {"column": "age", "question": "How old are you? (years)", "type": "number", "choices": None}]


# --------------------------------------------------------------------------
# export
# --------------------------------------------------------------------------

def qualtrics_txt(spec: Dict[str, Any]) -> str:
    """Qualtrics Advanced format TXT (Survey > Tools > Import/Export > Import Survey)."""
    L = ["[[AdvancedFormat]]", "", f"[[Block:MarketMirror real check: {spec['run']}]]", ""]

    def q(item: Dict[str, Any]) -> None:
        if item["type"] == "single_choice":
            L.extend(["[[Question:MC:SingleAnswer:Vertical]]", f"[[ID:{item['column']}]]", item["question"],
                      "[[Choices]]", *item["choices"], ""])
        elif item["type"] == "text":
            L.extend(["[[Question:TE:Essay]]", f"[[ID:{item['column']}]]", item["question"], ""])
        else:
            L.extend(["[[Question:TE:SingleLine]]", f"[[ID:{item['column']}]]", item["question"], ""])
    for item in _about_you(spec["segments"]):
        q(item)
    L.extend(["[[PageBreak]]", ""])
    for item in spec["questions"]:
        q(item)
    return "\n".join(L).rstrip() + "\n"


def generic_csv(spec: Dict[str, Any]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id", "question", "type", "choices", "required"])
    for item in _about_you(spec["segments"]) + spec["questions"]:
        w.writerow([item["column"], item["question"], item["type"], "|".join(item["choices"] or []),
                    "yes" if item["column"] == spec["questions"][0]["column"] else "no"])
    return out.getvalue()


def export(run_dir: str, fmt: str = "qualtrics", out: Optional[str] = None) -> Dict[str, Any]:
    if fmt not in FORMATS:
        raise ValueError(f"--format must be one of {', '.join(FORMATS)}")
    spec = load_questions(run_dir)
    text = qualtrics_txt(spec) if fmt == "qualtrics" else generic_csv(spec)
    out = os.path.abspath(out or os.path.join(run_dir, "panel_survey.txt" if fmt == "qualtrics" else "panel_survey.csv"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    manifest = {"kind": "panel_export", "version": VERSION, "run": spec["run"], "format": fmt, "file": out,
                "exported_at": _now(), "questions": spec["questions"], "about_you": _about_you(spec["segments"]),
                "note": "The survey holds the questions only. Real people answer before they see any simulated answer."}
    with open(os.path.join(run_dir, "panel_export.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return {"survey": out, "format": fmt, "questions": len(spec["questions"]), "run": spec["run"],
            "next": ("Import it in Qualtrics (Tools > Import/Export > Import Survey), field it with your panel, "
                     "export the responses as CSV and run `panel import`." if fmt == "qualtrics" else
                     "Load these questions into your panel provider, field them, export one row per person as CSV "
                     "(columns named by the id column) and run `panel import`.")}


# --------------------------------------------------------------------------
# import
# --------------------------------------------------------------------------

def _read_rows(path: str) -> Tuple[List[Dict[str, str]], bool]:
    """Rows of the answer CSV; skips Qualtrics' question-text and ImportId header rows."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError("the answers file is empty")
    header = [h.strip() for h in rows[0]]
    body = rows[1:]
    qualtrics = False
    for skip in (2, 1):                        # ImportId JSON on the 3rd (or 2nd) row
        if len(body) >= skip and any(str(c).strip().startswith('{"ImportId"') for c in body[skip - 1]):
            body, qualtrics = body[skip:], True
            break
    return [dict(zip(header, r)) for r in body if any(str(c).strip() for c in r)], qualtrics


def _scrub(text: str) -> Tuple[str, bool]:
    t = _EMAIL.sub("[email removed]", text)
    t = _PHONE.sub("[phone removed]", t)
    return t[:MAX_TEXT], t != text


def _choice(value: str, choices: List[str]) -> Optional[str]:
    v = value.strip()
    if not v:
        return None
    for c in choices:
        if v.casefold() == c.casefold():
            return c
    if v.isascii() and v.isdigit():                        # Qualtrics "export choice numbers" ("²" is no code)
        try:
            k = int(v)
        except ValueError:
            return None
        if 1 <= k <= len(choices):
            return choices[k - 1]
    return None


def import_answers(run_dir: str, answers: str, mapping: Optional[Dict[str, str]] = None,
                   out: Optional[str] = None) -> Dict[str, Any]:
    spec = load_questions(run_dir)
    rows, qualtrics = _read_rows(answers)
    mapping = mapping or {}
    keymap = {}
    if rows:
        lower = {k.strip().casefold(): k for k in rows[0]}
        for col in [*BASE_COLS, *[q["column"] for q in spec["questions"]]]:
            want = mapping.get(col, col)
            if want in rows[0]:
                keymap[col] = want
            elif want.casefold() in lower:
                keymap[col] = lower[want.casefold()]
        for alt in ("ResponseId", "ResponseID", "response_id", "id"):
            if "respondent" not in keymap and alt.casefold() in lower:
                keymap["respondent"] = lower[alt.casefold()]
    main = spec["questions"][0]
    if main["column"] not in keymap:
        raise ValueError(f"the answers have no column {main['column']!r} for the first question ({main['question']}); "
                         f"pass --map {main['column']}=<your column>")
    about = {q["column"]: q for q in _about_you(spec["segments"])}
    lower_all = {k.casefold(): k for k in (rows[0] if rows else {})}
    salt = secrets.token_hex(8)
    dropped: Dict[str, int] = {}
    invalid: Dict[str, int] = {}
    scrubbed = 0
    seen = set()
    kept: List[Dict[str, str]] = []

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    for r in rows:
        fin = r.get(lower_all.get("finished", ""), "").strip().lower()
        if fin in ("0", "false"):
            drop("not finished")
            continue
        status = r.get(lower_all.get("status", ""), "").strip().lower()
        if status == "256" or "synthetic" in status:
            drop("synthetic response (Qualtrics synthetic panel)")
            continue
        if status in NOT_A_PERSON or "preview" in status or "test" in status or "spam" in status:
            drop("preview, test or spam response")
            continue
        rid = r.get(keymap.get("respondent", ""), "").strip()
        if rid and rid in seen:                     # an id is taken only by a kept answer (below)
            drop("duplicate respondent")
            continue
        y = YES_NO.get(r.get(keymap[main["column"]], "").strip().lower())
        if y is None and main["choices"]:
            c = _choice(r.get(keymap[main["column"]], ""), main["choices"])
            y = YES_NO.get((c or "").lower())
        if y is None:
            drop(f"no valid answer to the first question ({main['column']})")
            continue
        row = {"respondent": hashlib.sha256((salt + rid).encode()).hexdigest()[:12] if rid else f"r{len(kept) + 1}",
               main["column"]: y}
        for col in ("segment", "country", "gender", "age"):
            v = r.get(keymap.get(col, ""), "").strip() if col in keymap else ""
            if col in ("segment", "gender") and about[col]["choices"] and v:
                c = _choice(v, about[col]["choices"])
                if c is None:
                    invalid[col] = invalid.get(col, 0) + 1
                v = "" if c in (None, NONE_OF_THESE, "Prefer not to say") else c
            if col == "gender" and v:
                v = {"Woman": "female", "Man": "male"}.get(v, v.lower())
            if col == "age" and v and not _AGE.match(v):
                invalid[col] = invalid.get(col, 0) + 1
                v = ""
            if col in ("segment", "country") and v:
                v, hit = _scrub(v)                  # scrub the whole value first, then shorten it
                v = v[:120]
                scrubbed += hit
            row[col] = v
        for q in spec["questions"][1:]:
            v = r.get(keymap.get(q["column"], ""), "").strip() if q["column"] in keymap else ""
            if v and q["choices"]:
                c = _choice(v, q["choices"])
                if c is None:
                    invalid[q["column"]] = invalid.get(q["column"], 0) + 1
                v = (c or "").lower()
            elif v:
                v, hit = _scrub(v)
                scrubbed += hit
            row[q["column"]] = v
        kept.append(row)
        if rid:
            seen.add(rid)
    if not kept:
        raise ValueError("no usable answers: " + (", ".join(f"{k}: {n}" for k, n in dropped.items()) or "the file has "
                                                  "no rows"))
    cols = list(BASE_COLS) + [q["column"] for q in spec["questions"]]
    real = os.path.abspath(out or os.path.join(run_dir, "real_answers.csv"))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for row in kept:
        w.writerow({c: row.get(c, "") for c in cols})
    counts = {}
    for q in spec["questions"]:
        vals = [row.get(q["column"]) for row in kept if row.get(q["column"])]
        counts[q["column"]] = ({c.lower(): sum(1 for v in vals if v == c.lower()) for c in q["choices"]}
                               if q["choices"] else {"answered": len(vals)})
    yes = sum(1 for row in kept if row[main["column"]] == "yes")
    run_abs = os.path.abspath(run_dir)
    cmd = calibrate_command(run_abs, real, [] if main["column"] == "y" else ["--map", f"y={main['column']}"])
    report = {"kind": "panel_import", "version": VERSION, "evidence": "real", "run": spec["run"],
              "source": os.path.basename(answers), "read_as": "Qualtrics export" if qualtrics else "one row per person",
              "imported_at": _now(), "rows_read": len(rows), "kept": len(kept), "dropped": dropped,
              "invalid_answers": invalid, "contact_details_removed": scrubbed, "columns": keymap,
              "answers": counts, "real_yes_pct": round(100 * yes / len(kept), 1), "real_answers": real,
              "calibrate_command": cmd,
              "note": ("Real answers from your panel. calibrate compares them with the run's simulated survey answers."
                       + (" Fewer than 30 real answers: the comparison will be very wide." if len(kept) < 30 else ""))}
    _publish([(real, buf.getvalue()),
              (os.path.join(run_dir, "panel_import.json"), json.dumps(report, ensure_ascii=False, indent=2)),
              (os.path.join(run_dir, "panel_import.md"), markdown(report))])
    return report


def _publish(files: List[Tuple[str, str]]) -> None:
    """Write the answers and their report together: every file is staged next to its target first, then moved into
    place; if any step fails, the files already replaced get their old contents back, so real_answers.csv and
    panel_import.json never describe different imports."""
    staged: List[Tuple[str, str]] = []
    try:
        for path, text in files:
            tmp = f"{path}.{secrets.token_hex(4)}.tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            staged.append((tmp, path))
    except OSError:
        for tmp, _ in staged:
            _remove(tmp)
        raise
    done: List[Tuple[str, Optional[bytes]]] = []
    try:
        for tmp, path in staged:
            old = None
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    old = f.read()
            os.replace(tmp, path)
            done.append((path, old))
    except OSError:
        for path, old in reversed(done):
            try:
                if old is None:
                    _remove(path)
                else:
                    with open(path, "wb") as f:
                        f.write(old)
            except OSError:
                pass
        for tmp, _ in staged:
            _remove(tmp)
        raise


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def markdown(r: Dict[str, Any]) -> str:
    L = ["# Real panel answers", "", f"Read {r['rows_read']} rows from {r['source']} ({r['read_as']}); kept "
         f"{r['kept']} real answers. {r['real_yes_pct']}% of them said yes to the first question (real).", ""]
    if r["dropped"]:
        L += ["Left out:", ""] + [f"- {k}: {n}" for k, n in r["dropped"].items()] + [""]
    if r["invalid_answers"]:
        L += ["Answers that matched no choice (kept the person, left the answer blank):", ""]
        L += [f"- {k}: {n}" for k, n in r["invalid_answers"].items()] + [""]
    if r["contact_details_removed"]:
        L += [f"Removed email addresses or phone numbers from {r['contact_details_removed']} answers.", ""]
    L += ["Compare them with the simulated answers:", "", "```bash", r["calibrate_command"], "```", "", r["note"], ""]
    return "\n".join(L)
