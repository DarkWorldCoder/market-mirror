"""[routing] Small word lists the router and the gather step read: countries, audience words, follow-up words and
typo repair. Pure data and helpers; no model call."""
from __future__ import annotations

import difflib
import re
from typing import Dict, List, Optional

from .context import fold

COUNTRIES: Dict[str, str] = {}
_C = {
    "United States": "us|usa|u.s.|america|united states|american|americans", "United Kingdom": "uk|u.k.|britain|england|british|united kingdom",
    "India": "india|indian|indians|bharat|inde|indien|भारत", "Kenya": "kenya|kenyan|kenyans|kenia", "Nigeria": "nigeria|nigerian|nigerians|nigéria",
    "South Africa": "south africa", "Ghana": "ghana", "Egypt": "egypt", "Morocco": "morocco", "Ethiopia": "ethiopia",
    "Uganda": "uganda", "Tanzania": "tanzania", "Rwanda": "rwanda", "Canada": "canada|canadian", "Mexico": "mexico|mexican",
    "Brazil": "brazil|brasil|brazilian", "Argentina": "argentina", "Colombia": "colombia", "Chile": "chile", "Peru": "peru",
    "Germany": "germany|german|deutschland", "France": "france|french", "Spain": "spain|spanish|espana",
    "Italy": "italy|italian", "Netherlands": "netherlands|dutch|holland", "Sweden": "sweden", "Norway": "norway",
    "Poland": "poland", "Portugal": "portugal", "Ireland": "ireland|irish", "Switzerland": "switzerland",
    "Turkey": "turkey|turkiye", "Australia": "australia|australian", "New Zealand": "new zealand|nz",
    "Japan": "japan|japanese", "South Korea": "south korea|korea|korean", "China": "china|chinese",
    "Indonesia": "indonesia", "Philippines": "philippines|filipino", "Vietnam": "vietnam", "Thailand": "thailand",
    "Malaysia": "malaysia", "Singapore": "singapore", "Pakistan": "pakistan", "Bangladesh": "bangladesh",
    "Nepal": "nepal|nepali", "Sri Lanka": "sri lanka", "United Arab Emirates": "uae|emirates|dubai",
    "Saudi Arabia": "saudi arabia|saudi", "Israel": "israel",
}
for _name, _aliases in _C.items():
    COUNTRIES[fold(_name)] = _name
    for _a in _aliases.split("|"):
        COUNTRIES[fold(_a)] = _name

WHO = ("young professionals", "professionals", "parents", "busy parents", "moms", "mums", "dads", "students",
       "college students", "teens", "teenagers", "gen z", "millennials", "retirees", "seniors", "small business owners",
       "business owners", "founders", "developers", "gamers", "nurses", "doctors", "teachers", "freelancers",
       "women", "men", "runners", "gym goers", "gym-goers", "commuters", "creators", "shoppers", "travellers",
       "travelers", "homeowners", "renters", "marketers", "engineers", "designers", "farmers", "drivers")

# a yes picks the server's own suggested next step; it never approves anything
YES = ("yes", "yeah", "yep", "yup", "sure", "ok", "okay", "sounds good", "please do", "si", "sí", "oui", "ja", "haan",
       "हाँ", "हां", "da")
# words that sound like approving spend: they only ever re-show an open card, and are never stored as an answer
APPROVE = ("approve", "approved", "run it", "go ahead", "go for it", "do it", "let's do it", "lets do it", "confirm",
           "proceed with it", "launch it", "start it", "spend it")
CONTINUE = ("continue", "go on", "keep going", "carry on", "proceed", "resume", "next", "retry", "try again",
            "again", "and?", "so?", "well?", "continua", "continúa", "continuer", "weiter", "aage", "आगे")
WHY = ("why", "why?", "why not", "how come", "explain", "why is that", "por qué", "pourquoi", "warum", "kyun", "क्यों")
DEFAULTS = ("use defaults", "use the defaults", "defaults", "default", "you decide", "whatever", "any", "skip",
            "doesn't matter", "dont care", "don't care", "your call", "up to you", "use default")
ORDINALS = {"first": 0, "1st": 0, "one": 0, "second": 1, "2nd": 1, "two": 1, "third": 2, "3rd": 2, "three": 2,
            "fourth": 3, "4th": 3, "last": -1}

# words the intent matcher listens for; typos are mapped onto these
VOCAB = ("results", "result", "objections", "objection", "people", "persons", "personas", "buyers", "compare",
         "comparison", "previous", "map", "world", "audience", "feed", "social", "activity", "report", "reports",
         "spend", "spending", "projects", "connectors", "connect", "skills", "settings", "insights", "dashboard",
         "runs", "experiments", "verdict", "country", "countries", "segment", "segments", "simulation", "simulate",
         "landing", "pricing", "price", "focus", "group", "show", "people", "women", "responses", "answers")


# real words that sit close to a vocabulary word and must never be "corrected" ("would" is not "world")
COMMON = set("would could should world words word works show shows shown showing slow price prices pricing person "
             "result reports report peoples compared comparing previously proves group groups grouped answer answered "
             "social setting feeds feed feel need seed spending spends spent sending projects project connect connected "
             "skill skilled insight insights audience audiences".split())


def fix_typos(tokens: List[str]) -> List[str]:
    out = []
    for tok in tokens:
        if len(tok) >= 4 and tok.isalpha() and tok not in VOCAB:
            close = [] if tok in COMMON else difflib.get_close_matches(tok, VOCAB, n=1, cutoff=0.85)
            out.append(close[0] if close else tok)
        else:
            out.append(tok)
    return out


def tokens(text: str) -> List[str]:
    return re.findall(r"[\w$%.'-]+", fold(text))


def find_countries(text: str) -> List[str]:
    t = " " + re.sub(r"[^\w\s.]", " ", fold(text)) + " "
    found = []
    for alias, name in sorted(COUNTRIES.items(), key=lambda kv: -len(kv[0])):
        if len(alias) <= 2 and alias not in ("us", "uk", "nz"):
            continue
        if alias in ("us",) and not re.search(r"\b(?:the )?us\b(?! (?:to|a|an|the|know|how|what|about))", t):
            continue
        if re.search(r"(?<![\w.])" + re.escape(alias) + r"(?![\w])", t) and name not in found:
            if alias == "us" and re.search(r"\b(ask|tell|show|give|help|let)\s+us\b", t):
                continue
            found.append(name)
    return found


def find_who(text: str) -> List[str]:
    t = fold(text)
    found = []
    for w in sorted(WHO, key=len, reverse=True):
        if re.search(r"\b" + re.escape(w) + r"\b", t) and not any(w in f for f in found):
            found.append(w)
    return found


def is_phrase(text: str, phrases) -> bool:
    t = re.sub(r"[!.,\s]+$", "", fold(text).strip())
    t = re.sub(r"^(ok|okay|yes|sure)[,!.]?\s+(?=\w)", "", t) if t not in phrases else t
    return t in phrases


def ordinal(text: str) -> Optional[int]:
    t = fold(text).strip().rstrip("?.! ")
    m = re.fullmatch(r"(?:the |option |number |#)?(first|second|third|fourth|last|1st|2nd|3rd|4th|\d)(?: one| option)?", t)
    if not m:
        return None
    w = m.group(1)
    return int(w) - 1 if w.isdigit() else ORDINALS.get(w)
