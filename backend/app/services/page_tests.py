"""Page tests on simulated people: five-second, first-click and preference tests on page screenshots.

These are the quickest page tests teams run in Lyssna or Maze. Run on simulated people first, they are a cheap
screen before paying for a real panel, never a replacement for one.

five_second   each person sees one page screenshot "for five seconds" (the prompt says so; a model cannot be
              timed), then answers from memory what the page offers, who it is for and what to do next. Recall is
              scored against the key points you give (or the brief's sentences): word overlap, plus local
              embeddings when the caller passes a similarity function.
first_click   each person names where they would click first for a task, as a described element and a region in a
              3x3 grid. Answers add up to a heat grid; a page with a target region also gets the share that hit it.
preference    each person sees design A and B in a random order (seeded per person and saved) and picks one with
              reasons. The share is shown with a Wilson interval, and a position check shows whether people
              simply picked whichever design came first.

Pages with several screenshots are split between people (each person sees one page), so a five-second or
first-click test of two designs is a between-person comparison. Answers that do not fit the format are left
missing, never coerced. Every result is labelled simulated.

The real-panel export writes two CSVs: the test plan (one row per block: block type, image file, instructions,
task or question, follow-up questions), matching the blocks Lyssna and Maze offer for these three tests, and the
simulated answers (one row per person), in the shape of a results export, to compare with the real panel later.

Stdlib only. `complete(system, parts) -> (text, usage)` takes OpenAI-style content parts (text and image_url), the
same shape creative_vision uses.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import random
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

VERSION = 1
KINDS = ("five_second", "first_click", "preference")
FILE = {k: f"page_{k}.json" for k in KINDS}
LABEL = ("Simulated people looking at a screenshot: a cheap screen before a real five-second, first-click or "
         "preference test, not a measured result.")
GRID = (("top-left", "top-center", "top-right"),
        ("middle-left", "center", "middle-right"),
        ("bottom-left", "bottom-center", "bottom-right"))
CELLS = tuple(c for row in GRID for c in row)
MAX_PAGES = 6
RECALL_OVERLAP = 0.5            # share of a key point's content words that must appear in the answer
RECALL_COSINE = 0.6             # cosine on local embeddings that also counts as recalled (when available)

CompleteVision = Callable[[str, List[Dict[str, Any]]], Tuple[str, Dict[str, Any]]]
Similarity = Callable[[str, str], Optional[float]]

SYSTEM = ("You are this person taking part in a short website study. You look at a screenshot of a web page. Answer "
          "as yourself, in your own everyday words, from what the screenshot shows; it is fine to say you did not "
          "notice something or are not sure. Reply with JSON only.")

STOP = set("""a an and are as at be but by can do for from get has have how i if in into is it its just more my no not
of on or our so that the their them then there these they this to too up us was we what when which who why will with
would you your yours page site website""".split())


# --------------------------------------------------------------------------
# spec
# --------------------------------------------------------------------------

def _image_ok(src: Any) -> bool:
    return isinstance(src, str) and (src.startswith("data:image/") or src.startswith("https://"))


def _points(v: Any) -> List[str]:
    if isinstance(v, str):
        v = [s for s in re.split(r"(?<=[.!?])\s+|\n+", v) if s.strip()]
    return [str(x).strip()[:200] for x in (v or []) if str(x).strip()][:12]


def _cells(v: Any) -> List[str]:
    out = []
    for c in ([v] if isinstance(v, str) else v or []):
        cell = region(str(c))
        if not cell:
            raise ValueError(f"target {c!r} is not a 3x3 region ({', '.join(CELLS)})")
        if cell not in out:
            out.append(cell)
    return out


def normalize(kind: str, spec: Any, require_images: bool = True) -> Dict[str, Any]:
    """Check a page-test spec. spec: {pages (or variants): [{id, name, image, key_points?, target?}], task?,
    question?, key_points?, brief?, seconds?}."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if not isinstance(spec, dict):
        raise ValueError("a page test spec must be an object")
    raw = spec.get("pages") or spec.get("variants") or []
    if not isinstance(raw, list) or not raw:
        raise ValueError("a page test needs pages: [{id, image}] (screenshots)")
    if len(raw) > MAX_PAGES:
        raise ValueError(f"a page test takes at most {MAX_PAGES} pages")
    if kind == "preference" and len(raw) != 2:
        raise ValueError("a preference test compares exactly two pages (A and B)")
    shared_points = _points(spec.get("key_points")) or _points(spec.get("brief"))
    pages, seen = [], set()
    for i, p in enumerate(raw):
        p = p if isinstance(p, dict) else {"image": str(p)}
        pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(p.get("id") or p.get("name") or f"page{i + 1}"))[:40] or f"page{i + 1}"
        if pid in seen:
            pid = f"{pid}_{i + 1}"
        seen.add(pid)
        if require_images and not _image_ok(p.get("image")):
            raise ValueError(f"page {pid} needs an image (a screenshot as a data URI, an https URL or a file path)")
        page = {"id": pid, "name": str(p.get("name") or pid)[:120], "image": p.get("image")}
        if p.get("source"):                     # the screenshot's file name, for the real-panel export
            page["source"] = str(p["source"])[:200]
        if kind == "five_second":
            page["key_points"] = _points(p.get("key_points")) or shared_points
            if not page["key_points"]:
                raise ValueError(f"page {pid}: a five-second test needs key_points (what the page must get across) or a brief")
        if kind == "first_click":
            page["target"] = _cells(p.get("target") if p.get("target") is not None else spec.get("target"))
        pages.append(page)
    task = str(spec.get("task") or "").strip()
    if kind == "first_click" and not task:
        raise ValueError("a first-click test needs a task, e.g. 'Where would you click to start a free trial?'")
    try:
        seconds = max(1, min(int(spec.get("seconds") or 5), 30))
    except (TypeError, ValueError):
        raise ValueError("seconds must be a whole number")
    return {"kind": kind, "pages": pages, "task": task[:300], "seconds": seconds,
            "question": str(spec.get("question") or "Which of these two designs would you rather use?")[:300],
            "topic": str(spec.get("topic") or spec.get("offer") or "")[:300]}


