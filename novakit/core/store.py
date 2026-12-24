"""Nova's local database: conversations, searchable history, tasks, notices, seen items, state, and memory.

One SQLite file (WAL mode) at ~/Library/Application Support/Nova/nova.db. Safe to share one
Store between threads (one connection guarded by a lock); other processes (the UI server) can
open their own Store on the same file, WAL plus a busy timeout keeps them out of each other's way.

Search uses SQLite FTS5 over message text and session titles/summaries.

Portions adapted from Hermes Agent, Copyright (c) 2025 Nous Research, MIT License
(the FTS5 query sanitizer and the any-term fallback come from
persistence/sqlite/conversation/_store/search.py).
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from novakit.core import meetings, paths


ROLES = ("user", "nova", "event", "tool")
# Where a conversation came from. Scheduled runs and agent check-ins rank below real talk in search.
SOURCES = ("voice", "typed", "scheduled", "agent-check")
INTERACTIVE_SOURCES = ("voice", "typed")
DEMOTED_SCORE = 0.5       # bm25 is negative (lower is better): halving it ranks a demoted hit lower
TASK_STATUSES = ("active", "waiting_on_user", "done", "dropped")
NOTICE_KINDS = ("brief", "alert", "nudge", "update")
URGENCIES = ("low", "normal", "urgent")
_TASK_FIELDS = ("title", "details", "status", "source", "due_at")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    reflected INTEGER NOT NULL DEFAULT 0,
    parent_id INTEGER,
    source TEXT NOT NULL DEFAULT 'voice'
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    meta TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    text, content='messages', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE OF text ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(
    title, summary, content='sessions', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS sessions_ai AFTER INSERT ON sessions BEGIN
    INSERT INTO sessions_fts(rowid, title, summary) VALUES (new.id, new.title, new.summary);
END;
CREATE TRIGGER IF NOT EXISTS sessions_ad AFTER DELETE ON sessions BEGIN
    INSERT INTO sessions_fts(sessions_fts, rowid, title, summary)
        VALUES ('delete', old.id, old.title, old.summary);
END;
CREATE TRIGGER IF NOT EXISTS sessions_au AFTER UPDATE OF title, summary ON sessions BEGIN
    INSERT INTO sessions_fts(sessions_fts, rowid, title, summary)
        VALUES ('delete', old.id, old.title, old.summary);
    INSERT INTO sessions_fts(rowid, title, summary) VALUES (new.id, new.title, new.summary);
END;

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    source TEXT NOT NULL DEFAULT 'nova',
    due_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    done_at TEXT
);
CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    urgency TEXT NOT NULL DEFAULT 'normal',
    meta TEXT,
    delivered_via TEXT,
    delivered_at TEXT,
    read_at TEXT
);
CREATE TABLE IF NOT EXISTS seen (
    source TEXT NOT NULL,
    item_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    PRIMARY KEY (source, item_id)
);
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT NOT NULL
);
""" + """
-- What Nova knows about the person (novakit/brain/memory/memory.py, docs/design/memory.md section 5).
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                       -- fact | preference | opinion | event | procedure
    text TEXT NOT NULL,                       -- never holds a date mark; dates are in the fields below
    cues TEXT NOT NULL DEFAULT '',            -- words the person might say later when this matters
    importance INTEGER NOT NULL DEFAULT 2,    -- 1..5
    pinned INTEGER NOT NULL DEFAULT 0,
    happens_at TEXT,                          -- events
    ends_at TEXT,                             -- the last day of an event over several days
    private INTEGER NOT NULL DEFAULT 0,       -- told in confidence, or about health, money or intimate life
    precision TEXT NOT NULL DEFAULT '',       -- time | day | week | month | year
    follow_up TEXT NOT NULL DEFAULT '',       -- '' | open | asked | closed
    valid_from TEXT,
    valid_until TEXT,                         -- NULL = still true
    superseded_by INTEGER REFERENCES memories(id),
    status TEXT NOT NULL DEFAULT 'live',      -- live | faded | merged
    merged_into INTEGER REFERENCES memories(id),
    half_life_days REAL,                      -- NULL = does not fade
    last_used_at TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0,
    key TEXT UNIQUE,                          -- a line code keeps current (keep_line)
    source TEXT NOT NULL,                     -- said | reflect | consolidate | migrated | code | a caller's name
    source_session INTEGER,
    source_messages TEXT NOT NULL DEFAULT '[]',
    section TEXT NOT NULL DEFAULT '',         -- the section it was written under, by a caller that thinks in sections
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_live ON memories(status, valid_until);
CREATE INDEX IF NOT EXISTS idx_memories_when ON memories(happens_at);
CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,     -- id 1 = the person themselves
    type TEXT NOT NULL,                       -- self | person | place | project | thing
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    relation TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    consolidated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_entities (
    memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'about',       -- about | with | at
    PRIMARY KEY (memory_id, entity_id, role)
);
CREATE INDEX IF NOT EXISTS idx_memory_entities_entity ON memory_entities(entity_id);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    text, cues, names, tokenize='porter unicode61'
);
CREATE TABLE IF NOT EXISTS memory_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    action TEXT NOT NULL,                     -- add | refine | change | correct | use | fade | merge | forget | migrate
    memory_id INTEGER,
    old_text TEXT,                            -- NULL for forget
    new_text TEXT,
    source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS forgotten_marks (
    mark TEXT PRIMARY KEY                     -- a one-way digest of a word that picked out something forgotten
);
"""

