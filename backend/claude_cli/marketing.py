"""
marketing.py - turn a MiroFish run into marketing and sales answers.

1. A post-run survey: every simulated person answers the same short questionnaire
   (interest, trust, would click, would convert, recommend, best message, main
   objection, what would change their mind, a quote). Answers are parsed from the
   agents' interview replies. Interest, trust, purchase intent and recommendation
   are first answered in free text; the backend maps each text to a 5-point rating
   distribution by embedding similarity (SSR, arXiv 2510.08338). The SSR
   purchase mean drives intent; "would convert" shares are always the stated
   yes|maybe|no, because the SSR top-2 share counts a 50-50 answer as about half
   a yes. Stated 0-10 numbers are used only when no SSR rating exists.
2. Analysis: funnel, intent by segment / country / community / age band / gender,
   objections, winning messages, voice-of-customer quotes, plain-language verdicts.
3. HTML sections for the dashboard (stdlib only, same CSS tokens as exporter.py).

Stdlib only, so offline `export --run-dir` keeps working anywhere.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

try:  # shared HTML helpers (stdlib only)
    import ui  # type: ignore
    import flattery  # type: ignore
except ImportError:  # pragma: no cover - imported as a package
    from . import ui  # type: ignore
    from . import flattery  # type: ignore

_e, trunc_text, _pct_ci, _low_n = ui.esc, ui.trunc, ui.pct_ci, ui.low_n_pill

YES, MAYBE, NO = "yes", "maybe", "no"
OBJECTION_TYPES = ["price", "trust", "relevance", "timing", "effort", "unclear", "privacy", "language",
                   "none", "other"]
OBJECTION_LABELS = {
    "price": "Cost / not sure it is really free", "trust": "Trust / looks like a scam",
    "relevance": "Not relevant to me", "timing": "Not the right time", "effort": "Too much effort",
    "unclear": "Unclear what it is", "privacy": "Privacy / personal data", "language": "Language barrier",
    "none": "No objection", "other": "Other",
}
# free-text survey fields -> SSR scale (see backend/app/services/ssr.py)
TEXT_FIELDS = {"purchase": "purchase_text", "interest": "interest_text", "trust": "trust_text",
               "recommend": "recommend_text"}
SSR_SCALES = tuple(TEXT_FIELDS)
# SSR purchase-intent mean (1-5) cut-offs shared by the playbook priority and the decision card.
# SSR embeds the verdict clause, which scores No 2.17, Probably not 2.72, Maybe 3.56, Probably yes 3.69 and
# Yes, definitely 4.07. Go needs some definite yeses (half "Yes, definitely" and half "Maybe" = 3.81; an all-
# "Probably yes" room = 3.69 stays iterate). Iterate needs about half at Maybe or better (half Maybe, half
# Probably not = 3.14).
SSR_GO_MEAN, SSR_ITERATE_MEAN = 3.75, 3.1
AGE_BANDS = [(0, 17, "Under 18"), (18, 24, "18-24"), (25, 34, "25-34"), (35, 44, "35-44"),
             (45, 54, "45-54"), (55, 64, "55-64"), (65, 200, "65+")]


# --------------------------------------------------------------------------
# Survey prompt and answer parsing
# --------------------------------------------------------------------------

VERDICTS = ["No", "Probably not", "Maybe", "Probably yes", "Yes, definitely"]
# several wordings per question: each person gets one (seeded by who they are), the retest another. Varying wording
# and option order per call reduces the order and phrasing artefacts that make LLM answer distributions too narrow
# (Dominguez-Olmedo et al., NeurIPS 2024; Jang et al. 2026, "prompt-perturbed" sampling).
PARAPHRASES = {
    "interest": ["are you interested in this?", "does this catch your interest?", "how interested are you in this?"],
    "trust": ["do you trust it?", "does it seem trustworthy to you?", "would you believe what it promises?"],
    "purchase": ["would you actually {goal}?", "realistically, would you {goal}?", "if you could right now, would you {goal}?"],
    "recommend": ["would you tell a friend or family member about it?", "would you mention it to someone you know?",
                  "would you recommend it to a friend?"],
}
# the would-click and would-convert verdicts drive the decision, so they get two wordings each (issue #923). The
# first wording is the bare key, as before; the second asks the same thing another way. The JSON keys never change.
VERDICT_WORDINGS = {
    "click": ["", "if this showed up in your feed today, would you tap it?"],
    "convert": ["", "being realistic about your time and money, would you go through with it?"],
}


def wording_for(variant: Optional[int]) -> Dict[str, Any]:
    """Which wording a person gets: the free-text questions rotate over three (variant % 3), the click and convert
    verdicts over two ((variant // 2) % 2, so they do not move together with the verdict order, variant % 2).
    Saved on every survey response so the analysis can compare wordings."""
    k = int(variant) if variant is not None else 0
    return {"purchase": k % len(PARAPHRASES["purchase"]), "convert": (k // 2) % len(VERDICT_WORDINGS["convert"]),
            "verdict_order": "no_first" if k % 2 == 0 else "yes_first"}


def survey_prompt(offer: str = "", goal: str = "", messages: Optional[List[str]] = None,
                  assigned: Optional[int] = None, currency: Optional[str] = None,
                  variant: Optional[int] = None, feel: bool = False) -> str:
    """The questionnaire. `assigned` (0-based) = split test: this person sees only that message.
    `currency` adds four price-sensitivity questions (Van Westendorp).
    `variant` (e.g. the agent id) picks one wording per question and the verdict order; None = the first wording,
    verdicts from No to Yes. The JSON keys and the verdict words never change, so parsing and SSR are unaffected."""
    about = f" about {offer}" if offer else " about the brand, product or offer you saw"
    goal_txt = goal or "take the action the offer asks for (sign up, buy, book or download)"
    msg_block, msg_fields = "", ""
    if messages and assigned is not None:
        msg_block = f"This is the ad/message you saw:\n\"{messages[assigned]}\"\n\n"
        msg_fields = '"message_reaction": 0-10, '
    elif messages:
        msg_block = "Here are the messages/ads being tested:\n" + "\n".join(
            f"{i + 1}. {m}" for i, m in enumerate(messages)) + "\n\n"
        msg_fields = '"best_message": "the number of the message that works best for you, or none", '
    k = int(variant) if variant is not None else 0
    q = {s: opts[k % len(opts)].format(goal=goal_txt) for s, opts in PARAPHRASES.items()}
    verdicts = " / ".join(VERDICTS if k % 2 == 0 else list(reversed(VERDICTS)))
    w2 = wording_for(variant)["convert"]
    # the second wording is asked in the prompt text; the JSON value stays the plain "yes|maybe|no"
    verdict_q = ("For \"would_click\" the question is: " + VERDICT_WORDINGS["click"][w2] + " For \"would_convert\" "
                 "the question is: " + VERDICT_WORDINGS["convert"][w2] + " Answer each with just yes, maybe or no.\n"
                 if VERDICT_WORDINGS["convert"][w2] else "")
    price_fields = ""
    if currency:
        price_fields = (f'"price_too_cheap": "price in {currency} so low you would doubt the quality", '
                        f'"price_cheap": "price in {currency} that feels like a bargain", '
                        f'"price_expensive": "price in {currency} that starts to feel expensive but you might pay", '
                        f'"price_too_expensive": "price in {currency} you would never pay", ')
    return (
        "Step out of the feed for a moment. A market researcher asks you a few quick questions"
        f"{about}. Answer as yourself, honestly, the way you really think. It is fine to be negative, "
        "unsure or not interested.\n\n"
        f"{msg_block}"
        f"The action we care about: {goal_txt}.\n\n"
        "First answer the four *_text questions in your own words, as \"Verdict: reason\". The verdict is "
        f"exactly one of: {verdicts}. The reason is one "
        "sentence. Write the whole answer, reason included, in plain English or entirely in your language's "
        "own script (for example Devanagari for Hindi). Do not write Hindi, Tagalog or any other language in "
        "Latin letters and do not mix languages (no Hinglish or Taglish) in these four answers. Say how you "
        "really feel; do not be polite. Then give the quick numbers.\n"
        f"{verdict_q}"
        "Reply with only this JSON, no other text (numbers as plain numbers):\n"
        f'{{"interest_text": "verdict: {q["interest"]} then why", '
        f'"trust_text": "verdict: {q["trust"]} then why or why not", '
        f'"purchase_text": "verdict: {q["purchase"]} then why", '
        f'"recommend_text": "verdict: {q["recommend"]} then why", '
        '"noticed": true, "interest": 0-10, "trust": 0-10, "would_click": "yes|maybe|no", '
        '"would_convert": "yes|maybe|no", '
        '"chances": {"click": {"yes": 0-100, "maybe": 0-100, "no": 0-100}, "convert": {"yes": 0-100, "maybe": 0-100, "no": 0-100}} '
        '(your honest odds, each set adding to 100: people are rarely certain), "recommend": 0-10, '
        f"{msg_fields}{price_fields}"
        '"main_objection": "your biggest hesitation, one sentence", '
        '"objection_type": "price|trust|relevance|timing|effort|unclear|privacy|language|none|other", '
        '"would_change_mind": "what would make you say yes, one sentence", '
        + (SURVEY_FEEL_FIELDS if feel else "")
        + '"quote": "one sentence about it in your own voice and the language you normally use"}'
        + (SURVEY_FEEL_HINT if feel else "")
    )


SURVEY_FEEL_FIELDS = (
    '"feeling_text": "one sentence, in your own words, on how this offer makes you feel (no verdict)", '
    '"feel": {"emotion": "neutral|interest|joy|trust|surprise|fomo|irritation|anxiety|sadness|disgust|regret|pressured", '
    '"intensity": 0-1, "pleasant": -1 to 1, "novel": 0-1, "relevant": 0-1, "control": 0-1, '
    '"fair": -1 (feels manipulative) to 1 (feels honest), "urgent": 0-1, "words": "under 10 words"}, ')
SURVEY_FEEL_HINT = ("\nFor \"feel\": most offers leave people feeling nothing much, so \"neutral\" with low intensity is "
                    "normal; only name a feeling you would really have.")


def _feel_clip(raw: Any) -> Optional[Dict[str, Any]]:
    """Keep the survey's 'feel' object small and typed; the server's emotion layer does the real normalising."""
    if not isinstance(raw, dict):
        return None
    out: Dict[str, Any] = {}
    for k in ("intensity", "pleasant", "novel", "relevant", "control", "fair", "urgent"):
        try:
            if raw.get(k) is not None:
                out[k] = round(max(-1.0, min(1.0, float(raw[k]))), 3)
        except (TypeError, ValueError):
            pass
    for k, n in (("emotion", 20), ("words", 60)):
        if raw.get(k):
            out[k] = " ".join(str(raw[k]).split())[:n]
    return out or None


def assign_messages(agent_ids: List[int], n_messages: int, seed: int = 11) -> Dict[int, int]:
    """Balanced random assignment of one message per person for a split test."""
    import random
    ids = sorted(agent_ids)
    rng = random.Random(seed)
    rng.shuffle(ids)
    return {aid: i % n_messages for i, aid in enumerate(ids)} if n_messages else {}


def _price(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if v >= 0 else None
    m = re.search(r"\d[\d,]*(\.\d+)?", str(v))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    if isinstance(text, dict):
        return text
    if not isinstance(text, str) or not text.strip():
        return None
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    blob = t[start:end + 1]
    for attempt in (blob, re.sub(r",\s*}", "}", blob)):
        try:
            v = json.loads(attempt)
            return v if isinstance(v, dict) else None
        except ValueError:
            continue
    return None


def _score(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return 10.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(max(0, min(10, v)))
    if isinstance(v, str):
        m = re.search(r"\d+(\.\d+)?", v)
        if m:
            return float(max(0, min(10, float(m.group(0)))))
    return None


def _ynm(v: Any) -> Optional[str]:
    if isinstance(v, bool):
        return YES if v else NO
    if isinstance(v, (int, float)):
        return YES if v >= 7 else MAYBE if v >= 4 else NO
    if not isinstance(v, str):
        return None
    # the leading verdict decides: "yes: but only on payday" is yes; an echoed template "yes|maybe|no" is no answer
    s = re.split(r"\s*[:;,.(\u2013\u2014]\s*|\s+-\s+", v.strip().lower(), maxsplit=1)[0].strip()
    if "|" in s or "/" in s:
        return None
    if s.startswith(("maybe", "perhaps", "possibly", "not sure", "unsure", "might", "depends", "it depends")):
        return MAYBE
    if s.startswith(("probably not", "unlikely", "never", "no", "nah", "nope")):
        return NO
    if s.startswith(("yes", "yeah", "yep", "definitely", "sure", "probably", "likely", "absolutely")):
        return YES
    return None


def _message_key(v: Any, n_messages: int = 0) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("none", "n/a", "na", "no", "null", "-"):
        return None
    m = re.match(r"^\D{0,12}?(\d{1,2})\b", s)
    if m and (not n_messages or 1 <= int(m.group(1)) <= n_messages):
        return f"#{int(m.group(1))}"
    return s[:60]


def _chances(v: Any) -> Optional[Dict[str, float]]:
    """{"yes": 60, "maybe": 30, "no": 10} -> normalised probabilities (verbalized sampling, arXiv 2510.01171)."""
    if not isinstance(v, dict):
        return None
    vals = {}
    for k in ("yes", "maybe", "no"):
        x = v.get(k)
        if isinstance(x, str):
            m = re.search(r"\d+(\.\d+)?", x)
            x = float(m.group(0)) if m else None
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0:
            vals[k] = float(x)
    if not vals:
        return None
    tot = sum(vals.values())
    if tot <= 0:
        return None
    return {k: round(vals.get(k, 0.0) / tot, 3) for k in ("yes", "maybe", "no")}


def parse_answer(response: Any, n_messages: int = 0) -> Optional[Dict[str, Any]]:
    """Normalise one interview reply into survey fields, or None if nothing usable came back."""
    data = _extract_json(response if not isinstance(response, dict) else json.dumps(response))
    if data is None and isinstance(response, dict):
        data = response
    if not data:
        return None
    obj_type = str(data.get("objection_type") or "").strip().lower()
    if obj_type not in OBJECTION_TYPES:
        obj_type = "other" if obj_type else ("none" if not data.get("main_objection") else "other")
    out = {
        "noticed": bool(data.get("noticed")) if data.get("noticed") is not None else None,
        "interest": _score(data.get("interest")),
        "trust": _score(data.get("trust")),
        "would_click": _ynm(data.get("would_click")),
        "would_convert": _ynm(data.get("would_convert") or data.get("would_sign_up") or data.get("would_buy")),
        "recommend": _score(data.get("recommend")),
        "best_message": _message_key(data.get("best_message"), n_messages),
        "main_objection": str(data.get("main_objection") or "").strip()[:300],
        "objection_type": obj_type,
        "would_change_mind": str(data.get("would_change_mind") or "").strip()[:300],
        "quote": str(data.get("quote") or "").strip()[:300],
        "message_reaction": _score(data.get("message_reaction")),
    }
    ch = data.get("chances") if isinstance(data.get("chances"), dict) else {}
    for key in ("click", "convert"):
        pc = _chances(ch.get(key))
        if pc:
            out[f"p_{key}"] = pc
    feel = _feel_clip(data.get("feel"))
    if feel:
        out["feel"] = feel
    if str(data.get("feeling_text") or "").strip():
        out["feeling_text"] = str(data["feeling_text"]).strip()[:300]
    texts = {scale: str(data.get(field) or "").strip()[:400] for scale, field in TEXT_FIELDS.items()}
    texts = {k: v for k, v in texts.items() if v}
    if texts:
        out["texts"] = texts
    prices = {k: _price(data.get(k)) for k in ("price_too_cheap", "price_cheap", "price_expensive",
                                                "price_too_expensive")}
    if any(v is not None for v in prices.values()):
        out.update(prices)
    if out["interest"] is None and out["would_convert"] is None and out["would_click"] is None and not texts:
        return None
    return out


def ssr_items(responses: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Free-text answers to send to the backend SSR endpoint: [{id: "<response index>:<scale>", scale, text}]."""
    items = []
    for i, r in enumerate(responses):
        for scale, text in ((r.get("answer") or {}).get("texts") or {}).items():
            if scale in TEXT_FIELDS and text:
                items.append({"id": f"{i}:{scale}", "scale": scale, "text": text})
    return items


def attach_ssr(responses: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> int:
    """Store each SSR result under answer["ssr"][scale]; returns how many answers got at least one rating."""
    for res in results or []:
        try:
            i, scale = str(res.get("id")).split(":", 1)
            ans = responses[int(i)].get("answer")
        except (ValueError, IndexError):
            continue
        if ans is None or scale not in TEXT_FIELDS or not isinstance(res.get("pmf"), list):
            continue
        ans.setdefault("ssr", {})[scale] = {k: res.get(k) for k in ("pmf", "mean", "sd", "score10")}
        if res.get("engine"):                     # engine "auto" says which engine rated each answer
            ans["ssr"][scale]["engine"] = res["engine"]
    return sum(1 for r in responses if (r.get("answer") or {}).get("ssr"))


def interview_texts(result: Any) -> Dict[int, str]:
    """Pull {agent_id: reply text} from the batch-interview API payload (any platform)."""
    res = result.get("result", result) if isinstance(result, dict) else {}
    items = res.get("results") if isinstance(res, dict) else None
    out: Dict[int, str] = {}
    if isinstance(items, dict):
        items = list(items.values())
    for it in items or []:
        if not isinstance(it, dict):
            continue
        aid, resp = it.get("agent_id"), it.get("response")
        if aid is None or resp in (None, ""):
            continue
        if isinstance(resp, (dict, list)):
            resp = json.dumps(resp, ensure_ascii=False)
        if int(aid) not in out or (not _extract_json(out[int(aid)]) and _extract_json(resp)):
            out[int(aid)] = str(resp)
    return out


# --------------------------------------------------------------------------
# Who is who
# --------------------------------------------------------------------------

def _profiles(bundle: Dict[str, Any]) -> List[Dict[str, Any]]:
    for key in ("profiles_reddit", "profiles_twitter"):
        v = bundle.get(key)
        if isinstance(v, list) and v:
            return v
    return []


def agent_meta(bundle: Dict[str, Any], *, id_type: type[int] | type[str] = int) -> Dict[Any, Dict[str, Any]]:
    """Index profiles by integer IDs for live runs or by string IDs for saved reports."""
    cfg = bundle.get("config") or {}
    meta: Dict[Any, Dict[str, Any]] = {}
    for row in cfg.get("persona_index") or []:
        if isinstance(row, dict) and row.get("agent_id") is not None:
            meta[id_type(row["agent_id"])] = dict(row)
    for i, p in enumerate(_profiles(bundle)):
        aid = p.get("user_id", i)
        try:
            aid = id_type(aid if aid is not None else i)
        except (TypeError, ValueError):
            aid = i
        m = meta.setdefault(aid, {"agent_id": aid})
        m.setdefault("name", p.get("name") or p.get("username"))
        for k in ("age", "gender", "country"):
            if m.get(k) in (None, "") and p.get(k) not in (None, ""):
                m[k] = p.get(k)
        if "kind" not in m:
            m["kind"] = "graph" if str(p.get("gender") or "").lower() == "other" else "person"
        m.setdefault("segment", p.get("profession") if m["kind"] == "person" else None)
    return meta


def people_ids(meta: Dict[Any, Dict[str, Any]]) -> List[Any]:
    personas = [a for a, m in meta.items() if m.get("kind") == "persona"]
    if personas:
        return sorted(personas)
    return sorted(a for a, m in meta.items() if m.get("kind") in ("person", "persona"))


def age_band(age: Any) -> Optional[str]:
    try:
        a = int(age)
    except (TypeError, ValueError):
        return None
    for lo, hi, label in AGE_BANDS:
        if lo <= a <= hi:
            return label
    return None


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------

def _pct(n: float, d: float) -> Optional[float]:
    return round(100.0 * n / d, 1) if d else None


def _avg(xs: List[Optional[float]]) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def conv_probs(r: Dict[str, Any]) -> Tuple[float, float, float]:
    """(yes, maybe, no) for one person from the stated would_convert. Not from the SSR distribution: its
    top-2 share gives a 50-50 answer about half a yes and ran 3x the stated yes share on a real run."""
    v = r.get("would_convert")
    return float(v == YES), float(v == MAYBE), float(v == NO)


def pool_ssr(rows: List[Dict[str, Any]], scale: str) -> Optional[Dict[str, Any]]:
    """Average the people's SSR distributions: n, pooled 5-point pmf, mean and spread (SD) on 1-5."""
    import math
    pm = [r["ssr"][scale]["pmf"] for r in rows if ((r.get("ssr") or {}).get(scale) or {}).get("pmf")]
    if not pm:
        return None
    avg = [sum(p[k] for p in pm) / len(pm) for k in range(5)]
    mean = sum((k + 1) * x for k, x in enumerate(avg))
    sd = math.sqrt(max(sum(((k + 1) - mean) ** 2 * x for k, x in enumerate(avg)), 0.0))
    out = {"n": len(pm), "pmf": [round(x, 3) for x in avg], "mean": round(mean, 2), "sd": round(sd, 2)}
    if scale == "purchase":
        out.update({"top2": round(100 * (avg[3] + avg[4]), 1), "middle": round(100 * avg[2], 1),
                    "bottom2": round(100 * (avg[0] + avg[1]), 1)})
    return out


SPLIT_SHRINK_PRIOR = 0.55     # simulated effects run large (Hewitt et al. 2024: r = .85 with real effects, but inflated)
# simulated gaps between segments run 2-4x larger than real ones, and the top segment is wrong about half the time
# (Chen, Zhu & Zheng 2026, arXiv 2607.26348); 0.4 undoes a 2.5x inflation, the middle of that range
SEGMENT_SHRINK_PRIOR = 0.4
SEGMENT_CLOSE_CALL = 3.0      # points of "would convert" between the top two segments after shrinking


def segment_shrink(by_segment: List[Dict[str, Any]], overall: Optional[float], factor: float = SEGMENT_SHRINK_PRIOR,
                   basis: str = "") -> Optional[Dict[str, Any]]:
    """Pull each segment's would-convert share toward the overall share (in place: convert_yes_shrunk) and say
    whether the choice of segment is a close call once the inflation is taken out. None with fewer than 2 segments."""
    rows = [r for r in by_segment if r.get("convert_yes") is not None]
    if overall is None or len(rows) < 2:
        return None
    for r in rows:
        r["convert_yes_shrunk"] = round(overall + factor * (r["convert_yes"] - overall), 1)
    top = sorted(rows, key=lambda r: -r["convert_yes"])
    raw_gap = round(top[0]["convert_yes"] - top[1]["convert_yes"], 1)
    shrunk_gap = round(factor * raw_gap, 1)
    thin = [r["key"] for r in top[:2] if r.get("n", 0) < 10]
    close = shrunk_gap < SEGMENT_CLOSE_CALL or bool(thin)
    return {"factor": factor, "leader": top[0]["key"], "runner_up": top[1]["key"], "raw_gap": raw_gap,
            "shrunk_gap": shrunk_gap, "close_call": close, "thin_segments": thin,
            "basis": basis or "prior: simulated segment gaps run 2-4x larger than real ones (Chen, Zhu & Zheng 2026)",
            "note": ((f"{top[0]['key']} and {top[1]['key']} are tied as simulated. " if raw_gap <= 0 else
                      f"{top[0]['key']} leads {top[1]['key']} by {raw_gap} points as simulated, about {shrunk_gap} after "
                      f"shrinking by {factor}. ")
                     + (f"Fewer than 10 people in {' and '.join(thin)}. " if thin else "")
                     + ("Treat the choice of segment as a close call: check it with real people before targeting."
                        if close else "The order is more likely to hold than the size of the gap."))}


def _tv(a: List[float], b: List[float]) -> float:
    return 0.5 * sum(abs(x - y) for x, y in zip(a, b))


def _pmf_mean(p: List[float]) -> float:
    return sum((k + 1) * x for k, x in enumerate(p))


def distribution_check(rows: List[Dict[str, Any]], estimate: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Per segment and scale: the pooled per-person SSR distribution, the segment-level described one (when the
    survey asked for it), their blend and distance, and whether the answers are distinguishable from uniform."""
    by_seg: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_seg[r["segment"]].append(r)
    described = (estimate or {}).get("by_segment") or {}
    out = []
    for seg, rs in sorted(by_seg.items()):
        for sc in SSR_SCALES:
            pooled = pool_ssr(rs, sc)
            desc = ((described.get(seg) or {}).get(sc) or {}).get("pmf")
            if not pooled and not desc:
                continue
            row: Dict[str, Any] = {"segment": seg, "scale": sc, "n": len(rs)}
            if pooled:
                row.update({"ssr_mean": pooled["mean"], "ssr_sd": pooled["sd"],
                            "uniform_gap": round(_tv(pooled["pmf"], [0.2] * 5), 3)})
                row["no_better_than_uniform"] = row["uniform_gap"] < 0.1 and len(rs) >= 5
            if desc:
                row["described_mean"] = round(_pmf_mean(desc), 2)
            if pooled and desc:
                blended = [(a + b) / 2 for a, b in zip(pooled["pmf"], desc)]
                row.update({"blended_pmf": [round(x, 3) for x in blended], "blended_mean": round(_pmf_mean(blended), 2),
                            "method_gap": round(_tv(pooled["pmf"], desc), 3),
                            "mean_margin": round(abs(pooled["mean"] - _pmf_mean(desc)) / 2, 2)})
            out.append(row)
    if not out:
        return None
    return {"rows": out, "methods": 2 if described else 1,
            "uniform_segments": sorted({r["segment"] for r in out if r.get("no_better_than_uniform")}),
            "note": ("SSR pools each person's own words; the described estimate asks for the segment's spread directly. "
                     "Their average is the blended estimate and half their mean difference an extra margin. Both are "
                     "simulated. A segment whose answers are no better than uniform carries no signal on that scale.")}


def _sd(xs: List[float]) -> float:
    import math
    if not xs:
        return 0.0
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def _intent_mean(stats: Dict[str, Any]) -> float:
    """SSR purchase mean of a group (0 without SSR): the tie-breaker when stated yes shares are equal."""
    return ((stats.get("ssr") or {}).get("purchase") or {}).get("mean") or 0.0


def _group_stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)
    probs = [conv_probs(r) for r in rows]
    click = Counter(r.get("would_click") for r in rows)
    ssr = {k: v for k, v in ((s, pool_ssr(rows, s)) for s in SSR_SCALES) if v}
    rec = [r.get("recommend") for r in rows if r.get("recommend") is not None]
    promoters = sum(1 for x in rec if x >= 9)
    detractors = sum(1 for x in rec if x <= 6)
    objections = Counter(r.get("objection_type") for r in rows if r.get("objection_type") not in (None, "none"))
    # best message: among people at least open to it (yes counts double), the message they saw or picked
    msgs = Counter()
    for r in rows:
        if r.get("message_key"):
            yes, maybe, _ = conv_probs(r)
            if yes or maybe:
                msgs[r["message_key"]] += 2 * yes + maybe
    pconv = [r["p_convert"]["yes"] for r in rows if isinstance(r.get("p_convert"), dict)]
    pclick = [r["p_click"]["yes"] for r in rows if isinstance(r.get("p_click"), dict)]
    weights = [float(r.get("weight") or 1.0) for r in rows]
    weighted = None
    if any(abs(w - 1.0) > 1e-6 for w in weights) and sum(weights) > 0:
        weighted = round(100.0 * sum(w * conv_probs(r)[0] for w, r in zip(weights, rows)) / sum(weights), 1)
    return {
        "n": n,
        "interest": _avg([r.get("interest") for r in rows]),
        "trust": _avg([r.get("trust") for r in rows]),
        # distribution-first: the mean stated chance of a yes, and how spread the chances are inside the group
        "expected_convert_yes": round(100.0 * sum(pconv) / len(pconv), 1) if pconv else None,
        "expected_click_yes": round(100.0 * sum(pclick) / len(pclick), 1) if pclick else None,
        "convert_spread": round(_sd(pconv), 3) if len(pconv) >= 3 else None,
        "weighted_convert_yes": weighted,
        "click_yes": _pct(click[YES], n), "click_maybe": _pct(click[MAYBE], n),
        "convert_yes": _pct(sum(p[0] for p in probs), n), "convert_maybe": _pct(sum(p[1] for p in probs), n),
        "convert_no": _pct(sum(p[2] for p in probs), n),
        "stated_convert_yes": _pct(sum(1 for r in rows if r.get("would_convert") == YES), n),
        # NPS needs a 0-10 answer; with free-text ratings, word of mouth is the SSR recommend mean instead
        "nps": None if "recommend" in ssr else (round(100.0 * (promoters - detractors) / len(rec)) if rec else None),
        "ssr": ssr,
        "top_objection": objections.most_common(1)[0][0] if objections else None,
        "top_message": msgs.most_common(1)[0][0] if msgs else None,
    }


def _wilson_pct(pct: Optional[float], n: int, z: float = 1.96) -> Tuple[Optional[float], Optional[float]]:
    """95% Wilson range for a share given in percent over n answers."""
    if pct is None or not n:
        return None, None
    p = pct / 100.0
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5 / d
    return round(100 * max(0.0, c - h), 1), round(100 * min(1.0, c + h), 1)


def provider_agreement(groups: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Where the providers' people agree: would-convert ranges that overlap, the same top objection, the same best
    message. Each provider wrote and answered for its own people, so a difference mixes the model and its people."""
    rows = []
    for g in groups:
        lo, hi = _wilson_pct(g.get("convert_yes"), int(g.get("n") or 0))
        rows.append({"provider": g["key"], "n": g.get("n"), "convert_yes": g.get("convert_yes"), "lo": lo, "hi": hi,
                     "top_objection": g.get("top_objection"), "top_message": g.get("top_message"),
                     "intent": ((g.get("ssr") or {}).get("purchase") or {}).get("mean")})
    pairs = [(a, b) for i, a in enumerate(rows) for b in rows[i + 1:] if None not in (a["lo"], b["lo"])]
    overlap = all(not (a["hi"] < b["lo"] or b["hi"] < a["lo"]) for a, b in pairs) if pairs else None

    def same(key):
        vals = [r[key] for r in rows if r.get(key)]
        return (len(set(vals)) == 1) if len(vals) == len(rows) and vals else None
    checks = {"ranges_overlap": overlap, "top_objection": same("top_objection"), "best_message": same("top_message")}
    known = [v for v in checks.values() if v is not None]
    rates = [r["convert_yes"] for r in rows if r["convert_yes"] is not None]
    return {"providers": rows, "checks": checks, "agree": sum(1 for v in known if v), "of": len(known),
            "gap": round(max(rates) - min(rates), 1) if len(rates) > 1 else None}


def analyze(bundle: Dict[str, Any]) -> Dict[str, Any]:
    meta = agent_meta(bundle, id_type=str)
    people = people_ids(meta)
    actions = bundle.get("actions") if isinstance(bundle.get("actions"), list) else []
    acted = Counter()
    for a in actions:
        action_type = str(a.get("action_type") or "").upper()
        if a.get("agent_id") is not None and action_type not in ("DO_NOTHING", "REFRESH", "INTERVIEW"):
            acted[str(a["agent_id"])] += 1
    survey = bundle.get("survey") or {}
    messages = survey.get("messages") or []
    rows = []
    for r in survey.get("responses") or []:
        ans = r.get("answer")
        if not ans or r.get("agent_id") is None:
            continue
        aid = str(r["agent_id"])
        m = meta.get(aid, {})
        # surveys before #923 recorded no wording: the free-text wording and verdict order followed the agent id
        wording = r.get("wording")
        if not isinstance(wording, dict):
            try:
                wording = {k: v for k, v in wording_for(int(aid)).items() if k != "convert"}
            except ValueError:
                wording = {}  # Imported string IDs do not encode a wording assignment.
        rows.append({**ans, "agent_id": aid, "name": m.get("name") or r.get("name"), "wording": wording,
                     "assigned": r.get("assigned_message"),
                     "segment": m.get("segment") or "Unassigned", "country": m.get("country") or "Unknown",
                     "communities": m.get("communities") or [], "age_band": age_band(m.get("age")),
                     "gender": m.get("gender"), "acted": acted.get(aid, 0), "weight": m.get("weight", 1.0),
                     "provider": ui.persona_provider(m)})

    split_mode = survey.get("mode") == "split"
    for r in rows:
        if split_mode and r.get("assigned") is not None:
            r["message_key"] = f"#{int(r['assigned']) + 1}"
        elif r.get("best_message"):
            r["message_key"] = r["best_message"]
    out: Dict[str, Any] = {
        "has_survey": bool(rows), "people": len(people),
        "engaged": sum(1 for a in people if acted.get(a)),
        "surveyed": len(survey.get("responses") or []), "answered": len(rows),
        "offer": survey.get("offer"), "goal": survey.get("goal"), "messages": messages,
        "currency": survey.get("currency"),
        "settle": survey.get("settle") if isinstance(survey.get("settle"), dict) else None,
    }
    # engagement by segment even without a survey
    seg_people: Dict[str, List[str]] = defaultdict(list)
    for a in people:
        seg_people[meta[a].get("segment") or "Unassigned"].append(a)
    out["engagement_by_segment"] = sorted(
        [{"key": s, "n": len(ids), "engaged": _pct(sum(1 for a in ids if acted.get(a)), len(ids)),
          "actions_per_person": round(sum(acted.get(a, 0) for a in ids) / len(ids), 1)}
         for s, ids in seg_people.items()], key=lambda r: -(r["actions_per_person"] or 0))
    if not rows:
        return out

    out["overall"] = _group_stats(rows)
    base = len(rows)
    out["funnel"] = [
        ("Simulated people", out["people"]),
        ("Answered the survey", base),
        ("Would click", sum(1 for r in rows if r.get("would_click") == YES)),
        (f"Would click and {_goal_verb(out['goal'])}",
         round(sum(conv_probs(r)[0] for r in rows if r.get("would_click") == YES))),
    ]
    out["ssr"] = (survey.get("ssr") or {}) if any(r.get("ssr") for r in rows) else None
    out["retest"] = survey.get("retest")
    oc = survey.get("objection_check")
    out["objection_check"] = oc if isinstance(oc, dict) and (oc.get("agreement") or {}).get("n") else None
    # mode-collapse check (arXiv 2607.18310): inside a segment, stated chances should not all be the same number
    segs_p: Dict[str, List[float]] = defaultdict(list)
    for r in rows:
        if isinstance(r.get("p_convert"), dict):
            segs_p[r["segment"]].append(r["p_convert"]["yes"])
    disp = [{"segment": k, "n": len(v), "sd": round(_sd(v), 3), "collapsed": len(v) >= 5 and _sd(v) < 0.08}
            for k, v in segs_p.items()]
    out["dispersion"] = {"by_segment": disp, "collapsed_segments": [d["segment"] for d in disp if d["collapsed"]],
                         "method": "verbalized chances"} if disp else None

    def breakdown(keyfn) -> List[Dict[str, Any]]:
        groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in rows:
            for k in keyfn(r):
                if k:
                    groups[k].append(r)
        res = [{"key": k, **_group_stats(v)} for k, v in groups.items()]
        return sorted(res, key=lambda x: (-(x["convert_yes"] or 0), -_intent_mean(x), -(x["interest"] or 0), -x["n"]))

    out["by_segment"] = breakdown(lambda r: [r["segment"]])
    seg_cfg = survey.get("shrink") or {}
    out["segment_shrink"] = segment_shrink(out["by_segment"], (out.get("overall") or {}).get("convert_yes"),
                                           float(seg_cfg.get("segment_factor") or SEGMENT_SHRINK_PRIOR),
                                           seg_cfg.get("segment_basis") or "")
    out["by_country"] = breakdown(lambda r: [r["country"]])
    out["by_community"] = breakdown(lambda r: r["communities"] or ["No community"])
    out["by_age"] = sorted(breakdown(lambda r: [r["age_band"]]),
                           key=lambda x: [b[2] for b in AGE_BANDS].index(x["key"]) if x["key"] in
                           [b[2] for b in AGE_BANDS] else 99)
    out["by_gender"] = breakdown(lambda r: [str(r["gender"]).title()] if r.get("gender") else [])
    # several providers in one market: each provider's people, side by side
    providers = {r["provider"] for r in rows if r.get("provider")}
    out["by_provider"] = breakdown(lambda r: [r["provider"]] if r.get("provider") else []) if len(providers) > 1 else []
    out["provider_agreement"] = provider_agreement(out["by_provider"]) if out["by_provider"] else None

    obj = Counter(r["objection_type"] for r in rows if r.get("objection_type") not in (None, "none"))
    out["objections"] = [{"type": t, "label": OBJECTION_LABELS.get(t, t), "count": c, "share": _pct(c, base),
                          "examples": [{"name": r["name"], "segment": r["segment"], "text": r["main_objection"],
                                        "fix": r.get("would_change_mind")}
                                       for r in rows if r.get("objection_type") == t and r.get("main_objection")][:3]}
                         for t, c in obj.most_common()]
    by_obj_seg: Dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        if r.get("objection_type") not in (None, "none"):
            by_obj_seg[r["segment"]][r["objection_type"]] += 1
    out["objections_by_segment"] = {s: dict(c) for s, c in by_obj_seg.items()}

    split = survey.get("mode") == "split" and any(r.get("assigned") is not None for r in rows)
    out["split_test"] = split
    msg_rows: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        key = f"#{int(r['assigned']) + 1}" if split and r.get("assigned") is not None else r.get("best_message")
        if key:
            r["message_key"] = key
            msg_rows[key].append(r)
    if split:
        # each person saw exactly one message: compare conversion between equal-sized random groups
        out["messages_ranked"] = sorted(
            [{"key": k, "label": _message_label(k, messages), "votes": len(v), "share": _pct(len(v), base),
              **{f: s for f, s in _group_stats(v).items() if f in ("convert_yes", "convert_maybe", "convert_no",
                                                                   "click_yes", "interest", "trust", "ssr")},
              "reaction": _avg([r.get("message_reaction") for r in v]),
              "segments": [s for s, _ in Counter(r["segment"] for r in v if r.get("would_convert") == YES).most_common(3)]}
             for k, v in msg_rows.items()],
            key=lambda x: (-(x["convert_yes"] or 0), -_intent_mean(x), -(x["reaction"] or 0), -(x["interest"] or 0)))
    else:
        out["messages_ranked"] = sorted(
            [{"key": k, "label": _message_label(k, messages), "votes": len(v), "share": _pct(len(v), base),
              "convert_yes": _pct(sum(1 for r in v if r.get("would_convert") == YES), len(v)),
              "segments": [s for s, _ in Counter(r["segment"] for r in v).most_common(3)]}
             for k, v in msg_rows.items()], key=lambda x: (-x["votes"], -(x["convert_yes"] or 0)))
    for m in out["messages_ranked"]:
        if not split:
            v = msg_rows[m["key"]]
            m["convert_yes"] = _pct(sum(conv_probs(r)[0] for r in v), len(v))
    if split and len(out["messages_ranked"]) > 1:
        # simulated differences between messages run large: shrink each arm toward the arms' average
        k = float((survey.get("shrink") or {}).get("factor") or SPLIT_SHRINK_PRIOR)
        vals = [m["convert_yes"] for m in out["messages_ranked"] if m.get("convert_yes") is not None]
        base_cv = sum(vals) / len(vals) if vals else None
        for m in out["messages_ranked"]:
            if base_cv is not None and m.get("convert_yes") is not None:
                m["convert_yes_shrunk"] = round(base_cv + k * (m["convert_yes"] - base_cv), 1)
        out["split_shrink"] = {"factor": k, "basis": (survey.get("shrink") or {}).get("basis") or
                               "prior: simulated effects run larger than real ones (Hewitt et al. 2024)"}

    # segment x message grid: which message for which audience
    grid: Dict[str, Dict[str, List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r.get("message_key"):
            grid[r["segment"]][r["message_key"]].append(r)
    out["message_grid"] = {
        "messages": [m["key"] for m in out["messages_ranked"]],
        "rows": [{"segment": seg_, "cells": {k: {"n": len(v), "convert_yes": _pct(sum(conv_probs(r)[0] for r in v), len(v)),
                                              "convert_maybe": _pct(sum(conv_probs(r)[1] for r in v), len(v))}
                                              for k, v in cells.items()}}
                 for seg_, cells in sorted(grid.items())],
    } if grid else None

    out["distribution_check"] = distribution_check(rows, survey.get("estimate"))
    out["answer_flags"] = flattery.answer_flags(rows, survey.get("benchmark"),
                                                survey.get("flags") if isinstance(survey.get("flags"), dict) else None)
    out["pricing"] = pricing(rows)
    out["playbook"] = playbook(out, rows)

    def quotes(pred, limit=6):
        return [{"name": r["name"], "segment": r["segment"], "country": r["country"],
                 "text": r.get("quote") or r.get("main_objection"), "convert": r.get("would_convert")}
                for r in sorted(rows, key=lambda r: -(r.get("interest") or 0)) if pred(r) and
                (r.get("quote") or r.get("main_objection"))][:limit]
    out["quotes_yes"] = quotes(lambda r: r.get("would_convert") == YES)
    out["quotes_no"] = quotes(lambda r: r.get("would_convert") == NO)
    out["change_mind"] = [{"name": r["name"], "segment": r["segment"], "text": r["would_change_mind"]}
                          for r in rows if r.get("would_convert") != YES and r.get("would_change_mind")][:8]
    out["verdicts"] = verdicts(out)
    return out


def _median(xs: List[float]) -> Optional[float]:
    xs = sorted(xs)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def _crossing(prices: List[float], falling, rising) -> Optional[float]:
    """First price where the rising curve meets or passes the falling one."""
    for p in prices:
        if rising(p) >= falling(p):
            return p
    return None


def pricing(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Van Westendorp price sensitivity from the four price answers (needs 4+ complete answers)."""
    keys = ("price_too_cheap", "price_cheap", "price_expensive", "price_too_expensive")
    full = [r for r in rows if all(isinstance(r.get(k), (int, float)) for k in keys)]
    if len(full) < 4:
        return None
    tc, ch, ex, te = ([r[k] for r in full] for k in keys)
    n = len(full)
    grid = sorted(set(tc + ch + ex + te))
    too_cheap = lambda p: sum(1 for v in tc if v >= p) / n          # noqa: E731 falls as price rises
    not_cheap = lambda p: sum(1 for v in ch if v <= p) / n          # noqa: E731 rises
    not_expensive = lambda p: sum(1 for v in ex if v >= p) / n      # noqa: E731 falls
    too_exp = lambda p: sum(1 for v in te if v <= p) / n            # noqa: E731 rises
    low = _crossing(grid, too_cheap, not_cheap)
    high = _crossing(grid, not_expensive, too_exp)
    optimal = _crossing(grid, too_cheap, too_exp)
    by_seg: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in full:
        by_seg[r["segment"]].append(r)
    step = max(1, len(grid) // 40)
    pts = grid[::step] + ([grid[-1]] if grid[-1] not in grid[::step] else [])
    return {
        "answers": n,
        "acceptable_low": low, "acceptable_high": high, "optimal": optimal,
        "curves": {"prices": pts,
                   "too_cheap": [round(100 * too_cheap(p), 1) for p in pts],
                   "cheap": [round(100 * (1 - not_cheap(p)), 1) for p in pts],
                   "expensive": [round(100 * (1 - not_expensive(p)), 1) for p in pts],
                   "too_expensive": [round(100 * too_exp(p), 1) for p in pts]},
        "median": {k: _median([r[k] for r in full]) for k in keys},
        "by_segment": [{"key": s, "n": len(v), "cheap": _median([r["price_cheap"] for r in v]),
                        "expensive": _median([r["price_expensive"] for r in v]),
                        "too_expensive": _median([r["price_too_expensive"] for r in v])}
                       for s, v in sorted(by_seg.items())],
    }


def playbook(a: Dict[str, Any], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per segment: who to target first, what to lead with, what to pre-empt and how."""
    grid = {r["segment"]: r["cells"] for r in ((a.get("message_grid") or {}).get("rows") or [])}
    comm = defaultdict(Counter)
    for r in rows:
        for c in r.get("communities") or []:
            comm[r["segment"]][c] += 1
    plays = []
    for s in a.get("by_segment") or []:
        seg_rows = [r for r in rows if r["segment"] == s["key"]]
        cells = grid.get(s["key"]) or {}
        lead = None
        if cells:
            lead = max(cells.items(), key=lambda kv: ((kv[1]["convert_yes"] or 0), (kv[1].get("convert_maybe") or 0), kv[1]["n"]))[0]
        fixes = Counter(r["would_change_mind"].strip().rstrip(".") for r in seg_rows
                        if r.get("would_convert") != YES and r.get("would_change_mind"))
        hooks = [r.get("quote") for r in seg_rows if r.get("would_convert") == YES and r.get("quote")]
        pi = (s.get("ssr") or {}).get("purchase")
        if pi:      # free-text intent: rank on the 1-5 mean (top-2-box shares run high for undecided people)
            score = 25 * (pi["mean"] - 1)
            priority = "high" if pi["mean"] >= SSR_GO_MEAN else "medium" if pi["mean"] >= SSR_ITERATE_MEAN else "low"
        else:
            score = (s["convert_yes"] or 0) + 0.3 * (s["convert_maybe"] or 0)      # a maybe is partial interest
            priority = "high" if score >= 30 else "medium" if score >= 12 else "low"
        plays.append({
            "segment": s["key"], "n": s["n"], "convert_yes": s["convert_yes"], "convert_maybe": s["convert_maybe"],
            "interest": s["interest"], "score": round(score, 1), "intent": pi,
            "priority": priority,
            "lead_with": _message_label(lead, a.get("messages") or []) if lead else None,
            "preempt": OBJECTION_LABELS.get(s.get("top_objection")) if s.get("top_objection") else None,
            "answer_with": fixes.most_common(1)[0][0] if fixes else None,
            "seed_in": comm[s["key"]].most_common(1)[0][0] if comm.get(s["key"]) else None,
            "proof_quote": hooks[0] if hooks else None,
        })
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(plays, key=lambda p: (order[p["priority"]], -p["score"]))


def _goal_verb(goal: Optional[str]) -> str:
    if not goal:
        return "convert"
    g = goal.strip().rstrip(".")
    return g[:1].lower() + g[1:] if len(g) <= 40 else "convert"


def _message_label(key: str, messages: List[str]) -> str:
    m = re.match(r"#(\d+)$", key or "")
    if m and messages and 1 <= int(m.group(1)) <= len(messages):
        return f"{key} {messages[int(m.group(1)) - 1]}"
    return key


def verdicts(a: Dict[str, Any]) -> List[str]:
    """Plain-language headline findings."""
    out = []
    o = a.get("overall") or {}
    pi = (o.get("ssr") or {}).get("purchase") if o else None
    if pi:
        out.append(f"Purchase intent from free-text answers: {pi['mean']:.1f}/5 (spread ±{pi['sd']:.1f}). "
                   f"{_fmt_pct(o.get('convert_yes'))} say they would {_goal_verb(a.get('goal'))}, "
                   f"{_fmt_pct(o.get('convert_maybe'))} maybe.")
    elif o:
        out.append(f"{_fmt_pct(o.get('convert_yes'))} of the people surveyed say they would "
                   f"{_goal_verb(a.get('goal'))}, and {_fmt_pct(o.get('convert_maybe'))} more are on the fence.")
    segs = [s for s in a.get("by_segment") or [] if s["n"] >= 2]
    no_yes = all(not (s.get("convert_yes") or 0) for s in segs)
    if len(segs) >= 2 and no_yes:
        ranked = sorted(segs, key=lambda s: (-(s.get("convert_maybe") or 0), -(s.get("interest") or 0)))
        best, worst = ranked[0], ranked[-1]
        out.append(f"Nobody committed yet. Most open audience: {best['key']} ({_fmt_pct(best['convert_maybe'])} maybe, "
                   f"interest {best['interest']}/10). Least open: {worst['key']} ({_fmt_pct(worst['convert_maybe'])} maybe).")
    elif len(segs) >= 2:
        best, worst = segs[0], segs[-1]
        out.append(f"Best audience: {best['key']} ({_fmt_pct(best['convert_yes'])} said they would {_goal_verb(a.get('goal'))}"
                   + (f", intent {_intent_mean(best):.1f}/5" if _intent_mean(best) else f", interest {best['interest']}/10")
                   + f"). Weakest: {worst['key']} ({_fmt_pct(worst['convert_yes'])}).")
    objs = a.get("objections") or []
    if objs:
        top = objs[0]
        out.append(f"Biggest blocker: {top['label'].lower()}, raised by {_fmt_pct(top['share'])} of people.")
    msgs = a.get("messages_ranked") or []
    if msgs and a.get("split_test") and not any(x.get("convert_yes") for x in msgs):
        m = max(msgs, key=lambda x: ((x.get("reaction") or 0), (x.get("convert_maybe") or 0)))
        out.append(f"No message produced a firm yes. Best reaction: {trunc_text(m['label'], 90)} "
                   f"({m.get('reaction')}/10, {_fmt_pct(m.get('convert_maybe'))} maybe). Treat the split test as inconclusive.")
    elif msgs and a.get("split_test"):
        m = msgs[0]
        tail = ""
        if len(msgs) > 1:
            tail = f" vs {_fmt_pct(msgs[-1]['convert_yes'])} for the weakest ({msgs[-1]['key']})"
        out.append(f"Split test winner: {trunc_text(m['label'], 90)}, {_fmt_pct(m['convert_yes'])} of the people "
                   f"who saw it said they would {_goal_verb(a.get('goal'))}"
                   + (f" (intent {_intent_mean(m):.1f}/5)" if _intent_mean(m) else "") + f"{tail}.")
    elif msgs:
        m = msgs[0]
        out.append(f"Most persuasive message: {trunc_text(m['label'], 90)} "
                   f"(picked by {_fmt_pct(m['share'])}; {_fmt_pct(m['convert_yes'])} of them would convert).")
    pr = a.get("pricing")
    if pr and pr.get("acceptable_low") is not None and pr.get("acceptable_high") is not None:
        out.append(f"Acceptable price range: {pr['acceptable_low']:g} to {pr['acceptable_high']:g}"
                   + (f", sweet spot around {pr['optimal']:g}." if pr.get("optimal") is not None else "."))
    rec = (o.get("ssr") or {}).get("recommend")
    if rec:
        out.append(f"Would recommend it: {rec['mean']:.1f}/5 on average (spread ±{rec['sd']:.1f}).")
    elif o.get("nps") is not None:
        out.append(f"Word of mouth score (NPS-style): {o['nps']:+d}.")
    return out


def _fmt_pct(v: Optional[float]) -> str:
    return "–" if v is None else f"{v:.0f}%"


# --------------------------------------------------------------------------
# HTML: MarketMirror theme (warm canvas, white cards, black pills, one accent)
# Charts are Apache ECharts containers rendered by MARKETING_JS; every chart
# has a table view next to it, so the numbers survive without the library.
# --------------------------------------------------------------------------

MARKETING_CSS = """
body{background:var(--bg);-webkit-font-smoothing:antialiased}
::selection{background:var(--mm-accent);color:var(--mm-accent-ink)}
.wrap{max-width:1240px}
header.top{display:flex;flex-wrap:wrap;gap:20px 40px;align-items:flex-end;justify-content:space-between;margin-top:8px}
header.top h1{font-size:clamp(2.1rem,4.4vw,3.5rem);line-height:.95;font-weight:500;letter-spacing:-.045em;
text-transform:uppercase;margin:6px 0 10px;max-width:16ch}
header.top .req{color:var(--text-2);max-width:70ch}
nav.toc{gap:8px;padding:10px 0}
nav.toc a{border-radius:999px;background:var(--surface);border:1px solid var(--border);padding:7px 15px;color:var(--text);
text-decoration:none;font-weight:500;font-size:.88rem;white-space:nowrap}
nav.toc a:hover{border-color:var(--text)}
section{scroll-margin-top:64px;background:transparent;border:0;padding:0;margin:0 0 36px;border-radius:0}
#report,#posts,#agents,#timeline,#graph,#overview{background:var(--surface);border-radius:24px;padding:22px 24px}
#report .card,#posts .card,#agents .card,#timeline .card,#graph .card,#overview .card,#overview .tile{background:var(--surface-2)}
section h2{font-size:1.35rem;font-weight:500;letter-spacing:-.02em}
.card,.tile{background:var(--surface);border:0;border-radius:24px;padding:20px 22px;box-shadow:none}
.card h3{font-size:1.02rem;font-weight:500;letter-spacing:-.01em;margin:0 0 10px}
@media (prefers-reduced-motion:no-preference){.card,.kpi,.play{transition:transform .18s cubic-bezier(.22,1,.36,1),box-shadow .18s}
.card:hover,.kpi:hover,.play:hover{transform:translateY(-2px);box-shadow:0 10px 26px rgba(17,17,17,.07)}}
.grid2{gap:14px}
.mm-top{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:14px}
@media (max-width:860px){.mm-top{grid-template-columns:1fr}}
.panel{background:var(--mm-panel);color:var(--mm-panel-ink);border-radius:24px;padding:22px 24px}
.panel .eyebrow{color:var(--mm-panel-muted);font-size:.8rem;text-transform:uppercase;letter-spacing:.08em}
.panel .headline{font-size:1.45rem;line-height:1.25;letter-spacing:-.02em;font-weight:500;margin:8px 0 14px}
.verdicts{list-style:none;padding:0;margin:0;display:grid;gap:10px}
.verdicts li{display:flex;gap:10px;align-items:flex-start;color:var(--mm-panel-ink);font-size:.95rem}
.verdicts li::before{content:"";flex:0 0 8px;height:8px;margin-top:7px;border-radius:50%;background:var(--mm-accent)}
.ec{width:100%;min-height:120px}
.ec-fallback{color:var(--muted);font-size:.85rem}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:.8rem;color:var(--muted);margin:2px 0 8px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.i-yes{background:var(--mm-yes)}.i-maybe{background:var(--mm-maybe)}.i-no{background:var(--mm-no)}
.seg-tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}
.seg-tabs button{font:inherit;font-size:.86rem;font-weight:500;border:1px solid var(--border);background:var(--surface);
color:var(--text);border-radius:999px;padding:6px 14px;cursor:pointer}
.seg-tabs button[aria-pressed="true"]{background:var(--text);border-color:var(--text);color:var(--surface)}
.seg-panel[hidden]{display:none}
details.tv{margin-top:8px}details.tv summary{cursor:pointer;color:var(--muted);font-size:.82rem}
.tbl table{font-size:.86rem}
.quotes{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}
.quote{background:var(--surface-2);border-radius:18px;padding:12px 14px}
.quote p{margin:0 0 6px}.quote .who{color:var(--muted);font-size:.8rem}
td.best{font-weight:600}
.plays{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:12px}
.play{background:var(--surface);border-radius:24px;padding:18px 20px}
.play.p-high{background:var(--mm-panel);color:var(--mm-panel-ink)}
.play.p-high dt,.play.p-high .muted{color:var(--mm-panel-muted)}
.play-h{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.play-h strong{font-size:1.05rem;font-weight:500}
.play dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:6px 12px;font-size:.9rem}
.play dt{color:var(--muted)}.play dd{margin:0}
h2.divider{margin-top:48px;padding-top:18px;border-top:1px solid var(--border);color:var(--muted);font-size:.85rem;
text-transform:uppercase;letter-spacing:.08em;font-weight:500}
"""

MARKETING_JS = r"""
(function(){
function th(){return window.MM.theme();}
function base(t){return {textStyle:{fontFamily:t.font,color:t.muted,fontSize:11},animationDuration:450,
 tooltip:{confine:true,backgroundColor:t.card,borderColor:t.line,borderWidth:1,padding:[8,12],textStyle:{color:t.ink,fontSize:12},
  extraCssText:'border-radius:12px;box-shadow:0 10px 26px rgba(0,0,0,.10)'}};}
function catAxis(t,data,extra){return Object.assign({type:'category',data:data,axisTick:{show:false},axisLine:{show:false},
 axisLabel:{color:t.ink2,fontSize:12,width:150,overflow:'truncate'}},extra||{});}
function valAxis(t,extra){return Object.assign({type:'value',axisLine:{show:false},axisTick:{show:false},
 splitLine:{lineStyle:{color:t.grid}},axisLabel:{color:t.muted}},extra||{});}
var B={
 funnel:function(s,t){var top=s.values[0]||1;return Object.assign(base(t),{grid:{left:8,right:110,top:6,bottom:6,containLabel:true},
  tooltip:Object.assign(base(t).tooltip,{trigger:'item',formatter:function(p){var i=p.dataIndex,prev=i?s.values[i-1]:null;
   return p.name+'<br><b>'+p.value+'</b> people'+(prev?' · '+Math.round(100*p.value/(prev||1))+'% of previous step':'');}}),
  xAxis:valAxis(t,{show:false,max:top}),yAxis:catAxis(t,s.stages,{inverse:true}),
  series:[{type:'bar',barMaxWidth:30,data:s.values.map(function(v,i){var last=i===s.values.length-1;
   return {value:v,itemStyle:{color:last?t.accent:t.bar,borderRadius:[0,8,8,0]}};}),
   label:{show:true,position:'right',color:t.ink,fontSize:12,formatter:function(p){return p.value+'  ('+Math.round(100*p.value/top)+'%)';}}}]});},
 intent:function(s,t){var mk=function(name,key,col,lbl){return {name:name,type:'bar',stack:'i',barMaxWidth:20,data:s[key],
   itemStyle:{color:col,borderColor:t.card,borderWidth:2,borderRadius:3},
   label:{show:lbl,position:'inside',color:'#fff',fontSize:11,formatter:function(p){return p.value>=12?Math.round(p.value)+'%':'';}}};};
  return Object.assign(base(t),{grid:{left:8,right:16,top:36,bottom:4,containLabel:true},
  legend:{top:0,left:0,icon:'roundRect',itemWidth:10,itemHeight:10,textStyle:{color:t.ink2}},
  tooltip:Object.assign(base(t).tooltip,{trigger:'axis',axisPointer:{type:'shadow',shadowStyle:{color:'rgba(127,127,127,.08)'}},
   valueFormatter:function(v){return Math.round(v)+'%';}}),
  xAxis:valAxis(t,{max:100,axisLabel:{color:t.muted,formatter:'{value}%'}}),yAxis:catAxis(t,s.cats,{inverse:true}),
  series:[mk('Would convert','yes',t.yes,true),mk('Maybe','maybe',t.maybe,false),mk('No','no',t.no,true)]});},
 bars:function(s,t){return Object.assign(base(t),{grid:{left:8,right:64,top:6,bottom:6,containLabel:true},
  tooltip:Object.assign(base(t).tooltip,{trigger:'item',formatter:function(p){return p.name+'<br><b>'+p.value+(s.unit||'')+'</b>'+(s.notes&&s.notes[p.dataIndex]?'<br>'+s.notes[p.dataIndex]:'');}}),
  xAxis:valAxis(t,{show:false,max:s.max||null}),yAxis:catAxis(t,s.cats,{inverse:true}),
  series:[{type:'bar',barMaxWidth:22,data:s.values.map(function(v,i){return {value:v,itemStyle:{color:i===s.highlight?t.accent:t.bar,borderRadius:[0,6,6,0]}};}),
   label:{show:true,position:'right',color:t.ink,fontSize:12,formatter:function(p){return p.value+(s.unit||'');}}}]});},
 heat:function(s,t){return Object.assign(base(t),{grid:{left:8,right:8,top:8,bottom:30,containLabel:true},
  tooltip:Object.assign(base(t).tooltip,{trigger:'item',formatter:function(p){var d=p.value;return s.y[d[1]]+' × '+s.x[d[0]]+'<br><b>'+d[2]+'%</b> would convert (n='+d[3]+')';}}),
  xAxis:catAxis(t,s.x,{position:'bottom',axisLabel:{color:t.ink2,fontSize:12}}),yAxis:catAxis(t,s.y,{inverse:true}),
  visualMap:{show:false,min:0,max:100,dimension:2,inRange:{color:t.seq}},
  series:[{type:'heatmap',data:s.cells.map(function(c){var light=t.dark?c[2]>=50:c[2]<50;
    return {value:c,label:{color:light?'#111111':'#ffffff'}};}),itemStyle:{borderColor:t.card,borderWidth:3,borderRadius:8},
   label:{show:true,fontSize:12,formatter:function(p){return p.value[2]+'%';}},
   emphasis:{itemStyle:{borderColor:t.ink,borderWidth:2}}}]});},
 scatter:function(s,t){var mx=Math.max.apply(null,s.points.map(function(p){return Math.max(p[0],p[1]);}).concat([1]))*1.15;
  return Object.assign(base(t),{grid:{left:8,right:24,top:16,bottom:8,containLabel:true},
  tooltip:Object.assign(base(t).tooltip,{trigger:'item',formatter:function(p){return p.data[2]+'<br>real '+p.data[0]+'% · simulated '+p.data[1]+'%';}}),
  xAxis:valAxis(t,{name:'Real CTR %',nameLocation:'middle',nameGap:26,max:mx,splitLine:{show:false},axisLine:{show:true,lineStyle:{color:t.axis}}}),
  yAxis:valAxis(t,{name:'Simulated CTR %',max:mx}),
  series:[{type:'scatter',symbolSize:14,data:s.points,itemStyle:{color:t.bar,borderColor:t.card,borderWidth:2},
   label:{show:true,position:'right',color:t.ink2,formatter:function(p){return p.data[2];}},
   markLine:{silent:true,symbol:'none',lineStyle:{color:t.muted,type:'dashed'},data:[[{coord:[0,0]},{coord:[mx,mx]}]]}}]});},
 likert:function(s,t){var op=[1,.55,1,.55,1],col=[t.no,t.no,t.maybe,t.yes,t.yes];
  var ser=s.labels.map(function(name,k){return {name:name,type:'bar',stack:'l',barMaxWidth:20,data:s.rows.map(function(r){return r[k];}),
   itemStyle:{color:col[k],opacity:op[k],borderColor:t.card,borderWidth:2,borderRadius:3},
   label:{show:true,position:'inside',color:k===2?t.ink:'#fff',fontSize:11,formatter:function(p){return p.value>=12?Math.round(p.value)+'%':'';}}};});
  return Object.assign(base(t),{grid:{left:8,right:16,top:36,bottom:4,containLabel:true},
  legend:{top:0,left:0,icon:'roundRect',itemWidth:10,itemHeight:10,textStyle:{color:t.ink2}},
  tooltip:Object.assign(base(t).tooltip,{trigger:'axis',axisPointer:{type:'shadow',shadowStyle:{color:'rgba(127,127,127,.08)'}},
   valueFormatter:function(v){return Math.round(v)+'%';}}),
  xAxis:valAxis(t,{max:100,axisLabel:{color:t.muted,formatter:'{value}%'}}),yAxis:catAxis(t,s.cats,{inverse:true}),series:ser});},
 price:function(s,t){var c=s.curves,mk=function(name,key,col,dash){return {name:name,type:'line',symbol:'none',smooth:false,
   data:c.prices.map(function(p,i){return [p,c[key][i]];}),lineStyle:{width:2,color:col,type:dash?'dashed':'solid'},itemStyle:{color:col},
   endLabel:{show:true,color:t.ink2,fontSize:11,formatter:name}};};
  var ser=[mk('Too cheap','too_cheap',t.s[0],true),mk('Bargain','cheap',t.s[0],false),mk('Getting expensive','expensive',t.s[1],false),mk('Too expensive','too_expensive',t.s[1],true)];
  if(s.low!=null&&s.high!=null)ser[1].markArea={silent:true,itemStyle:{color:t.accent,opacity:.28},data:[[{xAxis:s.low},{xAxis:s.high}]]};
  if(s.opt!=null)ser[1].markLine={symbol:'none',silent:true,lineStyle:{color:t.ink,type:'solid',width:1.5},label:{formatter:'Sweet spot '+s.opt,color:t.ink},data:[{xAxis:s.opt}]};
  return Object.assign(base(t),{grid:{left:8,right:120,top:40,bottom:8,containLabel:true},
  legend:{top:0,left:0,itemWidth:18,itemHeight:2,textStyle:{color:t.ink2}},
  tooltip:Object.assign(base(t).tooltip,{trigger:'axis',valueFormatter:function(v){return v+'%';}}),
  xAxis:valAxis(t,{name:s.currency||'',nameTextStyle:{color:t.muted},splitLine:{show:false},axisLine:{show:true,lineStyle:{color:t.axis}}}),
  yAxis:valAxis(t,{max:100,axisLabel:{color:t.muted,formatter:'{value}%'}}),series:ser});}
};
var made=[];
function draw(el){if(!window.echarts||el.__ec||el.offsetWidth===0)return;var s;try{s=JSON.parse(el.getAttribute('data-spec'));}catch(e){return;}
 var kind=el.getAttribute('data-kind'),b=B[kind]||((window.MM&&window.MM.charts)||{})[kind];if(!b)return;
 var c=echarts.init(el,null,{renderer:'svg'});c.setOption(b(s,th()));el.__ec=c;made.push(el);}
function drawAll(){document.querySelectorAll('.ec').forEach(draw);}
function redraw(){made.forEach(function(el){if(el.__ec){el.__ec.dispose();el.__ec=null;}});made=[];drawAll();}
if(!window.echarts){document.querySelectorAll('.ec').forEach(function(el){el.style.minHeight='0';el.style.height='auto';
 el.innerHTML='<p class="ec-fallback">Chart library not included; see the table below.</p>';});}
document.querySelectorAll('.seg-tabs').forEach(function(tabs){
 tabs.addEventListener('click',function(ev){var b=ev.target.closest('button');if(!b)return;
  tabs.querySelectorAll('button').forEach(function(x){x.setAttribute('aria-pressed',x===b?'true':'false');});
  var root=tabs.parentElement;root.querySelectorAll('.seg-panel').forEach(function(p){p.hidden=p.dataset.panel!==b.dataset.panel;});
  drawAll();});});
drawAll();
var rt;window.addEventListener('resize',function(){clearTimeout(rt);rt=setTimeout(function(){made.forEach(function(el){el.__ec&&el.__ec.resize();});},120);});
try{matchMedia('(prefers-color-scheme: dark)').addEventListener('change',redraw);}catch(e){}
new MutationObserver(redraw).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
})();
"""


def chart(kind: str, spec: Dict[str, Any], height: int, label: str) -> str:
    return (f'<div class="ec" style="height:{int(height)}px" data-kind="{kind}" role="img" aria-label="{_e(label)}" '
            f'data-spec="{_e(json.dumps(spec, ensure_ascii=False))}"></div>')


def _table_view(head: List[str], rows: List[List[Any]], summary: str = "Show the numbers") -> str:
    """Chart companion: the numbers in a sortable table behind a <details> (opened automatically when printing)."""
    return ui.table(head, rows, sortable=True, summary=summary, num=list(range(1, len(head))))


def _num(v: Any) -> str:
    return "–" if v is None else (f"{v:g}" if isinstance(v, (int, float)) else str(v))


def _ms(pool: Optional[Dict[str, Any]]) -> str:
    """'3.4 ±1.0' for a pooled SSR scale (mean and spread on 1-5)."""
    return "–" if not pool else f'{pool["mean"]:.1f} ±{pool["sd"]:.1f}'


def models_section(a: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """'Do the models agree?': the same survey, split by the provider that wrote and answered for each person."""
    pa = a.get("provider_agreement")
    if not pa:
        return None
    labels = {"ranges_overlap": "Would-convert ranges overlap", "top_objection": "Same top objection",
              "best_message": "Same best message"}
    chips = "".join(f'<span class="pill {"mint" if v else "orchid" if v is False else ""}">{_e(labels[k])}: '
                    f'{"yes" if v else "no" if v is False else "not enough data"}</span>' for k, v in pa["checks"].items())
    rows = [[r["provider"], r["n"], "–" if r["convert_yes"] is None else
             f'{r["convert_yes"]:g}% ({r["lo"]:g}–{r["hi"]:g})' if r["lo"] is not None else f'{r["convert_yes"]:g}%',
             "–" if r.get("intent") is None else f'{r["intent"]:g}',
             OBJECTION_LABELS.get(r["top_objection"], r["top_objection"] or "–"), r["top_message"] or "–"] for r in pa["providers"]]
    gap = f' The would-convert rates are {pa["gap"]:g} points apart.' if pa.get("gap") is not None else ""
    stood_in = any("(played by " in str(r["provider"]) for r in pa["providers"])
    who = (" Rows marked \u201cplayed by\u201d are people another provider answered for, because their writer\u2019s "
           "account ran out." if stood_in else "")
    return ("models", "Models", ui.section_head("Do the models agree?") + '<div class="card">'
            f'<p class="muted small" style="margin-top:0">Each provider wrote its own people and answered for them in the same '
            f'market.{_e(who)} {pa["agree"]} of {pa["of"]} checks agree.{_e(gap)} A difference mixes the model and the people it wrote, '
            'so treat agreement as robustness, not as proof about real buyers.</p>'
            f'<p style="display:flex;gap:8px;flex-wrap:wrap">{chips}</p>'
            + ui.table(["Model", "People", "Would convert (95% range)", "Purchase intent (1–5)", "Top objection", "Best message"], rows, sortable=False)
            + "</div>")


def _segment_shrink_note(a: Dict[str, Any]) -> str:
    sh = a.get("segment_shrink") or {}
    if not sh:
        return ""
    cls = "pill iterate" if sh.get("close_call") else "pill"
    return (f'<p class="small" style="margin:0 0 10px"><span class="{cls}">{"Close call" if sh.get("close_call") else "Gap check"}'
            f'</span> {_e(sh.get("note"))} <span class="muted">Simulated gaps between segments run 2-4x larger than real '
            f'ones ({_e(sh.get("basis"))}).</span></p>')


def _breakdown_block(rows: List[Dict[str, Any]], label: str) -> str:
    if not rows:
        return '<p class="empty">No data.</p>'
    if any(r.get("ssr") for r in rows):
        return _breakdown_block_ssr(rows, label)
    spec = {"cats": [r["key"] for r in rows], "yes": [r["convert_yes"] or 0 for r in rows],
            "maybe": [r["convert_maybe"] or 0 for r in rows], "no": [r["convert_no"] or 0 for r in rows]}
    ch = chart("intent", spec, 64 + 34 * len(rows), f"Would convert by {label.lower()}")
    best = max((r["convert_yes"] or 0) for r in rows)
    body = "".join(
        f'<tr><td class="{"best" if (r["convert_yes"] or 0) == best and best > 0 else ""}">{_e(r["key"])}{_low_n(r["n"])}</td>'
        f'<td class="num">{r["n"]}</td><td class="num">{_pct_ci(r["convert_yes"], r["n"])}</td>'
        f'<td class="num">{_fmt_pct(r["convert_maybe"])}</td><td class="num">{_fmt_pct(r["click_yes"])}</td>'
        f'<td class="num">{_num(r["interest"])}</td><td class="num">{_num(r["trust"])}</td>'
        f'<td>{_e(OBJECTION_LABELS.get(r["top_objection"], r["top_objection"] or "–"))}</td>'
        f'<td>{_e(r["top_message"] or "–")}</td></tr>' for r in rows)
    table = (f'<div class="tbl" style="margin-top:10px"><table class="sortable"><thead><tr><th>{_e(label)}</th><th class="num">People</th>'
             '<th class="num">Would convert</th><th class="num">Maybe</th><th class="num">Would click</th>'
             '<th class="num">Interest</th><th class="num">Trust</th><th>Top objection</th><th>Best message</th>'
             f'</tr></thead><tbody>{body}</tbody></table></div>')
    return ch + table


def _breakdown_block_ssr(rows: List[Dict[str, Any]], label: str) -> str:
    """Breakdown when free-text ratings exist: stated yes/maybe/no shares, then SSR mean ±spread per scale (1-5)."""
    spec = {"cats": [r["key"] for r in rows], "yes": [r["convert_yes"] or 0 for r in rows],
            "maybe": [r["convert_maybe"] or 0 for r in rows], "no": [r["convert_no"] or 0 for r in rows]}
    ch = chart("intent", spec, 64 + 34 * len(rows), f"Would convert by {label.lower()}")
    best = max(((r.get("ssr") or {}).get("purchase") or {}).get("mean") or 0 for r in rows)
    body = "".join(
        f'<tr><td class="{"best" if (((r.get("ssr") or {}).get("purchase") or {}).get("mean") or 0) == best and best > 0 else ""}">'
        f'{_e(r["key"])}{_low_n(r["n"])}</td><td class="num">{r["n"]}</td>'
        + "".join(f'<td class="num">{_e(_ms((r.get("ssr") or {}).get(sc)))}</td>' for sc in SSR_SCALES)
        + f'<td class="num">{_pct_ci(r["convert_yes"], r["n"])}</td><td class="num">{_fmt_pct(r["click_yes"])}</td>'
        f'<td>{_e(OBJECTION_LABELS.get(r["top_objection"], r["top_objection"] or "–"))}</td>'
        f'<td>{_e(r["top_message"] or "–")}</td></tr>' for r in rows)
    table = (f'<div class="tbl" style="margin-top:10px"><table class="sortable"><thead><tr><th>{_e(label)}</th><th class="num">People</th>'
             '<th class="num">Intent 1-5</th><th class="num">Interest 1-5</th><th class="num">Trust 1-5</th>'
             '<th class="num">Recommend 1-5</th><th class="num">Would convert</th><th class="num">Would click</th>'
             '<th>Top objection</th><th>Best message</th></tr></thead>'
             f'<tbody>{body}</tbody></table></div><p class="muted small">1-5 scores come from free-text answers (SSR): '
             'mean ± spread (standard deviation of the answers). Would convert and the bars are the stated answer: '
             '<span class="legend"><i class="i-yes"></i>yes <i class="i-maybe"></i>maybe <i class="i-no"></i>no</span></p>')
    return ch + table


LIKERT_LABELS = {"purchase": ["Definitely not", "Probably not", "Might or might not", "Probably", "Definitely"],
                 "interest": ["Not at all", "Not really", "Somewhat", "Quite", "Very"],
                 "trust": ["Not at all", "Doubtful", "Unsure", "Mostly", "Fully"],
                 "recommend": ["Never", "Probably not", "Maybe", "Probably", "Definitely"]}
SSR_SCALE_LABELS = {"purchase": "Purchase intent", "interest": "Interest", "trust": "Trust", "recommend": "Would recommend"}


def ssr_section(a: Dict[str, Any], insight: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """Free-text ratings: answer distributions, mean ± spread per scale and per segment, stated numbers next to them."""
    o = a.get("overall") or {}
    ssr = o.get("ssr") or {}
    if not ssr:
        return None
    pct = lambda p: [round(100 * x, 1) for x in p]          # noqa: E731
    scales = [sc for sc in SSR_SCALES if sc in ssr]
    stated = {"interest": o.get("interest"), "trust": o.get("trust")}
    overall_rows = [[SSR_SCALE_LABELS[sc]] + [f"{x:.0f}%" for x in pct(ssr[sc]["pmf"])]
                    + [_ms(ssr[sc]), f'{stated[sc]}/10' if stated.get(sc) is not None else "–"] for sc in scales]
    dist = chart("likert", {"cats": [SSR_SCALE_LABELS[sc] for sc in scales], "labels": ["1", "2", "3", "4", "5"],
                            "rows": [pct(ssr[sc]["pmf"]) for sc in scales]}, 64 + 38 * len(scales),
                 "Distribution of free-text ratings on a 1-5 scale")
    segs = [r for r in a.get("by_segment") or [] if (r.get("ssr") or {}).get("purchase")]
    seg_html = ""
    if segs:
        seg_html = ('<h3 style="margin-top:18px">Purchase intent by audience</h3>'
                    + chart("likert", {"cats": [r["key"] for r in segs], "labels": LIKERT_LABELS["purchase"],
                                       "rows": [pct(r["ssr"]["purchase"]["pmf"]) for r in segs]}, 64 + 34 * len(segs),
                            "Purchase intent distribution by segment")
                    + _table_view(["Segment", "People"] + [SSR_SCALE_LABELS[sc] + " (1-5)" for sc in SSR_SCALES],
                                  [[r["key"], r["n"]] + [_ms((r.get("ssr") or {}).get(sc)) for sc in SSR_SCALES] for r in segs],
                                  "Show mean ± spread by segment"))
    info = a.get("ssr") or {}
    engine = info.get("engine") or "embeddings"
    failed = (info.get("counts") or {}).get("failed") or 0
    if engine == "embeddings":
        how = ('Each answer is mapped to a 1-5 scale by its similarity to anchor statements ("I would definitely do it" … '
               '"I definitely would not"), which gives a distribution instead of a single number (semantic similarity '
               'rating, arXiv 2510.08338).')
        model = f' Embedding model: {info["model"]}.' if info.get("model") else ""
    else:
        how = ('Each answer was rated against the same anchor statements ("I would definitely do it" … "I definitely '
               'would not") by the Jev decision model, whose probability for each of the five levels is the distribution '
               '(semantic similarity rating, arXiv 2510.08338, with Jev in place of embeddings).')
        model = (f' Rated by {info.get("method") or engine}.'
                 + (f' {failed} answers could not be rated and are left out.' if failed else ""))
    dc = a.get("distribution_check") or {}
    dc_rows = [r for r in dc.get("rows") or [] if r.get("scale") == "purchase"]
    dc_html = ""
    if dc_rows:
        dc_html = ('<h3 style="margin-top:18px">Two ways of asking (purchase intent)</h3>'
                   + _table_view(["Segment", "People", "Per person (SSR)", "Described for the segment", "Blended", "Margin",
                                  "Signal"],
                                 [[r["segment"], r["n"], _num(r.get("ssr_mean")), _num(r.get("described_mean")),
                                   _num(r.get("blended_mean")), f'±{r["mean_margin"]}' if r.get("mean_margin") is not None else "–",
                                   "no better than uniform" if r.get("no_better_than_uniform") else "ok"] for r in dc_rows],
                                 "Show both estimates by segment")
                   + f'<p class="muted small">{_e(dc.get("note") or "")}</p>')
    return ("ratings", "Ratings", ui.section_head("How they rate it, in their own words", insight=insight) + '<div class="card">'
            f'<p class="muted small">Every person first answered in one or two sentences. {how} Direct '
            f'numeric answers from simulated people bunch up and run positive; they are shown only for comparison.{_e(model)}</p>'
            + dist + _table_view(["Scale", "1", "2", "3", "4", "5", "Mean ± spread", "Stated 0-10"], overall_rows,
                                 "Show the distributions") + seg_html + dc_html + "</div>")


def hero_stats(a: Dict[str, Any]) -> str:
    """Big numbers for the page header: who was simulated (the outcomes live in the KPI strip below)."""
    if not a.get("has_survey"):
        items = [(str(a.get("people") or 0), "Simulated people"), (str(a.get("engaged") or 0), "Joined the conversation")]
    else:
        items = [(str(a.get("people") or 0), "Simulated people"), (str(a["answered"]), "Answered the survey"),
                 (str(a.get("engaged") or 0), "Joined the conversation")]
    return '<div class="kpis hero">' + "".join(ui.kpi(v, k) for v, k in items) + "</div>"


def render_sections(a: Dict[str, Any], insights: Optional[Dict[str, str]] = None) -> List[Tuple[str, str, str]]:
    """[(anchor, nav label, section html)] for the marketing part of the dashboard. ``insights`` maps a section
    anchor to the one-line callout shown under its heading (built by the exporter)."""
    sections: List[Tuple[str, str, str]] = []
    ins = insights or {}

    def shead(anchor: str, title: str, intro: Optional[str] = None) -> str:
        return ui.section_head(title, intro, ins.get(anchor))
    if not a.get("has_survey"):
        eng = a.get("engagement_by_segment") or []
        body = '<p class="empty">No activity yet.</p>'
        if eng:
            body = chart("bars", {"cats": [r["key"] for r in eng], "values": [r["actions_per_person"] for r in eng],
                                  "highlight": 0, "notes": [f'{_fmt_pct(r["engaged"])} took part' for r in eng]},
                         40 + 34 * len(eng), "Actions per person by segment") + _table_view(
                ["Segment", "People", "Took part", "Actions per person"],
                [[r["key"], r["n"], _fmt_pct(r["engaged"]), r["actions_per_person"]] for r in eng])
        sections.append(("results", "Results", (
            shead("results", "Marketing results") + '<div class="mm-top"><div class="panel"><div class="eyebrow">Next step</div>'
            '<div class="headline">Run the buyer survey to see who would click, convert and why not.</div>'
            '<p style="margin:0;color:var(--mm-panel-muted)"><code>mirofish.py survey --simulation &lt;id&gt; --offer "..." '
            '--goal "..." --messages @ads.txt --split</code></p></div>'
            f'<div class="card"><h3>Who is talking most</h3>{body}</div></div>')))
        return sections

    o = a["overall"]
    verdicts_ = a.get("verdicts") or []
    panel = ('<div class="panel"><div class="eyebrow">What the simulation says</div>'
             f'<div class="headline">{_e(verdicts_[0] if verdicts_ else "")}</div>'
             '<ul class="verdicts">' + "".join(f"<li>{_e(v)}</li>" for v in verdicts_[1:]) + "</ul></div>")
    ssr = o.get("ssr") or {}

    def scale_kpi(name: str, key: str):
        if ssr.get(key):
            return (name, f'{ssr[key]["mean"]:.1f}/5', f'±{ssr[key]["sd"]:.1f} spread, from free text'
                    + (f' (stated {o[key]}/10)' if o.get(key) is not None else ""), False)
        return (name, f'{o[key]}/10' if o.get(key) is not None else "–", "average", False)
    if ssr.get("purchase"):
        intent = ("Would " + _goal_verb(a.get("goal")), _fmt_pct(o["convert_yes"]),
                  f'said yes, +{_fmt_pct(o["convert_maybe"])} maybe; intent {ssr["purchase"]["mean"]:.1f}/5', True)
    else:
        intent = ("Would " + _goal_verb(a.get("goal")), _fmt_pct(o["convert_yes"]), f'+{_fmt_pct(o["convert_maybe"])} maybe', True)
    if ssr.get("recommend"):
        wom = ("Word of mouth", f'{ssr["recommend"]["mean"]:.1f}/5', f'would recommend, ±{ssr["recommend"]["sd"]:.1f} spread', False)
    else:
        wom = ("Word of mouth", f'{o["nps"]:+d}' if o["nps"] is not None else "–", "NPS-style, −100 to +100", False)
    kpis = [
        intent,
        ("Would click", _fmt_pct(o["click_yes"]), f'+{_fmt_pct(o["click_maybe"])} maybe', False),
        scale_kpi("Interest", "interest"),
        scale_kpi("Trust", "trust"),
        wom,
        ("People surveyed", str(a["answered"]), f'of {a["people"]} simulated · {a["engaged"]} joined the conversation', False),
    ]
    kpi_html = '<div class="kpis">' + "".join(ui.kpi(v, k, h, hl=hl) for k, v, h, hl in kpis) + "</div>"
    offer = ""
    if a.get("offer") or a.get("goal"):
        offer = ('<p style="display:flex;gap:8px;flex-wrap:wrap;margin:0 0 12px">'
                 + (f'<span class="pill accent">Offer: {_e(a.get("offer"))}</span>' if a.get("offer") else "")
                 + (f'<span class="pill">Goal: {_e(a.get("goal"))}</span>' if a.get("goal") else "")
                 + (f'<span class="pill sky">Split test of {len(a.get("messages") or [])} messages</span>' if a.get("split_test") else "")
                 + "</p>")
    st = a.get("settle")
    if st:
        settle_cells = ", ".join(f"{k} n={v.get('n')}" for k, v in (st.get("cells") or {}).items())
        offer += (f'<p class="muted small">Asked {st.get("asked", 0):,} of {st.get("people", 0):,} simulated people: asking '
                  f'stopped in each group once its would-convert shares were within ±{st.get("margin", 5):g} points '
                  f'({_e(settle_cells)}).</p>')
    sections.append(("results", "Results", shead("results", "Marketing results") + f'{offer}<div class="mm-top">{panel}{kpi_html}</div>'))
    rs = ssr_section(a, ins.get("ratings"))
    if rs:
        sections.append(rs)
    ms = models_section(a)
    if ms:
        sections.append(ms)

    plays = a.get("playbook") or []
    if plays:
        cards = "".join(
            f'<div class="play p-{p["priority"]}"><div class="play-h"><strong>{_e(p["segment"])}</strong>'
            f'<span class="pill {"accent" if p["priority"] == "high" else "mint" if p["priority"] == "medium" else ""}">'
            f'{_e(p["priority"])} priority · ' + (f'intent {p["intent"]["mean"]:.1f}/5 · ' if p.get("intent") else "")
            + f'{_fmt_pct(p["convert_yes"])} said yes · {_fmt_pct(p.get("convert_maybe"))} maybe</span></div><dl>'
            + (f'<dt>Lead with</dt><dd>{_e(trunc_text(p["lead_with"], 160))}</dd>' if p.get("lead_with") else "")
            + (f'<dt>Pre-empt</dt><dd>{_e(p["preempt"])}</dd>' if p.get("preempt") else "")
            + (f'<dt>Answer with</dt><dd>{_e(trunc_text(p["answer_with"], 200))}</dd>' if p.get("answer_with") else "")
            + (f'<dt>Seed it in</dt><dd>{_e(p["seed_in"])}</dd>' if p.get("seed_in") else "")
            + (f'<dt>Proof line</dt><dd>“{_e(trunc_text(p["proof_quote"], 180))}”</dd>' if p.get("proof_quote") else "")
            + "</dl></div>" for p in plays)
        sections.append(("playbook", "Playbook", shead("playbook", "Sales & marketing playbook",
                                                       "One card per audience, highest priority first. Built from what the "
                                                       "simulated people said: confirm on real traffic before scaling spend.")
                         + f'<div class="plays">{cards}</div>'))

    fn = a["funnel"]
    fn_chart = chart("funnel", {"stages": [x[0] for x in fn], "values": [x[1] for x in fn]}, 48 * len(fn) + 12,
                     "Funnel from simulated people to would convert")
    fn_rows, prev = [], None
    for label, v in fn:
        fn_rows.append([label, v, "–" if not prev else f"{100 * v / prev:.0f}%"])
        prev = v
    sections.append(("funnel", "Funnel", shead("funnel", "Funnel") + '<div class="card"><p class="muted small">From everyone simulated '
                     'to people who say they would act. Hover a step for the drop-off.</p>'
                     f'{fn_chart}{_table_view(["Step", "People", "Of previous step"], fn_rows)}</div>'))

    tabs = [("segment", "Segment", a["by_segment"]), ("country", "Country", a["by_country"]),
            ("community", "Community", a["by_community"]), ("age", "Age", a["by_age"]),
            ("gender", "Gender", a["by_gender"]), ("provider", "Model", a.get("by_provider") or [])]
    tabs = [t for t in tabs if t[2]]
    tab_btns = "".join(f'<button type="button" data-panel="{k}" aria-pressed="{"true" if i == 0 else "false"}">{_e(lbl)}</button>'
                       for i, (k, lbl, _) in enumerate(tabs))
    panels = "".join(f'<div class="seg-panel" data-panel="{k}"{"" if i == 0 else " hidden"}>{_breakdown_block(rows_, lbl)}</div>'
                     for i, (k, lbl, rows_) in enumerate(tabs))
    sections.append(("audiences", "Audiences", shead("audiences", "Which audience to target") + '<div class="card">'
                     f'<div class="seg-tabs" role="group" aria-label="Break down by">{tab_btns}</div>'
                     '<p class="muted small" style="margin-top:0">Sorted best first. <span class="legend"><i class="i-yes"></i>would convert '
                     f'<i class="i-maybe"></i>maybe <i class="i-no"></i>no</span></p>{_segment_shrink_note(a)}{panels}</div>'))

    objs = a.get("objections") or []
    obj_chart = '<p class="empty">No objections raised.</p>'
    if objs:
        obj_chart = chart("bars", {"cats": [x["label"] for x in objs], "values": [x["share"] or 0 for x in objs],
                                   "unit": "%", "highlight": 0, "notes": [f'{x["count"]} people' for x in objs]},
                          40 + 34 * len(objs), "Share of people raising each objection") + _table_view(
            ["Objection", "People", "Share"], [[x["label"], x["count"], _fmt_pct(x["share"])] for x in objs])
    obj_examples = "".join(
        f'<div class="quote"><span class="pill orchid">{_e(x["label"])}</span>'
        + "".join(f'<p style="margin-top:8px">“{_e(trunc_text(ex["text"], 220))}”</p><div class="who">{_e(ex["name"])} · '
                  f'{_e(ex["segment"])}' + (f' · would say yes if: {_e(trunc_text(ex["fix"], 140))}' if ex.get("fix") else "")
                  + "</div>" for ex in x["examples"][:2]) + "</div>" for x in objs[:4])
    oc = a.get("objection_check") or {}
    ag = oc.get("agreement") or {}
    if ag.get("n"):
        obj_chart += (f'<p class="muted small">Check: the Jev decision model ({_e(oc.get("model") or "jev")}) gave the '
                      f'same objection type as the person\'s own tag for {_e(_fmt_pct(ag.get("pct")))} of {_e(ag["n"])} '
                      f'answers (95% range {_e(_fmt_pct(ag.get("lo")))}–{_e(_fmt_pct(ag.get("hi")))})'
                      + (f'; {_e(oc["failed"])} not labelled' if oc.get("failed") else "") + '.</p>')
    sections.append(("objections", "Objections", shead("objections", "What stops people") + '<div class="grid2">'
                     f'<div class="card"><h3>Objections</h3>{obj_chart}</div>'
                     f'<div class="card"><h3>In their words</h3><div class="quotes">{obj_examples or "<p class=empty>None.</p>"}</div></div></div>'))

    msgs = a.get("messages_ranked") or []
    if msgs:
        split = a.get("split_test")
        msg_chart = chart("bars", {"cats": [trunc_text(m["label"], 46) for m in msgs],
                                   "values": [m["convert_yes"] or 0 for m in msgs], "unit": "%", "max": 100,
                                   "highlight": 0, "notes": [f'{m["votes"]} people' for m in msgs]},
                          40 + 38 * len(msgs), "Would convert by message")
        shrink = a.get("split_shrink") or {}
        head = (["Message", "Shown to", "Would convert", "Shrunk", "Would click", "Reaction"] if split and shrink
                else ["Message", "Shown to", "Would convert", "Would click", "Reaction"] if split
                else ["Message", "Picked by", "Share", "Of them would convert"])
        rows_ = ([[m["label"], m["votes"], _fmt_pct(m["convert_yes"])]
                  + ([_fmt_pct(m.get("convert_yes_shrunk"))] if shrink else [])
                  + [_fmt_pct(m.get("click_yes")), _num(m.get("reaction"))]
                  for m in msgs] if split else
                 [[m["label"], m["votes"], _fmt_pct(m["share"]), _fmt_pct(m["convert_yes"])] for m in msgs])
        note = ("Each person saw one message, assigned at random in equal groups, so the bars compare like with like."
                if split else "People saw every message and picked the one that works best for them.")
        if split and shrink:
            note += (f' "Shrunk" pulls each message toward the average by a factor of {shrink.get("factor")} '
                     f'({shrink.get("basis")}): read the order, not the size of the gaps.')
        grid = a.get("message_grid") or {}
        heat = ""
        if grid.get("rows") and grid.get("messages"):
            xs, ys = grid["messages"], [r["segment"] for r in grid["rows"]]
            cells = [[xi, yi, round(r["cells"][m]["convert_yes"] or 0), r["cells"][m]["n"]]
                     for yi, r in enumerate(grid["rows"]) for xi, m in enumerate(xs) if m in r["cells"]]
            heat = ('<h3 style="margin-top:18px">Best message for each audience</h3><p class="muted small">Share who would '
                    'convert. Darker = better. Small cells are noisy.</p>'
                    + chart("heat", {"x": xs, "y": ys, "cells": cells}, 60 + 46 * len(ys), "Would convert by audience and message")
                    + _table_view(["Audience"] + xs, [[r["segment"]] + [
                        f'{_fmt_pct(r["cells"][m]["convert_yes"])} (n={r["cells"][m]["n"]})' if m in r["cells"] else "–"
                        for m in xs] for r in grid["rows"]]))
        sections.append(("messages", "Messages", shead("messages", f'Which message wins{" (split test)" if split else ""}')
                         + f'<div class="card"><p class="muted small">{_e(note)}</p>{msg_chart}{_table_view(head, rows_)}{heat}</div>'))

    pr = a.get("pricing")
    if pr:
        med = pr["median"]
        lo, hi, opt = pr.get("acceptable_low"), pr.get("acceptable_high"), pr.get("optimal")
        cur = (a.get("currency") or "")
        price_chart = chart("price", {"curves": pr["curves"], "low": lo, "high": hi, "opt": opt, "currency": cur},
                            340, "Van Westendorp price sensitivity curves")
        sections.append(("pricing", "Pricing", shead("pricing", "What people would pay") + '<div class="grid2">'
                         '<div class="kpis" style="align-content:start">'
                         + ui.kpi(f"{_num(lo)} – {_num(hi)}", f"Acceptable range {cur}", hl=True)
                         + ui.kpi(_num(opt), "Sweet spot") + ui.kpi(_num(med.get("price_cheap")), 'Median "bargain"')
                         + ui.kpi(_num(med.get("price_too_expensive")), 'Median "never pay"') + '</div>'
                         f'<div class="card"><h3>Price sensitivity</h3>{price_chart}'
                         + _table_view(["Segment", "Answers", "Bargain", "Getting expensive", "Never pay"],
                                       [[s["key"], s["n"], _num(s["cheap"]), _num(s["expensive"]), _num(s["too_expensive"])]
                                        for s in pr["by_segment"]], "Show prices by segment")
                         + f'<p class="muted small">Van Westendorp method, {pr["answers"]} answers. The shaded band is '
                         'the acceptable range; the line is the sweet spot.</p></div></div>'))

    def qcards(qs):
        return "".join(f'<div class="quote"><p>“{_e(trunc_text(q["text"], 260))}”</p><div class="who">{_e(q["name"])} · '
                       f'{_e(q["segment"])} · {_e(q["country"])}</div></div>' for q in qs) or '<p class="empty">None.</p>'
    change = "".join(f'<li><span class="pill">{_e(c["segment"])}</span> {_e(trunc_text(c["text"], 200))}</li>'
                     for c in a.get("change_mind") or [])
    sections.append(("voices", "Voices", shead("voices", "Voice of the customer") + '<div class="grid2">'
                     f'<div class="card"><h3><span class="pill mint">Would say yes</span></h3><div class="quotes">{qcards(a.get("quotes_yes") or [])}</div></div>'
                     f'<div class="card"><h3><span class="pill orchid">Would say no</span></h3><div class="quotes">{qcards(a.get("quotes_no") or [])}</div></div></div>'
                     + (f'<div class="card" style="margin-top:14px"><h3>What would change their mind</h3>'
                        f'<ul style="display:grid;gap:8px;padding-left:18px">{change}</ul></div>' if change else "")))
    return sections


def summary_block(a: Dict[str, Any]) -> Dict[str, Any]:
    """Compact numbers for summary.json."""
    if not a.get("has_survey"):
        return {"has_survey": False, "people": a.get("people"), "engaged": a.get("engaged"),
                "engagement_by_segment": a.get("engagement_by_segment")}
    keep = ("has_survey", "people", "engaged", "answered", "offer", "goal", "overall", "funnel", "verdicts",
            "by_segment", "by_country", "by_community", "by_age", "objections", "messages_ranked", "split_test",
            "message_grid", "pricing", "playbook", "ssr", "dispersion", "retest", "objection_check", "answer_flags")
    out = {k: a.get(k) for k in keep}
    out["objections"] = [{k: v for k, v in x.items() if k != "examples"} for x in a.get("objections") or []]
    if out.get("pricing"):
        out["pricing"] = {k: v for k, v in out["pricing"].items() if k != "curves"}
    return out