def public_spec(spec: Dict[str, Any]) -> Dict[str, Any]:
    """The spec without image bytes (results stay small)."""
    pages = [{k: v for k, v in p.items() if k != "image"} | ({"image": p["image"]} if str(p.get("image") or "").startswith("https://") else {})
             for p in spec["pages"]]
    return {**{k: v for k, v in spec.items() if k != "pages"}, "pages": pages}


# --------------------------------------------------------------------------
# who sees what
# --------------------------------------------------------------------------

def _h(*parts: Any) -> int:
    return int(hashlib.sha256(":".join(str(p) for p in parts).encode()).hexdigest()[:12], 16)


def assign(people: List[Dict[str, Any]], n_pages: int, seed: int = 7) -> Dict[Any, int]:
    """agent_id -> page index, balanced across pages in a seeded order."""
    order = sorted(people, key=lambda p: _h(seed, "page", p.get("agent_id")))
    return {p.get("agent_id"): i % max(1, n_pages) for i, p in enumerate(order)}


def preference_order(agent_id: Any, seed: int = 7) -> List[int]:
    """[0, 1] or [1, 0]: the order one person sees A and B in (seeded, so a rerun shows the same order)."""
    return [0, 1] if random.Random(f"{seed}:pref:{agent_id}").random() < 0.5 else [1, 0]


# --------------------------------------------------------------------------
# prompts and parsing
# --------------------------------------------------------------------------

def _img(src: str) -> Dict[str, Any]:
    return {"type": "image_url", "image_url": {"url": src}}


def five_second_prompt(page: Dict[str, Any], seconds: int) -> List[Dict[str, Any]]:
    schema = {"offer": "what the page offers, in your words", "for_whom": "who it is for",
              "next_step": "what you would do next on this page", "remembered": "anything else you remember (words, pictures)"}
    intro = (f"You get {seconds} seconds to look at this web page. Then it disappears and you cannot look again. "
             "This is what you see:")
    after = (f"The page is gone now. From memory only, answer: what does the page offer, who is it for, and what would "
             f"you do next? If you did not catch something, say so.\nReply with only this JSON:\n{json.dumps(schema)}")
    return [{"type": "text", "text": intro}, _img(page["image"]), {"type": "text", "text": after}]