# ---- FTS5 query sanitizing (adapted from Hermes) -------------------------------------------
MAX_FTS5_QUERY_CHARS = 500
_FTS5_SPECIAL_RE = re.compile("[" + re.escape('+{}():"^@/#&|~[]<>,;!?$=\\\'%') + "]")
_QUOTED_PHRASE_RE = re.compile(r'"[^"]*"')
_TOKEN_RE = re.compile(r'"[^"]+"|\S+')


def sanitize_fts5_query(query: str) -> str:
    """Make free text safe for FTS5 MATCH: keep balanced quoted phrases, strip special
    characters (an unquoted 'TODO: fix' would parse as column:term), drop dangling boolean
    operators, and quote dotted or hyphenated terms so they match as phrases."""
    query = (query or "")[:MAX_FTS5_QUERY_CHARS]
    held: list[str] = []

    def _hold(m: re.Match) -> str:
        held.append(m.group(0))
        return f"\x00Q{len(held) - 1}\x00"

    s = _QUOTED_PHRASE_RE.sub(_hold, query).replace('"', " ")
    s = _FTS5_SPECIAL_RE.sub(" ", s)
    s = re.sub(r"\*+", "*", s)
    s = re.sub(r"(^|\s)\*", r"\1", s)
    s = re.sub(r"(?i)^(AND|OR|NOT|NEAR)\b\s*", "", s.strip())
    s = re.sub(r"(?i)\s+(AND|OR|NOT|NEAR)\s*$", "", s.strip())
    s = re.sub(r"\b(\w+(?:[._-]\w+)+)\b", r'"\1"', s)
    for i, q in enumerate(held):
        s = s.replace(f"\x00Q{i}\x00", q)
    return " ".join(s.split())


