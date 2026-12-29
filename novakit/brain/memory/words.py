"""Every place that keeps the person's words, so that forgetting reaches all of them.

A forget works out what goes (items, and the words and names that pick it out) and hands one ScrubRequest to the
WordsRegistry. Each store that holds what the person said, or what was written from it, implements WordsStore beside
the data it owns: scrub removes or rewrites what matches, holds counts what still matches (for the audit and the tests).
One matcher (touching) decides what matches, in every store and every language.

A store with a copy in memory (a running object that saves its whole state later) registers itself with live(), so the
forget scrubs that copy instead of the file under it, and the copy cannot write the words back.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import threading
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

WIPED = "[forgotten on request]"


# ---- the one matcher ------------------------------------------------------------------------------------------------
_STEMMER = threading.local()


def stems(text: str) -> list[str]:
    """The words of text as the search index reads them (its own tokenizer, so every form of a word is one term). One
    small in-memory table per thread, emptied after each use."""
    con = getattr(_STEMMER, "con", None)
    if con is None:
        con = _STEMMER.con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize='porter unicode61')")
        con.execute("CREATE VIRTUAL TABLE v USING fts5vocab(t, 'instance')")
    try:
        con.execute("INSERT INTO t(x) VALUES (?)", (text,))
        return [r[0] for r in con.execute("SELECT term FROM v ORDER BY offset")]
    finally:
        con.execute("DELETE FROM t")


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", (text or "").casefold())


def forms(word: str) -> list[str]:
    """A word and the shorter words it may hold with one or two letters joined at its start or end, as some languages
    write a preposition or a pronoun onto a name ("for Maryam" is one word in Arabic). Only cores of 4 letters or
    more, so a short word is never found inside another."""
    n = len(word)
    return [word] + [word[i:n - j] for i in range(3) for j in range(3) if (i or j) and n - i - j >= 4]


def stem_each(words: list[str]) -> list[str]:
    """The search index's form of each word, one for one."""
    got = stems(" ".join(words)) if words else []
    return got if len(got) == len(words) else [(stems(w) or [w])[0] for w in words]


def touching(terms: Iterable[str]) -> Callable[[str], bool]:
    """Whether a text names one of these words or names: each word of a term found in it as a word, in another form of
    the word, or with one or two letters joined at its start or end. Any language, no word lists."""
    groups = [g for g in (tokens(str(t)) for t in terms or []) if g]
    roots = [stem_each(g) for g in groups]

    def hit(text: str) -> bool:
        low = (text or "").casefold()
        cand = [(g, st) for g, st in zip(groups, roots) if all(w[:3] in low for w in g)]
        if not cand:
            return False
        toks = tokens(low)
        have, kinds = set(toks), set(stem_each(toks))

        def has(w: str, st: str) -> bool:
            return w in have or st in kinds or (len(w) >= 4 and any(w in x and len(x) - len(w) <= 2 for x in toks))
        return any(all(has(w, st) for w, st in zip(g, sts)) for g, sts in cand)
    return hit


# ---- the contract -----------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ScrubRequest:
    terms: frozenset[str]
    matches: Callable[[str], bool]                  # the one matcher, the same for every store
    memory_ids: frozenset[int] = frozenset()        # items that went
    message_ids: frozenset[int] = frozenset()       # lines they came from
    session_ids: frozenset[int] = frozenset()       # conversations to look in as well

    @classmethod
    def of(cls, terms: Iterable[str], **ids) -> "ScrubRequest":
        terms = frozenset(t for t in terms if t)
        return cls(terms, touching(terms), **{k: frozenset(v) for k, v in ids.items()})


@dataclass
class ScrubReport:
    store: str
    removed: int = 0
    error: str = ""


class WordsStore(Protocol):
    name: str

    def scrub(self, req: ScrubRequest) -> ScrubReport: ...
    def holds(self, matches: Callable[[str], bool]) -> int: ...


class WordsRegistry:
    """The stores of one data folder. forget runs every one; one failing never stops the others."""

    def __init__(self, stores: Iterable = ()):
        self._stores: dict[str, WordsStore] = {}
        for s in stores:
            self.register(s)

    def register(self, store: WordsStore) -> None:
        self._stores[store.name] = store            # a live copy takes the place of the file under it

    def names(self) -> list[str]:
        return sorted(self._stores)

    def forget(self, req: ScrubRequest, extra: Iterable = ()) -> list[ScrubReport]:
        out = []
        for s in [*self._stores.values(), *extra]:
            try:
                rep = s.scrub(req)
                out.append(rep if isinstance(rep, ScrubReport) else ScrubReport(s.name, int(rep or 0)))
            except Exception as e:
                out.append(ScrubReport(getattr(s, "name", type(s).__name__), 0, type(e).__name__))
        return out

    def audit(self, terms: Iterable[str]) -> dict[str, int]:
        """What still holds these words, by store (0 everywhere after a forget)."""
        m = touching(terms)
        return {name: s.holds(m) for name, s in self._stores.items()}