def first_click_prompt(page: Dict[str, Any], task: str) -> List[Dict[str, Any]]:
    schema = {"element": "what you would click, as you see it (e.g. the button or link text)",
              "region": "one of: " + ", ".join(CELLS), "why": "one short sentence", "confidence": 3}
    text = (f"Your task: {task}\nLook at this page. Where would you click first? Name the element and where it sits on "
            "the page, in a 3x3 grid (top-left to bottom-right). If nothing fits, still name your best guess and say "
            "how sure you are from 1 (guessing) to 5 (certain).\nReply with only this JSON:\n" + json.dumps(schema))
    return [{"type": "text", "text": text}, _img(page["image"])]


def preference_prompt(pages: List[Dict[str, Any]], order: List[int], question: str) -> List[Dict[str, Any]]:
    schema = {"choice": 1, "reasons": "why, in one or two sentences", "strength": 3}
    parts: List[Dict[str, Any]] = [{"type": "text", "text": "Here are two versions of a web page."}]
    for shown, idx in enumerate(order, 1):
        parts += [{"type": "text", "text": f"Design {shown}:"}, _img(pages[idx]["image"])]
    parts.append({"type": "text", "text": (f"{question} Pick Design 1 or Design 2, say why, and how strongly you prefer "
                                           "it from 1 (barely) to 5 (strongly).\nReply with only this JSON:\n" + json.dumps(schema))})
    return parts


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


_ALIASES = {"top": "top-center", "bottom": "bottom-center", "left": "middle-left", "right": "middle-right",
            "middle": "center", "centre": "center", "middle-center": "center", "center-center": "center",
            "center-left": "middle-left", "center-right": "middle-right", "top-middle": "top-center",
            "bottom-middle": "bottom-center", "upper-left": "top-left", "upper-right": "top-right",
            "lower-left": "bottom-left", "lower-right": "bottom-right", "upper-center": "top-center",
            "lower-center": "bottom-center", "left-top": "top-left", "right-top": "top-right",
            "left-bottom": "bottom-left", "right-bottom": "bottom-right", "left-middle": "middle-left",
            "right-middle": "middle-right"}


def region(text: str) -> Optional[str]:
    """A 3x3 cell name from loose wording ('Top right', 'centre', 'upper_left'), or None."""
    s = re.sub(r"[\s_]+", "-", str(text or "").strip().lower()).replace("centre", "center").strip("-.")
    if s in CELLS:
        return s
    return _ALIASES.get(s)


def _int(v: Any, lo: int, hi: int) -> Optional[int]:
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


def parse_five_second(text: str) -> Optional[Dict[str, str]]:
    d = _json_block(text)
    if not isinstance(d, dict):
        return None
    out = {k: str(d.get(k) or "").strip()[:400] for k in ("offer", "for_whom", "next_step", "remembered")}
    return out if any(out.values()) else None


def parse_first_click(text: str) -> Optional[Dict[str, Any]]:
    d = _json_block(text)
    if not isinstance(d, dict):
        return None
    element = str(d.get("element") or "").strip()[:200]
    cell = region(str(d.get("region") or ""))
    if not element and not cell:
        return None
    return {"element": element, "region": cell, "region_raw": str(d.get("region") or "")[:60],
            "why": str(d.get("why") or "").strip()[:300], "confidence": _int(d.get("confidence"), 1, 5)}