def _or_relaxed(query: str) -> str | None:
    """The implicit-AND query rewritten as any-term OR, or None when it cannot relax."""
    units = []
    for tok in _TOKEN_RE.findall(query):
        up = tok.upper()
        if up in ("OR", "NOT"):
            return None
        if up != "AND":
            units.append(tok)
    return " OR ".join(units) if len(units) >= 2 else None


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.DATA / "nova.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.meetings = meetings.MeetingStore(self)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10,
                                   isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA busy_timeout=10000")     # first: the WAL switch below waits on it
            for attempt in range(50):
                # Switching to WAL needs a moment alone with the file and SQLite does not always wait for it:
                # two processes opening one file at once got "database is locked" about 1 in 80 times.
                try:
                    self._db.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError as e:
                    if "locked" not in str(e) or attempt == 49:
                        raise
                    time.sleep(0.02 * (attempt + 1))
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(_SCHEMA + meetings.SCHEMA)
            # a deleted meeting, a forgotten memory or a wiped line leaves none of its words behind in the search index
            # or in free pages
            for fts in ("meeting_lines_fts", "memories_fts", "messages_fts", "sessions_fts"):
                if not self._db.execute(f"SELECT 1 FROM {fts}_config WHERE k = 'secure-delete'").fetchone():
                    self._db.execute(f"INSERT INTO {fts}({fts}, rank) VALUES ('secure-delete', 1)")
            self._db.execute("PRAGMA secure_delete=ON")
            self._migrate()

    def _migrate(self) -> None:
        """Bring an older nova.db up to date in place. Additive only (ALTER TABLE ADD COLUMN with
        defaults), so old rows keep every value and an older Nova can still read the file. Runs
        inside BEGIN IMMEDIATE and re-checks the columns, so two processes opening the same file
        at once cannot both add a column."""
        for table, want in (("sessions", (("parent_id", "INTEGER"), ("source", "TEXT NOT NULL DEFAULT 'voice'"))),
                            ("memories", (("ends_at", "TEXT"), ("private", "INTEGER NOT NULL DEFAULT 0")))):
            cols = {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}
            if all(c in cols for c, _ in want):
                continue
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cols = {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}
                for col, decl in want:
                    if col not in cols:
                        self._db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_sessions_parent ON sessions(parent_id)")

    # ---- helpers ------------------------------------------------------------------------
    @contextmanager
    def transaction(self):
        """Everything inside is written together or not at all. A transaction inside another is part of the outer one."""
        with self._lock:
            if self._db.in_transaction:
                yield
                return
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def fts_rows(self, sql: str, query: str, limit: int, relax: bool = True) -> list[dict]:
        """Runs a search statement whose arguments are (match, limit): every word first, then (relax) any of them."""
        q = sanitize_fts5_query(query)
        for match in (q, _or_relaxed(q) if relax else None):
            try:
                if match and (rows := self._all(sql, (match, limit))):
                    return rows
            except sqlite3.OperationalError:
                continue
        return []

    def _exec(self, sql: str, args: tuple | list = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _all(self, sql: str, args: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple | list = ()) -> dict | None:
        with self._lock:
            r = self._db.execute(sql, args).fetchone()
        return dict(r) if r else None

    @staticmethod
    def _meta_in(meta: dict | None) -> str | None:
        return json.dumps(meta, ensure_ascii=False, default=str) if meta else None

    @staticmethod
    def _meta_out(row: dict) -> dict:
        if "meta" in row:
            try:
                row["meta"] = json.loads(row["meta"]) if row["meta"] else {}
            except (TypeError, ValueError):
                row["meta"] = {}
        return row

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- sessions and messages ------------------------------------------------------------
    def start_session(self, parent_id: int | None = None, source: str | None = None) -> int:
        """A new conversation. parent_id links a continuation (the part after a compaction) to the
        part before it; the child inherits the parent's source unless one is given."""
        if source is not None and source not in SOURCES:
            raise ValueError(f"source must be one of {SOURCES}")
        if parent_id and source is None:
            row = self._one("SELECT source FROM sessions WHERE id = ?", (parent_id,))
            source = row["source"] if row else None
        return self._exec("INSERT INTO sessions(started_at, parent_id, source) VALUES (?,?,?)",
                          (now_iso(), parent_id or None, source or "voice")).lastrowid

    WIPED = "[forgotten on request]"

    def wipe_messages(self, ids: list[int]) -> int:
        """Replaces the text of these messages for good (the search index follows); for forgetting on request."""
        ids = [int(i) for i in ids or []]
        if not ids:
            return 0
        return self._exec(f"UPDATE messages SET text = ?, meta = NULL WHERE id IN ({','.join('?' for _ in ids)}) "
                          "AND text != ?", [self.WIPED, *ids, self.WIPED]).rowcount

    def clear_summaries(self, sids: list[int]) -> None:
        """Empties the title and summary of these conversations (for forgetting on request); a later learning step may
        write new ones."""
        for sid in sids or []:
            self._exec("UPDATE sessions SET title = '', summary = '' WHERE id = ?", (int(sid),))

    def end_session(self, sid: int, title: str | None = None, summary: str | None = None) -> None:
        """Marks the session ended (first call wins for the end time) and sets title/summary."""
        with self._lock:
            self._db.execute("UPDATE sessions SET ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                             (now_iso(), sid))
            if title is not None:
                self._db.execute("UPDATE sessions SET title = ? WHERE id = ?", (title.strip(), sid))
            if summary is not None:
                self._db.execute("UPDATE sessions SET summary = ? WHERE id = ?", (summary.strip(), sid))

    def get_session(self, sid: int) -> dict | None:
        return self._one(
            "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count "
            "FROM sessions s WHERE s.id = ?", (sid,))

    def mark_reflected(self, sid: int, value: int = 1) -> None:
        self._exec("UPDATE sessions SET reflected = ? WHERE id = ?", (value, sid))

    def pending_reflection(self, limit: int = 10) -> list[dict]:
        """Ended sessions the learning loop has not processed yet, oldest first."""
        return self._all("SELECT * FROM sessions WHERE ended_at IS NOT NULL AND reflected = 0 "
                         "ORDER BY id ASC LIMIT ?", (limit,))

    def add_message(self, sid: int, role: str, text: str, meta: dict | None = None) -> int:
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        return self._exec("INSERT INTO messages(session_id, ts, role, text, meta) VALUES (?,?,?,?,?)",
                          (sid, now_iso(), role, text or "", self._meta_in(meta))).lastrowid

    def recent_sessions(self, limit: int = 20) -> list[dict]:
        return self._all(
            "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count "
            "FROM sessions s ORDER BY s.id DESC LIMIT ?", (limit,))

    def session_messages(self, sid: int) -> list[dict]:
        return [self._meta_out(r) for r in self._all(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY id ASC", (sid,))]

    # ---- lineage: a conversation split by compaction is one chain of sessions ------------------
    def lineage_root(self, sid: int) -> int:
        """The first session of the chain sid belongs to (sid itself when it has no parent)."""
        row = self._one(
            "WITH RECURSIVE up(id, parent_id, depth) AS ("
            "  SELECT id, parent_id, 0 FROM sessions WHERE id = ?"
            "  UNION ALL SELECT s.id, s.parent_id, up.depth + 1 FROM sessions s JOIN up ON s.id = up.parent_id"
            "  WHERE up.depth < 1000) "
            "SELECT id FROM up ORDER BY depth DESC LIMIT 1", (sid,))
        return row["id"] if row else sid

    def lineage(self, sid: int) -> list[int]:
        """Every session id in sid's chain, oldest first, whichever member sid is."""
        root = self.lineage_root(sid)
        rows = self._all(
            "WITH RECURSIVE down(id, depth) AS ("
            "  SELECT id, 0 FROM sessions WHERE id = ?"
            "  UNION ALL SELECT s.id, down.depth + 1 FROM sessions s JOIN down ON s.parent_id = down.id"
            "  WHERE down.depth < 1000) "
            "SELECT id FROM down ORDER BY id ASC", (root,))
        return [r["id"] for r in rows] or [sid]

    def lineage_messages(self, sid: int) -> list[dict]:
        """The whole conversation sid belongs to, every part in order."""
        ids = self.lineage(sid)
        return [self._meta_out(r) for r in self._all(
            f"SELECT * FROM messages WHERE session_id IN ({','.join('?' for _ in ids)}) ORDER BY id ASC", ids)]

    def messages_around(self, message_id: int, radius: int = 3,
                        roles: tuple[str, ...] = ("user", "nova", "event")) -> list[dict]:
        """A scroll window: the message plus up to `radius` messages on each side, within the same
        conversation chain (so it crosses a compaction split). Empty if the id is unknown."""
        row = self._one("SELECT session_id FROM messages WHERE id = ?", (message_id,))
        if not row:
            return []
        ids = self.lineage(row["session_id"])
        in_ids = ",".join("?" for _ in ids)
        role_sql = f" AND role IN ({','.join('?' for _ in roles)})" if roles else ""
        before = self._all(f"SELECT * FROM messages WHERE session_id IN ({in_ids}){role_sql} AND id < ? "
                           "ORDER BY id DESC LIMIT ?", [*ids, *roles, message_id, radius])
        rest = self._all(f"SELECT * FROM messages WHERE session_id IN ({in_ids}){role_sql} AND id >= ? "
                         "ORDER BY id ASC LIMIT ?", [*ids, *roles, message_id, radius + 1])
        return [self._meta_out(r) for r in list(reversed(before)) + rest]

    def search(self, query: str, limit: int = 8, session_id: int | None = None,
               roles: tuple[str, ...] = ("user", "nova", "event"), skip: int | None = None) -> list[dict]:
        """FTS5 search over message text and session titles/summaries. Best matches first,
        newest first on ties. Each hit: session_id, message_id (None for a summary hit), ts,
        role ('summary' for a summary hit), snippet, session_title, root_id (the chain the
        session belongs to) and matches (hits in that chain).
        All terms must match; if that finds nothing, any term may match.
        Across conversations: one hit per conversation chain, so a conversation split by
        compaction counts once, and scheduled or agent check-in sessions rank lower. With
        session_id: every hit inside that conversation's whole chain. skip: a conversation (its whole chain) left out,
        before the any-term retry, so a question never only finds itself."""
        q = sanitize_fts5_query(query)
        if not q:
            return []
        hits = self._search_once(q, limit, session_id, roles, skip)
        if not hits and (relaxed := _or_relaxed(q)):
            hits = self._search_once(relaxed, limit, session_id, roles, skip)
        return hits

    def _search_once(self, q: str, limit: int, session_id: int | None,
                     roles: tuple[str, ...], skip: int | None = None) -> list[dict]:
        scan = max(limit * 4, 20)
        chain = self.lineage(session_id) if session_id else []
        out_ids = self.lineage(skip) if skip else []
        role_sql = f" AND m.role IN ({','.join('?' for _ in roles)})" if roles else ""
        sess_sql = f" AND m.session_id IN ({','.join('?' for _ in chain)})" if chain else ""
        skip_sql = f" AND m.session_id NOT IN ({','.join('?' for _ in out_ids)})" if out_ids else ""
        skip_sum = f" AND s.id NOT IN ({','.join('?' for _ in out_ids)})" if out_ids else ""
        args: list[Any] = [q, *roles, *chain, *out_ids, scan]
        try:
            msg_rows = self._all(
                "SELECT m.session_id, m.id AS message_id, m.ts, m.role, "
                "snippet(messages_fts, 0, '[', ']', ' ... ', 14) AS snippet, "
                "s.title AS session_title, s.source AS source, bm25(messages_fts) AS score "
                "FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid "
                "JOIN sessions s ON s.id = m.session_id "
                f"WHERE messages_fts MATCH ?{role_sql}{sess_sql}{skip_sql} "
                "ORDER BY score ASC, m.id DESC LIMIT ?", args)
            sum_rows = [] if session_id else self._all(
                "SELECT s.id AS session_id, NULL AS message_id, COALESCE(s.ended_at, s.started_at) AS ts, "
                "'summary' AS role, "
                "CASE WHEN s.summary != '' THEN snippet(sessions_fts, 1, '[', ']', ' ... ', 20) "
                "ELSE s.title END AS snippet, "
                "s.title AS session_title, s.source AS source, bm25(sessions_fts) AS score "
                "FROM sessions_fts JOIN sessions s ON s.id = sessions_fts.rowid "
                f"WHERE sessions_fts MATCH ?{skip_sum} ORDER BY score ASC, s.id DESC LIMIT ?", (q, *out_ids, scan))
        except sqlite3.OperationalError:
            return []
        roots: dict[int, int] = {}
        for r in msg_rows + sum_rows:
            sid = r["session_id"]
            if sid not in roots:
                roots[sid] = self.lineage_root(sid)
            r["root_id"] = roots[sid]
            if r.pop("source", None) not in INTERACTIVE_SOURCES:
                r["score"] *= DEMOTED_SCORE
        rows = sorted(msg_rows + sum_rows,
                      key=lambda r: (round(r["score"], 6), -r["session_id"], -(r["message_id"] or 0)))
        counts: dict[int, int] = {}
        for r in rows:
            counts[r["root_id"]] = counts.get(r["root_id"], 0) + 1
        out, taken = [], set()
        for r in rows:
            if not session_id:  # one hit per conversation chain: the best one
                if r["root_id"] in taken:
                    continue
                taken.add(r["root_id"])
            r.pop("score", None)
            r["matches"] = counts[r["root_id"]]
            out.append(r)
            if len(out) >= limit:
                break
        return out

    # ---- tasks ------------------------------------------------------------------------------
    def add_task(self, title: str, details: str = "", status: str = "active", source: str = "nova",
                 due_at: str | None = None) -> int:
        if status not in TASK_STATUSES:
            raise ValueError(f"status must be one of {TASK_STATUSES}")
        if not (title or "").strip():
            raise ValueError("title is required")
        ts = now_iso()
        return self._exec(
            "INSERT INTO tasks(title, details, status, source, due_at, created_at, updated_at, done_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (title.strip(), details or "", status, source, due_at, ts, ts,
             ts if status == "done" else None)).lastrowid

    def update_task(self, tid: int, **fields) -> None:
        bad = set(fields) - set(_TASK_FIELDS)
        if bad:
            raise ValueError(f"unknown task fields: {sorted(bad)}")
        if "status" in fields and fields["status"] not in TASK_STATUSES:
            raise ValueError(f"status must be one of {TASK_STATUSES}")
        if not fields:
            return
        ts = now_iso()
        sets = [f"{k} = ?" for k in fields] + ["updated_at = ?"]
        args = list(fields.values()) + [ts]
        if "status" in fields:
            sets.append("done_at = ?")
            args.append(ts if fields["status"] == "done" else None)
        self._exec(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", args + [tid])

    def get_task(self, tid: int) -> dict | None:
        return self._one("SELECT * FROM tasks WHERE id = ?", (tid,))

    def list_tasks(self, status: str | None = None) -> list[dict]:
        if status:
            return self._all("SELECT * FROM tasks WHERE status = ? ORDER BY "
                             "COALESCE(due_at, '9999') ASC, id DESC", (status,))
        return self._all(
            "SELECT * FROM tasks ORDER BY CASE status WHEN 'waiting_on_user' THEN 0 WHEN 'active' THEN 1 "
            "WHEN 'done' THEN 2 ELSE 3 END, COALESCE(due_at, '9999') ASC, id DESC")

    # ---- notices ----------------------------------------------------------------------------
    def add_notice(self, kind: str, title: str, body: str, urgency: str = "normal",
                   meta: dict | None = None) -> int:
        if kind not in NOTICE_KINDS:
            raise ValueError(f"kind must be one of {NOTICE_KINDS}")
        if urgency not in URGENCIES:
            raise ValueError(f"urgency must be one of {URGENCIES}")
        return self._exec("INSERT INTO notices(ts, kind, title, body, urgency, meta) VALUES (?,?,?,?,?,?)",
                          (now_iso(), kind, title, body or "", urgency, self._meta_in(meta))).lastrowid

    def list_notices(self, limit: int = 50, unread_only: bool = False) -> list[dict]:
        where = "WHERE read_at IS NULL " if unread_only else ""
        return [self._meta_out(r) for r in self._all(
            f"SELECT * FROM notices {where}ORDER BY id DESC LIMIT ?", (limit,))]

    def mark_notice(self, nid: int, delivered_via: str | None = None, read: bool = False) -> None:
        ts = now_iso()
        with self._lock:
            if delivered_via:
                self._db.execute("UPDATE notices SET delivered_via = ?, delivered_at = ? WHERE id = ?",
                                 (delivered_via, ts, nid))
            if read:
                self._db.execute("UPDATE notices SET read_at = COALESCE(read_at, ?) WHERE id = ?", (ts, nid))

    # ---- seen items and small state -----------------------------------------------------------
    def seen(self, source: str, item_id: str) -> bool:
        return self._one("SELECT 1 AS x FROM seen WHERE source = ? AND item_id = ?",
                         (source, str(item_id))) is not None

    def mark_seen(self, source: str, item_id: str) -> None:
        self._exec("INSERT OR IGNORE INTO seen(source, item_id, ts) VALUES (?,?,?)",
                   (source, str(item_id), now_iso()))

    def get_state(self, key: str, default: Any = None) -> Any:
        row = self._one("SELECT value FROM state WHERE key = ?", (key,))
        if row is None or row["value"] is None:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def set_state(self, key: str, value: Any) -> None:
        self._exec("INSERT INTO state(key, value, updated_at) VALUES (?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                   (key, json.dumps(value, ensure_ascii=False, default=str), now_iso()))