# ---- live copies ------------------------------------------------------------------------------------------------------
_LIVE: "weakref.WeakValueDictionary[str, object]" = weakref.WeakValueDictionary()


def live(obj, path) -> None:
    """A running object that keeps the words of the file at path in memory and saves them later registers itself: a
    forget scrubs it (its scrub and holds) instead of the file."""
    try:
        _LIVE[str(Path(path).resolve())] = obj
    except (OSError, TypeError):
        pass


def _live(path: Path):
    try:
        return _LIVE.get(str(path.resolve()))
    except OSError:
        return None


# ---- what a store does with a value -----------------------------------------------------------------------------------
def scrub_value(v, matches: Callable[[str], bool]):
    """(value without what matches, how many went): a matching string is wiped; in a list, an element holding a match
    goes; in a mapping, each value is scrubbed."""
    if isinstance(v, str):
        return (WIPED, 1) if matches(v) else (v, 0)
    if isinstance(v, list):
        kept = [x for x in v if not matches(json.dumps(x, ensure_ascii=False))]
        return kept, len(v) - len(kept)
    if isinstance(v, dict):
        out, n = {}, 0
        for k, x in v.items():
            if matches(str(k)):                      # a key of the person's words (a misheard name) goes with its value
                n += 1
                continue
            out[k], m = scrub_value(x, matches)
            n += m
        return out, n
    return v, 0


def scrub_text(raw: str, matches: Callable[[str], bool]) -> tuple[str, int]:
    """A stored text cell: JSON is scrubbed inside, keeping its shape; anything else is wiped whole."""
    s = raw.strip()
    if s[:1] in "[{":
        try:
            new, n = scrub_value(json.loads(s), matches)
            return json.dumps(new, ensure_ascii=False), n
        except ValueError:
            pass
    return WIPED, 1


def put(path: Path, text: str) -> None:
    """Writes a file whole, its mode kept, never half written."""
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".scrub_")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


# ---- generic stores ---------------------------------------------------------------------------------------------------
@dataclass
class SqliteText:
    """Text columns of tables in a SQLite file (or an open store): matching cells are scrubbed."""
    name: str
    db: object                                      # a path, or a core Store (its _all and _exec)
    tables: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = field(default_factory=dict)   # table: (keys, cols)

    def _rows(self, sql: str, args=()):
        if hasattr(self.db, "_all"):
            return self.db._all(sql, args)
        if not Path(self.db).exists():
            return []
        con = sqlite3.connect(str(self.db))
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute(sql, args)]
        except sqlite3.OperationalError:            # a table not made yet
            return []
        finally:
            con.close()

    def _write(self, sql: str, args) -> None:
        if hasattr(self.db, "_exec"):
            self.db._exec(sql, args)
            return
        con = sqlite3.connect(str(self.db))
        try:
            con.execute(sql, args)
            con.commit()
        finally:
            con.close()

    def _each(self, matches):
        for table, (keys, cols) in self.tables.items():
            try:
                rows = self._rows(f"SELECT {', '.join(keys + cols)} FROM {table}")
            except Exception:
                continue
            for r in rows:
                bad = [c for c in cols if r[c] and matches(str(r[c]))]
                if bad:
                    yield table, keys, r, bad

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        n = 0
        for table, keys, r, bad in list(self._each(req.matches)):
            vals = [scrub_text(str(r[c]), req.matches)[0] for c in bad]
            self._write(f"UPDATE {table} SET {', '.join(f'{c} = ?' for c in bad)} WHERE "
                        f"{' AND '.join(f'{k} = ?' for k in keys)}", [*vals, *(r[k] for k in keys)])
            n += len(bad)
        return ScrubReport(self.name, n)

    def holds(self, matches) -> int:
        return sum(len(bad) for *_, bad in self._each(matches))