def parse_preference(text: str, order: List[int], pages: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    d = _json_block(text)
    if not isinstance(d, dict):
        return None
    shown = _int(d.get("choice"), 1, 2)
    if shown is None:
        m = re.search(r"design\s*([12])", str(d.get("choice") or ""), re.I)
        shown = int(m.group(1)) if m else None
    if shown is None:
        return None
    return {"choice_shown": shown, "choice": pages[order[shown - 1]]["id"],
            "reasons": str(d.get("reasons") or "").strip()[:400], "strength": _int(d.get("strength"), 1, 5)}


# --------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------

def words(text: str) -> set:
    out = set()
    for w in re.findall(r"[a-z0-9]+", str(text or "").lower()):
        if len(w) < 3 or w in STOP:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.add(w)
    return out


def overlap(answer: str, point: str) -> float:
    """Share of the key point's content words that appear in the answer (0-1)."""
    pw = words(point)
    return len(pw & words(answer)) / len(pw) if pw else 0.0


def recall(answer: Dict[str, str], points: Sequence[str], similarity: Optional[Similarity] = None) -> Dict[str, Any]:
    """Which key points one person recalled. A point counts when enough of its words appear in any answer field,
    or, with local embeddings, when one answer field is close enough to it."""
    fields = [v for v in answer.values() if v]
    whole = " ".join(fields)
    rows = []
    for pt in points:
        ov = overlap(whole, pt)
        cos = None
        if similarity is not None and fields:
            sims = [s for s in (similarity(f, pt) for f in fields) if s is not None]
            cos = round(max(sims), 3) if sims else None
        hit = ov >= RECALL_OVERLAP or (cos is not None and cos >= RECALL_COSINE)
        rows.append({"point": pt, "hit": hit, "overlap": round(ov, 3), **({"cosine": cos} if cos is not None else {})})
    return {"points": rows, "recall": round(sum(r["hit"] for r in rows) / len(rows), 3) if rows else None}


def wilson(k: int, n: int, z: float = 1.96) -> Optional[List[float]]:
    """95% Wilson interval for k of n (0-1)."""
    if not n:
        return None
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, mid - half), 3), round(min(1.0, mid + half), 3)]


def mean_ci(values: Sequence[float]) -> Tuple[Optional[float], Optional[List[float]]]:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None, None
    m = sum(vals) / len(vals)
    if len(vals) < 2:
        return round(m, 3), None
    sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (len(vals) - 1))
    half = 1.96 * sd / math.sqrt(len(vals))
    return round(m, 3), [round(max(0.0, m - half), 3), round(min(1.0, m + half), 3)]


def heat_grid(cells: Sequence[Optional[str]]) -> Dict[str, Any]:
    """3x3 counts and shares from first-click regions (missing regions are counted apart)."""
    got = [c for c in cells if c in CELLS]
    counts = [[sum(1 for c in got if c == name) for name in row] for row in GRID]
    n = len(got)
    shares = [[round(v / n, 3) if n else 0.0 for v in row] for row in counts]
    top = max(CELLS, key=lambda c: sum(1 for x in got if x == c)) if got else None
    return {"rows": [list(r) for r in GRID], "counts": counts, "shares": shares, "n": n,
            "no_region": len(cells) - n, "top_cell": top}


