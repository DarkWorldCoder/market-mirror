"""[routing] Per-chat conversation context: what the chat is about right now, so short follow-ups and references
resolve without the model guessing.

The state is small JSON. The server returns it with every turn (``done.context_state``), the browser keeps it in the
conversation record and sends it back with the next message; the in-process session keeps a copy for when the
browser does not. Fields:

* ``run`` / ``runs_shown``: the run in focus and the last pair shown side by side.
* ``person``: the last simulated person asked ({id, name, run, simulation_id}).
* ``segment``, ``country``, ``objection``: the last ones mentioned or filtered on.
* ``last_request`` {text, answered}, ``last_answer``, ``last_route``, ``last_tools``: the previous turn.
* ``options``: the last list the user could pick from (suggestion chips, a run picker), for "the second one".
* ``pending`` {id, kind, title}: an approval card still open. ``plan`` {id, goal}: the last Autopilot plan.
* ``gather``: an Autopilot-with-gather in progress (see gather.py).
* ``digest``: one short line per earlier turn, the rolling summary of a long chat.

Everything read back from the browser is untrusted: it is checked and trimmed here, and it only ever chooses
between saved runs and free reads; spend still needs the user's approval on a card.
"""
from __future__ import annotations

import copy
import re
import unicodedata
from typing import Any, Dict, List, Optional

MAX_DIGEST = 40
DIGEST_CHARS = 140
KEEP_VERBATIM = 12            # messages kept word for word; older turns are summarised
MAX_STATE_CHARS = 16000

EMPTY: Dict[str, Any] = {"run": None, "runs_shown": [], "person": None, "segment": None, "country": None,
                         "objection": None, "options_src": "model", "last_request": None, "last_answer": None, "last_route": None,
                         "last_tools": [], "options": [], "pending": None, "plan": None, "gather": None,
                         "digest": [], "turns": 0}


def _s(value: Any, limit: int = 200) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = "".join(c for c in value if c == "\n" or ord(c) >= 32).strip()
    return value[:limit] or None


def clean(raw: Any) -> Dict[str, Any]:
    """A context state from the browser, bounded and typed; anything odd is dropped."""
    out = copy.deepcopy(EMPTY)
    if not isinstance(raw, dict):
        return out
    out["run"] = _s(raw.get("run"))
    shown = raw.get("runs_shown")
    if isinstance(shown, list):
        out["runs_shown"] = [r for r in (_s(x) for x in shown[:2]) if r]
    p = raw.get("person")
    if isinstance(p, dict) and isinstance(p.get("id"), int) and 0 <= p["id"] < 10_000_000:
        out["person"] = {"id": p["id"], "name": _s(p.get("name"), 120), "run": _s(p.get("run")),
                         "simulation_id": _s(p.get("simulation_id"), 120)}
    for key in ("segment", "country", "objection", "last_answer"):
        out[key] = _s(raw.get(key), 600 if key == "last_answer" else 120)
    lr = raw.get("last_request")
    if isinstance(lr, dict) and _s(lr.get("text"), 4000):
        out["last_request"] = {"text": _s(lr.get("text"), 4000), "answered": bool(lr.get("answered"))}
    lroute = raw.get("last_route")
    if isinstance(lroute, dict):
        out["last_route"] = {k: _s(lroute.get(k), 200) for k in ("kind", "intent", "tool", "label") if _s(lroute.get(k))}
        if isinstance(lroute.get("arguments"), dict) and len(str(lroute["arguments"])) < 2000:
            out["last_route"]["arguments"] = copy.deepcopy(lroute["arguments"])
    out["last_tools"] = [t for t in (_s(x, 60) for x in (raw.get("last_tools") or [])[:8]) if t] \
        if isinstance(raw.get("last_tools"), list) else []
    out["options"] = [o for o in (_s(x, 300) for x in (raw.get("options") or [])[:8]) if o] \
        if isinstance(raw.get("options"), list) else []
    # who wrote the options: only "server" chips run on a typed yes; anything else (or unknown) asks first
    out["options_src"] = raw.get("options_src") if raw.get("options_src") in ("server", "model", "run") else "model"
    pend = raw.get("pending")
    if isinstance(pend, dict) and _s(pend.get("id"), 40):
        out["pending"] = {"id": _s(pend.get("id"), 40), "kind": _s(pend.get("kind"), 40), "title": _s(pend.get("title"), 200),
                          "tool": _s(pend.get("tool"), 60)}
    plan = raw.get("plan")
    if isinstance(plan, dict) and _s(plan.get("id"), 40):
        out["plan"] = {"id": _s(plan.get("id"), 40), "goal": _s(plan.get("goal"), 1000)}
    g = raw.get("gather")
    if isinstance(g, dict):
        slots = g.get("slots") if isinstance(g.get("slots"), dict) else {}
        out["gather"] = {"active": bool(g.get("active")),
                         "slots": {k: _s(v, 600) for k, v in slots.items() if isinstance(k, str) and len(k) < 30 and _s(v, 600)},
                         "asked": [a for a in (_s(x, 30) for x in (g.get("asked") or [])[:6]) if a]
                         if isinstance(g.get("asked"), list) else [],
                         "rounds": int(g.get("rounds") or 0) if isinstance(g.get("rounds"), int) else 0,
                         "request": _s(g.get("request"), 2000)}
    digest = raw.get("digest")
    if isinstance(digest, list):
        out["digest"] = [d for d in (_s(x, DIGEST_CHARS * 2 + 10) for x in digest[-MAX_DIGEST:]) if d]
    out["turns"] = raw.get("turns") if isinstance(raw.get("turns"), int) and raw["turns"] >= 0 else 0
    return out


