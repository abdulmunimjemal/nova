"""Working tasks: what Nova is doing on the screen right now (ported from Freefall tasks/__init__.py).

Different from the user's task list (novakit/core/store.py tasks, the to-do list they keep): these are Nova's own working
tasks. One task is active, the rest wait in a queue; Nova keeps short working notes on the active task (the last
five go into every request, so a long job survives a new round or a pause), and every add, activate and done is
written to an event log with the conversation it happened in.

Work nobody touched for STALE_S is left over (updated = 0): it stays in the list, but is not sent with requests any
more and never stands in the way of new work, until it is activated again.

SQLite at ~/Library/Application Support/Nova/work-tasks.db (owner-only, like the rest of the data folder).
Note text is capped and kept to one line; it never holds what Nova typed (the tool says so and the
screen-task feedback never quotes typed text).
"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from novakit.core import paths
from novakit.safety import redact as redact_mod

PATH = paths.DATA / "work-tasks.db"
MAX_TITLE = 300
MAX_PLAN = 2000          # items in one checklist
MAX_NOTE = 300
NOTES_IN_CONTEXT = 5
STALE_S = 4 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','queued','done')),
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER,
  text TEXT NOT NULL,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER,
  session TEXT,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS notes_by_task ON notes(task_id);
"""


@dataclass
class Task:
    id: int
    title: str
    status: str


def _line(text, cap: int) -> str:
    try:
        return redact_mod.redact(redact_mod.insert_text(text))[:cap]
    except Exception:
        return " ".join(str(text or "").split())[:cap]


