"""[routing] The routing step before the chat agent's model loop. Every turn, in order:

1. **Follow-ups and references.** Short replies ("continue", "yes", "the second one", "same for Kenya", "why?") and
   references ("ask her", "this run", "compare them", "the objection") are resolved against the chat's context state
   (context.py) before anything else. A structured draft "Ask <name> (simulated person N) from <run>: <question>"
   parses into the ask call directly, so it never reaches a model turn that lost its target.
2. **Free intents.** A deterministic matcher answers "show results", "who said no", "objections by country",
   "people in Kenya", "world map", "compare with last run", "what's my spend" and the like from saved files, with no
   model call.
3. **Context resolution.** The run the message is about: a name or brand in the text, "this run", the last two
   runs, the run open in the chat, the run last talked about. When several runs fit equally, one quick picker card
   asks instead of guessing.
4. **Autopilot.** A new simulation or a multi-step request ("test two prices on parents in Kenya and tell me which
   wins") goes to the gather step (gather.py) and then to the Autopilot plan card with one approval.
5. **Shortlist.** Everything else gets a ranked shortlist of tools built from the registry at runtime (BM25 over
   each tool's routing guide, fused with local fastembed similarity when available). The model chooses from it.

Nothing here spends: spend is still approved on a card, and ``tools.refusal()`` still applies when a call runs.
"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import gather as G, guides, tools as T, vocab as V
from .context import fold

SHORTLIST = 8
CONFIRM_KINDS = ("autopilot", "gather", "direct", "clarify")    # a picked suggestion that leads here asks first
MAX_PICKER = 6
NOT_RANKED = ("ask_user", "switch_phase")          # always offered, never ranked
NEVER_SHORTLISTED = ("cli",)                       # raw commands: offered only when pinned in the Tools picker

# ---------------------------------------------------------------------------------------------------- registry


def registry(names: Optional[Iterable[str]] = None, schemas: Optional[Dict[str, Dict[str, Any]]] = None,
             classify=None) -> Dict[str, Dict[str, Any]]:
    """Every tool the agent may call right now, with its routing text. Built at runtime, so a tool another branch adds
    to tools.MCP_TOOLS / tools.APP_TOOLS (or a mock registry in tests) is ranked without changes here."""
    schemas = schemas or {}
    classify = classify or (lambda n: T.classify(n, {})["cost"])
    names = list(dict.fromkeys(names if names is not None else T.all_tools()))
    out = {}
    for name in names:
        if name in NOT_RANKED:
            continue
        schema = T.APP_TOOLS.get(name) or schemas.get(name) or {}
        try:
            cost = classify(name)
        except Exception:  # noqa: BLE001 - a tool with an odd classifier still ranks
            cost = T.FREE
        out[name] = {"name": name, "title": guides.title(name), "cost": cost,
                     "text": guides.search_text(name, str(schema.get("description") or ""))}
    return out


# ---------------------------------------------------------------------------------------------------- ranking

_STOP = set("a an the to of for in on at and or is are was were be do does did i me my we our you your it its this that "
            "these those with from by about can could would should please show me what how who".split())


def _stem(tok: str) -> str:
    for suf in ("ings", "ing", "ies", "es", "s"):
        if len(tok) > len(suf) + 3 and tok.endswith(suf):
            return tok[: -len(suf)] + ("y" if suf == "ies" else "")
    return tok


def _terms(text: str) -> List[str]:
    toks = V.fix_typos(re.findall(r"[\w]+", fold(text)))
    return [_stem(t) for t in toks if t not in _STOP and len(t) > 1]


class Index:
    """BM25 over the registry's routing texts, plus optional embeddings fused by reciprocal rank."""

    def __init__(self, reg: Dict[str, Dict[str, Any]], embedder=None):
        self.names = list(reg)
        self.docs = [_terms(reg[n]["text"]) for n in self.names]
        self.df = Counter(t for d in self.docs for t in set(d))
        self.avg = sum(len(d) for d in self.docs) / max(1, len(self.docs))
        self.tf = [Counter(d) for d in self.docs]
        self.embedder, self.vectors = embedder, None
        if embedder is not None:
            try:
                self.vectors = embedder.embed([reg[n]["text"][:600] for n in self.names])
            except Exception:  # noqa: BLE001 - keyword ranking is the fallback
                self.vectors = None

    def bm25(self, text: str, k1: float = 1.2, b: float = 0.6) -> List[Tuple[str, float]]:
        q = _terms(text)
        n = len(self.docs)
        scores = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            for t in q:
                if t not in tf:
                    continue
                idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(self.docs[i]) / self.avg))
            scores.append((self.names[i], s))
        return sorted(scores, key=lambda x: -x[1])

    def rank(self, text: str) -> List[Tuple[str, float, str]]:
        """(tool, score, why) best first."""
        kw = self.bm25(text)
        if not self.vectors:
            return [(n, s, "keywords") for n, s in kw]
        try:
            qv = self.embedder.embed([text], query=True)
        except Exception:  # noqa: BLE001
            qv = None
        if not qv:
            return [(n, s, "keywords") for n, s in kw]
        import numpy as np
        sims = [(self.names[i], float(np.dot(qv[0], v)) if v is not None else -1.0) for i, v in enumerate(self.vectors)]
        sem = sorted(sims, key=lambda x: -x[1])
        fused: Dict[str, float] = {}
        for ranking in ([n for n, s in kw if s > 0], [n for n, _ in sem]):
            for r, name in enumerate(ranking):
                fused[name] = fused.get(name, 0.0) + 1.0 / (60 + r + 1)
        return [(n, s, "keywords and meaning") for n, s in sorted(fused.items(), key=lambda x: -x[1])]


_INDEX_LOCK = threading.Lock()
_INDEX_CACHE: Dict[Tuple, Index] = {}


def index_for(reg: Dict[str, Dict[str, Any]], embedder=None) -> Index:
    key = (tuple(sorted(reg)), id(embedder) if embedder is not None else None)
    with _INDEX_LOCK:
        idx = _INDEX_CACHE.get(key)
        if idx is None:
            idx = _INDEX_CACHE[key] = Index(reg, embedder)
        return idx