def merge(server: Optional[Dict[str, Any]], browser: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The browser's copy wins when it is at least as far along (it survives restarts); else the server's."""
    b = clean(browser) if browser else None
    s = clean(server) if server else None
    if b and (not s or b["turns"] >= s["turns"]):
        return b
    return s or copy.deepcopy(EMPTY)


def _one_line(text: str, limit: int = DIGEST_CHARS) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def record_turn(ctx: Dict[str, Any], request: str, answer: str, *, answered: bool) -> None:
    """After a turn: remember the request and the answer, and add one line to the rolling summary."""
    ctx["turns"] = int(ctx.get("turns") or 0) + 1
    ctx["last_request"] = {"text": _one_line(request, 4000), "answered": bool(answered)}
    if answer:
        ctx["last_answer"] = _one_line(answer, 600)
    line = f"user: {_one_line(request)}"
    if answer:
        line += f" | answer: {_one_line(answer)}"
    elif not answered:
        line += " | (no answer yet)"
    ctx["digest"] = [*(ctx.get("digest") or []), line][-MAX_DIGEST:]


def complete_turn(ctx: Dict[str, Any], answer: str, *, answered: bool) -> None:
    """A paused turn finished after the user's answer: complete its request and its summary line."""
    lr = ctx.get("last_request") or {}
    lr["answered"] = bool(answered or lr.get("answered"))
    ctx["last_request"] = lr
    if answer:
        ctx["last_answer"] = _one_line(answer, 600)
        digest = list(ctx.get("digest") or [])
        if digest:
            line = digest[-1].replace(" | (no answer yet)", "")
            if " | answer: " not in line:
                line += f" | answer: {_one_line(answer)}"
            digest[-1] = line
            ctx["digest"] = digest


def summary_lines(ctx: Dict[str, Any], history_len: int) -> List[str]:
    """Earlier turns that fell out of the verbatim window, as the rolling summary (oldest first)."""
    digest = ctx.get("digest") or []
    kept = min(int(history_len or 0), KEEP_VERBATIM)
    earlier_turns_in_window = max(0, (kept - 1) // 2)     # the last message is the current request
    return digest[: max(0, len(digest) - earlier_turns_in_window)]


def trim_history(messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """The messages kept word for word: the last KEEP_VERBATIM, starting on a user message."""
    if len(messages) <= KEEP_VERBATIM:
        return list(messages)
    out = list(messages[-KEEP_VERBATIM:])
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out or list(messages[-1:])


def describe(ctx: Dict[str, Any], runs: List[Dict[str, Any]], history_len: int) -> str:
    """The compact context summary the agent reads every turn."""
    titles = {r.get("name"): r.get("title") or r.get("name") for r in runs or []}
    parts = []
    if ctx.get("run"):
        parts.append(f"run in focus: {ctx['run']} ({titles.get(ctx['run'], 'saved run')})")
    if ctx.get("runs_shown"):
        parts.append("last runs shown side by side: " + " and ".join(ctx["runs_shown"]))
    p = ctx.get("person")
    if p:
        parts.append(f"last person asked: {p.get('name') or 'person'} (simulated person {p['id']}) in run {p.get('run')}")
    for key in ("segment", "country", "objection"):
        if ctx.get(key):
            parts.append(f"last {key}: {ctx[key]}")
    if ctx.get("last_tools"):
        parts.append("last tools: " + ", ".join(ctx["last_tools"]))
    lr = ctx.get("last_request")
    if lr:
        parts.append(f"previous request{' (never answered)' if not lr.get('answered') else ''}: {_one_line(lr['text'], 300)}")
    if ctx.get("pending"):
        parts.append(f"open card waiting for the user: {ctx['pending'].get('title') or ctx['pending'].get('kind')}")
    if ctx.get("plan"):
        parts.append(f"last Autopilot plan: {_one_line(ctx['plan'].get('goal') or '', 200)}")
    earlier = summary_lines(ctx, history_len)
    if earlier:
        parts.append("earlier in this chat (summary, oldest first):\n  - " + "\n  - ".join(earlier[-20:]))
    return "\n".join(f"- {p}" for p in parts)


def fold(text: str) -> str:
    """Lower case without accents, for matching."""
    text = unicodedata.normalize("NFKD", text or "")
    # only Latin accents (U+0300-U+036F) go; Devanagari and other scripts keep their marks
    return "".join(c for c in text if not 0x300 <= ord(c) <= 0x36F).lower()


def size_ok(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Keep the stored state under its size budget by dropping the oldest summary lines."""
    import json
    while len(json.dumps(ctx, default=str)) > MAX_STATE_CHARS and ctx.get("digest"):
        ctx["digest"] = ctx["digest"][1:]
    return ctx
