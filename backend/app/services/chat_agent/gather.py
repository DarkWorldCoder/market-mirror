"""[routing] Autopilot-with-gather: a plain "run a simulation for my app" becomes a full plan without the user
steering.

The gather step works out what it still needs (product or link, who the buyers are and where, what to compare),
reads what the user already gave (the message, a link, attached files, the project, the product profile, earlier
runs) and asks one or two short questions at a time, each with quick-reply chips and a smart default. Budget and
size always have defaults (shown on the plan card, where the user can change them). It stops asking once it has
enough, and "use defaults" fills every open slot. Many open fields, or the user's own choice, open one form instead.

When it has enough it hands over a goal and a budget to the Autopilot plan card: one approval, spend never starts
before it. No model call happens here.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import vocab as V
from .context import fold

DEFAULT_BUDGET = 5
DEFAULT_SIZE = 24
DEFAULT_COMPARE = "overall appeal and the price"
DEFAULT_WHO = "young professionals"
MAX_ROUNDS = 3
FORM_AT = 4                      # this many open fields and nothing to suggest: one form instead of questions
FORM_WORDS = ("form", "fill a form", "open the form", "fill in a form", "use a form", "formulario", "formulaire")

DOMAIN = re.compile(r"(?<![@\w.])((?:https?://)?(?:[a-z0-9-]+\.)+(?:app|com|io|ai|co|org|net|dev|in|ke|ng|uk|xyz|store|shop|so|me|tech|site)(?:/[^\s]*)?)(?![\w])", re.I)
SIM = re.compile(r"\b(run|start|do|launch|kick off|make|create|set up|setup|plan)\b.{0,30}\b(simulation|sim|market test|test|launch|study)\b"
                 r"|\bsimulat\w*|\bmarket test\b|\btest (?:my|our|the|this) (?:app|product|idea|startup|brand|site|website|service)\b"
                 r"|\b(?:simula\w*|simuler|simulieren)|सिमुलेशन|सिमुलेट", re.I)


def is_simulation_request(text: str) -> bool:
    t = text or ""
    if re.search(r"\b(results?|compare|show|why did|ask)\b", t, re.I) and not re.search(r"\b(run|simulate|start|new)\b", t, re.I):
        return False
    return bool(SIM.search(t) or re.search(r"\b(test|try|check)\b.{0,20}\b(app|product|idea)\b", t, re.I)
                or (DOMAIN.search(t) and re.search(r"\b(test|simulat\w*|try)\b", t, re.I)))


def _link(text: str) -> Optional[str]:
    m = DOMAIN.search(text or "")
    if not m:
        return None
    url = m.group(1).rstrip(".,;)")
    return url if url.lower().startswith("http") else "https://" + url


def _product_from_text(text: str) -> Optional[str]:
    t = text or ""
    link = _link(t)
    if link:
        host = re.sub(r"^https?://(www\.)?", "", link).split("/")[0]
        return host.split(".")[0].capitalize()
    m = re.search(r"\b(?:for|of|called|named|app|product|brand)\s+([A-Z][\w'-]+(?:\s[A-Z][\w'-]+)?)", t)
    if m and m.group(1).lower() not in ("my", "our", "the", "a", "an", "kenya", "india"):
        name = m.group(1)
        if name not in V.COUNTRIES.values():
            return name
    m = re.search(r"\b(?:my|our)\s+([\w-]+(?:\s[\w-]+){0,3}?)\s+(?:app|product|service|startup|brand|subscription)\b", t, re.I)
    if m and m.group(1).lower() not in ("new", "own", "the"):
        return m.group(0).split(" ", 1)[1]
    return None


def _compare_from_text(text: str) -> Optional[str]:
    t = fold(text)
    prices = re.findall(r"[$€£₹]\s?\d+(?:\.\d+)?|\b\d+(?:\.\d+)?\s?(?:usd|dollars|eur|inr|kes|rs)\b", t)
    if len(prices) >= 2:
        return "price " + " vs ".join(p.strip() for p in prices[:3])
    if re.search(r"\b(\d+)\s*(?:vs|versus|or)\s*(\d+)\b", t) and re.search(r"pric|cost|\$", t):
        a, b = re.search(r"\b(\d+)\s*(?:vs|versus|or)\s*(\d+)\b", t).groups()
        return f"price {a} vs {b}"
    for pat, label in ((r"\b(two|2|both) prices\b|\bpric(e|es|ing)\b", "two prices"), (r"\bheadlines?\b", "two headlines"),
                       (r"\b(ads?|creatives?)\b", "two ads"), (r"\bmessag", "two messages"), (r"\bnames?\b", "two names"),
                       (r"\blanding page\b", "the landing page"), (r"\blaunch\b", "the launch plan")):
        if re.search(pat, t):
            return label
    return None


MIN_BUDGET, MAX_BUDGET = 0.5, 1000.0          # what one Autopilot plan can cap
_AMOUNT = r"\$?\s?(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,])|\d+(?:\.\d+)?(?![\d.,]))\s?(?P<mult>k\b|thousand\b)?"
_NOT_PEOPLE = (r"(?!\s*(?:k\b|thousand\b)?\s*(?:simulated\s+)?(?:people|persons|personas|buyers|users|respondents|participants|"
               r"customers|visitors|agents)\b)")
_BUDGET_BEFORE = (r"\b(?:budget|spend(?:ing)? (?:cap|limit)|cost cap|cap|max(?:imum)? spend|spend (?:under|below|up to)|"
                  r"keep (?:it|spend|spending|the spend|costs?|the cost) (?:under|below))\b\s*(?:of|is|at|to|=|:)?\s*"
                  r"(?:about|around|up to|max)?\s*")
_BUDGET_AFTER = r"\s*(?:budget|cap|spend(?:ing)? cap|spend(?:ing)? limit)\b"
_BUDGET_RE = re.compile(_BUDGET_BEFORE + _AMOUNT + _NOT_PEOPLE + "|" +
                        _AMOUNT.replace("?P<n>", "?P<n2>").replace("?P<mult>", "?P<mult2>") + _NOT_PEOPLE + _BUDGET_AFTER, re.I)
_BARE_RE = re.compile(r"^\s*(?:about |around |up to )?" + _AMOUNT + r"\s*(?:usd|dollars|bucks)?\s*$", re.I)


def _amount(n: str, mult: Optional[str]) -> float:
    value = float(n.replace(",", ""))
    return value * 1000 if (mult or "").lower() in ("k", "thousand") else value


def parse_budget(text: str, *, bare: bool = False) -> Optional[float]:
    """A spending budget in US dollars, read only next to a budget word ("budget $5", "$3 cap", "keep it under $10";
    with `bare`, a reply that is just an amount). Commas, k and thousand are read; a number of people never is."""
    t = fold(text or "")
    m = _BUDGET_RE.search(t)
    if m:
        return _amount(m.group("n") or m.group("n2"), m.group("mult") or m.group("mult2"))
    if bare:
        m = _BARE_RE.match(t)
        if m:
            return _amount(m.group("n"), m.group("mult"))
    return None


def _set_budget(s: Dict[str, Any], value: Optional[float]) -> None:
    """Keep a budget inside what a plan can cap; anything else is asked about again, never clamped."""
    if value is None:
        return
    if MIN_BUDGET <= value <= MAX_BUDGET:
        s["budget"] = f"{value:g}"
        s.pop("budget_invalid", None)
    else:
        s.pop("budget", None)
        s["budget_invalid"] = f"{value:,.2f}".rstrip("0").rstrip(".")


NOT_ANSWERS = (*V.YES, *V.APPROVE, *V.CONTINUE, *V.WHY)


def _size(text: str) -> Optional[str]:
    m = re.search(r"\b(\d{1,4})\s*(?:simulated\s+)?(?:people|persons|personas|buyers|users|respondents|participants)\b", fold(text))
    return m.group(1) if m else None


def absorb(state: Dict[str, Any], text: str, *, asked: Optional[List[str]] = None) -> None:
    """Fill slots from free text (the first request or a reply)."""
    s = state.setdefault("slots", {})
    link = _link(text)
    if link and not s.get("link"):
        s["link"] = link
    countries = V.find_countries(text)
    who = V.find_who(text)
    if countries:
        s["markets"] = " and ".join(countries[:4])
    if who:
        s["who"] = ", ".join(who[:3])
    cmp_ = _compare_from_text(text)
    if cmp_ and (not s.get("compare") or "compare" in (asked or [])):
        s["compare"] = cmp_
    _set_budget(s, parse_budget(text, bare=(asked or []) == ["budget"]))
    n = _size(text)
    if n:
        s["size"] = n
    product = _product_from_text(text)
    if product and not s.get("product"):
        s["product"] = product
    asked = asked or []
    # a plain reply to a single question fills that slot with the reply itself
    plain = re.sub(r"\s+", " ", (text or "").strip())
    if asked and plain and not V.is_phrase(plain, V.DEFAULTS):
        yes_product = _yes_product(plain, state) if asked == ["product"] else None
        if yes_product:
            s["product"] = yes_product
            return
        if V.is_phrase(plain, NOT_ANSWERS):       # "approve", "yes", "continue" are never a product or an audience
            return
        if asked == ["budget"]:
            return
        if asked == ["product"] and not product and not link:
            s["product"] = plain[:300]
        elif "audience" in asked and not (countries or who) and len(asked) == 1:
            s["who"] = plain[:300]
        elif asked == ["compare"] and not cmp_:
            s["compare"] = plain[:300]
        elif "audience" in asked and "compare" in asked and not (countries or who or cmp_):
            s["who"] = plain[:300]


def _yes_product(reply: str, state: Dict[str, Any]) -> Optional[str]:
    """'Yes, FitLoop' / 'yes' to "Is this for FitLoop?"."""
    guess = state.get("guess")
    if guess and re.match(r"^(yes|yeah|yep|sure|ok|correct|right|si|sí|oui|ja|haan)\b", fold(reply)):
        return guess
    return None


def use_defaults(state: Dict[str, Any], defaults: Dict[str, str]) -> None:
    s = state.setdefault("slots", {})
    if not s.get("product") and not s.get("link"):
        s["product"] = state.get("guess") or "the user's product (details to add on the plan)"
    if not s.get("who"):
        s["who"] = defaults.get("who") or DEFAULT_WHO
    if not s.get("markets"):
        s["markets"] = defaults.get("markets") or "United States"
    s.setdefault("compare", DEFAULT_COMPARE)
    s.setdefault("budget", str(DEFAULT_BUDGET))
    s.setdefault("size", str(DEFAULT_SIZE))


def guess_product(*, runs: List[Dict[str, Any]], project: Optional[Dict[str, Any]], profile: Optional[Dict[str, Any]],
                  files: List[Dict[str, Any]]) -> Optional[str]:
    if isinstance(profile, dict) and (profile.get("name") or profile.get("product")):
        return str(profile.get("name") or profile.get("product"))[:120]
    if project and project.get("name"):
        return str(project["name"])[:120]
    if files:
        first = (files[0].get("text") or "").strip().splitlines()
        if first:
            return re.sub(r"^#+\s*", "", first[0])[:120]
    for r in runs or []:
        title = str(r.get("title") or r.get("name") or "")
        name = re.split(r"[,:(\-–]| v\d", title)[0].strip()
        name = re.sub(r"\s+(launch|test|check|run|market|simulation|study|mixed|population)\b.*$", "", name, flags=re.I).strip()
        if name:
            return name[:120]
    return None


def smart_defaults(runs: List[Dict[str, Any]], profile: Optional[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if isinstance(profile, dict):
        aud = str(profile.get("audience") or profile.get("for_whom") or "")
        if aud:
            c, w = V.find_countries(aud), V.find_who(aud)
            if c:
                out["markets"] = " and ".join(c[:3])
            if w:
                out["who"] = ", ".join(w[:2])
    for r in runs or []:
        text = " ".join(str(r.get(k) or "") for k in ("title", "audience", "markets", "countries"))
        c, w = V.find_countries(text), V.find_who(text)
        if c and "markets" not in out:
            out["markets"] = " and ".join(c[:3])
        if w and "who" not in out:
            out["who"] = ", ".join(w[:2])
    return out


def open_slots(state: Dict[str, Any]) -> List[str]:
    s = state.get("slots") or {}
    out = []
    if not s.get("product") and not s.get("link"):
        out.append("product")
    if not s.get("who") or not s.get("markets"):
        out.append("audience")
    if not s.get("compare"):
        out.append("compare")
    if s.get("budget_invalid"):
        out.append("budget")
    return out


def open_fields(state: Dict[str, Any]) -> int:
    s = state.get("slots") or {}
    return sum(1 for ok in (s.get("product") or s.get("link"), s.get("who"), s.get("markets"), s.get("compare")) if not ok)


def form_fields(state: Dict[str, Any], defaults: Dict[str, str]) -> List[Dict[str, Any]]:
    s = state.get("slots") or {}
    rows = [("product", "Product: name and one line about it", "textarea", s.get("product") or state.get("guess") or "", True),
            ("link", "Link (optional)", "text", s.get("link") or "", False),
            ("who", "Who the buyers are", "text", s.get("who") or defaults.get("who") or DEFAULT_WHO, True),
            ("markets", "Countries", "text", s.get("markets") or defaults.get("markets") or "", True),
            ("compare", "What to compare", "text", s.get("compare") or DEFAULT_COMPARE, True),
            ("size", "Simulated people", "number", s.get("size") or str(DEFAULT_SIZE), True),
            ("budget", "Budget cap in US dollars", "number", s.get("budget") or str(DEFAULT_BUDGET), True)]
    return [{"name": f"gather.{n}", "label": label, "type": t, "required": req, "value": v} for n, label, t, v, req in rows]


def from_form(state: Dict[str, Any], values: Dict[str, Any]) -> None:
    s = state.setdefault("slots", {})
    for key in ("product", "link", "who", "markets", "compare", "size", "budget"):
        v = values.get(f"gather.{key}")
        if v in (None, ""):
            continue
        if key == "budget":
            value = parse_budget(str(v), bare=True)
            if value is None:
                s["budget_invalid"] = str(v).strip()[:40]
                s.pop("budget", None)
            else:
                _set_budget(s, value)
            continue
        s[key] = str(v).strip()[:600]


def questions(state: Dict[str, Any], defaults: Dict[str, str]) -> Tuple[str, List[str], List[str]]:
    """(message, chips, asked slots): the next one or two questions."""
    slots = state.get("slots") or {}
    todo = open_slots(state)
    if "product" in todo:
        guess = state.get("guess")
        if guess:
            return (f"Is this for {guess}? A link to the product works too.",
                    [f"Yes, {guess}", "Something else", "Fill a form"], ["product"])
        return ("What's the product? A name and one line about it, or a link.",
                ["Fill a form", "Use defaults"], ["product"])
    if "budget" in todo:
        bad = slots.get("budget_invalid")
        return (f"A budget of ${bad} is outside what one plan can cap ($0.50 to $1,000). What cap should I use?",
                ["$5", "$10", "$50"], ["budget"])
    asks, chips, asked = [], [], []
    if "audience" in todo:
        if slots.get("markets") and not slots.get("who"):
            where = slots["markets"]
            asks.append(f"Who in {where} should the simulated buyers be?")
            chips += [f"{(defaults.get('who') or DEFAULT_WHO).capitalize()} in {where}", f"Parents in {where}", f"Students in {where}"]
        elif slots.get("who") and not slots.get("markets"):
            asks.append(f"Which countries should the {slots['who']} live in?")
            chips += [defaults.get("markets") or "United States", "India and Kenya", "US and UK"]
        else:
            d = f"{(defaults.get('who') or DEFAULT_WHO).capitalize()} in {defaults.get('markets') or 'India and Kenya'}"
            asks.append("Who should the simulated buyers be, and where?")
            chips += [d, "Parents in the US", "Students in the UK"]
        asked.append("audience")
    if "compare" in todo:
        asks.append("What should they compare?")
        chips += ["Overall appeal", "Two prices", "Two headlines"]
        asked.append("compare")
    if len(asked) == 2:
        # one chip answers both questions: the suggested audience with each of two common comparisons
        chips = [f"{chips[0]}, overall appeal", f"{chips[0]}, two prices", chips[1]]
    chips = list(dict.fromkeys(chips))[:3] + ["Use defaults"]         # the chat shows four chips at most
    if len(asks) == 2:
        msg = f"Two quick questions. {asks[0]} And {asks[1][0].lower() + asks[1][1:]}"
    else:
        msg = asks[0] if asks else ""
    return msg, chips, asked


def goal(state: Dict[str, Any]) -> Tuple[str, float, Dict[str, str]]:
    s = dict(state.get("slots") or {})
    s.setdefault("budget", str(DEFAULT_BUDGET))
    s.setdefault("size", str(DEFAULT_SIZE))
    s.setdefault("compare", DEFAULT_COMPARE)
    budget = parse_budget(str(s["budget"]), bare=True)      # set only through _set_budget, so already in range
    if budget is None or not MIN_BUDGET <= budget <= MAX_BUDGET:
        budget = float(DEFAULT_BUDGET)
    try:
        size = max(5, min(int(float(re.sub(r"[^\d.]", "", s["size"]) or DEFAULT_SIZE)), 500))
    except ValueError:
        size = DEFAULT_SIZE
    product = s.get("product") or "the product"
    if s.get("link"):
        product += f" ({s['link']})"
    text = (f"Run a market test for {product} with {size} simulated people: {s.get('who') or DEFAULT_WHO} in "
            f"{s.get('markets') or 'United States'}. Compare {s['compare']}. Keep spend under ${budget:g}. "
            "Then show the results.")
    if state.get("request"):
        text += f" The user's request: {state['request'][:600]}"
    return text, budget, {**s, "size": str(size), "budget": f"{budget:g}"}


def start(text: str, *, runs, project, profile, files) -> Dict[str, Any]:
    state = {"active": True, "slots": {}, "asked": [], "rounds": 0, "request": (text or "")[:2000]}
    state["guess"] = guess_product(runs=runs, project=project, profile=profile, files=files)
    absorb(state, text)
    if files and not state["slots"].get("product"):
        state["slots"]["product"] = state["guess"] or files[0].get("name")
    if isinstance(project, dict) and project.get("description"):
        absorb(state, str(project["description"]))
    return state


def step(state: Dict[str, Any], reply: Optional[str], *, runs, profile) -> Dict[str, Any]:
    """Advance one turn. Returns {kind: ask, message, chips} | {kind: form, fields} | {kind: done, goal, budget}."""
    defaults = smart_defaults(runs, profile)
    if reply is not None:
        if V.is_phrase(reply, V.CONTINUE):
            reply = None                     # "continue" is not an answer: ask the open question again
            state["rounds"] = max(0, int(state.get("rounds") or 0) - 1)
        elif V.is_phrase(reply, FORM_WORDS):
            return {"kind": "form", "fields": form_fields(state, defaults)}
    if reply is not None:
        if V.is_phrase(reply, V.DEFAULTS) or re.search(r"\b(use|go with) (the )?defaults?\b", fold(reply)):
            use_defaults(state, defaults)
        elif fold(reply).strip() in ("something else", "no", "nope", "other"):
            state["guess"] = None
            state["asked"] = ["product"]
            return {"kind": "ask", "message": "What's the product then? A name and one line, or a link.",
                    "chips": ["Fill a form"], "asked": ["product"]}
        else:
            absorb(state, reply, asked=state.get("asked") or [])
    todo = open_slots(state)
    if todo and state.get("rounds", 0) >= MAX_ROUNDS:
        use_defaults(state, defaults)
        todo = []
    if not todo:
        state["active"] = False
        text, budget, slots = goal(state)
        return {"kind": "done", "goal": text, "budget": budget, "slots": slots}
    if state.get("rounds", 0) == 0 and not state.get("guess") and open_fields(state) >= FORM_AT:
        return {"kind": "form", "fields": form_fields(state, defaults)}
    msg, chips, asked = questions(state, defaults)
    state["asked"] = asked
    state["rounds"] = int(state.get("rounds") or 0) + 1
    return {"kind": "ask", "message": msg, "chips": chips, "asked": asked}