def default_embedder():
    """The local fastembed model when it is already loaded in this process (graph search loads it) or when
    MM_ROUTER_EMBEDDINGS=on; otherwise None, and ranking stays on BM25 so a chat turn never waits for a download."""
    import os
    try:
        from ...utils.embeddings import get_default_embedder
        emb = get_default_embedder()
        if emb is None or not emb.available:
            return None
        wanted = str(os.environ.get("MM_ROUTER_EMBEDDINGS") or "").lower() in ("1", "on", "true", "yes")
        return emb if wanted or getattr(emb, "_model", None) is not None else None
    except Exception:  # noqa: BLE001
        return None


# intent words that pull one tool to the front whatever BM25 says (requests the eval set showed are easy to miss)
HINTS: Sequence[Tuple[str, Tuple[str, ...]]] = (
    (r"\bfocus group|\bgroup discussion|\bgrupo focal|\bgroupe de discussion|\b(get|put|bring|gather)\b.{0,40}\b(in a room|together|round a table|around a table)\b|"
     r"\b(discuss|debate|talk through|talk about)\b.{0,40}\b(price|pricing|offer|idea|product|ad|ads|it|this)\b", ("ask_buyers",)),
    (r"^(ask|pregunta|preguntale|demande|frag)\b|\bask (him|her|them|the buyers|the people|people|buyers|\w+ about)\b", ("ask_buyers",)),
    (r"\b\d+\s*(vs|versus|or)\s*\$?\d+\b|\bpric\w* (test|check)|\bwhich price\b|\bprecio|\bprix\b|\bpreis", ("run_test",)),
    (r"\b(what|which) should (i|we) test|\bnext test|\btest next|\bwhat next|\bnext step|\bwhat now", ("advise", "ideas")),
    (r"\bscreenshot|\bfive.second|\bfirst.click", ("page_test",)),
    (r"\blanding page\b|\bwebsite\b|\bhomepage\b|\bsign ?up (flow|page)|\bcheckout\b", ("website_test", "page_test")),
    (r"\bemail|\bsubject line|\bnewsletter", ("email_test",)),
    (r"\bpitch\b|\bsales (call|script)|\bcold call", ("pitch",)),
    (r"\bwhat do (people|users|customers) say|\breddit\b|\bapp store\b|\bhacker news\b|\bonline reviews?\b", ("research",)),
    (r"^(preview|open|visit|look at)\s+\S+\.\w{2,}|\bhttps?://", ("browse_page", "understand")),
    (r"\bga4\b|\bgoogle analytics\b|\bposthog\b", ("analytics_audience",)),
    (r"\bab test|\ba/b\b|\bsignifican", ("ab_test",)),
    (r"\bforecast|\bpredict|\bexpect\b.*\b(ctr|roi|cpl|cpa)\b|\bhow many (sign ?ups|sales)", ("predict",)),
    (r"\bhow many\b|\bcount\b|\bbreakdown\b|\bshare of\b", ("run_query", "results")),
    (r"\bwho (mentioned|talked about|said .+ about)|\bquotes? about|\bwhat did (people|they) say about", ("run_search", "open_view")),
    (r"\bwho influenced|\bcommunit(y|ies)\b|\btalked to whom", ("run_graph", "open_view")),
    (r"\bdesign (an |the )?audience|\bbuild (an |the )?audience|\bcreate (an |the )?audience", ("design_audience",)),
    (r"\breal (survey )?answers|\bcalibrat", ("calibrate",)),
    (r"\bimport\b.*\bads?\b|\bads? export", ("ads_import", "creative_metrics")),
    (r"\bcompetitor ads|\bad library|\bad patterns", ("ad_patterns",)),
    (r"\bis (it|everything|mm|marketmirror) (working|set up|ready)|\bhealth check|\bsomething.{0,10}broken", ("doctor",)),
    (r"\bwhy\b", ("results", "read_run_file", "run_search")),
)


def shortlist(text: str, reg: Dict[str, Dict[str, Any]], *, k: int = SHORTLIST, pins: Sequence[str] = (),
              blocks: Sequence[str] = (), embedder=None, extra_hints: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """The ranked tools the model chooses from: pins first, then hints, then BM25 (+ embeddings); blocks removed."""
    blocked = set(blocks)
    idx = index_for(reg, embedder)
    ranked = idx.rank(text)
    out: List[Dict[str, Any]] = []

    def add(name, score, why):
        if name in NEVER_SHORTLISTED and name not in pins:
            return
        if name in reg and name not in blocked and all(o["tool"] != name for o in out):
            out.append({"tool": name, "score": round(float(score), 4), "why": why, "cost": reg[name]["cost"],
                        "title": reg[name]["title"]})

    for p in pins:
        add(p, 99, "pinned in the Tools picker")
    t = fold(text)
    for pattern, tools in HINTS:
        if re.search(pattern, t):
            for name in tools:
                add(name, 50, "matched the request")
    for name in extra_hints:
        add(name, 40, "follows the previous turn")
    for name, score, why in ranked:
        if score <= 0 and len(out) >= 3:
            break
        add(name, score, f"ranked on {why}")
        if len(out) >= k + len(pins):
            break
    return out[: max(k, len(pins))]


# ---------------------------------------------------------------------------------------------------- runs


# words in run names that are also request words ("csca_meta_results" is not named by "show results")
RUN_GENERIC = frozenset(("run", "runs", "test", "tests", "experiment", "simulation", "one", "market", "person", "people", "check",
                         "results", "result", "report", "reports", "mixed", "small", "full", "fast", "launch", "ads", "meta"))


_PLACE_WORDS = frozenset(w for alias in V.COUNTRIES for w in alias.split())
_WHO_WORDS = frozenset(w for who in V.WHO for w in re.findall(r"[a-z]+", who))


def _run_terms(r: Dict[str, Any]) -> List[str]:
    """Distinctive words of a run's name and title. Request words, countries and audience words are left out:
    "show people in Kenya" is about the open run's Kenyans, not about a run called acme_kenya_pilot."""
    return [t for t in re.findall(r"[a-z0-9]+", fold(f"{r.get('name', '')} {r.get('title') or ''}"))
            if t not in _STOP and t not in RUN_GENERIC and t not in V.VOCAB and t not in _PLACE_WORDS
            and t not in _WHO_WORDS]


def match_runs(text: str, runs: List[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], int]]:
    """Runs named in the text, best first: exact run name, then distinctive words of the name or title."""
    t = fold(text)
    words = set(re.findall(r"[a-z0-9]+", t))
    out = []
    for r in runs:
        name = fold(str(r.get("name") or ""))
        score = 0
        if name and re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", t):
            score += 10
        title = fold(str(r.get("title") or ""))
        if title and len(title) > 3 and title in t:
            score += 8
        for term in set(_run_terms(r)):
            if term in words and (len(term) > 2 or term.startswith("v")):
                score += 3 if re.fullmatch(r"v\d+", term) else 2
        if score:
            out.append((r, score))
    return sorted(out, key=lambda x: -x[1])