def summarize(kind: str, spec: Dict[str, Any], responses: List[Dict[str, Any]]) -> Dict[str, Any]:
    ok = [r for r in responses if r.get("answer")]
    if kind == "five_second":
        per = []
        for p in spec["pages"]:
            rows = [r for r in ok if r["page"] == p["id"]]
            m, ci = mean_ci([r["recall"]["recall"] for r in rows if r["recall"]["recall"] is not None])
            pts = [{"point": pt, "n": len(rows),
                    "recalled": round(sum(1 for r in rows if r["recall"]["points"][i]["hit"]) / len(rows), 3) if rows else None}
                   for i, pt in enumerate(p["key_points"])]
            per.append({"id": p["id"], "name": p["name"], "n": len(rows), "recall_mean": m, "recall_ci": ci,
                        "points": pts, "next_steps": [r["answer"]["next_step"] for r in rows if r["answer"].get("next_step")][:8]})
        return {"pages": per}
    if kind == "first_click":
        per = []
        for p in spec["pages"]:
            rows = [r for r in ok if r["page"] == p["id"]]
            grid = heat_grid([r["answer"].get("region") for r in rows])
            elements: Dict[str, int] = {}
            for r in rows:
                key = re.sub(r"\s+", " ", (r["answer"].get("element") or "").strip().lower())[:60]
                if key:
                    elements[key] = elements.get(key, 0) + 1
            target = None
            if p.get("target"):
                k = sum(1 for r in rows if r["answer"].get("region") in p["target"])
                n = grid["n"]
                target = {"cells": p["target"], "k": k, "n": n, "share": round(k / n, 3) if n else None, "ci": wilson(k, n)}
            per.append({"id": p["id"], "name": p["name"], "n": len(rows), "grid": grid, "target": target,
                        "elements": [{"element": e, "count": c} for e, c in sorted(elements.items(), key=lambda x: -x[1])[:8]]})
        return {"pages": per}
    n = len(ok)
    shares = {}
    for p in spec["pages"]:
        k = sum(1 for r in ok if r["answer"]["choice"] == p["id"])
        shares[p["id"]] = {"name": p["name"], "k": k, "n": n, "share": round(k / n, 3) if n else None, "ci": wilson(k, n),
                           "reasons": [r["answer"]["reasons"] for r in ok if r["answer"]["choice"] == p["id"] and r["answer"].get("reasons")][:8]}
    lead = max(shares, key=lambda i: shares[i]["k"]) if n else None
    ci = shares[lead]["ci"] if lead else None
    first = sum(1 for r in ok if r["answer"]["choice_shown"] == 1)
    fci = wilson(first, n)
    return {"shares": shares, "n": n, "leader": lead, "clear": bool(ci and ci[0] > 0.5),
            "position": {"first_shown_picked": first, "n": n, "share": round(first / n, 3) if n else None, "ci": fci,
                         "order_effect": bool(fci and (fci[0] > 0.5 or fci[1] < 0.5))}}


# --------------------------------------------------------------------------
# run on simulated people
# --------------------------------------------------------------------------

def person_text(p: Dict[str, Any]) -> str:
    who = ", ".join(str(p[k]) for k in ("age", "gender", "occupation", "city", "country") if p.get(k))
    return f"{p.get('name') or 'A person'}{f' ({who})' if who else ''}. {str(p.get('persona') or '')[:1500]}"


def run(kind: str, people: List[Dict[str, Any]], spec: Dict[str, Any], complete: CompleteVision, parallel: int = 8,
        seed: int = 7, similarity: Optional[Similarity] = None, progress: Optional[Callable[[int, int], None]] = None,
        recall_method: str = "") -> Dict[str, Any]:
    """One call per person. spec must come from normalize()."""
    pages = spec["pages"]
    where = assign(people, len(pages), seed)
    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    done = [0]

    def one(p):
        aid = p.get("agent_id")
        row: Dict[str, Any] = {"agent_id": aid, "name": p.get("name"), "segment": p.get("segment") or "",
                               "country": p.get("country") or ""}
        if kind == "preference":
            order = preference_order(aid, seed)
            row["order"] = [pages[i]["id"] for i in order]
            parts = preference_prompt(pages, order, spec["question"])
        else:
            page = pages[where.get(aid, 0)]
            row["page"] = page["id"]
            parts = (five_second_prompt(page, spec["seconds"]) if kind == "five_second"
                     else first_click_prompt(page, spec["task"]))
        try:
            text, u = complete(SYSTEM + "\nWho you are: " + person_text(p), parts)
        except Exception as e:  # noqa: BLE001 - a failed person is left out
            row["error"] = str(e)[:160]
            text, u = None, {}
        if text is not None:
            if kind == "five_second":
                ans = parse_five_second(text)
                if ans:
                    row["recall"] = recall(ans, pages[where.get(aid, 0)]["key_points"], similarity)
            elif kind == "first_click":
                ans = parse_first_click(text)
            else:
                ans = parse_preference(text, order, pages)
            row["answer"] = ans
            if ans is None:
                row["error"] = "answer did not fit the format (left missing)"
        done[0] += 1
        if progress:
            progress(done[0], len(people))          # a cancelled job raises here and stops the test
        return row, u or {}, text is not None

    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        results = list(pool.map(one, people))
    responses = []
    for row, u, called in results:
        if called:
            usage["calls"] += 1
            for k in ("input_tokens", "output_tokens"):
                usage[k] += int(u.get(k) or 0)
        responses.append(row)
    answered = sum(1 for r in responses if r.get("answer"))
    out = {"version": VERSION, "kind": kind, "label": LABEL, "simulated": True, "spec": public_spec(spec),
           "people": len(people), "answered": answered, "failed": len(people) - answered, "seed": seed,
           "usage": usage, "responses": responses, **summarize(kind, spec, responses)}
    if kind == "five_second":
        out["recall_method"] = recall_method or ("word overlap + local embeddings" if similarity else "word overlap")
        out["recall_rule"] = (f"a key point counts as recalled when {int(RECALL_OVERLAP * 100)}% of its content words "
                              "appear in the answer" + (f", or an answer is within cosine {RECALL_COSINE} of it on local "
                                                       "embeddings" if similarity else ""))
    if kind == "preference":
        out["order_note"] = "Each person saw A and B in a random order (seeded per person, saved in responses[].order)."
    return out


