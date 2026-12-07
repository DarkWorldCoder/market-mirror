"""Small text helpers for the run index: objection labels and keyword types, sentiment, margins, keyword contrast.
Stdlib only."""
from __future__ import annotations

import importlib.util
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# the same types and labels as claude_cli/marketing.py (OBJECTION_TYPES / OBJECTION_LABELS)
OBJECTION_LABELS = {
    "price": "Cost / not sure it is really free", "trust": "Trust / looks like a scam",
    "relevance": "Not relevant to me", "timing": "Not the right time", "effort": "Too much effort",
    "unclear": "Unclear what it is", "privacy": "Privacy / personal data", "language": "Language barrier",
    "other": "Other",
}
OBJECTION_TYPES = tuple(OBJECTION_LABELS)

# keyword rules for free text that carries no objection type (landing drop reasons, posts, comments). A text can
# mention several; the first match is its main type. Plain substrings on lower-cased text, so they also catch
# transliterated words that sit inside longer ones.
OBJECTION_WORDS: Dict[str, Tuple[str, ...]] = {
    "price": ("price", "pricing", "cost", "expensive", "afford", "cheap", "money", "budget", "pay ", "paying", "paid",
              "fee", "usd", "dollar", "$", "₹", "rupee", "peso", "ksh", "subscription", "too much", "mahal", "ghali",
              "mehenga", "mehnga", "card", "upi", "gcash", "m-pesa", "mpesa", "forex", "billing", "charge"),
    "trust": ("trust", "scam", "fake", "legit", "proof", "review", "credib", "believe", "suspicious", "shady",
              "hidden", "dhokha", "fraud", "peke", "tapeli", "too good to be true", "who designed", "evidence"),
    "effort": ("effort", "hassle", "too hard", "complicated", "time-consuming", "no time", "tired", "commit",
               "motivation", "lazy"),
    "unclear": ("unclear", "confus", "don't understand", "do not understand", "what is it", "vague", "not sure what"),
    "privacy": ("privacy", "personal data", "my data", "tracking", "track me", "permission", "location access"),
    "relevance": ("not for me", "don't need", "do not need", "irrelevant", "already have", "already use",
                  "not interested", "youtube"),
    "timing": ("not now", "later", "next month", "wrong time", "not the right time", "after payday"),
    "language": ("language", "english only", "english page", "translation", "tagalog", "hindi", "swahili"),
}

TOPIC_WORDS: Dict[str, Tuple[str, ...]] = {k: v for k, v in OBJECTION_WORDS.items()}
TOPIC_WORDS["price"] = TOPIC_WORDS["price"] + ("worth", "value", "free trial", "trial", "plan")


def objection_types_in(text: Any) -> List[str]:
    s = f" {str(text or '').lower()} "
    return [t for t, words in OBJECTION_WORDS.items() if any(w in s for w in words)]


def objection_type(value: Any, text: Any = "") -> Optional[str]:
    """A known objection type from a saved type field, else from the text's keywords, else None ('none' is None)."""
    v = str(value or "").strip().lower()
    if v in ("none", "no", "n/a", "null"):
        return None
    if v in OBJECTION_LABELS:
        return v
    if v:
        found = objection_types_in(v)
        if found:
            return found[0]
    found = objection_types_in(text)
    return found[0] if found else ("other" if v else None)


def label(kind: Optional[str]) -> str:
    return OBJECTION_LABELS.get(kind or "", str(kind or "Other").replace("_", " ").capitalize())


