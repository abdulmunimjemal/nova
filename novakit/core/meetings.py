"""What Nova keeps of a meeting: the lines, cards, the user's own notes, the written notes and the actions.

Tables in the same nova.db as everything else (core/store.py creates them). Audio is never stored. Line and card ids
count from 1 inside one meeting: the model cites them, and a meeting that is not kept needs no row to have them.
Times on lines, cards and marks are seconds since the meeting started; started and ended are epoch seconds.
A brief is made before a meeting, under the key of its calendar event; meeting_id is set when the meeting begins.
A line's channel is me, them, room (somebody beside the user), screen (what was read from a shared screen) or gap.
"""
from __future__ import annotations

import json
import time

OPEN_STATES = ("live", "paused", "ending", "writing")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    title_by TEXT NOT NULL DEFAULT 'app',
    started REAL NOT NULL,
    ended REAL,
    state TEXT NOT NULL DEFAULT 'live',
    event_id TEXT,
    series_key TEXT,
    people TEXT NOT NULL DEFAULT '[]',
    about TEXT NOT NULL DEFAULT '',
    help TEXT NOT NULL DEFAULT 'on',
    summary_line TEXT NOT NULL DEFAULT '',
    notes_state TEXT NOT NULL DEFAULT '',
    notes_reason TEXT NOT NULL DEFAULT '',
    cost_usd REAL NOT NULL DEFAULT 0,
    page TEXT
);
CREATE INDEX IF NOT EXISTS idx_meetings_started ON meetings(started);
CREATE TABLE IF NOT EXISTS meeting_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id),
    seq INTEGER NOT NULL,
    t0 REAL NOT NULL,
    t1 REAL NOT NULL,
    channel TEXT NOT NULL,
    speaker_id INTEGER,
    text TEXT NOT NULL DEFAULT '',
    flags TEXT NOT NULL DEFAULT '[]',
    UNIQUE (meeting_id, seq)
);
CREATE VIRTUAL TABLE IF NOT EXISTS meeting_lines_fts USING fts5(
    text, content='meeting_lines', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS meeting_lines_ai AFTER INSERT ON meeting_lines BEGIN
    INSERT INTO meeting_lines_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS meeting_lines_ad AFTER DELETE ON meeting_lines BEGIN
    INSERT INTO meeting_lines_fts(meeting_lines_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TABLE IF NOT EXISTS meeting_speakers (
    meeting_id INTEGER NOT NULL REFERENCES meetings(id),
    id INTEGER NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    sure INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT '',
    quote TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (meeting_id, id)
);
CREATE TABLE IF NOT EXISTS meeting_cards (
    meeting_id INTEGER NOT NULL REFERENCES meetings(id),
    id INTEGER NOT NULL,
    run INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL,
    origin TEXT NOT NULL,
    question TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]',
    lines TEXT NOT NULL DEFAULT '[]',
    t REAL NOT NULL DEFAULT 0,
    dismissed_at REAL,
    pinned INTEGER NOT NULL DEFAULT 0,
    parent_id INTEGER,
    PRIMARY KEY (meeting_id, id)
);
CREATE TABLE IF NOT EXISTS meeting_marks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id),
    t REAL NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meeting_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id),
    version INTEGER NOT NULL,
    body TEXT NOT NULL,
    written_by TEXT NOT NULL DEFAULT 'model',
    instruction TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    t REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meeting_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id),
    notes_id INTEGER,
    text TEXT NOT NULL,
    owner TEXT NOT NULL DEFAULT '',
    mine INTEGER NOT NULL DEFAULT 0,
    due TEXT,
    stated INTEGER NOT NULL DEFAULT 1,
    confirmed INTEGER NOT NULL DEFAULT 1,
    quote TEXT NOT NULL DEFAULT '',
    lines TEXT NOT NULL DEFAULT '[]',
    state TEXT NOT NULL DEFAULT 'proposed',
    task_id INTEGER
);
CREATE TABLE IF NOT EXISTS meeting_briefs (
    key TEXT PRIMARY KEY,
    meeting_id INTEGER,
    starts REAL NOT NULL,
    event TEXT NOT NULL DEFAULT '{}',
    print TEXT NOT NULL DEFAULT '',
    plan TEXT NOT NULL DEFAULT '{}',
    seen TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL,
    shown INTEGER NOT NULL DEFAULT 0,
    t REAL NOT NULL,
    cost_usd REAL NOT NULL DEFAULT 0
);
"""
_PARTS = ("meeting_lines", "meeting_speakers", "meeting_cards", "meeting_marks", "meeting_notes",
          "meeting_actions", "meeting_briefs")             # the rows of one meeting
_JSON = ("people", "lines", "sources", "flags", "body", "event", "plan")
_BOOL = ("pinned", "mine", "stated", "confirmed", "shown")
_FIELDS = ("app", "title", "title_by", "started", "ended", "state", "event_id", "series_key", "people", "about", "help",
           "summary_line", "notes_state", "notes_reason", "cost_usd", "page")
_CARD = ("id", "run", "kind", "origin", "question", "text", "status", "sources", "lines", "t", "dismissed_at", "pinned",
         "parent_id")
_OPEN_ACTIONS = "(SELECT COUNT(*) FROM meeting_actions a WHERE a.meeting_id = m.id AND a.state = 'proposed' " \
                "AND a.mine = 1) AS open_actions"


def _out(row: dict | None) -> dict | None:
    if row:
        for k in _JSON:
            if k in row:
                row[k] = json.loads(row[k])
        for k in _BOOL:
            if k in row:
                row[k] = bool(row[k])
    return row


def _in(key, value):
    return json.dumps(value, ensure_ascii=False) if key in _JSON else value


class MeetingStore:
    """The meeting tables of one Store (same connection, same lock)."""

    def __init__(self, store):
        self.s = store

    # text a person said or that was written from it, by table: (key columns, text columns)
    _WORDS = {"meetings": (("id",), ("title", "about", "summary_line", "people", "page")),
              "meeting_lines": (("id",), ("text",)), "meeting_speakers": (("meeting_id", "id"), ("name", "quote")),
              "meeting_cards": (("meeting_id", "id"), ("question", "text")), "meeting_marks": (("id",), ("text",)),
              "meeting_notes": (("id",), ("body",)), "meeting_actions": (("id",), ("text", "owner", "quote")),
              "meeting_briefs": (("key",), ("event", "print", "plan", "seen", "body"))}

    name = "meetings"

    def _matching(self, touches):
        for table, (keys, cols) in self._WORDS.items():
            for r in self.s._all(f"SELECT {', '.join(keys + cols)} FROM {table}"):
                bad = [c for c in cols if r[c] and touches(str(r[c]))]
                if bad:
                    yield table, keys, r, bad

    def holds(self, touches) -> int:
        return sum(len(bad) for *_, bad in self._matching(touches))

    def scrub(self, req) -> int:
        """Forgetting (the memory's WordsStore contract): every text of a meeting that holds what went is wiped (lines,
        notes, cards, actions, titles). Returns how many texts were wiped."""
        touches, n = req.matches, 0
        for table, keys, r, bad in list(self._matching(touches)):
            if table == "meeting_lines":       # the search index follows the line
                self.s._exec("INSERT INTO meeting_lines_fts(meeting_lines_fts, rowid, text) VALUES ('delete', ?, ?)",
                             (r["id"], r["text"]))
            wiped = ["[]" if c in ("people",) else "{}" if c in _JSON else "" if c == "page" else
                     "[forgotten on request]" for c in bad]
            self.s._exec(f"UPDATE {table} SET {', '.join(f'{c} = ?' for c in bad)} WHERE "
                         f"{' AND '.join(f'{k} = ?' for k in keys)}", [*wiped, *(r[k] for k in keys)])
            if table == "meeting_lines":
                self.s._exec("INSERT INTO meeting_lines_fts(rowid, text) VALUES (?, ?)",
                             (r["id"], "[forgotten on request]"))
            n += len(bad)
        return n

    # ---- meetings
    def create(self, **fields) -> int:
        fields.setdefault("started", time.time())
        cols = [k for k in _FIELDS if k in fields]
        return self.s._exec(f"INSERT INTO meetings({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                            [_in(k, fields[k]) for k in cols]).lastrowid

    def update(self, mid: int, **fields) -> None:
        bad = set(fields) - set(_FIELDS)
        if bad:
            raise ValueError(f"unknown meeting fields: {sorted(bad)}")
        self.s._exec(f"UPDATE meetings SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                     [_in(k, v) for k, v in fields.items()] + [mid])

    def get(self, mid: int) -> dict | None:
        return _out(self.s._one(f"SELECT m.*, {_OPEN_ACTIONS} FROM meetings m WHERE m.id = ?", (mid,)))

    def page(self, before: float | None = None, limit: int = 50, ids: list[int] | None = None) -> list[dict]:
        """Newest first; only the meetings in `ids` when given."""
        where, args = ["m.started < ?"], [before or 1e18]
        if ids is not None:
            where.append(f"m.id IN ({','.join('?' for _ in ids)})")
            args += ids
        return [_out(r) for r in self.s._all(
            f"SELECT m.*, {_OPEN_ACTIONS} FROM meetings m WHERE {' AND '.join(where)} "
            "ORDER BY m.started DESC LIMIT ?", args + [limit])]

    def unfinished(self) -> list[dict]:
        """Meetings that were still open when Nova stopped."""
        return [_out(r) for r in self.s._all(
            f"SELECT * FROM meetings WHERE state IN ({','.join('?' for _ in OPEN_STATES)}) ORDER BY id", OPEN_STATES)]

    def waiting_notes(self) -> list[int]:
        """Finished meetings whose notes are still to be written."""
        return [r["id"] for r in self.s._all("SELECT id FROM meetings WHERE state = 'done' AND notes_state IN ('writing', "
                                             "'waiting') ORDER BY id")]

    def previous(self, series_key: str, before: float) -> dict | None:
        """The last finished meeting of the same series."""
        return _out(self.s._one("SELECT * FROM meetings WHERE series_key = ? AND started < ? ORDER BY started DESC "
                                "LIMIT 1", (series_key, before))) if series_key else None

    def delete(self, mid: int | None = None) -> int:
        """Removes a meeting (or every one) with all its rows, the search rows included. Accepted tasks stay."""
        where, args = (" WHERE meeting_id = ?", (mid,)) if mid is not None else ("", ())
        with self.s.transaction():
            for t in _PARTS:
                self.s._exec(f"DELETE FROM {t}{where}", args)
            return self.s._exec("DELETE FROM meetings" + (" WHERE id = ?" if mid is not None else ""), args).rowcount

    def retire(self, days: int, now: float | None = None) -> int:
        """Lines, cards and briefs older than `days` go; notes, actions and the user's own notes stay. 0 keeps for ever."""
        if days <= 0:
            return 0
        cutoff = (now or time.time()) - days * 86400
        old = [r["id"] for r in self.s._all(
            f"SELECT id FROM meetings WHERE started < ? AND state NOT IN ({','.join('?' for _ in OPEN_STATES)})",
            (cutoff, *OPEN_STATES))]
        with self.s.transaction():
            self.s._exec("DELETE FROM meeting_briefs WHERE starts < ?", (cutoff,))
            return sum(self.s._exec(f"DELETE FROM {t} WHERE meeting_id = ?", (m,)).rowcount
                       for m in old for t in ("meeting_lines", "meeting_cards"))

    # ---- lines
    def add_lines(self, mid: int, lines: list[dict]) -> None:
        with self.s.transaction():
            for ln in lines:
                self.s._exec("INSERT INTO meeting_lines(meeting_id, seq, t0, t1, channel, speaker_id, text, flags) "
                             "VALUES (?,?,?,?,?,?,?,?)",
                             (mid, ln["id"], ln["t0"], ln["t1"], ln["channel"], ln.get("speaker_id"), ln["text"],
                              json.dumps(ln.get("flags") or [])))

    def lines(self, mid: int, after: int = 0, limit: int = 100000) -> list[dict]:
        return [_out(r) for r in self.s._all(
            "SELECT l.seq AS id, l.t0, l.t1, l.channel, l.speaker_id, COALESCE(s.name, '') AS speaker, l.text, l.flags "
            "FROM meeting_lines l LEFT JOIN meeting_speakers s ON s.meeting_id = l.meeting_id AND s.id = l.speaker_id "
            "WHERE l.meeting_id = ? AND l.seq > ? ORDER BY l.seq LIMIT ?", (mid, after, limit))]

    # ---- who speaks
    def speakers(self, mid: int) -> list[dict]:
        """Everybody told apart in a meeting: {id, name, sure, source, quote, lines}. No name: nobody knows."""
        return [{**r, "sure": bool(r["sure"])} for r in self.s._all(
            "SELECT s.id, s.name, s.sure, s.source, s.quote, (SELECT COUNT(*) FROM meeting_lines l WHERE l.meeting_id = "
            "s.meeting_id AND l.speaker_id = s.id) AS lines FROM meeting_speakers s WHERE s.meeting_id = ? ORDER BY s.id",
            (mid,))]

    def save_speaker(self, mid: int, sid: int, name: str = "", sure: bool = False, source: str = "", quote: str = "") -> None:
        self.s._exec("INSERT OR REPLACE INTO meeting_speakers(meeting_id, id, name, sure, source, quote) VALUES (?,?,?,?,?,?)",
                     (mid, sid, name, int(sure), source, quote))

    # ---- cards and the user's own notes
    def save_card(self, mid: int, card: dict) -> None:
        self.s._exec(f"INSERT OR REPLACE INTO meeting_cards(meeting_id, {', '.join(_CARD)}) "
                     f"VALUES (?,{','.join('?' for _ in _CARD)})", [mid] + [_in(k, card.get(k)) for k in _CARD])

    def cards(self, mid: int) -> list[dict]:
        return [_out(r) for r in self.s._all(f"SELECT {', '.join(_CARD)} FROM meeting_cards WHERE meeting_id = ? "
                                             "ORDER BY id", (mid,))]

    def add_mark(self, mid: int, t: float, text: str) -> int:
        return self.s._exec("INSERT INTO meeting_marks(meeting_id, t, text) VALUES (?,?,?)", (mid, t, text)).lastrowid

    def marks(self, mid: int) -> list[dict]:
        return self.s._all("SELECT id, t, text FROM meeting_marks WHERE meeting_id = ? ORDER BY t, id", (mid,))

    # ---- written notes and actions
    def add_notes(self, mid: int, body: dict, by: str = "model", instruction: str = "", model: str = "") -> dict:
        with self.s.transaction():
            n = self.s._one("SELECT COALESCE(MAX(version), 0) + 1 AS v FROM meeting_notes WHERE meeting_id = ?", (mid,))
            nid = self.s._exec("INSERT INTO meeting_notes(meeting_id, version, body, written_by, instruction, model, t) "
                               "VALUES (?,?,?,?,?,?,?)", (mid, n["v"], json.dumps(body, ensure_ascii=False), by,
                                                          instruction, model, time.time())).lastrowid
        return {"id": nid, "version": n["v"]}

    def notes(self, mid: int, version: int | None = None) -> dict | None:
        """One version; the newest when none is named."""
        return _out(self.s._one("SELECT id, version, body, written_by, instruction, model, t FROM meeting_notes "
                                "WHERE meeting_id = ? AND version = COALESCE(?, version) ORDER BY version DESC LIMIT 1",
                                (mid, version)))

    def versions(self, mid: int) -> list[dict]:
        """Every version of the notes without its text, newest first."""
        return self.s._all("SELECT version, written_by, instruction, t, COALESCE(json_extract(body, '$.summary_line'), '') "
                           "AS summary_line FROM meeting_notes WHERE meeting_id = ? ORDER BY version DESC", (mid,))

    def set_actions(self, mid: int, notes_id: int, actions: list[dict]) -> None:
        """The actions of a new version replace the ones the user has not answered yet."""
        with self.s.transaction():
            self.s._exec("DELETE FROM meeting_actions WHERE meeting_id = ? AND state = 'proposed'", (mid,))
            kept = {a["text"] for a in self.actions(mid)}
            for a in actions:
                if a["text"] not in kept:
                    self.s._exec("INSERT INTO meeting_actions(meeting_id, notes_id, text, owner, mine, due, stated, "
                                 "confirmed, quote, lines) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                 (mid, notes_id, a["text"], a.get("owner") or "", int(bool(a.get("mine"))),
                                  a.get("due"), int(bool(a.get("stated", True))), int(bool(a.get("confirmed", True))),
                                  a.get("quote") or "", json.dumps(a.get("lines") or [])))

    def actions(self, mid: int) -> list[dict]:
        return [_out(r) for r in self.s._all(
            "SELECT id, text, owner, mine, due, stated, confirmed, quote, lines, state, task_id FROM meeting_actions "
            "WHERE meeting_id = ? ORDER BY id", (mid,))]

    def answer_action(self, mid: int, aid: int, accept: bool) -> dict | None:
        """Yes makes it a task (once), no puts it away. The only place a meeting creates a task."""
        with self.s.transaction():
            a = next((x for x in self.actions(mid) if x["id"] == aid), None)
            if a is None:
                return None
            if accept and not a["task_id"]:
                title = (self.get(mid) or {}).get("title") or "a meeting"
                a["task_id"] = self.s.add_task(a["text"], details=f"From {title}", source="meeting", due_at=a["due"])
            a["state"] = "accepted" if accept else "no"
            self.s._exec("UPDATE meeting_actions SET state = ?, task_id = ? WHERE id = ?",
                         (a["state"], a["task_id"], aid))
        return a

    # ---- briefs
    def brief(self, key: str) -> dict | None:
        return _out(self.s._one("SELECT * FROM meeting_briefs WHERE key = ?", (key,)))

    def brief_of(self, mid: int) -> dict | None:
        return _out(self.s._one("SELECT * FROM meeting_briefs WHERE meeting_id = ? ORDER BY t DESC LIMIT 1", (mid,)))

    def save_brief(self, key: str, **fields) -> dict:
        """Changes the brief of an event, or adds it (then with starts, state and t). Returns it."""
        cols, values = list(fields), [_in(k, v) for k, v in fields.items()]
        with self.s.transaction():
            if self.brief(key):
                self.s._exec(f"UPDATE meeting_briefs SET {', '.join(f'{c} = ?' for c in cols)} WHERE key = ?", values + [key])
            else:
                self.s._exec(f"INSERT INTO meeting_briefs(key, {', '.join(cols)}) VALUES (?{', ?' * len(cols)})", [key] + values)
            return self.brief(key)

    # ---- search
    def search(self, query: str, limit: int = 20, relax: bool = True) -> list[dict]:
        """Lines that match the words, best first: [{meeting_id, line_id, t, speaker, text, title, started}]."""
        return self.s.fts_rows(
            "SELECT l.meeting_id, l.seq AS line_id, l.t0 AS t, COALESCE(s.name, '') AS speaker, l.text, m.title, m.started "
            "FROM meeting_lines_fts f JOIN meeting_lines l ON l.id = f.rowid JOIN meetings m ON m.id = l.meeting_id "
            "LEFT JOIN meeting_speakers s ON s.meeting_id = l.meeting_id AND s.id = l.speaker_id "
            "WHERE meeting_lines_fts MATCH ? ORDER BY bm25(meeting_lines_fts) LIMIT ?", query, limit, relax)

    def find(self, query: str, limit: int = 200) -> dict[int, dict | None]:
        """Meetings whose title, people, summary or notes contain the text, or whose lines have all its words: the
        meeting's id -> its best line {line_id, t, speaker, text}, or None."""
        like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self.s._all(
            "SELECT m.id FROM meetings m WHERE m.title LIKE ?1 ESCAPE '\\' OR m.people LIKE ?1 ESCAPE '\\' "
            "OR m.summary_line LIKE ?1 ESCAPE '\\' OR EXISTS (SELECT 1 FROM meeting_notes n WHERE n.meeting_id = m.id "
            "AND n.body LIKE ?1 ESCAPE '\\') ORDER BY m.started DESC LIMIT ?2", (like, limit))
        found = {r["id"]: None for r in rows}
        for h in self.search(query, limit, relax=False):
            if found.get(h["meeting_id"]) is None:
                found[h["meeting_id"]] = {k: h[k] for k in ("line_id", "t", "speaker", "text")}
        return found

    def size(self) -> dict:
        """How much is kept, for the settings page."""
        r = self.s._one("SELECT (SELECT COUNT(*) FROM meetings) AS meetings, "
                        "(SELECT COALESCE(SUM(LENGTH(CAST(text AS BLOB))), 0) FROM meeting_lines) "
                        "+ (SELECT COALESCE(SUM(LENGTH(CAST(body AS BLOB))), 0) FROM meeting_notes) AS bytes")
        return r
