"""Forgetting: what goes, the keyed marks of the words that picked it out, and the stores that scrub it."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
from collections.abc import Callable
from pathlib import Path

from novakit.core import filelock, paths
from novakit.core.log import log
from novakit.brain.memory import words as words_mod
from novakit.brain.memory.history import History
from novakit.brain.memory.wiki import Wiki
from novakit.brain.memory.words import (WIPED, ScrubReport, ScrubRequest, WordsRegistry, forms as _forms,
                                        stem_each as _stem_each, stems as _stems, tokens as _tokens)
from novakit.brain.memory.items import SELF_ID, _json_list, _norm
from novakit.brain.memory.writer import writes

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from novakit.brain.memory.memory import Memory


FORGET_GEN_KEY = "memory:forget_gen"

def _marks(words, key: bytes) -> set[str]:
    """One-way marks of the words in words (any case, any form of a word), so what was forgotten is never kept as
    text. Keyed (key: a secret kept outside the database), so the database alone cannot confirm a guessed word."""
    raw = " ".join(t for w in words or [] for t in _tokens(str(w)) if len(t) >= 3 and not t.isdigit())
    return {hmac.new(key, t.encode(), hashlib.sha256).hexdigest()[:24] for t in _stems(raw)} if raw else set()

class Talk:
    """A conversation held in memory (the model's message list), as a place that keeps what the person said: a forget
    wipes its lines the way it wipes the stored ones (words.WordsStore)."""
    name = "conversation"

    def __init__(self, messages: list):
        self.messages = messages

    def _texts(self):
        for m in self.messages or []:
            content = m.get("content")
            if isinstance(content, str):
                yield m, "content", content
                continue
            for b in content or []:
                if isinstance(b, dict) and b.get("type") == "text":
                    yield b, "text", b.get("text") or ""

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        hit = [(box, key) for box, key, text in self._texts() if req.matches(text)]
        for box, key in hit:
            box[key] = WIPED
        return ScrubReport(self.name, len(hit))

    def holds(self, matches) -> int:
        return sum(1 for _, _, text in self._texts() if matches(text))

class _MemoryText:
    """What stays in memory but still names what went: search cues, people's summaries, the change log, and the time
    line's periods (one drawn from a forgotten item goes too, whatever its words: the next daily pass tells it again
    from what is left)."""
    name = "memory"

    def __init__(self, memory: Memory):
        self.m = memory

    def _rows(self, matches, ids=()):
        st = self.m.store
        cues = [("cues", r["id"], r["cues"]) for r in st._all("SELECT id, cues FROM memories WHERE cues != ''")
                if matches(r["cues"])]
        sums = [("summary", r["id"], r["summary"]) for r in st._all("SELECT id, summary FROM entities WHERE summary != ''")
                if matches(r["summary"])]
        logs = [("log", r["id"], "") for r in st._all("SELECT id, old_text, new_text FROM memory_log WHERE old_text IS "
                                                      "NOT NULL OR new_text IS NOT NULL")
                if matches(f"{r['old_text'] or ''} {r['new_text'] or ''}")]
        items = [("item", r["id"], "") for r in st._all("SELECT id, text FROM memories") if matches(r["text"])]
        gone = set(ids)
        periods = [("period", r["id"], "") for r in st._all("SELECT id, text, covers FROM periods")
                   if matches(r["text"]) or gone & set(_json_list(r["covers"]))]
        return cues + sums + logs + periods, items

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        rows, _items = self._rows(req.matches, req.memory_ids or ())
        for kind, rid, text in rows:
            if kind == "cues":
                cues = ", ".join(p.strip() for p in text.split(",") if p.strip() and not req.matches(p))
                self.m.store._exec("UPDATE memories SET cues = ? WHERE id = ?", (cues, rid))
                self.m._index(rid)
            elif kind == "summary":
                self.m.store._exec("UPDATE entities SET summary = '' WHERE id = ?", (rid,))
            elif kind == "period":
                self.m.store._exec("DELETE FROM periods WHERE id = ?", (rid,))
            else:
                self.m.store._exec("UPDATE memory_log SET old_text = NULL, new_text = NULL WHERE id = ?", (rid,))
        return ScrubReport(self.name, len(rows))

    def holds(self, matches) -> int:
        """Items still naming it are counted too: the learning step rewrites those (forget_rest), never code."""
        rows, items = self._rows(matches)
        return len(rows) + len(items)

class _PastTalk:
    """Lines of past conversations and their titles and summaries."""
    name = "talk"

    def __init__(self, memory: Memory):
        self.m = memory

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        before = self.holds(req.matches) if req.terms else 0
        self.m._wipe_talk(set(req.message_ids), set(req.session_ids), set(req.terms), req.matches)
        return ScrubReport(self.name, before)

    def holds(self, matches) -> int:
        st = self.m.store
        return (sum(1 for r in st._all("SELECT text, meta FROM messages") if matches(f"{r['text']} {r['meta'] or ''}"))
                + sum(1 for r in st._all("SELECT title, summary FROM sessions") if matches(f"{r['title']} {r['summary']}")))

def default_stores(memory: Memory) -> list:
    """The stores of the data folder memory lives in, each beside the code that owns its data (words.WordsStore). A
    running object that keeps a copy (routines, hearing fixes, activity) registered itself with words.live and is
    scrubbed in place of its file. The log is a store only for the real install, whose log it is."""
    data, st = memory.dir.parent, memory.store
    out = [_MemoryText(memory), _PastTalk(memory), st.meetings,
           words_mod.SqliteText("nova", st, {"tasks": (("id",), ("title", "details")),
                                             "notices": (("id",), ("title", "body", "meta")),
                                             "state": (("key",), ("value",))}),
           Wiki(memory.dir / "wiki"), History(data / "history" / "tasks.jsonl"),
           words_mod.TextFiles("memory_files", memory.dir, "*.md"),
           words_mod.TextFiles("memory_history", memory.dir / "history.jsonl"),
           words_mod.TextFiles("skills", data / "skills", "**/*.md"),
           words_mod.JsonFile("routines", data / "recipes.json"),
           words_mod.JsonFile("hearing", data / "hearing.json"),
           words_mod.JsonFile("activity", data / "activity.json"),
           words_mod.JsonFile("app_notes", data / "app-notes.json"),
           words_mod.SqliteText("work_tasks", data / "work-tasks.db", {"tasks": (("id",), ("title",)),
                                                                       "notes": (("id",), ("text",)),
                                                                       "history": (("id",), ("text", "session"))}),
           words_mod.SqliteText("attempts", data / "attempts.db",          # control labels may hold a name
                                {"routes": (("rowid",), ("app", "route", "goal", "fail_goal"))}),
           words_mod.TextFiles("decider_log", data / "decider", "*.jsonl"),
           _SettingsRules(data / "settings.json"),
           words_mod.TextFiles("settings_log", data / "settings-changes.jsonl"),
           words_mod.TextFiles("agent_backups", data / "backups", "**/*"),
           words_mod.TextFiles("tmp_files", data / "tmp", "**/*"),       # long shell output and document reads
           memory.snapshots]
    try:
        if data.resolve() == paths.DATA.resolve():
            out.append(words_mod.TextFiles("log", paths.LOG_DIR, "*.log", in_place=True))
    except OSError:
        pass
    return out

class _SettingsRules:
    """The standing rules the person set, in their own words: the rules list of the settings file, edited under the
    settings folder lock (a running settings object sees the file change and reads it again)."""
    name = "settings_rules"

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        if not self.path.is_file():
            return ScrubReport(self.name)
        with filelock.locked(threading.RLock(), self.path.parent):
            data = self._read()
            rules = list(data.get("rules") or [])
            kept = [r for r in rules if not req.matches(str(r))]
            if len(kept) != len(rules):
                data["rules"] = kept
                words_mod.put(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        return ScrubReport(self.name, len(rules) - len(kept))

    def holds(self, matches) -> int:
        return sum(1 for r in self._read().get("rules") or [] if matches(str(r)))


class ForgetMixin:
    """The part of Memory that forgets."""

    @writes
    def forget(self, ids: list[int], source: str = "said", words: list[str] | tuple = (),
               sessions: list[int] | tuple = (), holders: list | tuple = ()) -> int:
        """Forgets for real, everywhere: these items and the older versions they replaced (rows, search rows, links,
        and any entity left with no item); the lines of past conversations they came from; every line, in the
        conversations that mention it, holding one of `words` or the name of a person or thing that goes with them;
        and the titles and summaries of those conversations (a later learning step may write new ones). sessions:
        conversations to look in as well (the one going on now). The log keeps only that an item of that id was
        forgotten, never its text. Returns how many items went. A word that names a person, place or thing still known
        afterwards is not used: they stay, and so do the lines about them. Every other place that keeps what the person
        said (linked pages, the task list, meetings, and holders: a conversation held in memory) wipes what names the
        words too, through the words registry (words.py)."""
        ids = {int(i) for i in ids or [] if str(i).lstrip("-").isdigit()}
        while True:                       # the older versions of what goes, which say the same thing
            older = {r["id"] for r in self.store._all(
                f"SELECT id FROM memories WHERE superseded_by IN ({','.join('?' * len(ids))}) OR merged_into IN "
                f"({','.join('?' * len(ids))})", [*ids, *ids])} - ids if ids else set()
            if not older:
                break
            ids |= older
        gone = self.items(sorted(ids))
        # the names of what went are forgotten words too (unless still known elsewhere)
        own = [a["name"] for it in gone for a in it["about"] if a["type"] != "self" and len(a["name"] or "") >= 3]
        about = {a["id"] for it in gone for a in it["about"] if a["type"] != "self"}
        msgs = {m for it in gone for m in _json_list(it["source_messages"]) if str(m).isdigit()}
        convs = {it["source_session"] for it in gone if it["source_session"]} | {int(s) for s in sessions or [] if s}
        n = 0
        with self.store.transaction():
            for it in gone:
                mid = it["id"]
                self.store._exec("UPDATE memories SET superseded_by = NULL WHERE superseded_by = ?", (mid,))
                self.store._exec("UPDATE memories SET merged_into = NULL WHERE merged_into = ?", (mid,))
                self.store._exec("DELETE FROM memories_fts WHERE rowid = ?", (mid,))
                self.store._exec("DELETE FROM memory_entities WHERE memory_id = ?", (mid,))
                self.store._exec("DELETE FROM memories WHERE id = ?", (mid,))
                self.store._exec("UPDATE memory_log SET old_text = NULL, new_text = NULL WHERE memory_id = ?", (mid,))
                self._log("forget", mid, None, None, source)
                n += 1
            # a person, place or thing named by the words stays linked only to items whose text still names it
            said = [" ".join(str(w).split()) for w in words or [] if len(" ".join(str(w).split())) >= 3]
            touched: set[int] = set()
            for e in self.entities() if said else []:
                names = [e["name"], *e["aliases"]]
                if e["id"] == SELF_ID or not {_norm(x) for x in names} & {_norm(w) for w in said}:
                    continue
                for r in self.store._all("SELECT m.id, m.text FROM memories m JOIN memory_entities me ON "
                                         "me.memory_id = m.id WHERE me.entity_id = ?", (e["id"],)):
                    if not self.holding_text(names, r["text"]):
                        self.store._exec("DELETE FROM memory_entities WHERE memory_id = ? AND entity_id = ?",
                                         (r["id"], e["id"]))
                        touched.add(r["id"])
            orphans = self.store._all("SELECT name, aliases FROM entities WHERE id != ? AND id NOT IN "
                                      "(SELECT entity_id FROM memory_entities)", (SELF_ID,))
            self.store._exec("DELETE FROM entities WHERE id != ? AND id NOT IN (SELECT entity_id FROM memory_entities)",
                             (SELF_ID,))
        kept = {_norm(x) for e in self.entities() if e["id"] != SELF_ID for x in [e["name"], *e["aliases"]]}
        terms = {" ".join(str(w).split()) for w in [*(words or []), *own] if _norm(str(w)) not in kept} | {
            x for e in orphans for x in [e["name"], *_json_list(e["aliases"])]}
        terms = {t for t in terms if len(t) >= 3}
        # a one-way mark of each word, never the word: a later question that touches it is told it was let go. Only
        # the words that picked it out and the names it was about: everyday words of its text never count
        for m in _marks(terms, self._key()):
            self.store._exec("INSERT OR IGNORE INTO forgotten_marks(mark) VALUES (?)", (m,))
        self.store.set_state(FORGET_GEN_KEY, self.forget_gen() + 1)   # a learning step under way checks this
        # a person's summary from the daily pass may tell of what went: it is written again on the next pass
        for eid in about:
            self.store._exec("UPDATE entities SET summary = '' WHERE id = ? AND id != ?", (eid, SELF_ID))
        for mid in touched:
            self._index(mid)
        req = ScrubRequest.of(terms, memory_ids=ids, message_ids=msgs, session_ids=convs)
        for rep in self.words.forget(req, extra=holders):
            if rep.error:               # the items are gone already; one place failing never stops the others
                log(f"  (forgetting in {rep.store} failed: {rep.error})")
        self._seal()
        return n

    @property
    def words(self) -> WordsRegistry:
        """Every place in this data folder that keeps the person's words (novakit/brain/memory/words.py)."""
        if self._registry is None:
            self._registry = WordsRegistry(default_stores(self))
        return self._registry

    def _seal(self) -> None:
        """What a forget deleted leaves no text in the database file: freed pages are zeroed and the write-ahead log
        is folded in and emptied."""
        try:
            self.store._exec("PRAGMA secure_delete = ON")
            self.store._all("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception as e:
            log(f"  (sealing the database after a forget failed: {type(e).__name__})")

    def forget_gen(self) -> int:
        """How many times something was forgotten: a learning step that read the talk before a forget must not write
        back what it read."""
        try:
            return int(self.store.get_state(FORGET_GEN_KEY) or 0)
        except (TypeError, ValueError):
            return 0

    def _key(self) -> bytes:
        """The secret the forgotten marks are made with: random, in a file beside the database (only the person can read
        it), never in the database, so a copy of the database alone cannot tell which name was forgotten. Marks made
        before the key existed would give names away, so they go when it is made."""
        if self._mark_key is None and str(self.store.path) == ":memory:":
            self._mark_key = secrets.token_hex(32).encode()      # a database that lives only here, a key the same
        if self._mark_key is None:
            path = self.store.path.parent / "forget.key"
            if not path.exists():
                tmp = path.with_name(f".forget.key.{os.getpid()}.{threading.get_ident()}")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as fh:
                    fh.write(secrets.token_hex(32))
                try:
                    os.link(tmp, path)          # whoever links first made the key; the other reads it
                    self.store._exec("DELETE FROM forgotten_marks")
                except FileExistsError:
                    pass
                finally:
                    tmp.unlink(missing_ok=True)
            self._mark_key = path.read_text().strip().encode()
        return self._mark_key

    def has_let_go(self) -> bool:
        """Whether {user} ever asked to forget something (the marks say so, never what it was)."""
        try:
            return self.store._one("SELECT 1 AS x FROM forgotten_marks LIMIT 1") is not None
        except Exception:
            return False

    def forgotten_words(self, text: str) -> list[str]:
        """The words of text that picked out something {user} asked to forget (matched by their one-way marks), in any
        form, also with a letter or two joined at the start or end."""
        try:
            have = {r["mark"] for r in self.store._all("SELECT mark FROM forgotten_marks")}
        except Exception:
            return []
        words = self._words(text) if have else []
        if not words:
            return []
        key, forms = self._key(), [_forms(w) for w in words]
        stems = iter(_stem_each([f for fs in forms for f in fs]))
        out = []
        for w, fs in zip(words, forms):
            if {hmac.new(key, next(stems).encode(), hashlib.sha256).hexdigest()[:24] for _ in fs} & have:
                out.append(w)
        return out

    def _wipe_talk(self, msgs: set[int], convs: set[int], terms: set[str], touches: Callable[[str], bool]) -> None:
        """Wipes the lines of past conversations that hold what was forgotten, and those conversations' summaries. Lines
        are found by the letters of each word (so a word written joined to another is found too), then confirmed."""
        try:
            rx = touches if terms else None
            for t in terms:
                for part in _tokens(t)[:1]:
                    like = "%" + part[:-1 if len(part) > 4 else None].replace("%", "").replace("_", "") + "%"
                    convs |= {r["session_id"] for r in self.store._all(
                        "SELECT session_id, text FROM messages WHERE text LIKE ?", (like,)) if touches(r["text"])}
                    convs |= {r["id"] for r in self.store._all(
                        "SELECT id, title, summary FROM sessions WHERE title LIKE ? OR summary LIKE ?", (like, like))
                        if touches(f"{r['title']} {r['summary']}")}
            if msgs:
                convs |= {r["session_id"] for r in self.store._all(
                    f"SELECT session_id FROM messages WHERE id IN ({','.join('?' * len(msgs))})", list(msgs))}
            wipe = set(msgs)
            for mid in msgs:            # the answer to a line that is forgotten was about it too
                nxt = self.store._one("SELECT n.id, n.role FROM messages m JOIN messages n ON n.session_id = m.session_id "
                                      "AND n.id > m.id WHERE m.id = ? ORDER BY n.id LIMIT 1", (mid,))
                if nxt and nxt["role"] != "user":
                    wipe.add(nxt["id"])
            for sid in convs:
                wipe |= {r["id"] for r in self.store._all("SELECT id, text, meta FROM messages WHERE session_id = ?",
                                                          (sid,)) if rx and rx(f"{r['text']} {r['meta'] or ''}")}
            self.store.wipe_messages(sorted(wipe))
            self.store.clear_summaries(sorted(convs))
        except Exception as e:          # the items are gone already; a search hiccup must not undo that
            log(f"  (wiping past talk failed: {type(e).__name__})")