def verdict(value: Any) -> Optional[str]:
    """yes | maybe | no from a saved verdict ("Probably yes", "maybe: ...", true/false), else None."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    s = str(value or "").strip().lower()
    if not s:
        return None
    head = re.split(r"[:.,;\-(]", s, maxsplit=1)[0].strip()
    if head in ("yes", "y", "definitely", "yes definitely", "probably yes", "true"):
        return "yes"
    if head in ("maybe", "unsure", "not sure", "undecided"):
        return "maybe"
    if head in ("no", "n", "probably not", "false", "never"):
        return "no"
    return None


_SENTIMENT: Optional[Callable[[Any], str]] = None


def sentiment(text: Any) -> str:
    """'pos' | 'neg' | 'neu' with the social feed's own word list (app/services/feed_story.py), loaded by path so the
    CLI can use this package without the Flask app."""
    global _SENTIMENT
    if _SENTIMENT is None:
        try:
            from ..feed_story import sentiment_label  # type: ignore
            _SENTIMENT = sentiment_label
        except (ImportError, ValueError):
            try:
                path = Path(__file__).resolve().parents[1] / "feed_story.py"
                spec = importlib.util.spec_from_file_location("mm_run_index_feed_story", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)  # type: ignore[union-attr]
                _SENTIMENT = mod.sentiment_label
            except Exception:  # noqa: BLE001 - neutral is the honest fallback
                _SENTIMENT = lambda _t: "neu"  # noqa: E731
    return _SENTIMENT(text)


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[Optional[float], Optional[float]]:
    """95% Wilson interval for k of n, in percent."""
    if not n:
        return None, None
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return round(100 * max(0.0, mid - half), 1), round(100 * min(1.0, mid + half), 1)


def pct(k: float, n: float) -> Optional[float]:
    return round(100.0 * k / n, 1) if n else None


AGE_BANDS = [(0, 17, "Under 18"), (18, 24, "18-24"), (25, 34, "25-34"), (35, 44, "35-44"), (45, 54, "45-54"),
             (55, 64, "55-64"), (65, 200, "65+")]


def age_band(age: Any) -> Optional[str]:
    try:
        a = int(float(age))
    except (TypeError, ValueError):
        return None
    return next((b for lo, hi, b in AGE_BANDS if lo <= a <= hi), None)


STOP = set("""
a about above after again against all also am an and any are as at be because been before being below between both but
by can could did do does doing down during each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself just me more most my myself no nor not now of off on once only or other
our ours ourselves out over own same she should so some such than that the their theirs them themselves then there these
they this those through to too under until up very was we were what when where which while who whom why will with would
you your yours yourself yourselves i'd i'll i'm i've it's don't can't won't isn't that's there's let's maybe yes
probably really want like get got going one would also even still much many thing things something sure think know
make makes made need needs try trying first see look looks lot lots way well back day days time times right say says
said tell told use using used give work works good just might will since still only then though unless without
already actually definitely perhaps feel feels seems seem enough every because yeah okay right sound sounds kind sort
able cannot shall must want wants wanted try tried app""".split())
VERDICT_WORDS = {"yes", "maybe", "no", "probably", "definitely", "not"}
_TOKEN = re.compile(r"[a-zà-ɏ][a-zà-ɏ'-]{2,}")


def tokens(text: Any) -> List[str]:
    return [w.strip("'-") for w in _TOKEN.findall(str(text or "").lower()) if w.strip("'-") not in STOP and len(w) > 3]


def terms(text: Any) -> List[str]:
    """Content words plus two-word phrases of adjacent content words ("free trial", "no card" stays "card")."""
    words = [w.strip("'-") for w in _TOKEN.findall(str(text or "").lower())]
    out, prev = [], None
    for w in words:
        if w in STOP or w in VERDICT_WORDS or len(w) <= 3:
            prev = None
            continue
        out.append(w)
        if prev:
            out.append(f"{prev} {w}")
        prev = w
    return out


def contrast(group: Sequence[str], rest: Sequence[str], top: int = 6, min_count: int = 3) -> List[Tuple[str, int, float]]:
    """Words that set `group` apart from `rest`: (word, documents in group, weighted log-odds), highest first.
    Monroe, Colaresi & Quinn (2008) log-odds with an informative Dirichlet prior from both groups together."""
    g_docs = [set(terms(t)) for t in group]
    r_docs = [set(terms(t)) for t in rest]
    g = Counter(w for d in g_docs for w in d)
    r = Counter(w for d in r_docs for w in d)
    prior = g + r
    total = sum(prior.values()) or 1
    scale = max(10.0, min(100.0, total * 0.1))       # strength of the prior, in pseudo-counts
    ng, nr = sum(g.values()) or 1, sum(r.values()) or 1
    out = []
    for w, cg in g.items():
        if cg < min_count:
            continue
        aw = prior[w] * scale / total
        cr = r.get(w, 0)
        # the odds' denominators reach 0 when one word is all a group says; keep them positive
        lg = math.log((cg + aw) / max(ng + scale - cg - aw, 1e-6))
        lr = math.log((cr + aw) / max(nr + scale - cr - aw, 1e-6))
        var = 1.0 / (cg + aw) + 1.0 / (cr + aw)
        out.append((w, cg, (lg - lr) / math.sqrt(var)))
    out.sort(key=lambda x: -x[2])
    picked: List[Tuple[str, int, float]] = []
    for w, n, z in out:
        if z <= 1.96:
            break
        # a phrase and its own words say the same thing: keep whichever ranks first
        if any(w in p.split(" ") or p in w.split(" ") for p, _, _ in picked):
            continue
        picked.append((w, n, z))
        if len(picked) >= top:
            break
    return picked


def first_with(texts: Iterable[str], word: str, limit: int = 2, length: int = 220) -> List[str]:
    out = []
    for t in texts:
        if t and word in str(t).lower():
            out.append(short(t, length))
            if len(out) >= limit:
                break
    return out


def short(text: Any, n: int = 220) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"
