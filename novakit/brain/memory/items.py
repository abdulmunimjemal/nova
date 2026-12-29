"""Memory items in the database: reading them, finding them by name or word, and how alive each one is."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from novakit.core import store as store_mod
from novakit.core.log import log
from novakit.brain.memory.threats import threat_reason
from novakit.brain.memory.render import _numbered, calendar_words, strip_date_mark, today


SECTIONS = ("user", "people", "projects", "tools", "nova")

MAX_ENTRY_CHARS = 600       # one entry should be a short fact, not a document

KINDS = ("fact", "preference", "opinion", "event", "procedure")

ENTITY_TYPES = ("self", "person", "place", "project", "thing")

ROLES = ("about", "with", "at")

PRECISIONS = ("time", "day", "week", "month", "year", "yearly")   # yearly: the same day every year (a birthday)

SELF_ID = 1                 # the entity that is the person themselves

DEFAULT_HALF_LIFE = {1: 3.0, 2: 14.0, 3: 60.0, 4: 240.0}     # days, by importance; 5 and pinned do not fade

INDEX_KEY, INDEX_VERSION = "memory.index", 2                  # state: what the search rows hold (2: calendar words)

COMING_DAYS = 14            # events this many days ahead are under "Coming up"

PACK_CUT, PACK_ITEMS, PACK_CHARS = 0.6, 6, 1200   # the recall pack: share of the best score, most items, characters

FOLLOW_UP_DAYS, FOLLOW_UP_MAX = 7, 1      # an event that passed shows under "To ask about" this many days; the latest only

FADE_BELOW = 0.05           # the daily pass hides unused items of importance 1 or 2 weaker than this

MAX_HALF_LIFE = 3650.0      # days; use keeps an item alive, up to about ten years

def scan_text(text: str) -> str | None:
    """A plain-English refusal reason if text looks like an injection or holds a secret, else None."""
    if why := threat_reason(text):
        return f"Not saved: the text {why}. Memory and skills only hold plain facts and procedures."
    return None

# ---- tolerant matching (adapted from Hermes memory_tool_store) --------------------------------
_MATCH_FOLD = str.maketrans({**dict.fromkeys("\"`\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f", "'"),
                             **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")})

def _norm(text: str) -> str:
    return " ".join(str(text).replace("\\n", " ").translate(_MATCH_FOLD).split()).lower()

def find_entry(entries: list[str], old_text: str) -> tuple[int | None, list[int]]:
    """(index, candidates). index is set when exactly one distinct entry matches: a whole-entry
    exact match wins, then byte-exact substring, then a quote/dash/space/case folded substring.
    When several distinct entries match, index is None and candidates lists them."""
    exact = [i for i, e in enumerate(entries) if e == old_text]
    matches = exact or [i for i, e in enumerate(entries) if old_text in e]
    if not matches:
        needle = _norm(old_text)
        if any(c.isalnum() for c in needle):
            matches = [i for i, e in enumerate(entries) if needle in _norm(e)]
    if len({entries[i] for i in matches}) > 1:
        return None, matches
    return (matches[0] if matches else None), matches

def closest_entries(entries: list[str], old_text: str, n: int = 3) -> list[str]:
    words = set(re.findall(r"\w+", old_text.lower()))
    if not words:
        return []
    scored = sorted(((len(words & set(re.findall(r"\w+", e.lower()))) / len(words), i)
                     for i, e in enumerate(entries)), key=lambda p: (-p[0], p[1]))
    return [entries[i] for s, i in scored[:n] if s >= 0.3]

def _json_list(raw) -> list:
    if isinstance(raw, list):
        return raw
    try:
        got = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return got if isinstance(got, list) else []

CORE_SHOWN = 8     # the weightiest current facts the learning step always sees


# The memory tables' own versions, applied in order once each (schema_version, part "memory"). A step only adds: an
# older Nova reading a newer file still works, and a step that ran in another process is not run again.
SCHEMA_PART = "memory"
MIGRATIONS: list[tuple[int, str, list[str]]] = [
    (1, "who asked for each write", ["ALTER TABLE memories ADD COLUMN origin TEXT NOT NULL DEFAULT ''",
                                     "ALTER TABLE memory_log ADD COLUMN origin TEXT NOT NULL DEFAULT ''"]),
    (2, "a time line: the conversations about each person; the items a period's gist stands for",
     ["CREATE TABLE IF NOT EXISTS session_entities (session_id INTEGER NOT NULL, entity_id INTEGER NOT NULL, "
      "PRIMARY KEY (session_id, entity_id))",
      "CREATE INDEX IF NOT EXISTS session_entities_entity ON session_entities(entity_id, session_id)",
      "INSERT OR IGNORE INTO session_entities SELECT m.source_session, me.entity_id FROM memories m "
      "JOIN memory_entities me ON me.memory_id = m.id WHERE m.source_session IS NOT NULL",
      "ALTER TABLE memories ADD COLUMN covers TEXT NOT NULL DEFAULT '[]'"]),
    (3, "what was going on in a week, month or year: a time line beside the items, never a current fact",
     ["CREATE TABLE IF NOT EXISTS periods (id INTEGER PRIMARY KEY AUTOINCREMENT, scale TEXT NOT NULL, start TEXT NOT "
      "NULL, end TEXT NOT NULL, text TEXT NOT NULL, covers TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, "
      "origin TEXT NOT NULL DEFAULT '', UNIQUE (scale, start))",
      "INSERT OR IGNORE INTO periods(scale, start, end, text, covers, created_at, origin) SELECT "
      "substr(key, 8, instr(substr(key, 8), ':') - 1), substr(happens_at, 1, 10), substr(ends_at, 1, 10), text, covers, "
      "created_at, origin FROM memories WHERE key LIKE 'period:%'",
      "DELETE FROM memories_fts WHERE rowid IN (SELECT id FROM memories WHERE key LIKE 'period:%')",
      "DELETE FROM memory_entities WHERE memory_id IN (SELECT id FROM memories WHERE key LIKE 'period:%')",
      "DELETE FROM memories WHERE key LIKE 'period:%'"]),
]


class ItemsMixin:
    """The part of Memory that reads items and finds them."""

    def _migrate_schema(self) -> None:
        st = self.store
        with self.writer.turn():
            st._exec("CREATE TABLE IF NOT EXISTS schema_version (part TEXT PRIMARY KEY, version INTEGER NOT NULL, "
                     "updated_at TEXT NOT NULL)")
            row = st._one("SELECT version FROM schema_version WHERE part = ?", (SCHEMA_PART,))
            have = int(row["version"]) if row else 0
            for version, _why, steps in MIGRATIONS:
                if version <= have:
                    continue
                with st.transaction():
                    for sql in steps:
                        try:
                            st._exec(sql)
                        except sqlite3.OperationalError as e:      # another process ran it first
                            if "duplicate column" not in str(e):
                                raise
                    st._exec("INSERT INTO schema_version(part, version, updated_at) VALUES (?,?,?) ON CONFLICT(part) "
                             "DO UPDATE SET version = excluded.version, updated_at = excluded.updated_at",
                             (SCHEMA_PART, version, store_mod.now_iso()))

    def schema_version(self) -> int:
        row = self.store._one("SELECT version FROM schema_version WHERE part = ?", (SCHEMA_PART,))
        return int(row["version"]) if row else 0

    @contextmanager
    def by(self, prov):
        """Every write inside says it came from prov (a writer.Provenance), on this thread."""
        before = getattr(self.writer.local, "by", None)
        self.writer.local.by = prov
        try:
            yield prov
        finally:
            self.writer.local.by = before

    def _origin(self) -> str:
        prov = self.writer.provenance()
        return prov.origin if prov else ""

    def _reindex_once(self) -> None:
        """Rebuild every item's search row once when what goes into it changed (INDEX_VERSION)."""
        try:
            if self.store.get_state(INDEX_KEY) == INDEX_VERSION:
                return
            for r in self.store._all("SELECT id FROM memories WHERE status != 'forgotten'"):
                self._index(r["id"])
            self.store.set_state(INDEX_KEY, INDEX_VERSION)
        except Exception as e:                       # the old rows still work; try again next start
            log(f"  (memory reindex skipped: {type(e).__name__})")

    @staticmethod
    def half_life(importance: int) -> float | None:
        """Days until an unused item is half as strong, from its importance. None: it does not fade."""
        return None if importance >= 5 else DEFAULT_HALF_LIFE.get(max(1, int(importance)), DEFAULT_HALF_LIFE[2])

    # ---- rows ----------------------------------------------------------------------------------
    def _ensure_self(self) -> None:
        now = store_mod.now_iso()
        self.store._exec("INSERT OR IGNORE INTO entities(id, type, name, created_at, updated_at) VALUES (?,?,?,?,?)",
                         (SELF_ID, "self", "", now, now))

    def items(self, ids: list[int] | None = None, now: bool = False) -> list[dict]:
        """Every memory item (or those with ids), oldest first, each with its links under "about". now: only those true
        now (live, not ended, not merged)."""
        if ids is not None and not ids:
            return []
        conds = ([f"m.id IN ({','.join('?' for _ in ids)})"] if ids else []) + (
            ["m.status = 'live' AND m.valid_until IS NULL"] if now else [])
        where = " WHERE " + " AND ".join(conds) if conds else ""
        rows = self.store._all(f"SELECT * FROM memories m{where} ORDER BY m.id", list(ids or []))
        if not rows:
            return []
        links: dict[int, list[dict]] = {}
        aliases: dict[int, list] = {}
        on = f"WHERE me.memory_id IN ({','.join('?' for _ in rows)})" if ids else (
            "JOIN memories m ON m.id = me.memory_id" + where)     # every row: no list of ids to send
        for r in self.store._all(
                "SELECT me.memory_id, me.role, e.id, e.type, e.name, e.relation, e.aliases FROM memory_entities me "
                f"JOIN entities e ON e.id = me.entity_id {on} ORDER BY e.id", [r["id"] for r in rows] if ids else []):
            if r["id"] not in aliases:
                aliases[r["id"]] = _json_list(r["aliases"])
            links.setdefault(r["memory_id"], []).append(
                {"id": r["id"], "type": r["type"], "name": r["name"], "relation": r["relation"], "role": r["role"],
                 "aliases": aliases[r["id"]]})
        for r in rows:
            r["about"] = links.get(r["id"], [])
            r["source_messages"] = _json_list(r.get("source_messages"))
        return rows

    def item(self, mid: int) -> dict | None:
        got = self.items([mid])
        return got[0] if got else None

    def current(self) -> list[dict]:
        """Items that are true now: live, not ended, not merged into another."""
        return self.items(now=True)

    def entities(self) -> list[dict]:
        return [dict(e, aliases=_json_list(e["aliases"])) for e in self.store._all("SELECT * FROM entities ORDER BY id")]

    def _entity(self, a: dict) -> int:
        """The id of the entity a names ({name, type, relation}), made when it is new. The person themselves is
        SELF_ID. A name matches an existing name or alias (case and quotes folded); two people with one name are kept
        apart by different relations."""
        etype = str(a.get("type") or "person").strip().lower()
        if etype == "self":
            return SELF_ID
        name = " ".join(str(a.get("name") or "").split())[:80]
        if not name:
            return SELF_ID
        etype = etype if etype in ENTITY_TYPES else "thing"
        rel = " ".join(str(a.get("relation") or a.get("relation_to_user") or "").split())[:60]
        if int(a.get("id") or 0) > 0 and self.store._one("SELECT id FROM entities WHERE id = ?", (int(a["id"]),)):
            return int(a["id"])
        others = [" ".join(str(x).split())[:80] for x in a.get("aliases") or [] if str(x).strip()]
        wants = {_norm(name), *(_norm(x) for x in others)}       # a nickname given with the name is the same person
        same = [e for e in self.entities() if e["id"] != SELF_ID and
                wants & {_norm(e["name"]), *(_norm(x) for x in e["aliases"])}]
        if rel:
            same = [e for e in same if not e["relation"] or _norm(e["relation"]) == _norm(rel)] or (
                [] if any(e["relation"] for e in same) else same)
        now = store_mod.now_iso()
        if same:
            e = same[0]
            if rel and not e["relation"]:
                self.store._exec("UPDATE entities SET relation = ?, updated_at = ? WHERE id = ?", (rel, now, e["id"]))
            known = {_norm(e["name"]), *(_norm(x) for x in e["aliases"])}
            more = [x for x in dict.fromkeys([name, *others]) if _norm(x) not in known]
            if more:
                self.store._exec("UPDATE entities SET aliases = ?, updated_at = ? WHERE id = ?",
                                 (json.dumps(e["aliases"] + more, ensure_ascii=False), now, e["id"]))
            return e["id"]
        aliases = [x for x in dict.fromkeys(others) if _norm(x) != _norm(name)]
        return self.store._exec("INSERT INTO entities(type, name, relation, aliases, created_at, updated_at) "
                                "VALUES (?,?,?,?,?,?)", (etype, name, rel, json.dumps(aliases, ensure_ascii=False),
                                                         now, now)).lastrowid

    def _link(self, mid: int, about: list[dict] | None) -> None:
        for a in about or [{"type": "self"}]:
            role = a.get("role") if a.get("role") in ROLES else "about"
            eid = self._entity(a)
            self.store._exec("INSERT OR IGNORE INTO memory_entities(memory_id, entity_id, role) VALUES (?,?,?)",
                             (mid, eid, role))
            self.store._exec("INSERT OR IGNORE INTO session_entities(session_id, entity_id) SELECT source_session, ? "
                             "FROM memories WHERE id = ? AND source_session IS NOT NULL", (eid, mid))   # the time line

    def _index(self, mid: int) -> None:
        """The item's search row: its text, its cue words, and the names, other names and relations of what it is
        about (so "my sister" finds what is linked to the sister)."""
        row = self.store._one("SELECT text, cues, happens_at, ends_at, valid_from, valid_until, precision FROM memories "
                              "WHERE id = ?", (mid,))
        self.store._exec("DELETE FROM memories_fts WHERE rowid = ?", (mid,))
        if not row:
            return
        names = []
        for e in self.store._all("SELECT e.name, e.aliases, e.relation FROM memory_entities me JOIN entities e "
                                 "ON e.id = me.entity_id WHERE me.memory_id = ? AND e.id != ?", (mid, SELF_ID)):
            names += [e["name"], *_json_list(e["aliases"]), e["relation"]]
        when = calendar_words(row["happens_at"], row["ends_at"], row["valid_from"], row["valid_until"], row["precision"])
        self.store._exec("INSERT INTO memories_fts(rowid, text, cues, names) VALUES (?,?,?,?)",
                         (mid, row["text"], " ".join(x for x in (row["cues"], when) if x), " ".join(n for n in names if n)))

    @property
    def _version(self) -> int:
        """Goes up with every change to memory (each one is logged), so caches know when to start over."""
        row = self.store._one("SELECT MAX(id) AS v FROM memory_log")
        return int(row["v"] or 0) if row else 0

    def _log(self, action: str, mid: int | None, old: str | None, new: str | None, source: str) -> None:
        self.store._exec("INSERT INTO memory_log(ts, action, memory_id, old_text, new_text, source, origin) "
                         "VALUES (?,?,?,?,?,?,?)", (store_mod.now_iso(), action, mid, old, new, source, self._origin()))

    @staticmethod
    def holding_text(words: list[str] | tuple, text: str) -> bool:
        """Whether text holds one of these words or names (whole words, any case)."""
        words = [" ".join(str(w).split()) for w in words or [] if len(" ".join(str(w).split())) >= 3]
        return bool(words) and bool(re.search("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), text, re.I))

    def holding(self, words: list[str] | tuple) -> list[int]:
        """Items, current or not, whose text holds one of these words or names (whole words, any case, or another form
        of the word), or that are about a person, place or thing of that name."""
        words = [" ".join(str(w).split()) for w in words or [] if len(" ".join(str(w).split())) >= 3]
        if not words:
            return []
        rx = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), re.I)
        named = {e["id"] for e in self.entities() if e["id"] != SELF_ID and
                 any(rx.fullmatch(n.strip()) for n in [e["name"], *e["aliases"]])}
        out = [r["id"] for r in self.store._all("SELECT id, text FROM memories") if rx.search(r["text"])]
        # the same word in another form ("owe" finds "owes" and "owing"), as the search index reads words
        q = " OR ".join('text : "{}"'.format(w.replace('"', "")) for w in words)
        try:
            out += [r["id"] for r in self.store._all("SELECT rowid AS id FROM memories_fts WHERE memories_fts MATCH ?",
                                                     (q,))]
        except Exception:
            pass
        if named:
            out += [r["memory_id"] for r in self.store._all(
                f"SELECT memory_id FROM memory_entities WHERE entity_id IN ({','.join('?' * len(named))})",
                sorted(named))]
        return sorted(set(out))

    def gist_due(self, at: int = 15, limit: int = 3) -> list[int]:
        """Entities whose items added since their last daily pass add up to importance `at` or more, most first."""
        return [r["id"] for r in self.store._all(
            "SELECT e.id, SUM(m.importance) AS s FROM entities e JOIN memory_entities me ON me.entity_id = e.id "
            "JOIN memories m ON m.id = me.memory_id WHERE m.status = 'live' AND m.valid_until IS NULL AND "
            "(e.consolidated_at IS NULL OR m.created_at > e.consolidated_at) GROUP BY e.id HAVING s >= ? "
            "ORDER BY s DESC LIMIT ?", (at, limit))]

    def entity_items(self, eid: int, limit: int = 30) -> list[dict]:
        """An entity's current items, the newest `limit` of them, oldest first."""
        rows = self.store._all("SELECT m.id FROM memories m JOIN memory_entities me ON me.memory_id = m.id WHERE "
                               "me.entity_id = ? AND m.status = 'live' AND m.valid_until IS NULL ORDER BY m.id DESC "
                               "LIMIT ?", (eid, limit))
        return self.items(sorted(r["id"] for r in rows))

    # ---- finding items ---------------------------------------------------------------------------------------
    def _names(self) -> list[tuple[str, int]]:
        """(folded name or alias, entity id) for every known entity but the person, longest first. Cached until memory
        changes."""
        return self._name_cache()["names"]

    def _name_cache(self) -> dict:
        cache = self.__dict__.setdefault("_names_cache", {"v": None, "names": [], "own": {}})
        if cache["v"] != self._version:
            names, own = [], {}
            for e in self.entities():
                if e["id"] == SELF_ID:
                    continue
                own[e["id"]] = e["name"]
                for n in [e["name"], *e["aliases"], e["relation"]]:   # "my sister" names the entity whose relation it is
                    if len(_norm(n)) >= 2:
                        names.append((_norm(n), e["id"]))
            cache.update(v=self._version, names=sorted(names, key=lambda p: -len(p[0])), own=own)
        return cache

    def entity_hits(self, text: str) -> list[int]:
        """Entities named in text (a name or alias as whole words), in the order first named."""
        folded, found = " " + _norm(text) + " ", {}
        for name, eid in self._names():
            m = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", folded)
            if m and eid not in found:
                found[eid] = m.start()
        return sorted(found, key=found.get)

    @staticmethod
    def _words(text: str, cap: int = 60) -> list[str]:
        """The distinct words of text that can carry meaning in a search, longest first (bm25 weighs rare ones up)."""
        seen = dict.fromkeys(w for w in re.findall(r"\w+", (text or "").lower()) if len(w) >= 3 and not w.isdigit())
        return sorted(seen, key=len, reverse=True)[:cap]

    def text_hits(self, text: str, limit: int = 40, words: list[str] | None = None) -> list[tuple[int, float]]:
        """(item id, bm25 score, lower is better) for items whose text, cues or linked names share a word with text."""
        words = words if words is not None else self._words(text)
        if not words:
            return []
        q = " OR ".join(f'"{w}"' for w in words)
        try:
            rows = self.store._all("SELECT rowid AS id, bm25(memories_fts, 1.0, 0.6, 0.8) AS score FROM memories_fts "
                                   "WHERE memories_fts MATCH ? ORDER BY score LIMIT ?", (q, limit))
        except Exception:
            return []
        return [(r["id"], r["score"]) for r in rows]

    def related(self, text: str, limit: int = 40) -> list[dict]:
        """Items, current or ended, that bear on text: those about an entity it names, then those sharing its words,
        then the most recently used, up to limit. For the learning step, so it sees what it may update. The weightiest
        facts of their life (where they live, work, who they are with) are always among them: news changes those most
        often, and the words of the news rarely match theirs ("got the job at Ostrander" ends "works at Brightwater")."""
        ids: list[int] = [i["id"] for i in self.follow_ups()]
        ids += [r["id"] for r in self.store._all(
            "SELECT id FROM memories WHERE status = 'live' AND valid_until IS NULL AND key IS NULL AND kind = 'fact' "
            "AND importance >= 4 ORDER BY importance DESC, id DESC LIMIT ?", (CORE_SHOWN,))]
        for eid in self.entity_hits(text):
            ids += [r["memory_id"] for r in self.store._all(
                "SELECT me.memory_id FROM memory_entities me JOIN memories m ON m.id = me.memory_id "
                "WHERE me.entity_id = ? AND m.status != 'merged' AND m.key IS NULL ORDER BY m.id DESC LIMIT 12", (eid,))]
        ids += [i for i, _ in self.text_hits(text, limit)]
        ids += [r["id"] for r in self.store._all(
            "SELECT id FROM memories WHERE status = 'live' AND valid_until IS NULL AND key IS NULL "
            "ORDER BY last_used_at DESC, id DESC LIMIT ?", (limit,))]
        keep = list(dict.fromkeys(ids))
        items = {i["id"]: i for i in self.items(keep[: limit * 2])} if keep else {}
        return [items[i] for i in keep if i in items and items[i]["status"] != "merged" and not items[i]["key"]][:limit]

    def update_candidates(self, mid: int, skip: set[int] | None = None, n: int = 4) -> list[dict]:
        """Current items that a new item might replace: about one of the same entities, or sharing words with it; how-tos
        only with how-tos; never one learned in the same conversation (that one already knew of the other). An item that
        shares only the person themselves must also share a word with it."""
        it = self.item(mid)
        if not it:
            return []
        ents = {a["id"] for a in it["about"]}
        others = ents - {SELF_ID}
        rows = self.store._all(
            f"SELECT DISTINCT m.id, me.entity_id FROM memories m JOIN memory_entities me ON me.memory_id = m.id "
            f"WHERE (m.kind = 'procedure') = (? = 'procedure') AND m.status = 'live' AND m.valid_until IS NULL AND "
            f"m.key IS NULL AND m.id != ? AND me.entity_id IN ({','.join('?' for _ in ents)})",
            [it["kind"], mid, *ents]) if ents else []
        by_other = {r["id"] for r in rows if r["entity_id"] in others}
        near = [i for i, _ in self.text_hits(f"{it['text']} {it['cues']}", 30)]
        rank = {i: k for k, i in enumerate(near)}
        cands = {r["id"] for r in rows if r["id"] in by_other or r["id"] in rank} - (skip or set())
        if it["source_session"] and cands:
            cands -= {r["id"] for r in self.store._all(
                f"SELECT id FROM memories WHERE source_session = ? AND id IN ({','.join('?' * len(cands))})",
                [it["source_session"], *cands])}
        best = sorted(cands, key=lambda i: (rank.get(i, 999), -i))[:n]
        return self.items(best) if best else []

    def linked(self, mid: int, skip: set[int] | None = None, n: int = 4) -> list[dict]:
        """Current items about one of the same people, places or things as this one (the person themselves aside),
        newest first."""
        skip = skip or set()
        rows = self.store._all(
            "SELECT DISTINCT m.id FROM memories m JOIN memory_entities me ON me.memory_id = m.id WHERE me.entity_id IN "
            "(SELECT entity_id FROM memory_entities WHERE memory_id = ? AND entity_id != ?) AND m.status = 'live' AND "
            "m.valid_until IS NULL AND m.id != ? ORDER BY m.id DESC LIMIT ?", (mid, SELF_ID, mid, n + len(skip)))
        ids = [r["id"] for r in rows if r["id"] not in skip][:n]
        return self.items(ids) if ids else []

    def find_current(self, part: str) -> tuple[dict | None, str]:
        """The one current item whose text contains part (quotes, dashes, case and spaces folded), or a reason."""
        items = [i for i in self.current() if not i["key"]]
        texts = [i["text"] for i in items]
        idx, cands = find_entry(texts, strip_date_mark(part))
        if idx is not None:
            return items[idx], ""
        if cands:
            return None, ("Nothing changed: that matches several things you know:\n"
                          + _numbered([texts[i] for i in cands[:5]]) + "\nUse more of the text so it matches one.")
        close = closest_entries(texts, part)
        return None, ("Nothing changed: nothing you know contains that text."
                      + ("\nClosest:\n" + _numbered(close) if close else ""))

    # ---- recall: the pack on every turn, and the recall tool --------------------------------------------------
    def _common(self, words: list[str]) -> set[str]:
        """Words found in so many items that they say nothing about which one is meant (more than a quarter of them,
        and at least 5): measured on this memory, so no list of words is needed. Cached until memory changes."""
        cache = self.__dict__.setdefault("_df", {"v": None, "n": 0, "df": {}})
        if cache["v"] != self._version:
            cache.update(v=self._version, df={}, n=self.store._one("SELECT COUNT(*) AS n FROM memories_fts")["n"])
        cut = max(5, cache["n"] // 4)
        out = set()
        for w in words:
            if w not in cache["df"]:
                try:
                    cache["df"][w] = self.store._one("SELECT COUNT(*) AS n FROM memories_fts WHERE memories_fts MATCH ?",
                                                     (f'"{w}"',))["n"]
                except Exception:
                    cache["df"][w] = 0
            if cache["df"][w] > cut:
                out.add(w)
        return out

    # ---- strength ---------------------------------------------------------------------------------------------
    @staticmethod
    def strength(it: dict, day: str | None = None) -> float:
        """How alive an item is today, 0 to 1: 0.5 ^ (days unused / half-life), counted in whole days so it is the
        same all day. Pinned items and those without a half-life do not fade; an event does not fade before it
        happens."""
        hl = it.get("half_life_days")
        if it.get("pinned") or not hl:
            return 1.0
        start = max((it.get("last_used_at") or it.get("created_at") or "")[:10],
                    (it.get("ends_at") or it.get("happens_at") or "")[:10])
        try:
            days = (datetime.fromisoformat(day or today()) - datetime.fromisoformat(start)).days
        except ValueError:
            return 1.0
        return 0.5 ** (max(0, days) / float(hl))

    def _rank(self, it: dict, day: str) -> float:
        return it["importance"] / 5 + self.strength(it, day) + (10 if it["pinned"] else 0)