# --------------------------------------------------------------------------
# real panel export
# --------------------------------------------------------------------------

def _csv(rows: List[List[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


def image_file(page: Dict[str, Any]) -> str:
    src = str(page.get("source") or page.get("image") or "")
    if src.startswith("data:"):
        return f"{page['id']}.png"
    return src.rsplit("/", 1)[-1][:120] or f"{page['id']}.png"


def panel_plan_csv(kind: str, spec: Dict[str, Any]) -> str:
    """The same test, block by block, to set up in Lyssna or Maze (five-second test, first-click test, preference
    test blocks): one row per block with the image file to upload and the questions to ask."""
    head = ["block", "block_type", "image_file", "image_file_b", "instructions", "task_or_question", "follow_up_questions",
            "target_region", "note"]
    rows: List[List[Any]] = [head]
    note = "Set up from a MarketMirror simulated page test; compare the real answers with page_answers CSV."
    if kind == "five_second":
        for i, p in enumerate(spec["pages"], 1):
            rows.append([i, "five_second_test", image_file(p), "", f"You will see a page for {spec['seconds']} seconds.",
                         "", " | ".join(["What does this page offer?", "Who is it for?", "What would you do next on this page?"]),
                         "", note + (" Show each page to a separate group." if len(spec["pages"]) > 1 else "")])
    elif kind == "first_click":
        for i, p in enumerate(spec["pages"], 1):
            rows.append([i, "first_click_test", image_file(p), "", "Click where you would click first.", spec["task"],
                         "How sure are you about that click? (1-5)", " ".join(p.get("target") or []),
                         note + (" Show each page to a separate group." if len(spec["pages"]) > 1 else "")])
    else:
        a, b = spec["pages"]
        rows.append([1, "preference_test", image_file(a), image_file(b), "Look at both designs.", spec["question"],
                     "Why did you choose that design?", "", note + " Randomise the order of the two designs."])
    return _csv(rows)


def answers_csv(result: Dict[str, Any]) -> str:
    """Simulated answers, one row per person, in the shape of a results export (every row is simulated)."""
    kind = result["kind"]
    if kind == "five_second":
        head = ["respondent", "segment", "country", "page", "offer", "for_whom", "next_step", "remembered", "recall", "source"]
    elif kind == "first_click":
        head = ["respondent", "segment", "country", "page", "element", "region", "confidence", "why", "source"]
    else:
        head = ["respondent", "segment", "country", "order", "chosen", "chosen_position", "strength", "reasons", "source"]
    rows: List[List[Any]] = [head]
    for r in result.get("responses") or []:
        a = r.get("answer")
        if not a:
            continue
        base = [f"sim-{r.get('agent_id')}", r.get("segment") or "", r.get("country") or ""]
        if kind == "five_second":
            rows.append(base + [r.get("page"), a.get("offer"), a.get("for_whom"), a.get("next_step"), a.get("remembered"),
                                (r.get("recall") or {}).get("recall"), "simulated"])
        elif kind == "first_click":
            rows.append(base + [r.get("page"), a.get("element"), a.get("region") or "", a.get("confidence") or "",
                                a.get("why"), "simulated"])
        else:
            rows.append(base + [" then ".join(r.get("order") or []), a.get("choice"), a.get("choice_shown"),
                                a.get("strength") or "", a.get("reasons"), "simulated"])
    return _csv(rows)
