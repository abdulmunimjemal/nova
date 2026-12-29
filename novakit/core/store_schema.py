"""The tables of Nova's store and the plain-text search over them: the schema, and how a person's words become a safe search query."""
from __future__ import annotations

import re


SCHEMA = """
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


def or_relaxed(query: str) -> str | None:
    """The implicit-AND query rewritten as any-term OR, or None when it cannot relax."""
    units = []
    for tok in _TOKEN_RE.findall(query):
        up = tok.upper()
        if up in ("OR", "NOT"):
            return None
        if up != "AND":
            units.append(tok)
    return " OR ".join(units) if len(units) >= 2 else None