def run_by_label(label: str, runs: List[Dict[str, Any]], prefer: Sequence[Optional[str]] = ()) -> Optional[Dict[str, Any]]:
    """The run behind a shortened card label ("Fitloop, one 3,000-person mar…"). Card labels cut a title at its first
    colon, so two runs can share one; the run open in the chat (or in context) wins among those that fit."""
    lab = fold(label).strip().rstrip("…").rstrip(".").strip()
    if not lab:
        return None
    by_name = {r.get("name"): r for r in runs}
    for name in prefer:
        r = by_name.get(name)
        if r and any(c and (c == lab or c.startswith(lab)) for c in (fold(str(r.get("title") or "")), fold(str(name)))):
            return r
    for r in runs:
        for cand in (r.get("title"), r.get("name")):
            c = fold(str(cand or ""))
            if c and (c == lab or c.startswith(lab) or lab.startswith(c)):
                return r
    best = match_runs(label, runs)
    return best[0][0] if best and (len(best) == 1 or best[0][1] > best[1][1]) else None


THIS = re.compile(r"\b(this|that|the same|current|open) (run|test|experiment|simulation|one)\b|\bit\b", re.I)
LAST = re.compile(r"\b(last|latest|newest|most recent|recent) (run|test|experiment|simulation|one)\b", re.I)
LAST_TWO = re.compile(r"\b(last|latest|recent) (two|2)\b|\btwo (latest|last|most recent)\b|\b(last|latest) (runs|experiments|tests)\b", re.I)
THEM = re.compile(r"\b(them|both|these two|those two|the two)\b", re.I)
PREVIOUS = re.compile(r"\b(with|to|against|vs\.?|versus) (the |my )?(last|previous|prior|earlier|other|old|older) "
                      r"(run|one|test|experiment|simulation|version)?\b|\bprevious (run|one|test)\b|\blast time\b", re.I)