@dataclass
class JsonFile:
    """A JSON file of the person's words (routines, hearing fixes, app notes, activity). A running copy registered with
    live() is scrubbed instead."""
    name: str
    path: Path

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        if (obj := _live(self.path)) is not None:
            return ScrubReport(self.name, int(obj.scrub(req) or 0))
        if not self.path.is_file():
            return ScrubReport(self.name)
        new, n = scrub_value(json.loads(self.path.read_text(encoding="utf-8") or "null"), req.matches)
        if n:
            put(self.path, json.dumps(new, ensure_ascii=False, indent=1))
        return ScrubReport(self.name, n)

    def holds(self, matches) -> int:
        if (obj := _live(self.path)) is not None:
            return int(obj.holds(matches) or 0)
        return self._count(matches) if self.path.is_file() else 0

    def _count(self, matches) -> int:
        return scrub_value(json.loads(self.path.read_text(encoding="utf-8") or "null"), matches)[1]


@dataclass
class TextFiles:
    """Text files under a folder (one file, or every file matching a pattern): matching lines go. in_place: the file
    is rewritten where it is, for one another process keeps appending to (the log)."""
    name: str
    root: Path
    pattern: str = ""
    in_place: bool = False

    def files(self) -> list[Path]:
        if not self.pattern:
            return [self.root] if self.root.is_file() else []
        return sorted(p for p in self.root.glob(self.pattern) if p.is_file()) if self.root.is_dir() else []

    def _lines(self, p: Path) -> list[str] | None:
        try:
            return p.read_text(encoding="utf-8").splitlines(True)
        except (UnicodeDecodeError, OSError):
            return None                              # not text

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        n = 0
        for p in self.files():
            lines = self._lines(p)
            if lines is None:
                continue
            kept = [ln for ln in lines if not req.matches(ln)]
            if len(kept) == len(lines):
                continue
            n += len(lines) - len(kept)
            if self.in_place:
                with open(p, "r+", encoding="utf-8") as fh:
                    fh.write("".join(kept))
                    fh.truncate()
            else:
                put(p, "".join(kept))
        return ScrubReport(self.name, n)

    def holds(self, matches) -> int:
        return sum(sum(1 for ln in (self._lines(p) or []) if matches(ln)) for p in self.files())


# ---- the manifest ------------------------------------------------------------------------------------------------------
# Every file or folder under the data folder and every table in a Nova database, by name: the store that scrubs it
# (memory.default_stores), or why it holds none of the person's words. tests/test_words_registry.py checks that every
# name the code writes is listed here, so a new place cannot be added without deciding.
COVERED = {
    "nova.db": "talk", "memories": "memory", "memories_fts": "memory", "entities": "memory", "memory_log": "memory",
    "messages": "talk", "messages_fts": "talk", "sessions": "talk", "sessions_fts": "talk",
    "meetings": "meetings", "meeting_lines": "meetings", "meeting_lines_fts": "meetings", "meeting_speakers": "meetings",
    "meeting_cards": "meetings", "meeting_marks": "meetings", "meeting_notes": "meetings", "meeting_actions": "meetings",
    "meeting_briefs": "meetings", "tasks": "nova", "notices": "nova", "state": "nova",
    "memory": "wiki", "history": "task_history", "skills": "skills", "recipes.json": "routines",
    "hearing.json": "hearing", "activity.json": "activity", "app-notes.json": "app_notes",
    "work-tasks.db": "work_tasks", "notes": "work_tasks", "attempts.db": "attempts", "routes": "attempts", "decider": "decider_log", "settings.json": "settings_rules",
    "settings-changes.jsonl": "settings_log", "backups": "agent_backups", "tmp": "tmp_files",
    "snapshots": "snapshots", "periods": "memory",
}
NO_USER_WORDS = {
    "control.sock": "a socket", "menubar.sock": "a socket", "nova.lock": "the running process id",
    "migrations.json": "which one-time moves have run", "onboarding.json": "setup steps and consent flags",
    "keychain-labels.json": "names of stored keys", "mcp-token": "a random token",
    "openrouter-reasoning.json": "which models take a reasoning setting", "catalog": "the list of models",
    "models": "downloaded model files", "voice": "voice prints (numbers) and short spoken acknowledgements",
    "clicks.json": "click accuracy counts", "agents": "other agents' tool settings and file locks",
    "updates": "downloaded releases", "voice_speed.json": "a speaking speed", "overlay.json": "where the overlay sits",
    "location.json": "where the Mac is, from the system", "nightly": "the nightly check's result",
    "seen": "ids of mail already seen", "forgotten_marks": "keyed marks, never words",
    "memory_entities": "links between ids", "schema_version": "version numbers of the tables",
    "session_entities": "links between conversation and entity ids",
}