class TaskStore:
    def __init__(self, path: str | Path = PATH, session=""):
        in_memory = str(path) == ":memory:"
        if not in_memory:
            Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)
        self.session = str(session or "")

    def close(self):
        self.db.close()

    def _q(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def add(self, title: str, activate: bool = False) -> Task:
        title = _line(title, MAX_TITLE)
        if not title:
            raise ValueError("a task needs a title")
        now = time.time()
        with self.lock:
            status = "queued"
            if activate or self.active() is None:
                self._q("UPDATE tasks SET status='queued', updated=? WHERE status='active'", (now,))
                status = "active"
            cur = self._q("INSERT INTO tasks (title, status, created, updated) VALUES (?,?,?,?)",
                          (title, status, now, now))
            self.log("task_add", title, cur.lastrowid)
            return Task(cur.lastrowid, title, status)

    def plan(self, items) -> list[Task]:
        """A checklist: every item becomes a working task, the first active (unless one is), the rest queued in
        order. Empty and repeated items are skipped."""
        seen, out = set(), []
        for it in list(items or [])[:MAX_PLAN]:
            title = _line(it, MAX_TITLE)
            if title and title.lower() not in seen:
                seen.add(title.lower())
                out.append(self.add(title))
        return out

    def open_count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM tasks WHERE status!='done' AND updated>0").fetchone()[0]

    def done_count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM tasks WHERE status='done'").fetchone()[0]

    def drop_open(self, note: str = "dropped") -> int:
        """Close every open item (the user said stop the list, or a new list replaces it)."""
        with self.lock:
            ids = [r[0] for r in self.db.execute("SELECT id FROM tasks WHERE status!='done'").fetchall()]
            for i in ids:
                self._q("UPDATE tasks SET status='done', updated=? WHERE id=?", (time.time(), i))
                self.log("task_done", note, i)
        return len(ids)

    def leave_old(self, now: float | None = None) -> int:
        """Before new work: when nothing was touched for STALE_S, everything still open is left over."""
        with self.lock:
            last = self.db.execute("SELECT MAX(MAX(updated), (SELECT COALESCE(MAX(created), 0) FROM notes)) FROM tasks "
                                   "WHERE status!='done' AND updated>0").fetchone()[0]
            if last is None or (time.time() if now is None else now) - last < STALE_S:
                return 0
            return self._q("UPDATE tasks SET status='queued', updated=0 WHERE status!='done'").rowcount

    def activate(self, task_id: int) -> Task | None:
        with self.lock:
            t = self.get(task_id)
            if t is None or t.status == "done":
                return None
            now = time.time()
            if self._q("SELECT updated FROM tasks WHERE id=?", (task_id,)).fetchone()[0] == 0:      # back to an old list: all of it
                self._q("UPDATE tasks SET updated=? WHERE updated=0 AND status!='done'", (now,))
            self._q("UPDATE tasks SET status='queued', updated=? WHERE status='active'", (now,))
            self._q("UPDATE tasks SET status='active', updated=? WHERE id=?", (now, task_id))
            self.log("task_activate", "", task_id)
            return self.get(task_id)

    def done(self, task_id: int | None = None, note: str = "") -> Task | None:
        with self.lock:
            if task_id is None:
                a = self.active()
                task_id = a.id if a else None
            if task_id is None or self.get(task_id) is None:
                return None
            self._q("UPDATE tasks SET status='done', updated=? WHERE id=?", (time.time(), task_id))
            if note:
                self.note_for(task_id, note)
            self.log("task_done", _line(note, MAX_NOTE), task_id)
            # The next queued task becomes active, oldest first.
            if self.active() is None:
                r = self.db.execute("SELECT id FROM tasks WHERE status='queued' AND updated>0 ORDER BY id LIMIT 1").fetchone()
                if r:
                    self.activate(r[0])
            return self.get(task_id)

    def get(self, task_id: int) -> Task | None:
        with self.lock:
            r = self.db.execute("SELECT id, title, status FROM tasks WHERE id=?", (task_id,)).fetchone()
        return Task(*r) if r else None

    def active(self) -> Task | None:
        with self.lock:
            r = self.db.execute("SELECT id, title, status FROM tasks WHERE status='active' "
                                "ORDER BY updated DESC").fetchone()
        return Task(*r) if r else None

    def list(self, status: str | None = None) -> list[Task]:
        with self.lock:
            rows = (self.db.execute("SELECT id, title, status FROM tasks WHERE status=? AND updated>0 ORDER BY id", (status,))
                    if status else self.db.execute("SELECT id, title, status FROM tasks ORDER BY id")).fetchall()
        return [Task(*r) for r in rows]

    def note(self, text: str, task_id: int | None = None) -> bool:
        if task_id is None:
            a = self.active()
            task_id = a.id if a else None
        return self.note_for(task_id, text)

    def note_for(self, task_id: int | None, text: str) -> bool:
        text = _line(text, MAX_NOTE)
        if not text:
            return False
        self._q("INSERT INTO notes (task_id, text, created) VALUES (?,?,?)", (task_id, text, time.time()))
        return True

    def notes(self, task_id: int | None = None, limit: int = 10) -> list[str]:
        with self.lock:
            if task_id is None:
                rows = self.db.execute("SELECT text FROM notes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = self.db.execute("SELECT text FROM notes WHERE task_id=? ORDER BY id DESC LIMIT ?",
                                       (task_id, limit)).fetchall()
        return [r[0] for r in rows][::-1]

    def log(self, kind: str, text: str, task_id: int | None = None):
        self._q("INSERT INTO history (task_id, session, kind, text, created) VALUES (?,?,?,?,?)",
                (task_id, self.session, kind, text or "", time.time()))

    def events(self, session=None, limit: int = 50) -> list[dict]:
        with self.lock:
            if session is None:
                rows = self.db.execute("SELECT task_id, session, kind, text, created FROM history ORDER BY id DESC "
                                       "LIMIT ?", (limit,)).fetchall()
            else:
                rows = self.db.execute("SELECT task_id, session, kind, text, created FROM history WHERE session=? "
                                       "ORDER BY id DESC LIMIT ?", (str(session), limit)).fetchall()
        return [dict(task_id=r[0], session=r[1], kind=r[2], text=r[3], created=r[4]) for r in rows][::-1]

    def summary(self) -> str:
        with self.lock:
            rows = self.db.execute("SELECT id, title, status, updated FROM tasks WHERE status!='done' ORDER BY id").fetchall()
        return "\n".join(f"#{i} [{s if u else 'left over'}] {t}" for i, t, s, u in rows) or "none"

    def context(self) -> str:
        """The block for every request: the active task, the queue and the last five working notes."""
        a = self.active()
        queued = self.list("queued")
        if a is None and not queued:
            return ""
        lines = []
        if a:
            lines.append(f"Your active working task: #{a.id} {a.title}")
            notes = self.notes(a.id, NOTES_IN_CONTEXT)
            if notes:
                lines.append("Your working notes on it (latest last): " + " | ".join(notes))
        if queued:
            more = f" (and {len(queued) - 8} more)" if len(queued) > 8 else ""
            lines.append(f"Checklist, {len(queued)} still to do, next: "
                         + "; ".join(f"#{t.id} {t.title}" for t in queued[:8]) + more)
        return "\n".join(lines)

    def run_tool(self, inp: dict) -> str:
        action = str((inp or {}).get("action") or "list")
        try:
            tid = int((inp or {}).get("id") or 0) or None
        except (TypeError, ValueError):
            tid = None
        text = str((inp or {}).get("text") or "")
        if action == "plan":
            items = (inp or {}).get("items")
            if isinstance(items, str):
                items = [s for s in items.splitlines() if s.strip()]
            got = self.plan(items or [])
            if not got:
                return "A checklist needs items."
            a = self.active()
            return (f"Checklist of {len(got)} item{'s' if len(got) != 1 else ''} made (#{got[0].id} to #{got[-1].id}). "
                    f"Now on #{a.id} {a.title}. Mark each done (work_task done) as you finish it; the next one "
                    "becomes active by itself.") if a else f"Checklist of {len(got)} made."
        if action == "clear":
            n = self.drop_open("cleared")
            return f"Cleared {n} open item{'s' if n != 1 else ''}."
        if action == "add":
            if not text.strip():
                return "A working task needs a title."
            t = self.add(text, activate=bool((inp or {}).get("activate")))
            return f"Working task #{t.id} added ({t.status})."
        if action == "activate":
            t = self.activate(tid) if tid else None
            return f"Working task #{t.id} is active now." if t else "No open working task with that id."
        if action == "done":
            t = self.done(tid, text)
            return f"Working task #{t.id} is done." if t else "No working task to finish."
        if action == "note":
            if not text.strip():
                return "A note needs text."
            a = self.get(tid) if tid else self.active()
            if a is None:
                return "No active working task to note on. Add one first."
            self.note_for(a.id, text)
            return f"Noted on #{a.id}."
        return self.summary()