def resolve_run(text: str, runs: List[Dict[str, Any]], *, open_run: Optional[str], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """{run, source} or {ambiguous: [run names]} or {run: None, source: 'none'}."""
    names = [r.get("name") for r in runs]
    named = match_runs(text, runs)
    if named:
        top = [r for r, s in named if s == named[0][1]]
        if len(top) == 1:
            return {"run": top[0]["name"], "source": "named in the message"}
        for pick, why in ((open_run, "open in this chat"), (ctx.get("run"), "the run in context")):
            if pick in [r["name"] for r in top]:
                return {"run": pick, "source": f"named in the message and {why}"}
        if LAST.search(text):
            return {"run": top[0]["name"], "source": "the latest of the runs named"}
        return {"ambiguous": [r["name"] for r in top][:MAX_PICKER]}
    if THIS.search(text) and (ctx.get("run") in names or open_run in names):
        return {"run": ctx.get("run") if ctx.get("run") in names else open_run, "source": "the run in context"}
    if LAST.search(text) and runs:
        return {"run": runs[0]["name"], "source": "the latest run"}
    if open_run in names:
        return {"run": open_run, "source": "open in this chat"}
    if ctx.get("run") in names:
        return {"run": ctx["run"], "source": "the run last talked about"}
    if len(runs) == 1:
        return {"run": runs[0]["name"], "source": "the only saved run"}
    if not runs:
        return {"run": None, "source": "none"}
    return {"ambiguous": names[:MAX_PICKER]}


def _by(runs: List[Dict[str, Any]], name: str) -> Dict[str, Any]:
    return next((r for r in runs if r.get("name") == name), {})


def _family(r: Dict[str, Any]) -> str:
    """The project, else the product: the first word of the title or the run name without its version suffix."""
    if r.get("project"):
        return "project:" + str(r["project"])
    stem = re.sub(r"([_-]?(v\d+|\d+|attempt\d*|copy|retry|final|draft|test|run|sonnet|haiku|opus|mixed|small|full|fast))+$", "",
                  fold(str(r.get("name") or "")))
    word = (re.findall(r"[a-z0-9]+", fold(str(r.get("title") or ""))) or [""])[0]
    return "product:" + (word or stem.split("_")[0])


def previous_of(focus: str, runs: List[Dict[str, Any]]) -> Optional[str]:
    """The newest run older than `focus` in the same project or product (runs are newest first), or None."""
    names = [r.get("name") for r in runs]
    if focus not in names:
        return None
    fam = _family(_by(runs, focus))
    for r in runs[names.index(focus) + 1:]:
        if _family(r) == fam:
            return r["name"]
    return None


def resolve_pair(text: str, runs: List[Dict[str, Any]], *, open_run: Optional[str], ctx: Dict[str, Any]) -> Dict[str, Any]:
    names = [r.get("name") for r in runs]
    if len(runs) < 2:
        return {"runs": None, "source": "fewer than two runs"}
    shown = [r for r in ctx.get("runs_shown") or [] if r in names]
    if THEM.search(text) and len(shown) == 2:
        return {"runs": shown, "source": "the two runs just shown"}
    named = [r["name"] for r, _ in match_runs(text, runs)]
    if len(named) >= 2 and not LAST_TWO.search(text):
        return {"runs": named[:2], "source": "named in the message"}
    if LAST_TWO.search(text):
        return {"runs": names[:2], "source": "the last two runs"}
    focus = named[0] if named else open_run if open_run in names else ctx.get("run") if ctx.get("run") in names else None
    if focus:
        if PREVIOUS.search(text) or not named or len(named) == 1:
            other = previous_of(focus, runs)
            if other:
                return {"runs": [focus, other], "source": "the run in focus and the one before it on the same product"}
            same = [r["name"] for r in runs if r["name"] != focus and _family(r) == _family(_by(runs, focus))]
            return {"focus": focus, "ambiguous": (same or [n for n in names if n != focus])[:MAX_PICKER]}
    if len(shown) == 2:
        return {"runs": shown, "source": "the two runs just shown"}
    return {"runs": names[:2], "source": "the last two runs"}


# ---------------------------------------------------------------------------------------------------- free intents

SHOW = re.compile(r"^(show|open|view|see|display|list|give me|let me see|pull up|bring up|take me to|go to|what are|what were|"
                  r"what was|what's|whats|what is|which|who|where|how did|how much|how many|muestra|mostrar|montre|afficher|zeig|dikhao|"
                  r"दिखाओ|compare|comparar|comparer|vergleich)\b", re.I)
ACTION = re.compile(r"\b(re)?run (a|an|another|new|it|again|this|my|the (test|simulation))\b|^run\b|\bsimulat\w*|\btest\w*\b|"
                    r"\bask\b|\bplan\b|\blaunch\w*|\bdesign\b|\bbuild\b|\bcreate\b|\banaly[sz]e\b|\bresearch\b|\brehearse\b|"
                    r"\bcalibrat\w*|\bpredict\w*|\bforecast\w*|\bfocus group|\bshould (i|we)\b|\btry\b|\bimport\b|\bupload\b|"
                    r"\bpitch\b|\bstudy\b|\bis my\b|\bpreview\b|\bwhy\b|\bhow can\b|\bimprove\b|\bfix\b|\bwrite\b|\bdraft\b|"
                    r"\binfluenc\w*|\bwhom\b|\bmake\b|\bgenerate\b|\bprepare\b|\bset up\b|\bstart\b|\badd\b|\bchange\b|\bedit\b|\bdelete\b|\bsend\b|"
                    r"\b\d+\s*(vs|versus)\s*\d+\b|\bwhat (do|did|does) (people|they|users|customers|anyone) (say|think)\b", re.I)

WORKSPACE_INTENTS = (
    ("spend", r"\bspen(d|t|ding)\b|\bhow much (did|have|has) (i|we|that|it|this|everything|they|the \w+)\b|\bcosts? so far\b|"
              r"\b(did|has|have) (that|it|this|everything) cost\b|\bcost (me|us)\b|\bmy bill\b|\bgasto|\bdépense", "spend", "Spend"),
    ("connectors", r"\bconnect(ors?|ions?|ed)?\b|\bintegrations?\b|\bhook up\b|\blink my\b|\bconectar|\bconnecter", "connectors", "Connections"),
    ("projects", r"\bprojects?\b|\bproyectos?\b|\bprojets?\b", "projects", "Projects"),
    ("skills", r"\bskills?\b", "skills", "Skills"),
    ("settings", r"\bsettings\b|\bwhich models?\b|\bmy models?\b|\bconfiguraci", "settings_summary", "Settings"),
    ("dashboard_map", r"\b(audience|buyers|people) (map )?across (all )?(my )?runs\b|\bdashboard map\b", "dashboard_map", "Audience across runs"),
    ("insights", r"\binsights?\b|\bdashboard\b|\boverview\b", "insights", "Insights"),
)

RUN_INTENTS = (
    ("objections", r"\bobjections?\b|\bsaid no\b|\bsay(ing)? no\b|\bwalk(ed)? away\b|\bdid(n'?t| not) buy\b|"
                   r"\bwould(n'?t| not) buy\b|\bholding back\b|\bhold(s)? (them |people )?back\b|\bwhy not buy\b|"
                   r"\bobjeciones\b|\bobjeções\b|\beinw(a|ä)nde\b|\bआपत्ति", "buyer_responses", "Objections"),
    ("said_yes", r"\bsaid yes\b|\bwould buy\b|\bwho bought\b|\bwho liked\b", "buyer_responses", "Who said yes"),
    ("buyer_responses", r"\bwhat (the )?(buyers|people) said\b|\bbuyer (responses|answers)\b|\banswers\b|\bresponses\b|\brespuestas\b", "buyer_responses", "Buyer answers"),
    ("map", r"\bworld map\b|\bmap\b|\bglobe\b|\bmapa\b|\bcarte\b|\bkarte\b|\bनक्शा", "world_map", "World map"),
    ("people", r"\bpeople\b|\bpersons?\b|\bpersonas\b|\beveryone\b|\bparticipants\b|\bwomen\b|\bmen\b|\bgente\b|\bpersonnes\b|\bleute\b|\bलोग", "people", "People"),
    ("audience", r"\baudiences?\b|\bsegments?\b|\bpúblico\b", "audience", "Audience"),
    ("feed", r"\bsocial feed\b|\bfeed\b|\bposts\b|\bsocial\b", "social_feed", "Social feed"),
    ("activity", r"\bactivity\b|\bwhat happened\b|\btimeline\b", "activity", "Activity"),
    ("landing", r"\blanding (page )?analysis\b", "landing", "Landing analysis"),
    ("brain", r"\bbrain response\b", "brain_response", "Brain response"),
    ("reports", r"\breports?\b|\binformes?\b|\brapport\b", "reports", "Report"),
    ("results", r"\bresults?\b|\bverdict\b|\boutcome\b|\bdecision\b|\bhow did (it|we|the run|my run|the test|they) (go|do|perform)\b|"
                r"\bwhat did (it|the run|the test) find\b|\bresultados?\b|\br(é|e)sultats?\b|\bergebnisse?\b|\bपरिणाम|\bनतीजे|結果|결과",
     "results", "Results"),
)

RUN_REF = re.compile(r"\b(previous|last|earlier|prior|other|older|latest) (one|run|test|experiment|simulation|version)\b|"
                     r"\b(runs|experiments|them|both|v\d+)\b", re.I)
QUESTION_VERB = re.compile(r"\b(will|would|can|could|does|do|is|are|should|get|gets|need|needs|want|wants|use|through)\b", re.I)
COMPARE = re.compile(r"\bcompar\w*|\bvs\.?\b|\bversus\b|\bside by side\b|\bdiff(erence)? between\b|\bvergleich\w*|\bतुलना", re.I)
VARIANT_WORDS = re.compile(r"\b(prices?|pricing|headlines?|ads?|creatives?|messages?|subject lines?|emails?|names?|offers?|"
                           r"landing pages?|variants?|captions?|\$\d+|\d+\s*(vs|versus)\s*\d+)\b", re.I)


def _filters(text: str, ctx: Dict[str, Any]) -> Dict[str, str]:
    f: Dict[str, str] = {}
    countries = V.find_countries(text)
    if countries:
        f["country"] = countries[0]
    t = fold(text)
    if re.search(r"\bwomen\b|\bfemale\b|\bmujeres\b|\bfemmes\b", t):
        f["gender"] = "female"
    elif re.search(r"\bmen\b|\bmale\b|\bhombres\b", t):
        f["gender"] = "male"
    if re.search(r"\bsaid no\b|\bobjection|\bwalk(ed)? away|\bdid(n'?t| not) buy|\bwould(n'?t| not) buy|\bholding back", t):
        f["verdict"] = "no"
    elif re.search(r"\bsaid yes\b|\bwould buy\b|\bbought\b", t):
        f["verdict"] = "yes"
    elif re.search(r"\bsaid maybe\b|\bunsure\b|\bon the fence\b", t):
        f["verdict"] = "maybe"
    for obj in T.OBJECTION_TYPES:
        if obj != "other" and re.search(rf"\b{obj}\b", t) and re.search(r"objection|said no|worr|concern", t):
            f["objection"] = obj
    if re.search(r"\b(the|that|this) objection\b", t) and ctx.get("objection") in T.OBJECTION_TYPES:
        f["objection"] = ctx["objection"]
    who = V.find_who(text)
    if who and who[0] not in ("women", "men"):
        f["segment"] = who[0]
    return f


def free_intent(text: str, ctx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A free read the message asks for, or None. Only show-like requests qualify; anything that asks to run, ask,
    test or plan goes on to the agent."""
    t = fold(text).strip().rstrip("?.! ")
    if not t or len(t) > 220:
        return None
    t = " ".join(V.fix_typos(t.split()))
    showy = bool(SHOW.match(t))
    if re.fullmatch(r"why (did|do|would) (people|buyers|they|users|customers) (say no|not buy|walk away|hold back|refuse)"
                    r"( in [\w\s]+)?", t):
        showy = True                     # "why did people say no" is the saved objections, not a model question
        t = re.sub(r"^why ", "show ", t)
    if ACTION.search(t) and not (showy and not re.search(r"\b(ask|simulat\w*|test \w+|plan|launch|influenc\w*|whom)\b", t)):
        return None
    if COMPARE.search(t) and not VARIANT_WORDS.search(t) and (showy or len(t.split()) <= 7 or RUN_REF.search(t)):
        return {"intent": "compare", "tool": "compare_runs", "label": "Compare runs"}
    if not showy and len(t.split()) > 7:
        return None
    if not showy and QUESTION_VERB.search(t):
        return None
    if re.search(r"\b(my|saved|past|all|previous|other) (runs|experiments|tests|simulations)\b|\blist (my )?runs\b|"
                 r"\bwhat (runs|tests|experiments) (do i have|have i run|did i run)\b|^runs$", t) and not re.search(r"\bcompar", t):
        return {"intent": "runs", "tool": "list_runs", "label": "Saved runs"}
    for intent, pattern, view, label in WORKSPACE_INTENTS:
        if re.search(pattern, t):
            if intent == "connectors" and re.search(r"\bconnect\w*\b.{0,30}\b(people|buyers|persons)\b", t):
                continue
            return {"intent": intent, "tool": "open_view", "view": view, "label": label}
    for intent, pattern, view, label in RUN_INTENTS:
        if re.search(pattern, t):
            filters = _filters(text, ctx)
            if view == "buyer_responses" and intent == "objections":
                filters.setdefault("verdict", "no")
            if view == "buyer_responses" and intent == "said_yes":
                filters.setdefault("verdict", "yes")
            if view == "buyer_responses" and (filters.get("country") or filters.get("gender")):
                view = "people"              # answers have no country filter; the people view filters both
            if view not in T.VIEW_FILTERS:
                filters = {}
            else:
                filters = {k: v for k, v in filters.items() if k in T.VIEW_FILTERS[view]}
            if intent == "objections" and re.search(r"\bby (country|countries|market|region)\b", t):
                label = "Objections by country"
            elif intent == "objections" and re.search(r"\bby (segment|audience)\b", t):
                label = "Objections by audience"
            if filters.get("country") and intent in ("people", "objections", "buyer_responses"):
                label += f" in {filters['country']}"
            return {"intent": intent, "tool": "open_view", "view": view, "label": label, "filters": filters}
    who = V.find_who(text)
    if showy and who:                     # "show the parents": the people view, filtered to that audience
        filters = {k: v for k, v in _filters(text, ctx).items() if k in T.VIEW_FILTERS["people"]}
        return {"intent": "people", "tool": "open_view", "view": "people", "label": f"People: {who[0]}", "filters": filters}
    return None


# ---------------------------------------------------------------------------------------------------- direct asks

ASK_DRAFT = re.compile(r"^\s*ask\s+(?P<name>.+?)\s*\(\s*simulated person\s+(?P<id>\d{1,7})\s*\)\s*from\s+(?P<label>.+?)\s*:\s*(?P<q>.*)$",
                       re.I | re.S)
ASK_PRONOUN = re.compile(r"^\s*(?:and\s+)?(?:now\s+)?ask\s+(?:her|him|them|this person|that person|the same person|the person)\b"
                         r"[\s,:]*(?P<q>.*)$", re.I | re.S)


def _question(q: str) -> str:
    q = q.strip()
    m = re.match(r"^(about|regarding|on)\s+(.+)$", q, re.I)
    if m:
        return f"What do you think about {m.group(2).rstrip('?.')}?"
    m = re.match(r"^(if|whether)\s+(.+)$", q, re.I)
    if m:
        return m.group(2)[0].upper() + m.group(2)[1:].rstrip("?.") + "?"
    return q


def ask_call(person: Dict[str, Any], run: Optional[Dict[str, Any]], question: str) -> Dict[str, Any]:
    args = {"action": "ask", "agent_id": int(person["id"]), "message": _question(question)}
    sim = (run or {}).get("simulation_id")         # from the saved run's card, never from the chat's context state
    if sim:
        args["simulation_id"] = sim
    if run:
        args["run"] = run["name"]
    if not args["message"]:
        args.pop("message")
    return args


def direct_ask(text: str, runs: List[Dict[str, Any]], *, open_run: Optional[str], ctx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    by_name = {r.get("name"): r for r in runs}
    m = ASK_DRAFT.match(text or "")
    if m:
        run = run_by_label(m.group("label"), runs, prefer=(open_run, ctx.get("run"))) or by_name.get(open_run) \
            or by_name.get(ctx.get("run"))
        person = {"id": int(m.group("id")), "name": m.group("name").strip()[:120]}
        return {"kind": "direct", "tool": "ask_buyers", "arguments": ask_call(person, run, m.group("q")),
                "label": f"Asked {person['name']}", "why": "your message names the person and the run",
                "person": {**person, "run": run["name"] if run else None, "simulation_id": (run or {}).get("simulation_id")},
                "run": run["name"] if run else None}
    m = ASK_PRONOUN.match(text or "")
    if m and ctx.get("person"):
        p = ctx["person"]
        run = by_name.get(p.get("run")) or by_name.get(ctx.get("run")) or by_name.get(open_run)
        return {"kind": "direct", "tool": "ask_buyers", "arguments": ask_call(p, run, m.group("q")),
                "label": f"Asked {p.get('name') or 'the same person'}", "why": "the person asked last in this chat",
                "person": p, "run": run["name"] if run else p.get("run"), "followup": "reference"}
    return None


# ---------------------------------------------------------------------------------------------------- autopilot

MULTI = re.compile(r"\b(and|then|,)\s*(then\s+)?(tell|show|report|give|pick|find|recommend|summari[sz]e|let me know|say|decide|"
                   r"choose|rank|send|write|draft|compare|explain)\b.{0,40}\b(which|what|who|winner|wins|best|results?|"
                   r"me|it|them|why)\b|\bthen\b|\band (then )?(run|test|simulate|ask)\b", re.I)
PLAN_WORDS = re.compile(r"\bplan (a|the|my|an) (test|launch|experiment|simulation|study|campaign test)\b|\bend.to.end\b|"
                        r"\bfrom start to finish\b|\bautopilot\b|\bdo (it|everything) for me\b|\bwhole (thing|test)\b", re.I)
TEST_VERB = re.compile(r"\b(test|try|simulat\w*|run|check|compare|launch|price|pricing)\b", re.I)


def is_multi_step(text: str) -> bool:
    t = text or ""
    if PLAN_WORDS.search(t):
        return True
    return bool(TEST_VERB.search(t) and MULTI.search(t) and len(t.split()) >= 6)


# ---------------------------------------------------------------------------------------------------- the route


def _clarify(question: str, names: List[str], runs: List[Dict[str, Any]], resume: Dict[str, Any]) -> Dict[str, Any]:
    titles = {r.get("name"): r for r in runs}

    def short(n):            # the card label the chat already uses: the title up to its first colon or bracket
        title = str((titles.get(n) or {}).get("title") or n)
        return (re.split(r"[:(]", title)[0].strip() or title)[:60]
    labels = [short(n) for n in names[:MAX_PICKER]]
    opts = []
    for n, label in zip(names[:MAX_PICKER], labels):
        people = (titles.get(n) or {}).get("people")
        if labels.count(label) > 1:          # two runs share a short title: tell them apart
            label += f" · {people} people" if people else f" · {n}"
        opts.append({"value": n, "label": label, "detail": f"{people or '?'} simulated people"})
    return {"kind": "clarify", "question": question, "options": opts, "resume": resume, "why": "several saved runs fit"}


def _free_route(intent: Dict[str, Any], text: str, runs, open_run, ctx) -> Dict[str, Any]:
    if intent["tool"] == "compare_runs":
        pair = resolve_pair(text, runs, open_run=open_run, ctx=ctx)
        if pair.get("ambiguous"):
            route = {"kind": "free", "intent": "compare", "tool": "compare_runs", "label": intent["label"],
                     "why": "free read; second run picked by you", "focus": pair["focus"], "arguments": {}}
            return _clarify("Compare with which run?", pair["ambiguous"], runs, {"route": route})
        if not pair.get("runs"):
            return {"kind": "answer", "intent": "compare", "message": "There is only one saved experiment so far. Run a "
                    "second one, then ask me to compare them." if runs else "There are no saved experiments to compare yet."}
        return {"kind": "free", "intent": "compare", "tool": "compare_runs", "arguments": {"runs": pair["runs"]},
                "label": intent["label"], "why": f"free read; {pair['source']}", "runs": pair["runs"]}
    if intent["tool"] == "list_runs":
        return {"kind": "free", "intent": "runs", "tool": "list_runs", "arguments": {}, "label": intent["label"],
                "why": "free read"}
    args: Dict[str, Any] = {"view": intent["view"]}
    if intent.get("filters"):
        args["filters"] = intent["filters"]
    route = {"kind": "free", "intent": intent["intent"], "tool": "open_view", "label": intent["label"],
             "why": "free read from saved files", "arguments": args}
    if intent["view"] in T.RUN_VIEWS:
        res = resolve_run(text, runs, open_run=open_run, ctx=ctx)
        if res.get("ambiguous"):
            return _clarify("Which run?", res["ambiguous"], runs, {"route": route})
        if not res.get("run"):
            return {"kind": "answer", "intent": intent["intent"], "message": "There are no saved runs yet. Tell me about "
                    "your product and I'll set up a first simulation."}
        args["run"] = res["run"]
        route["run"] = res["run"]
        route["why"] = f"free read; run: {res['source']}"
    return route


def _pick_option(ctx: Dict[str, Any], n: int, why: str, confirm: bool = False) -> Dict[str, Any]:
    """A suggestion picked by a short reply. Chips the server wrote run at once (unless they plan, ask or spend:
    route() turns those into a confirmation); chips from the model or a run's files only ever ask first."""
    text = ctx["options"][n]
    if confirm or ctx.get("options_src") != "server":
        return {"action": "confirm", "text": text, "why": why + " (asks first: the suggestion did not come from the app)"}
    return {"action": "reroute", "text": text, "why": why, "option": True}


OFF_TOPIC = re.compile(r"^(show|open|list|compare|ask|what|why|how|who|which|where|when|can|could|would|should|is|are|do|does|"
                       r"did|tell|give|explain|analy[sz]e|research|preview|import|connect|delete|stop|cancel)\b|\?\s*$", re.I)


def leaves_gather(text: str, runs: List[Dict[str, Any]], ctx: Dict[str, Any]) -> bool:
    """A message that is not an answer to the open gather question: a free read, an ask, a compare, a message that
    names a saved run, or a question or command (the gather step itself never stores those as answers)."""
    t = (text or "").strip()
    if not t or free_intent(t, ctx) or ASK_DRAFT.match(t) or COMPARE.search(t):
        return True
    if any(score >= 8 for _, score in match_runs(t, runs)):
        return True
    if V.is_phrase(t, V.CONTINUE) or V.is_phrase(t, V.YES) or V.is_phrase(t, G.FORM_WORDS) or V.is_phrase(t, V.DEFAULTS):
        return False
    return bool(OFF_TOPIC.search(t))


def followup(text: str, ctx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What a short follow-up refers to: {action, text?, ...} or None when the message stands on its own."""
    t = fold(text).strip()
    lr = ctx.get("last_request") or {}
    if V.is_phrase(t, V.CONTINUE):
        if ctx.get("pending"):
            return {"action": "pending"}
        if lr.get("text") and not lr.get("answered"):
            return {"action": "reroute", "text": lr["text"], "why": "retries the request that got no answer"}
        if ctx.get("plan") and ctx["plan"].get("id"):
            return {"action": "plan"}
        if lr.get("text"):
            return {"action": "reroute", "text": lr["text"], "why": "continues the previous request", "continue": True}
        return None
    approve = V.is_phrase(t, V.APPROVE)
    if V.is_phrase(t, V.YES) or approve:
        if ctx.get("pending"):
            return {"action": "pending"}                    # a typed yes never answers a card
        if ctx.get("options"):
            return _pick_option(ctx, 0, "accepts the suggested next step", confirm=approve)
        if not approve and lr.get("text") and not lr.get("answered"):
            return {"action": "reroute", "text": lr["text"], "why": "retries the request that got no answer"}
        return None
    n = V.ordinal(t)
    if n is not None and ctx.get("options"):
        opts = ctx["options"]
        if -len(opts) <= n < len(opts):
            return _pick_option(ctx, n, f"picks option {n + 1 if n >= 0 else len(opts)} from the last list")
    m = re.match(r"^(?:and |now |ok |okay )?(?:the )?(?:same|do the same|same thing|and|what about|how about|now|ok now)\s+"
                 r"(?:for|in|with|about|but for)?\s*(?P<what>.+?)\??$", t)
    if m and lr.get("text") and (V.find_countries(m.group("what")) or V.find_who(m.group("what"))):
        what = m.group("what")
        prev = lr["text"]
        countries = V.find_countries(what)
        if countries:
            replaced = prev
            for c in V.find_countries(prev):
                replaced = re.sub(re.escape(c), countries[0], replaced, flags=re.I)
                for alias, name in V.COUNTRIES.items():
                    if name == c and len(alias) > 2:
                        replaced = re.sub(r"\b" + re.escape(alias) + r"\b", countries[0], replaced, flags=re.I)
            new = replaced if replaced != prev else f"{prev} in {countries[0]}"
        else:
            new = f"{prev} for {what}"
        return {"action": "reroute", "text": new, "why": f"repeats the previous request for {what}"}
    if V.is_phrase(t, V.WHY) or re.fullmatch(r"(but )?why( (is|was) that| not| so)?\??", t):
        about = ctx.get("last_answer") or lr.get("text") or ""
        if about:
            return {"action": "why", "text": f"Why? (about the previous answer: {about[:300]})",
                    "why": "asks why about the previous answer"}
    return None


def route(text: str, *, runs: List[Dict[str, Any]], ctx: Dict[str, Any], open_run: Optional[str] = None,
          reg: Optional[Dict[str, Dict[str, Any]]] = None, pins: Sequence[str] = (), blocks: Sequence[str] = (),
          embedder=None, files: Sequence[Dict[str, Any]] = (), project: Optional[Dict[str, Any]] = None,
          profile: Optional[Dict[str, Any]] = None, _depth: int = 0) -> Dict[str, Any]:
    """The route for one message. Kinds: free, direct, clarify, gather, autopilot, pending, plan, answer, tools."""
    reg = reg if reg is not None else registry()
    runs = runs or []
    text = (text or "").strip()

    # 0. an Autopilot-with-gather in progress takes the reply, unless the message is clearly a new request
    g = ctx.get("gather")
    if g and g.get("active") and _depth == 0:
        if leaves_gather(text, runs, ctx):
            ctx["gather"] = None                              # a new request: the open questions are dropped
        else:
            return {"kind": "gather", "reply": text, "why": "answers the open question"}

    # 1. follow-ups and references
    if _depth == 0:
        fu = followup(text, ctx)
        if fu:
            if fu["action"] in ("pending", "plan"):
                return {"kind": fu["action"], "why": "the open card is still waiting for you" if fu["action"] == "pending"
                        else "the last plan", "followup": "continue"}
            if fu["action"] == "confirm":
                return {"kind": "confirm", "text": fu["text"], "why": fu["why"], "followup": "confirm"}
            sub = route(fu["text"], runs=runs, ctx=ctx, open_run=open_run, reg=reg, pins=pins, blocks=blocks,
                        embedder=embedder, files=files, project=project, profile=profile, _depth=1)
            if fu.get("option") and sub.get("kind") in CONFIRM_KINDS:
                return {"kind": "confirm", "text": fu["text"], "why": fu["why"] + "; it plans, asks or spends, so it asks first",
                        "followup": "confirm"}
            sub["followup"] = fu["action"]
            sub["resolved_text"] = fu["text"]
            sub["why"] = f"{fu['why']}; {sub.get('why', '')}".strip("; ")
            if fu["action"] == "why" and sub.get("kind") == "tools":
                sub["shortlist"] = shortlist(fu["text"], reg, pins=pins, blocks=blocks, embedder=embedder,
                                             extra_hints=[*(ctx.get("last_tools") or []), "results", "read_run_file"])
            return sub
    direct = direct_ask(text, runs, open_run=open_run, ctx=ctx)
    if direct:
        if "ask_buyers" in blocks:
            direct = None
        else:
            return direct

    # 2. free intents
    intent = free_intent(text, ctx)
    if intent and intent["tool"] not in blocks:
        return _free_route(intent, text, runs, open_run, ctx)

    # 3/4. new simulations and multi-step requests: gather, then the Autopilot plan
    if G.is_simulation_request(text) or is_multi_step(text):
        state = G.start(text, runs=runs, project=project, profile=profile, files=list(files))
        detailed = is_multi_step(text) or len(text.split()) >= 9
        if detailed and state.get("guess") and G.open_slots(state) == ["product"]:
            state["slots"]["product"] = state["guess"]
        if not G.open_slots(state):
            state["active"] = False
            goal, budget, slots = G.goal(state)
            return {"kind": "autopilot", "goal": goal, "budget_usd": budget, "slots": slots, "why": "a multi-step request: one plan, one approval"}
        return {"kind": "gather", "state": state, "why": "a new simulation: a few details first"}

    # 5. the shortlist; the run in context is resolved for the model as a hint
    res = resolve_run(text, runs, open_run=open_run, ctx=ctx)
    out = {"kind": "tools", "shortlist": shortlist(text, reg, pins=pins, blocks=blocks, embedder=embedder),
           "why": "the model chooses from a ranked shortlist"}
    if res.get("run"):
        out["run"] = res["run"]
        out["run_source"] = res["source"]
    elif res.get("ambiguous"):
        out["run_candidates"] = res["ambiguous"]
    return out


def remember(ctx: Dict[str, Any], r: Dict[str, Any], runs: List[Dict[str, Any]]) -> None:
    """What a route teaches the context: the run in focus, the pair shown, the person asked, filters."""
    args = r.get("arguments") or {}
    if r.get("run"):
        ctx["run"] = r["run"]
    if r.get("tool") == "compare_runs" and isinstance(args.get("runs"), list):
        ctx["runs_shown"] = list(args["runs"])[:2]
        ctx["run"] = args["runs"][0]
    if r.get("person"):
        ctx["person"] = r["person"]
    f = args.get("filters") or {}
    for key in ("segment", "country", "objection"):
        if f.get(key):
            ctx[key] = f[key]
    if r.get("kind") in ("free", "direct", "tools", "autopilot", "gather"):
        ctx["last_route"] = {k: r.get(k) for k in ("kind", "intent", "tool", "label") if r.get(k)}
        if args:
            ctx["last_route"]["arguments"] = args
    if r.get("tool"):
        ctx["last_tools"] = [r["tool"]]


VIEW_TITLES = {"results": "Results", "reports": "Report", "audience": "Audience", "world_map": "World map",
               "people": "People", "buyer_responses": "Buyer answers", "activity": "Activity", "social_feed": "Social feed",
               "landing": "Landing analysis", "brain_response": "Brain response", "compare": "Compare",
               "dashboard_map": "Audience across runs", "insights": "Insights", "projects": "Projects", "skills": "Skills",
               "connectors": "Connections", "settings_summary": "Settings", "spend": "Spend"}


def call_title(name: str, args: Dict[str, Any]) -> str:
    """A short title for the "Used:" line: the view and its filters, or the tool's own title."""
    args = args if isinstance(args, dict) else {}
    if name == "open_view":
        title = VIEW_TITLES.get(args.get("view"), "View")
        f = args.get("filters") or {}
        if args.get("view") in ("buyer_responses", "people") and f.get("verdict") == "no":
            title = "Objections"
        if args.get("panel"):
            title += f" ({str(args['panel']).replace('_', ' ')})"
        if f.get("country"):
            title += f" in {f['country']}"
        return title
    if name == "ask_buyers":
        return "Focus group" if args.get("action") == "focus_group" else f"Asked person {args.get('agent_id', '')}".strip()
    return guides.title(name)


def summary(r: Dict[str, Any]) -> Dict[str, Any]:
    """The route as the browser sees it (no shortlist internals beyond names and reasons)."""
    out = {k: r.get(k) for k in ("kind", "intent", "tool", "label", "why", "run", "followup", "resolved_text") if r.get(k)}
    if r.get("shortlist"):
        out["shortlist"] = [{"tool": s["tool"], "why": s["why"], "cost": s["cost"]} for s in r["shortlist"]]
    return out


_MESSAGES = {"results": "Results of {t}.", "objections": "Why people said no in {t}.", "said_yes": "Who said yes in {t}.",
             "buyer_responses": "What the buyers said in {t}.", "map": "Where the people in {t} live.",
             "people": "The simulated people in {t}.", "audience": "The audience of {t}.", "feed": "The social feed of {t}.",
             "activity": "What happened in {t}.", "landing": "The landing analysis of {t}.",
             "brain": "Predicted brain response in {t}.", "reports": "The report of {t}."}


def _answer_text(result: Any) -> Optional[str]:
    if isinstance(result, str):
        return result.strip()[:3000] or None
    if isinstance(result, dict):
        for key in ("answer", "reply", "response", "text", "message", "content"):
            if isinstance(result.get(key), str) and result[key].strip():
                return result[key].strip()[:3000]
        for key in ("result", "data", "stdout"):
            inner = _answer_text(result.get(key))
            if inner:
                return inner
    return None


def routed_message(call: Dict[str, Any], result: Any, runs: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """The short message and follow-up chips for a routed call (no model step)."""
    name, args = call["name"], call.get("arguments") or {}
    titles = {r.get("name"): r.get("title") or r.get("name") for r in runs or []}
    intent = call.get("intent")
    if name == "compare_runs":
        a, b = (args.get("runs") or ["", ""])[:2]
        return (f"{titles.get(a, a)} and {titles.get(b, b)} side by side.",
                ["Why did they differ?", "Who said no?", "What should I test next?"])
    if name == "list_runs":
        n = len(result.get("runs") or []) if isinstance(result, dict) and isinstance(result.get("runs"), list) else len(runs or [])
        return (f"You have {n} saved run{'s' if n != 1 else ''}.", ["Show results", "Compare the last two runs"])
    if name == "ask_buyers" and args.get("action") == "ask":
        who = re.sub(r"^Asked\s+", "", call.get("label") or "") or f"Person {args.get('agent_id')}"
        answer = _answer_text(result) or "They had nothing to add."
        return (f"{who} (simulated): {answer}", ["Ask them about price", "Run a focus group", "Who said no?"])
    if name == "open_view":
        view = args.get("view")
        if view in T.RUN_VIEWS:
            t = titles.get(args.get("run"), args.get("run") or "this run")
            msg = _MESSAGES.get(intent or "", "{label} for {t}.").format(t=t, label=call.get("label") or "View")
            f = args.get("filters") or {}
            if (call.get("label") or "").startswith("Objections by country"):
                msg = f"Why people said no in {t}, by country."
            elif f.get("country") and "{t}" in _MESSAGES.get(intent or "", ""):
                msg = msg[:-1] + f", in {f['country']}."
            chips = {"results": ["Who said no?", "Compare with last run", "What should I test next?"],
                     "objections": ["Objections by country", "Ask the buyers about price", "What should I test next?"]}
            shown = fold(call.get("label") or "")
            return msg, [c for c in chips.get(intent or "", ["Show results", "Who said no?"]) if fold(c) != shown]
        return (f"{VIEW_TITLES.get(view, 'View')}.", [])
    return (f"{call.get('label') or guides.title(name)}: done.", [])


def expected_tools(r: Dict[str, Any]) -> List[str]:
    """The tools a route will run or offer, best first (used by the eval)."""
    if r.get("tool"):
        return [r["tool"]]
    return [s["tool"] for s in r.get("shortlist") or []]
