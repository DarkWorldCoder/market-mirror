"""Build one run's index from its saved files: no model call, stdlib only.

Every reader is defensive: a missing file is skipped, a corrupt or oversized one is recorded in `sources` with its
problem, and the rest of the run is still indexed. People come from config.json's persona_index (else the platform
profiles, the feed story or the answers themselves); every table keeps the person's segment and country so queries
never need a join to group.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import textutil as tu
from .schema import DDL, INDEXES, SCHEMA_VERSION
from .store import source_files

MAX_JSON = int(float(os.environ.get("MM_RUN_INDEX_MAX_MB") or 64) * 1024 * 1024)   # per file; larger ones are skipped
MAX_TEXT = 4000
CACHE_BYTES = 12 * 1024 * 1024          # parsed files up to this size are kept for the report lines
REPORT_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(json|md|csv|html)$")
PLATFORM_FILE = re.compile(r"^(posts|comments|profiles)_([a-z0-9]+)\.json$")


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _int(v: Any) -> Optional[int]:
    f = _num(v)
    return int(f) if f is not None else None


def _str(v: Any, n: int = MAX_TEXT) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    s = str(v).strip()
    return s[:n] if s else None


def _bool(v: Any) -> Optional[int]:
    if v is None:
        return None
    if isinstance(v, str):
        return 1 if v.strip().lower() in ("true", "yes", "1") else 0
    return 1 if v else 0


def _obj(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> List[Any]:
    return v if isinstance(v, list) else []


class Builder:
    def __init__(self, run_dir: Path, conn: sqlite3.Connection):
        self.dir = run_dir
        self.c = conn
        self.status: Dict[str, Dict[str, Any]] = {}
        self.people: Dict[int, Dict[str, Any]] = {}
        self.by_name: Dict[str, int] = {}
        self.texts: List[tuple] = []
        self.nodes: Dict[str, Tuple[str, str, Dict[str, Any]]] = {}
        self.edges: List[tuple] = []
        self.meta: Dict[str, Any] = {}
        self.brand_ids: set = set()
        self.counts: Dict[str, int] = Counter()
        self._cache: Dict[str, Any] = {}
        self.cpu0 = time.process_time()
        self.objection_rows: List[tuple] = []
        self.community_of: Dict[int, str] = {}
        self.feed_summary: Optional[Dict[str, Any]] = None

    # ---- files -------------------------------------------------------------------------------------------------
    def read(self, name: str) -> Any:
        if name in self._cache:
            return self._cache[name]
        path = self.dir / name
        try:
            if path.is_symlink() or not path.is_file():
                return None
            size = path.stat().st_size
            if size > MAX_JSON:
                self.mark(name, "too_large", note=f"{size // (1024 * 1024)} MB, over the index limit")
                return None
            with path.open(encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, UnicodeDecodeError) as e:
            self.mark(name, "unreadable", note=type(e).__name__)
            return None
        except ValueError as e:
            self.mark(name, "corrupt", note=f"not valid JSON ({str(e)[:80]})")
            return None
        if isinstance(data, dict) and "success" in data and "data" in data:
            data = data["data"]
        self.mark(name, "ok")
        if size <= CACHE_BYTES:
            self._cache[name] = data
        return data

    def read_csv(self, name: str) -> Optional[List[Dict[str, str]]]:
        path = self.dir / name
        if path.is_symlink() or not path.is_file():
            return None
        size = path.stat().st_size
        if size > MAX_JSON:
            self.mark(name, "too_large", note=f"{size // (1024 * 1024)} MB, over the index limit")
            return None
        try:
            with path.open(encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
        except (OSError, UnicodeDecodeError, csv.Error) as e:
            self.mark(name, "corrupt", note=type(e).__name__)
            return None
        self.mark(name, "ok", rows=len(rows))
        return rows

    def mark(self, name: str, status: str, rows: Optional[int] = None, note: Optional[str] = None) -> None:
        cur = self.status.setdefault(name, {})
        if status != "ok" or not cur.get("status"):
            cur["status"] = status
        if rows is not None:
            cur["rows"] = rows
        if note:
            cur["note"] = note

    # ---- graph helpers ---------------------------------------------------------------------------------------
    def node(self, nid: str, ntype: str, label: str, **props: Any) -> str:
        if nid not in self.nodes:
            self.nodes[nid] = (ntype, label, {k: v for k, v in props.items() if v not in (None, "", [], {})})
        return nid

    def edge(self, src: str, dst: str, etype: str, weight: float = 1.0, **props: Any) -> None:
        self.edges.append((src, dst, etype, json.dumps(props, ensure_ascii=False) if props else None, weight))

    def person_node(self, aid: int) -> str:
        p = self.people.get(aid) or {}
        return self.node(f"person:{aid}", "person", p.get("name") or f"Person {aid}", segment=p.get("segment"),
                         country=p.get("country"), kind=p.get("kind"))

    def text(self, source: str, ref: str, aid: Optional[int], text: Any, *, round_: Optional[int] = None,
             verdict: Optional[str] = None, objection: Optional[str] = None) -> None:
        t = _str(text)
        if not t:
            return
        p = self.people.get(aid) if aid is not None else None
        self.texts.append((source, ref, aid, (p or {}).get("name"), (p or {}).get("segment"), (p or {}).get("country"),
                           round_, verdict, objection, t))

    def who(self, aid: Optional[int]) -> Tuple[Optional[str], Optional[str]]:
        p = self.people.get(aid) if aid is not None else None
        return ((p or {}).get("segment"), (p or {}).get("country"))

    def ensure_person(self, aid: Optional[int], **fields: Any) -> None:
        if aid is None:
            return
        p = self.people.setdefault(aid, {"agent_id": aid})
        for k, v in fields.items():
            if k not in ("traits", "communities") and isinstance(v, (dict, list)):
                v = _str(v, 300)          # a malformed file never reaches SQLite as an object
            if v not in (None, "") and not p.get(k):
                p[k] = v
        if p.get("name"):
            self.by_name.setdefault(str(p["name"]).strip().lower(), aid)

    # ---- people ------------------------------------------------------------------------------------------------
    def load_people(self) -> None:
        cfg = _obj(self.read("config.json"))
        self.config_meta = {k: cfg.get(k) for k in ("simulation_requirement", "llm_model", "simulation_id", "generated_at")}
        index = _list(cfg.get("persona_index"))
        types = {a.get("agent_id"): a.get("entity_type") for a in _list(cfg.get("agent_configs")) if isinstance(a, dict)}
        for p in index:
            if not isinstance(p, dict):
                continue
            aid = _int(p.get("agent_id"))
            if aid is None:
                continue
            habits = p.get("habits") if isinstance(p.get("habits"), dict) else None
            traits = {k: v for k, v in (("habits", habits), ("psych_traits", p.get("psych_traits")),
                                        ("languages", p.get("languages")), ("decision_role", p.get("decision_role")))
                      if v}
            self.ensure_person(aid, name=_str(p.get("name"), 200), kind=_str(p.get("kind"), 40), segment=_str(p.get("segment"), 200),
                               country=_str(p.get("country"), 100), city=_str(p.get("city"), 100), age=_int(p.get("age")),
                               gender=_str(p.get("gender"), 40), income=_str(p.get("income_level") or p.get("income"), 60),
                               occupation=_str(p.get("occupation"), 300), life_stage=_str(p.get("life_stage"), 120),
                               traits=traits or None, communities=[str(c) for c in _list(p.get("communities"))][:10],
                               model_provider=_str(p.get("model_provider"), 60), weight=_num(p.get("weight")),
                               interview_summary=_str(p.get("interview_summary"), 2000),
                               entity_type=p.get("entity_type") or types.get(aid))
        self.counts["persona_index"] = len(index)
        comm = _obj(cfg.get("community_config"))
        self.communities: Dict[str, Dict[str, Any]] = {}
        for c in _list(comm.get("communities")):
            if not isinstance(c, dict) or not c.get("name"):
                continue
            name = str(c["name"])[:200]
            members = [m for m in (_int(x) for x in _list(c.get("member_ids"))) if m is not None]
            self.communities[name] = {"kind": _str(c.get("kind"), 60), "norms": _str(c.get("norms"), 500), "members": members}
            acct = _int(c.get("account_id"))
            if acct is not None:
                self.ensure_person(acct, name=name, kind="community")
        for aid, p in self.people.items():
            for name in p.get("communities") or []:
                self.communities.setdefault(name, {"kind": None, "norms": None, "members": []})
        self.follows = [(a, b) for pair in _list(comm.get("follows"))[:200000] if isinstance(pair, list) and len(pair) == 2
                        for a, b in [(_int(pair[0]), _int(pair[1]))] if a is not None and b is not None]
        # other sources of people, for runs without a persona index
        profile_files = [] if index else sorted(n for n in os.listdir(self.dir) if PLATFORM_FILE.match(n) and n.startswith("profiles_"))
        for name in profile_files:
            for p in _list(self.read(name)):
                if not isinstance(p, dict):
                    continue
                aid = _int(p.get("user_id", p.get("agent_id")))
                self.ensure_person(aid, name=_str(p.get("name") or p.get("username"), 200), country=_str(p.get("country"), 100),
                                   age=_int(p.get("age")), gender=_str(p.get("gender"), 40),
                                   occupation=_str(p.get("profession"), 300))
        story = _obj(self.read("feed_story.json"))
        for key, p in _obj(story.get("people")).items():
            if isinstance(p, dict):
                self.ensure_person(_int(p.get("agent_id", key)), name=_str(p.get("name"), 200), kind=_str(p.get("kind"), 40),
                                   segment=_str(p.get("segment"), 200), country=_str(p.get("country"), 100))
        self.story = story
        brand = str(_obj(self.manifest.get("profile")).get("name") or "").strip().lower()
        for aid, p in self.people.items():
            if p.get("entity_type") == "Brand" or (brand and str(p.get("name") or "").strip().lower() == brand
                                                     and p.get("kind") != "persona"):
                self.brand_ids.add(aid)

    def write_people(self) -> None:
        rows, members = [], []
        for aid, p in sorted(self.people.items()):
            comms = p.get("communities") or []
            rows.append((aid, p.get("name"), p.get("kind"), p.get("segment"), p.get("country"), p.get("city"), p.get("age"),
                         tu.age_band(p.get("age")), p.get("gender"), p.get("income"), p.get("occupation"),
                         p.get("life_stage"), json.dumps(p["traits"], ensure_ascii=False) if p.get("traits") else None,
                         json.dumps(comms, ensure_ascii=False) if comms else None, p.get("model_provider"),
                         p.get("weight"), p.get("interview_summary")))
        member_sets: Dict[str, set] = defaultdict(set)
        for name, c in self.communities.items():
            member_sets[name].update(c["members"])
        for aid, p in self.people.items():
            for name in p.get("communities") or []:
                member_sets[name].add(aid)
        for name, ids in member_sets.items():
            for aid in ids:
                members.append((aid, name))
        self.c.executemany("INSERT INTO people VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        self.c.executemany("INSERT INTO memberships VALUES (?,?)", members)
        self.c.executemany("INSERT INTO communities VALUES (?,?,?,?)",
                           [(n, c["kind"], c["norms"], len(member_sets.get(n, ()))) for n, c in self.communities.items()])
        self.counts["people"] = sum(1 for p in self.people.values() if p.get("kind") in (None, "persona"))
        self.counts["personas"] = sum(1 for p in self.people.values() if p.get("kind") == "persona")
        # graph: people, their segment, country and communities
        for aid, p in self.people.items():
            pid = self.person_node(aid)
            if p.get("segment"):
                self.edge(pid, self.node(f"segment:{p['segment']}", "segment", p["segment"]), "belongs_to")
            if p.get("country"):
                self.edge(pid, self.node(f"country:{p['country']}", "country", p["country"]), "lives_in")
        for name, ids in member_sets.items():
            cid = self.node(f"community:{name}", "community", name, kind=self.communities.get(name, {}).get("kind"))
            for aid in ids:
                if aid in self.people:
                    self.edge(self.person_node(aid), cid, "belongs_to", via="community")
        for a, b in self.follows:
            if a in self.people and b in self.people:
                self.edge(self.person_node(a), self.person_node(b), "follows")
        self.community_of = {}
        for name, ids in member_sets.items():
            for aid in ids:
                self.community_of.setdefault(aid, name)

    # ---- survey ------------------------------------------------------------------------------------------------
    def load_survey(self) -> None:
        data = self.read("survey.json")
        partial = False
        if not isinstance(data, dict) or not isinstance(data.get("responses"), list):
            data = self.read("survey_partial.json") if (self.dir / "survey_partial.json").is_file() else None
            partial = isinstance(data, dict)
        rows: List[Dict[str, Any]] = []
        meta: Dict[str, Any] = {}
        if isinstance(data, dict) and isinstance(data.get("responses"), list):
            meta = {k: data.get(k) for k in ("offer", "goal", "mode", "currency", "platform", "asked_at", "retest")}
            # the run's own segment shrink settings (survey.shrink.segment_factor / segment_basis), as marketing.py reads them
            shrink_cfg = data.get("shrink") if isinstance(data.get("shrink"), dict) else {}
            factor = _num(shrink_cfg.get("segment_factor"))
            meta["shrink"] = {"segment_factor": factor if factor is not None and 0 <= factor <= 1 else None,
                              "segment_basis": _str(shrink_cfg.get("segment_basis"), 400)}
            for i, m in enumerate(_list(data.get("messages"))):
                self.c.execute("INSERT OR REPLACE INTO messages VALUES (?,?)", (i, _str(m, 2000)))
                self.node(f"message:{i}", "message", f"Message #{i + 1}", text=_str(m, 300))
            for r in data["responses"]:
                if not isinstance(r, dict):
                    continue
                a = _obj(r.get("answer"))
                ssr = _obj(a.get("ssr"))
                texts = _obj(a.get("texts"))
                rows.append({"agent_id": _int(r.get("agent_id")), "name": r.get("name"), "wording": r.get("wording"),
                             "assigned_message": _int(r.get("assigned_message")), "noticed": a.get("noticed"),
                             "interest": a.get("interest"), "trust": a.get("trust"), "would_click": a.get("would_click"),
                             "would_convert": a.get("would_convert"), "purchase_ssr": _obj(ssr.get("purchase")).get("mean"),
                             "recommend": a.get("recommend"), "objection_type": a.get("objection_type"),
                             "main_objection": a.get("main_objection"), "would_change_mind": a.get("would_change_mind"),
                             "quote": a.get("quote"), "best_message": a.get("best_message"),
                             "reason": texts.get("purchase") or texts.get("interest"),
                             "price_cheap": a.get("price_cheap"), "price_expensive": a.get("price_expensive")})
            self.mark("survey_partial.json" if partial else "survey.json", "ok", rows=len(rows))
        else:
            csv_rows = self.read_csv("survey_answers.csv") or []
            for r in csv_rows:
                aid = _int(r.get("agent_id"))
                self.ensure_person(aid, name=r.get("name"), segment=r.get("segment"), country=r.get("country"),
                                   age=_int(r.get("age")), gender=r.get("gender"))
                rows.append({**r, "agent_id": aid, "purchase_ssr": r.get("purchase_ssr_mean"),
                             "reason": r.get("purchase_text") or r.get("interest_text"),
                             "assigned_message": _int(r.get("assigned_message"))})
            if csv_rows:
                meta = {"source": "survey_answers.csv"}
        self.meta["survey"] = {**{k: v for k, v in meta.items() if v not in (None, "", {})}, "partial": partial,
                               "answered": len(rows)} if rows else None
        out = []
        offer = self.node("offer:main", "message", str(meta.get("offer") or "The offer")[:200])
        for r in rows:
            aid = r["agent_id"]
            self.ensure_person(aid, name=_str(r.get("name"), 200))
            seg, country = self.who(aid)
            p = self.people.get(aid, {})
            v = tu.verdict(r.get("would_convert"))
            otype = tu.objection_type(r.get("objection_type"), r.get("main_objection"))
            wording = r.get("wording")
            out.append((aid, p.get("name"), seg, country, tu.age_band(p.get("age")), p.get("gender"),
                        self.community_of.get(aid), json.dumps(wording, ensure_ascii=False) if isinstance(wording, (dict, list)) else _str(wording, 200),
                        r.get("assigned_message"), _bool(r.get("noticed")), _num(r.get("interest")), _num(r.get("trust")),
                        tu.verdict(r.get("would_click")), v, _num(r.get("purchase_ssr")), _num(r.get("recommend")),
                        otype, _str(r.get("main_objection")), _str(r.get("would_change_mind")), _str(r.get("quote")),
                        _str(r.get("best_message"), 40), _str(r.get("reason")), _num(r.get("price_cheap")),
                        _num(r.get("price_expensive"))))
            if aid is None:
                continue
            pid = self.person_node(aid)
            target = offer
            if r.get("assigned_message") is not None:
                idx = r["assigned_message"]
                target = self.node(f"message:{idx}", "message", f"Message #{idx + 1}")
                self.edge(pid, target, "saw")
            if v:
                self.edge(pid, target, {"yes": "said_yes_to", "maybe": "said_maybe_to", "no": "said_no_to"}[v])
            if otype:
                self.add_objection(aid, "survey", otype, r.get("main_objection"), v)
            ref = f"survey:{aid}"
            self.text("survey", ref, aid, r.get("reason"), verdict=v, objection=otype)
            self.text("survey_objection", ref, aid, r.get("main_objection"), verdict=v, objection=otype)
            self.text("survey_change_mind", ref, aid, r.get("would_change_mind"), verdict=v, objection=otype)
            self.text("survey_quote", ref, aid, r.get("quote"), verdict=v, objection=otype)
        self.c.executemany(f"INSERT INTO survey VALUES ({','.join('?' * 24)})", out)
        self.counts["survey"] = len(out)

    def add_objection(self, aid: Optional[int], source: str, otype: str, text: Any, v: Optional[str] = None) -> None:
        seg, country = self.who(aid)
        self.objection_rows.append((aid, source, otype, tu.label(otype), _str(text), seg, country, v,
                                    self.community_of.get(aid) if aid is not None else None))
        oid = self.node(f"objection:{otype}", "objection", tu.label(otype), type=otype)
        if aid is not None:
            self.edge(self.person_node(aid), oid, "raised", source=source)

    # ---- pitch and focus group ---------------------------------------------------------------------------------
    def load_pitch(self) -> None:
        data = _obj(self.read("pitch.json"))
        rows = []
        for p in _list(data.get("people")):
            if not isinstance(p, dict):
                continue
            aid = _int(p.get("agent_id"))
            self.ensure_person(aid, name=_str(p.get("name"), 200), segment=_str(p.get("segment"), 200),
                               country=_str(p.get("country"), 100))
            seg, country = self.who(aid)
            for turn in (1, 2):
                t = _obj(p.get(f"turn{turn}"))
                if not t:
                    continue
                v = tu.verdict(t.get("verdict") if turn == 1 else t.get("verdict") or p.get("final_verdict"))
                otype = tu.objection_type(t.get("objection_type"), t.get("objection") or t.get("remaining_objection"))
                text = t.get("reply")
                rows.append((aid, _str(p.get("name"), 200), seg, country, turn, v, otype, _str(text), _str(t.get("moved"), 40)))
                self.text("pitch", f"pitch:{aid}:{turn}", aid, text, verdict=v, objection=otype)
                if turn == 1 and otype:
                    self.add_objection(aid, "pitch", otype, t.get("objection"), v)
        self.c.executemany("INSERT INTO pitch_turns VALUES (?,?,?,?,?,?,?,?,?)", rows)
        self.counts["pitch_turns"] = len(rows)
        if data:
            self.meta["pitch"] = {k: data.get(k) for k in ("people_pitched", "answered", "pitch_score", "verdict_before",
                                                           "verdict_after", "channel") if data.get(k) is not None}

    def load_focus(self) -> None:
        data = _obj(self.read("focus_group.json"))
        if not data:
            return
        ids = {}
        rows = []
        i = 0
        for p in _list(data.get("participants")):
            if not isinstance(p, dict):
                continue
            aid = _int(p.get("agent_id"))
            pid = _str(p.get("id"), 40)
            ids[pid] = aid
            for kind, vkey, tkey in (("private_before", "pre", "pre_text"), ("private_after", "post", "post_text")):
                rows.append((i, None, pid, aid, _str(p.get("segment"), 200), kind, tu.verdict(p.get(vkey)),
                             _str(p.get(tkey))))
                i += 1
                self.text("focus_group", f"focus:{pid}:{kind}", aid, p.get(tkey), verdict=tu.verdict(p.get(vkey)))
        for t in _list(data.get("transcript")):
            if not isinstance(t, dict):
                continue
            aid = ids.get(_str(t.get("speaker"), 40))
            rows.append((i, _int(t.get("q")), _str(t.get("speaker"), 40), aid, _str(t.get("segment"), 200),
                         "moderator" if t.get("speaker") == "Moderator" else "said", None, _str(t.get("text"))))
            if t.get("speaker") != "Moderator":
                self.text("focus_group", f"focus:{t.get('speaker')}:{i}", aid, t.get("text"))
            i += 1
        self.c.executemany("INSERT INTO focus_turns VALUES (?,?,?,?,?,?,?,?)", rows)
        self.counts["focus_turns"] = len(rows)
        self.meta["focus_group"] = {"participants": len(ids), "shift": data.get("shift"),
                                    "guide": _list(data.get("guide"))[:8]}

    # ---- social ----------------------------------------------------------------------------------------------------
    def load_social(self) -> None:
        actions = self.read("actions.json")
        actions = actions if isinstance(actions, list) else []
        post_round: Dict[Tuple[str, int], int] = {}
        comment_round: Dict[Tuple[str, int], int] = {}
        for a in actions:
            if not isinstance(a, dict):
                continue
            plat, rnd, args = str(a.get("platform") or "reddit"), _int(a.get("round_num")), _obj(a.get("action_args"))
            t = a.get("action_type")
            if t == "CREATE_POST" and _int(args.get("post_id")) is not None:
                post_round[(plat, _int(args["post_id"]))] = rnd
            elif t in ("REPOST", "QUOTE_POST") and _int(args.get("new_post_id")) is not None:
                post_round[(plat, _int(args["new_post_id"]))] = rnd
            elif t == "CREATE_COMMENT" and _int(args.get("comment_id")) is not None:
                comment_round[(plat, _int(args["comment_id"]))] = rnd
        story_sent: Dict[Tuple[str, int], str] = {}
        brand_posts: set = set()
        for plat, block in _obj(self.story.get("platforms")).items():
            for p in _list(_obj(block).get("posts")):
                if not isinstance(p, dict):
                    continue
                pid = _int(p.get("post_id"))
                if pid is None:
                    continue
                if p.get("round") is not None:
                    post_round.setdefault((plat, pid), _int(p.get("round")))
                if p.get("is_brand"):
                    brand_posts.add((plat, pid))
                for c in _list(p.get("comments")):
                    if isinstance(c, dict) and _int(c.get("comment_id")) is not None:
                        key = (plat, _int(c["comment_id"]))
                        if c.get("sentiment"):
                            story_sent[key] = str(c["sentiment"])
                        if c.get("round") is not None:
                            comment_round.setdefault(key, _int(c.get("round")))
        self.meta["sentiment_method"] = self.story.get("sentiment_method") or "lexicon"
        posts, comments = [], []
        post_original: Dict[Tuple[str, int], int] = {}
        for name in sorted(n for n in os.listdir(self.dir) if PLATFORM_FILE.match(n)):
            kind, plat = PLATFORM_FILE.match(name).groups()
            if kind == "profiles":
                continue
            items = self.read(name)
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict):
                    continue
                aid = _int(it.get("user_id", it.get("agent_id")))
                seg, country = self.who(aid)
                content = it.get("content")
                if kind == "posts":
                    pid = _int(it.get("post_id"))
                    if pid is None:
                        continue
                    orig = _int(it.get("original_post_id"))
                    if orig is not None:
                        post_original[(plat, pid)] = orig
                    brand = int(aid in self.brand_ids or (plat, pid) in brand_posts)
                    sent = tu.sentiment(content or it.get("quote_content"))
                    rnd = post_round.get((plat, pid))
                    posts.append((pid, plat, aid, rnd, _str(content), _int(it.get("num_likes")) or 0,
                                  _int(it.get("num_dislikes")) or 0, _int(it.get("num_shares")) or 0, brand, orig,
                                  _str(it.get("quote_content")), sent, seg, country))
                    node = self.node(f"post:{plat}:{pid}", "post", tu.short(content or it.get("quote_content") or f"Post {pid}", 80),
                                     platform=plat, round=rnd, brand=brand or None, sentiment=sent)
                    if aid is not None:
                        self.edge(self.person_node(aid), node, "posted")
                    if orig is not None:
                        self.edge(node, self.node(f"post:{plat}:{orig}", "post", f"Post {orig}", platform=plat),
                                  "quotes" if it.get("quote_content") else "reposts")
                    self.mentions(node, content or it.get("quote_content"))
                    self.text("post", f"post:{plat}:{pid}", aid, content or it.get("quote_content"), round_=rnd)
                else:
                    cid = _int(it.get("comment_id"))
                    if cid is None:
                        continue
                    post_id = _int(it.get("post_id"))
                    sent = story_sent.get((plat, cid)) or tu.sentiment(content)
                    rnd = comment_round.get((plat, cid))
                    comments.append((cid, plat, post_id, aid, rnd, _str(content), _int(it.get("num_likes")) or 0,
                                     _int(it.get("num_dislikes")) or 0, sent, seg, country))
                    node = self.node(f"comment:{plat}:{cid}", "comment", tu.short(content or f"Comment {cid}", 80),
                                     platform=plat, round=rnd, sentiment=sent)
                    if aid is not None:
                        self.edge(self.person_node(aid), node, "posted")
                    if post_id is not None:
                        self.edge(node, self.node(f"post:{plat}:{post_id}", "post", f"Post {post_id}", platform=plat),
                                  "replied_to")
                    self.mentions(node, content)
                    self.text("comment", f"comment:{plat}:{cid}", aid, content, round_=rnd)
        self.c.executemany(f"INSERT INTO posts VALUES ({','.join('?' * 14)})", posts)
        self.c.executemany(f"INSERT INTO comments VALUES ({','.join('?' * 11)})", comments)
        self.counts["posts"], self.counts["comments"] = len(posts), len(comments)
        reactions = []
        kinds = {"LIKE_POST": ("liked", "post", "post_id"), "DISLIKE_POST": ("disliked", "post", "post_id"),
                 "LIKE_COMMENT": ("liked", "comment", "comment_id"), "DISLIKE_COMMENT": ("disliked", "comment", "comment_id"),
                 "REPOST": ("reposted", "post", None), "QUOTE_POST": ("quoted", "post", "quoted_id"),
                 "FOLLOW": ("followed", "user", None)}
        for a in actions:
            if not isinstance(a, dict) or a.get("action_type") not in kinds:
                continue
            kind, ttype, key = kinds[a["action_type"]]
            plat, args, aid = str(a.get("platform") or "reddit"), _obj(a.get("action_args")), _int(a.get("agent_id"))
            if a["action_type"] == "REPOST":
                target = post_original.get((plat, _int(args.get("new_post_id")) or -1))
            elif a["action_type"] == "FOLLOW":
                target = self.by_name.get(str(args.get("target_user_name") or "").strip().lower())
            else:
                target = _int(args.get(key))
            seg, country = self.who(aid)
            reactions.append((aid, plat, kind, ttype, target, _int(a.get("round_num")), seg, country))
            if aid is None or target is None:
                continue
            if ttype == "user":
                if target in self.people:
                    self.edge(self.person_node(aid), self.person_node(target), "follows")
            else:
                self.edge(self.person_node(aid), self.node(f"{ttype}:{plat}:{target}", ttype, f"{ttype.capitalize()} {target}",
                                                           platform=plat), kind)
        self.c.executemany("INSERT INTO reactions VALUES (?,?,?,?,?,?,?,?)", reactions)
        self.counts["reactions"] = len(reactions)
        self.counts["actions"] = len(actions)
        timeline = self.read("timeline.json")
        self.timeline = {(_int(r.get("round_num"))): r for r in (timeline if isinstance(timeline, list) else [])
                         if isinstance(r, dict) and _int(r.get("round_num")) is not None}

    def mentions(self, node: str, text: Any) -> None:
        for t in tu.objection_types_in(text):
            self.edge(node, self.node(f"objection:{t}", "objection", tu.label(t), type=t), "mentions")

    def write_rounds(self) -> None:
        stats: Dict[int, Dict[str, int]] = defaultdict(Counter)
        for table, key in (("posts", "posts"), ("comments", "comments")):
            for rnd, sent, n in self.c.execute(f"SELECT round, sentiment, COUNT(*) FROM {table} WHERE round IS NOT NULL "
                                               "GROUP BY round, sentiment"):
                stats[rnd][key] += n
                stats[rnd][sent or "neu"] += n
        for rnd, kind, n in self.c.execute("SELECT round, kind, COUNT(*) FROM reactions WHERE round IS NOT NULL "
                                           "GROUP BY round, kind"):
            if kind in ("liked", "disliked"):
                stats[rnd]["likes" if kind == "liked" else "dislikes"] += n
        rounds = sorted(set(stats) | set(k for k in self.timeline if k is not None))
        rows = []
        for r in rounds:
            t, s = _obj(self.timeline.get(r)), stats.get(r, {})
            rows.append((r, _int(t.get("total_actions")), _int(t.get("active_agents_count")), s.get("posts", 0),
                         s.get("comments", 0), s.get("likes", 0), s.get("dislikes", 0), s.get("pos", 0), s.get("neu", 0),
                         s.get("neg", 0)))
        self.c.executemany("INSERT INTO rounds VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        self.counts["rounds"] = len(rows)

    # ---- feed test -----------------------------------------------------------------------------------------------
    def load_feed(self) -> None:
        data = _obj(self.read("feed_test.json"))
        if not data:
            return
        creatives = {}
        for c in _list(data.get("creatives")):
            if isinstance(c, dict) and c.get("id"):
                cid = str(c["id"])[:120]
                creatives[cid] = c
                self.c.execute("INSERT OR REPLACE INTO creatives VALUES (?,?,?,?,?,?,?)",
                               (cid, _str(c.get("name"), 300), _str(c.get("platform"), 40), _str(c.get("headline"), 300),
                                _str(c.get("text")), _str(c.get("format"), 40), _str(c.get("cta"), 120)))
                self.node(f"creative:{cid}", "creative", _str(c.get("name"), 120) or cid, platform=c.get("platform"))
        rows = []
        for s in _list(data.get("sessions")):
            if not isinstance(s, dict):
                continue
            aid, ad, land = _int(s.get("agent_id")), _obj(s.get("ad")), s.get("landing")
            land = land if isinstance(land, dict) else None
            self.ensure_person(aid, name=_str(s.get("name"), 200), segment=_str(s.get("segment"), 200),
                               country=_str(s.get("country"), 100))
            seg, country = self.who(aid)
            cid = _str(s.get("creative_id"), 120)
            clicked = _bool(ad.get("click"))
            rows.append((aid, _str(s.get("name"), 200), seg or _str(s.get("segment"), 200), country or _str(s.get("country"), 100), cid,
                         _str(s.get("platform"), 40), _int(s.get("exposure")), _bool(ad.get("noticed")),
                         _bool(ad.get("stopped")), clicked, _bool(ad.get("hide")), _str(ad.get("reaction"), 40),
                         int(str(ad.get("share") or "none") != "none"), _bool(ad.get("save")), _num(ad.get("dwell")),
                         _num(ad.get("watched_pct")), _str(ad.get("thought")), _str(ad.get("comment")),
                         1 if land else 0, _bool((land or {}).get("loaded")), _bool((land or {}).get("started_form")),
                         _bool((land or {}).get("completed")), _str((land or {}).get("drop_reason")),
                         _str((land or {}).get("friction_gate"), 60), _str(s.get("model_provider"), 60)))
            if aid is not None and cid:
                cnode = self.node(f"creative:{cid}", "creative", cid)
                pnode = self.person_node(aid)
                self.edge(pnode, cnode, "saw", noticed=bool(ad.get("noticed")))
                if clicked:
                    self.edge(pnode, cnode, "clicked")
            ref = f"feed:{aid}:{cid}:{s.get('exposure')}"
            self.text("feed_thought", ref, aid, ad.get("thought"))
            self.text("feed_comment", ref, aid, ad.get("comment"))
            if land:
                drop = land.get("drop_reason")
                if drop and not land.get("completed"):
                    otype = tu.objection_type(None, drop) or "other"
                    self.add_objection(aid, "landing", otype, drop)
                    self.text("landing_drop", ref, aid, drop, objection=otype)
                self.text("landing_thought", ref, aid, land.get("thought"))
        self.c.executemany(f"INSERT INTO feed_sessions VALUES ({','.join('?' * 25)})", rows)
        self.counts["feed_sessions"] = len(rows)
        summary = _obj(data.get("summary"))
        per = _obj(summary.get("per_creative"))
        steps = []
        for cid in creatives or per:
            lf = _obj(_obj(per.get(cid)).get("landing"))
            if lf.get("clicks") is not None:
                seq = [("Clicked", lf.get("clicks")), ("Page loaded", lf.get("page_loaded")),
                       ("Started the form", lf.get("form_started")), ("Converted", lf.get("converted"))]
            else:
                q = self.c.execute("SELECT SUM(clicked), SUM(loaded), SUM(started_form), SUM(converted) FROM feed_sessions "
                                   "WHERE creative_id = ?", (cid,)).fetchone()
                seq = [("Clicked", q[0]), ("Page loaded", q[1]), ("Started the form", q[2]), ("Converted", q[3])]
            for i, (step, n) in enumerate(seq):
                if _int(n) is not None:
                    steps.append((cid, i, step, _int(n)))
        self.c.executemany("INSERT INTO landing_steps VALUES (?,?,?,?)", steps)
        self.feed_summary = {
            "summary": {"ranked": _list(summary.get("ranked"))[:20], "calibration": summary.get("calibration") or {},
                        "per_creative": {cid: {k: v.get(k) for k in ("expected_ctr", "ctr", "hide_rate", "impressions",
                                                                     "clicks", "thumb_stop", "noticed")}
                                         | {"landing": {k: _obj(v.get("landing")).get(k) for k in ("clicks", "load_rate", "converted")}}
                                         for cid, v in per.items() if isinstance(v, dict)}},
            "creatives": [{"id": cid, "platform": c.get("platform"), "name": c.get("name")} for cid, c in creatives.items()],
            "multi_seed": data.get("multi_seed") if isinstance(data.get("multi_seed"), dict) else None,
        }

    # ---- reports -----------------------------------------------------------------------------------------------
    def load_reports(self) -> None:
        rows = []
        for name in sorted(os.listdir(self.dir)):
            path = self.dir / name
            if not REPORT_FILE.match(name) or path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            kind, title, line, numbers, nrows = describe(name, path, size, self)
            st = self.status.get(name, {})
            if st.get("status") in ("corrupt", "unreadable", "too_large"):
                line = f"Could not be read: {st.get('note') or st['status']}."
            rows.append((name, kind, title, size, nrows, line, json.dumps(numbers, ensure_ascii=False) if numbers else None))
            self.node(f"report:{name}", "report", title, kind=kind, file=name)
        self.c.executemany("INSERT INTO reports VALUES (?,?,?,?,?,?,?)", rows)
        self.counts["reports"] = len(rows)

    # ---- market map (the knowledge graph the run was seeded with) -----------------------------------------------
    def load_market_map(self) -> None:
        g = _obj(self.read("graph.json"))
        names = {}
        for n in _list(g.get("nodes"))[:5000]:
            if isinstance(n, dict) and n.get("uuid"):
                names[n["uuid"]] = self.node(f"entity:{n['uuid']}", "entity", _str(n.get("name"), 200) or "Entity",
                                             summary=_str(n.get("summary"), 400),
                                             labels=[x for x in _list(n.get("labels")) if x != "Entity"][:4])
        for e in _list(g.get("edges"))[:20000]:
            if isinstance(e, dict) and e.get("source_node_uuid") in names and e.get("target_node_uuid") in names:
                self.edge(names[e["source_node_uuid"]], names[e["target_node_uuid"]], "related",
                          relation=_str(e.get("name"), 80), fact=_str(e.get("fact"), 400))
        self.counts["market_map_entities"] = len(names)

    # ---- run metadata --------------------------------------------------------------------------------------------
    def load_manifest(self) -> None:
        self.manifest = _obj(self.read("run_manifest.json"))

    def write_meta(self, fp: str, started: float) -> None:
        summary = _obj(self.read("summary.json"))
        status = _obj(self.read("run_status.json"))
        sim = _obj(self.read("simulation.json"))
        project = _obj(self.read("project.json"))
        profile = _obj(self.read("product_profile.json"))
        research = _obj(self.read("research.json"))
        m = self.manifest
        prov = _obj(m.get("provenance"))
        providers = Counter(p.get("model_provider") for p in self.people.values() if p.get("model_provider"))
        spend = _obj(self.read("spend_cap.json")) if (self.dir / "spend_cap.json").is_file() else {}
        if _num(spend.get("spent_usd")) is None:
            spend = _obj(m.get("spend_cap"))
        progress = last_progress(self.dir / "progress.log")
        rs = _obj(research.get("summary"))
        meta = {
            "schema_version": SCHEMA_VERSION, "fingerprint": fp, "run": self.dir.name, "built_at": time.time(),
            "title": m.get("title") or summary.get("project_name") or project.get("name") or self.dir.name,
            "brief": _str(project.get("simulation_requirement") or self.config_meta.get("simulation_requirement")
                          or summary.get("simulation_requirement"), 3000),
            "question": _str(m.get("requirement") or summary.get("simulation_requirement")
                             or self.config_meta.get("simulation_requirement"), 3000),
            "product": {k: profile.get(k) for k in ("name", "one_liner", "category", "offer") if profile.get(k)}
                       or _obj(m.get("profile")) or None,
            "models": {"providers": dict(providers), "llm_model": self.config_meta.get("llm_model"),
                       "provenance": {k: prov.get(k) for k in ("models", "model", "engine_commit") if prov.get(k)} or None},
            "spend": {k: spend.get(k) for k in ("spent_usd", "limit_usd", "calls", "reached") if spend.get(k) is not None} or None,
            "decision": summary.get("decision") if isinstance(summary.get("decision"), dict) else None,
            "has_summary": bool(summary.get("marketing")), "has_market_report": (self.dir / "market_report.json").is_file(),
            "status": {"runner": status.get("runner_status") or summary.get("runner_status"),
                       "simulation": sim.get("status") or summary.get("simulation_status"),
                       "round": status.get("current_round"), "rounds": status.get("total_rounds"),
                       "profiles_generated": sim.get("profiles_generated"), "profiles_count": sim.get("profiles_count"),
                       "error": m.get("error") or sim.get("error"), "progress": progress,
                       "started_at": m.get("started_at"), "finished_at": m.get("finished_at")},
            "manifest": {"project_id": m.get("project_id"), "out_dir": m.get("out_dir"), "simulation_id": m.get("simulation_id")},
            "research": {"quotes": rs.get("quotes") or len(_list(research.get("quotes"))), "query": rs.get("query"),
                         "sentiment": rs.get("sentiment"), "by_source": rs.get("by_source"),
                         "themes": [{"theme": t.get("theme"), "share_pct": t.get("share_pct"), "sentiment": t.get("sentiment")}
                                    for t in _list(rs.get("themes"))[:6] if isinstance(t, dict)]} if research else None,
            "counts": dict(self.counts), "feed_summary": self.feed_summary,
            "analyst_panel": analyst_consensus(self.read("analyst_panel.json")),
            "build_ms": round((time.perf_counter() - started) * 1000, 1),
            "build_cpu_ms": round((time.process_time() - self.cpu0) * 1000, 1),
        }
        for k in ("survey", "pitch", "focus_group", "sentiment_method"):
            if self.meta.get(k) is not None:
                meta[k] = self.meta[k]
        # files the index had to leave out: every answer that depends on one says so (query.incomplete_for)
        meta["incomplete"] = [{"file": n, "status": st["status"], "note": st.get("note")}
                              for n, st in sorted(self.status.items())
                              if st.get("status") in ("too_large", "corrupt", "unreadable")]
        self.c.executemany("INSERT INTO meta VALUES (?,?)",
                           [(k, json.dumps(v, ensure_ascii=False, default=str)) for k, v in meta.items()])
        files = {n: (s, t) for n, s, t in source_files(self.dir)}
        rows = []
        for name in sorted(set(files) | set(self.status)):
            st = self.status.get(name, {})
            size, mtime = files.get(name, (None, None))
            rows.append((name, size, mtime, st.get("status") or "not_used", st.get("rows"), st.get("note")))
        self.c.executemany("INSERT INTO sources VALUES (?,?,?,?,?,?)", rows)


def analyst_consensus(data: Any) -> Optional[Dict[str, Any]]:
    cons = _obj(_obj(data).get("consensus"))
    v = _obj(cons.get("verdict"))
    if not v.get("winner"):
        return None
    return {"verdict": {"winner": v.get("winner"), "agreement": v.get("agreement")}, "analysts_ok": cons.get("analysts_ok")}


def last_progress(path: Path) -> Optional[str]:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 4096))
            tail = f.read().decode("utf-8", "replace").strip().splitlines()
    except OSError:
        return None
    return tu.short(tail[-1], 300) if tail else None


KINDS = {
    "summary.json": ("summary", "Key numbers and decision"), "market_report.json": ("market_report", "Market report"),
    "market_report.md": ("market_report", "Market report (Markdown)"), "report.md": ("narrative", "Narrative report"),
    "survey.json": ("survey", "Buyer survey"), "survey_partial.json": ("survey", "Buyer survey (partial)"),
    "survey_answers.csv": ("survey", "Survey answers (table)"), "feed_test.json": ("feed_test", "Feed test"),
    "feed_test_sessions.csv": ("feed_test", "Feed sessions (table)"), "feed_test_creatives.csv": ("feed_test", "Creatives (table)"),
    "feed_story.json": ("social", "Social feed"), "pitch.json": ("pitch", "Sales rehearsal"),
    "analyst_panel.json": ("panel", "Analyst panel"), "focus_group.json": ("focus_group", "Focus group"),
    "config.json": ("people", "Simulated people and settings"), "actions.json": ("social", "Recorded actions"),
    "timeline.json": ("social", "Round timeline"), "agent_stats.json": ("social", "Activity per person"),
    "graph.json": ("market_map", "Market map"), "ontology.json": ("market_map", "Market map types"),
    "project.json": ("setup", "Project"), "product_profile.json": ("setup", "Product profile"),
    "research.json": ("research", "Real-world research"), "run_manifest.json": ("setup", "Run manifest"),
    "run_status.json": ("setup", "Run status"), "simulation.json": ("setup", "Simulation"),
    "action_plan.json": ("plan", "Action plan"), "leads.csv": ("pitch", "Lead scores (table)"),
    "segments.csv": ("survey", "Audiences (table)"), "behavior_state.json": ("people", "Moods and memory"),
    "dashboard.html": ("dashboard", "Dashboard"), "disclosure.md": ("trust", "AI-use disclosure"),
    "ideas.json": ("ideas", "Test ideas"), "ideas.md": ("ideas", "Test ideas (Markdown)"),
    "calibration.json": ("calibration", "Real-sample check"), "backtest.json": ("calibration", "Backtest"),
    "real_check.md": ("trust", "Real-people check kit"), "real_check.csv": ("trust", "Real-people check (table)"),
    "experiment_result.json": ("experiment", "Experiment result"), "abtest.json": ("abtest", "Real A/B test"),
    "website_test.json": ("website", "Website test"), "email_test.json": ("email", "Email test"),
    "questionnaire.json": ("questionnaire", "Questionnaire"), "competitor_intel.json": ("research", "Competitor notes"),
    "cro_lab.json": ("cro", "Landing page lab"), "gtm_suite.json": ("plan", "Go-to-market plan"),
    "brain_response.json": ("research", "Predicted brain response"), "spend_cap.json": ("trust", "Spending cap"),
}


def describe(name: str, path: Path, size: int, b: Builder) -> Tuple[str, str, str, Dict[str, Any], Optional[int]]:
    """(kind, title, one line, headline numbers, rows) for one saved file, from what the build already read or a
    cheap look at small files. Never a model call."""
    kind, title = KINDS.get(name, (None, None))
    m = PLATFORM_FILE.match(name)
    if m and not kind:
        kind, title = ("social" if m.group(1) != "profiles" else "people",
                       {"posts": "Posts", "comments": "Comments", "profiles": "Profiles"}[m.group(1)] + f" ({m.group(2)})")
    if not kind:
        stem, ext = os.path.splitext(name)
        kind, title = ext.lstrip("."), stem.replace("_", " ").capitalize()
    c = b.c
    numbers: Dict[str, Any] = {}
    line = ""
    nrows = None
    try:
        if name in ("survey.json", "survey_partial.json", "survey_answers.csv") and b.counts.get("survey"):
            n = b.counts["survey"]
            yes, maybe, no = (c.execute("SELECT COUNT(*) FROM survey WHERE verdict = ?", (v,)).fetchone()[0]
                              for v in ("yes", "maybe", "no"))
            numbers = {"answered": n, "yes_pct": tu.pct(yes, n), "maybe_pct": tu.pct(maybe, n), "no_pct": tu.pct(no, n)}
            line = f"{n:,} people answered: {numbers['yes_pct']}% yes, {numbers['maybe_pct']}% maybe, {numbers['no_pct']}% no."
            if name == "survey_partial.json" and (b.dir / "survey.json").is_file():
                line = "An earlier, partial save of the survey; survey.json is the full one."
            nrows = n
        elif name == "summary.json" or name == "market_report.json":
            d = _obj(b.read(name)) if size < 5_000_000 else {}
            if name == "summary.json":
                dec = _obj(d.get("decision"))
                numbers = {"decision": dec.get("decision"), "people": _obj(d.get("marketing")).get("people")}
                line = (f"Decision: {dec.get('decision')}. {dec.get('summary') or ''}".strip() if dec.get("decision")
                        else "Key numbers without a decision.")
            else:
                ex = _obj(_obj(d.get("sections")).get("executive_summary"))
                numbers = {"decision": ex.get("decision")}
                line = tu.short(ex.get("headline") or "Plain-language market report.", 240)
        elif name == "feed_test.json" and b.feed_summary:
            per = b.feed_summary["summary"]["per_creative"]
            ranked = b.feed_summary["summary"]["ranked"] or list(per)
            best = ranked[0] if ranked else None
            numbers = {"creatives": len(per), "sessions": b.counts.get("feed_sessions"),
                       "best": best, "best_expected_ctr": _obj(per.get(best)).get("expected_ctr") if best else None}
            line = (f"{len(per)} ads shown in {b.counts.get('feed_sessions', 0):,} feed sessions; best: {best} "
                    f"({numbers['best_expected_ctr']}% expected click rate)." if best else "Feed test with no ranked ads.")
        elif name == "pitch.json" and b.meta.get("pitch"):
            p = b.meta["pitch"]
            before, after = _obj(p.get("verdict_before")), _obj(p.get("verdict_after"))
            numbers = {"pitched": p.get("people_pitched"), "yes_before": before.get("yes"), "yes_after": after.get("yes")}
            line = (f"{p.get('people_pitched') or 0:,} people pitched; yes {before.get('yes')}% before the rebuttal, "
                    f"{after.get('yes')}% after; no {before.get('no')}% to {after.get('no')}%.")
        elif name == "focus_group.json" and b.meta.get("focus_group"):
            f = b.meta["focus_group"]
            line = f"{f['participants']} people in a moderated discussion over {len(f.get('guide') or [])} questions."
            numbers = {"participants": f["participants"]}
        elif name == "config.json":
            segs = c.execute("SELECT COUNT(DISTINCT segment) FROM people WHERE segment IS NOT NULL").fetchone()[0]
            numbers = {"people": b.counts.get("personas") or b.counts.get("people"), "segments": segs,
                       "communities": len(getattr(b, "communities", {}))}
            line = f"{numbers['people'] or 0:,} simulated people in {segs} segments and {numbers['communities']} communities."
        elif name == "feed_story.json":
            line = f"The social feed: {b.counts.get('posts', 0):,} posts and {b.counts.get('comments', 0):,} comments with reply sentiment."
        elif m and m.group(1) in ("posts", "comments"):
            n = c.execute(f"SELECT COUNT(*) FROM {m.group(1)} WHERE platform = ?", (m.group(2),)).fetchone()[0]
            numbers, nrows = {m.group(1): n}, n
            line = f"{n:,} {m.group(1)} on {m.group(2).capitalize()}." if n else f"No {m.group(1)} were saved."
        elif m and m.group(1) == "profiles":
            d = b.read(name)
            nrows = len(d) if isinstance(d, list) else 0
            line = f"{nrows:,} platform profiles." if nrows else "No profiles were saved."
        elif name == "actions.json":
            n = b.counts.get("actions", 0)
            numbers, nrows = {"actions": n}, n
            line = f"{n:,} recorded actions in the social rounds." if n else "No actions were recorded."
        elif name == "timeline.json":
            n = b.counts.get("rounds", 0)
            line = f"{n} rounds of social activity." if n else "No rounds ran."
        elif name == "agent_stats.json":
            d = b.read(name)
            nrows = len(d) if isinstance(d, list) else 0
            line = f"Activity counts for {nrows:,} people." if nrows else "No one acted yet."
        elif name == "graph.json":
            g = _obj(b.read(name))
            numbers = {"nodes": g.get("node_count") or len(_list(g.get("nodes"))), "edges": g.get("edge_count") or len(_list(g.get("edges")))}
            line = f"Market map with {numbers['nodes']} entities and {numbers['edges']} relations from the brief."
        elif name == "ontology.json":
            o = _obj(_obj(b.read(name)).get("ontology"))
            line = f"{len(_list(o.get('entity_types')))} entity types and {len(_list(o.get('edge_types')))} relation types for the market map."
        elif name == "research.json":
            r = _obj(_obj(b.read(name)).get("summary"))
            s = _obj(r.get("sentiment"))
            numbers = {"quotes": r.get("quotes")}
            line = (f"{r.get('quotes')} real quotes about {r.get('query')!r}: {s.get('pos', 0)} positive, "
                    f"{s.get('neg', 0)} negative, {s.get('neu', 0)} neutral." if r else "Real-world research.")
        elif name == "product_profile.json":
            p = _obj(b.read(name))
            line = tu.short(f"{p.get('name') or 'The product'}: {p.get('one_liner') or p.get('what_it_does') or ''}", 240)
        elif name == "project.json":
            p = _obj(b.read(name))
            line = f"Project status: {p.get('status') or 'unknown'}."
        elif name == "run_manifest.json":
            line = tu.short(f"Run record: {b.manifest.get('title') or name}", 240)
        elif name == "run_status.json":
            s = _obj(b.read(name))
            line = f"Runner {s.get('runner_status') or 'unknown'}, round {s.get('current_round') or 0} of {s.get('total_rounds') or 0}."
        elif name == "simulation.json":
            s = _obj(b.read(name))
            line = (f"Simulation {s.get('status') or 'unknown'}; {s.get('profiles_count') or 0:,} profiles"
                    f"{' generated' if s.get('profiles_generated') else ' (not finished)'}.")
        elif name == "analyst_panel.json":
            a = analyst_consensus(b.read(name)) if size < 5_000_000 else None
            line = (f"Simulated analysts: {a['verdict']['winner']} ({a['verdict']['agreement']}% agree)." if a
                    else "Simulated analyst panel.")
        elif name == "action_plan.json":
            d = _obj(b.read(name))
            fixes = _list(d.get("fixes"))
            line = tu.short(f"First fix: {fixes[0]}", 240) if fixes else "Action plan."
        elif name.endswith(".csv"):
            nrows = csv_rows(path)
            line = f"A table with {nrows:,} rows." if nrows is not None else "A table."
        elif name.endswith(".md"):
            line = md_line(path) or f"{title}."
        elif name.endswith(".html"):
            line = "The exported dashboard: one self-contained page."
        elif name.endswith(".json"):
            if size > 5_000_000:
                line = f"A large JSON file ({size / 1_048_576:.1f} MB)."
            else:
                d = b.read(name)
                line = (f"{len(d):,} records." if isinstance(d, list) else
                        f"Fields: {', '.join(list(d)[:6])}." if isinstance(d, dict) else "Saved data.")
    except (sqlite3.Error, OSError, TypeError, ValueError, KeyError) as e:
        line = f"Saved file ({type(e).__name__} while summarising)."
    if size == 0:
        line = "An empty file."
    elif name.endswith(".json") and line == "" :
        line = f"{title}."
    return kind, title or name, line or f"{title}.", {k: v for k, v in numbers.items() if v is not None}, nrows


def csv_rows(path: Path) -> Optional[int]:
    """Data rows of a CSV: parsed when small, else counted as line breaks (quoted line breaks make it an estimate)."""
    try:
        if path.stat().st_size <= 512 * 1024:
            with path.open(encoding="utf-8", newline="") as f:
                return max(0, sum(1 for _ in csv.reader(f)) - 1)
        n = 0
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                n += chunk.count(b"\n")
        return max(0, n - 1)
    except (OSError, UnicodeDecodeError, csv.Error):
        return None


def md_line(path: Path) -> Optional[str]:
    try:
        with path.open(encoding="utf-8") as f:
            for raw in f.read(20000).splitlines():
                s = raw.strip().lstrip("#>").strip().strip("*").strip()
                if s and not s.startswith(("|", "---", "<")):
                    return tu.short(s, 200)
    except (OSError, UnicodeDecodeError):
        return None
    return None


def build_index(run_dir: Path, dest: Path, fp: str) -> Dict[str, Any]:
    started = time.perf_counter()
    conn = sqlite3.connect(str(dest))
    try:
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.executescript(DDL)
        b = Builder(Path(run_dir), conn)
        b.load_manifest()
        b.load_people()
        # people first in memory; the answers below may add names, so the table is written after them
        b.load_survey()
        b.load_pitch()
        b.load_focus()
        b.load_social()
        b.load_feed()
        b.write_people()
        # rows written before memberships were known: fill the survey's and objections' community now
        b.c.executemany("INSERT INTO objections VALUES (?,?,?,?,?,?,?,?,?)",
                        [r[:8] + (b.community_of.get(r[0]) if r[0] is not None else None,) for r in b.objection_rows])
        b.c.execute("UPDATE survey SET community = (SELECT community FROM memberships m WHERE m.agent_id = survey.agent_id "
                    "LIMIT 1) WHERE community IS NULL")
        b.write_rounds()
        b.load_market_map()
        b.load_reports()
        b.c.executemany("INSERT INTO texts (source, ref, agent_id, name, segment, country, round, verdict, objection_type, text) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)", b.texts)
        b.c.execute("INSERT INTO texts_fts(texts_fts) VALUES ('rebuild')")
        b.counts["texts"] = len(b.texts)
        b.counts["objections"] = len(b.objection_rows)
        b.c.executemany("INSERT OR IGNORE INTO nodes VALUES (?,?,?,?)",
                        [(nid, t, label, json.dumps(props, ensure_ascii=False) if props else None)
                         for nid, (t, label, props) in b.nodes.items()])
        b.c.executemany("INSERT INTO edges VALUES (?,?,?,?,?)", b.edges)
        b.counts["nodes"], b.counts["edges"] = len(b.nodes), len(b.edges)
        b.c.executescript(INDEXES)
        b.write_meta(fp, started)
        conn.commit()
        conn.execute("ANALYZE")
        conn.commit()
    finally:
        conn.close()
    return {"build_ms": round((time.perf_counter() - started) * 1000, 1)}
