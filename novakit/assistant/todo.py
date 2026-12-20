"""Nova's built-in to-do list: spoken times, fuzzy matching by name, and reminders.

Items live in the store's tasks table (the same list the Nova window shows). Nova asks
"when do you want it?" for items with no time, reminds at the due time, and asks once more
the next day if an item is still open ("done, move it, or drop it?").
"""
from __future__ import annotations

import difflib
import re
import threading
import time
from datetime import datetime, timedelta

OPEN = ("active", "waiting_on_user")
EARLY_HOURS_END = 4        # before 4 am, "tomorrow" is the day that is just starting


def say_when(dt: datetime | None, now: datetime | None = None) -> str:
    if dt is None:
        return "no time set"
    now = now or datetime.now()
    mins = (dt - now).total_seconds() / 60
    if 0 <= mins < 60:
        return f"in {max(1, round(mins))} minute{'s' if round(mins) != 1 else ''}"
    clock = dt.strftime("%-I:%M %p").replace(":00", "").lower().replace("am", "a m").replace("pm", "p m")
    if dt.date() == now.date():
        return f"today at {clock}"
    if dt.date() == (now + timedelta(days=1)).date():
        return f"tomorrow at {clock}"
    if 0 < (dt.date() - now.date()).days < 7:
        return f"{dt:%A} at {clock}"
    return f"{dt:%A %-d %B} at {clock}"


def to_dt(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(iso)
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    except ValueError:
        return None


def iso(dt: datetime) -> str:
    return dt.astimezone().isoformat(timespec="seconds")


class Todo:
    def __init__(self, store):
        self.store = store

    def open_items(self) -> list[dict]:
        return [t for t in self.store.list_tasks() if t.get("status") in OPEN]

    def add(self, title: str, due: datetime | None = None) -> int:
        title = title.strip().rstrip(".")
        title = title[:1].upper() + title[1:]
        return self.store.add_task(title, source="voice", due_at=iso(due) if due else None)

    def find(self, query: str) -> dict | None:
        q = re.sub(r"\b(?:the|my|a|an|task|todo|item|thing|one|to|about)\b", " ", query.lower())
        q = re.sub(r"\s+", " ", q).strip()
        if not q:
            return None
        best, score = None, 0.0
        qw = set(q.split())
        for t in self.open_items():
            title = t["title"].lower()
            tw = set(re.findall(r"[a-z0-9]+", title))
            overlap = len(qw & tw) / max(1, len(qw))
            s = max(difflib.SequenceMatcher(None, q, title).ratio(), overlap * 0.95)
            if q in title:
                s = max(s, 0.9)
            if s > score:
                best, score = t, s
        return best if score >= 0.55 else None

    def set_due(self, tid: int, due: datetime | None):
        self.store.update_task(tid, due_at=iso(due) if due else None)
        self._clear_reminded(tid)

    def done(self, tid: int):
        self.store.update_task(tid, status="done")

    def drop(self, tid: int):
        self.store.update_task(tid, status="dropped")

    def _clear_reminded(self, tid):
        r = self.store.get_state("todo_reminded", {}) or {}
        if str(tid) in r:
            r.pop(str(tid))
            self.store.set_state("todo_reminded", r)

    def spoken_list(self, limit: int = 6) -> str:
        items = self.open_items()
        if not items:
            return "Your to-do list is empty."
        now = datetime.now()
        items.sort(key=lambda t: (to_dt(t.get("due_at")) or datetime.max))
        overdue = [t for t in items if (to_dt(t.get("due_at")) or datetime.max) < now]
        parts = []
        for t in items[:limit]:
            d = to_dt(t.get("due_at"))
            parts.append(t["title"] + ("" if not d else (", overdue" if d < now else f", {say_when(d, now)}")))
        head = f"You have {len(items)} thing{'s' if len(items) != 1 else ''}"
        if overdue:
            head += f", {len(overdue)} overdue"
        more = f", and {len(items) - limit} more" if len(items) > limit else ""
        return f"{head}: " + "; ".join(parts) + more + "."

    # ---- reminders -------------------------------------------------------------------------
    def _next(self, t: dict, reminded: dict):
        """(stage, when it fires, text) for the item's next nudge, or None: at the due time, then once a day later."""
        d = to_dt(t.get("due_at"))
        if not d:
            return None
        last = reminded.get(str(t["id"]))
        stage = (last or {}).get("stage", 0) if isinstance(last, dict) else 0
        if (last or {}).get("due") != t.get("due_at"):
            stage = 0
        if stage == 0:
            return 0, d, f"Reminder: {t['title']}. Done, snooze, or drop it?"
        if stage == 1:
            return 1, d + timedelta(hours=24), (f"{t['title']} is overdue since {d:%A}. Do you want to do it, "
                                                "move it, or drop it?")
        return None

    def due_reminders(self, now: datetime | None = None, held=None) -> list[tuple[dict, str]]:
        """Items that need a nudge now, each once: at the due time, then once a day later if still open.
        held(when) -> True: it came due while the Mac slept or Nova was off; the catch-up says it, not this."""
        now = now or datetime.now()
        reminded = self.store.get_state("todo_reminded", {}) or {}
        out = []
        changed = False
        for t in self.open_items():
            n = self._next(t, reminded)
            if not n or n[1] > now:
                continue
            stage, at, text = n
            if held is not None and held(at):
                continue
            reminded[str(t["id"])] = {"stage": stage + 1, "due": t.get("due_at"), "at": iso(now)}
            changed = True
            out.append((t, text))
        if changed:
            self.store.set_state("todo_reminded", reminded)
        return out

    def missed(self, in_gap, now: datetime | None = None) -> list[tuple[dict, int, datetime]]:
        """(task, stage, when it was due to fire) for each nudge that came due inside a gap (in_gap(when)), not
        yet given. Nothing is marked: mark_caught_up does that once the catch-up has them."""
        now = now or datetime.now()
        reminded = self.store.get_state("todo_reminded", {}) or {}
        out = []
        for t in self.open_items():
            n = self._next(t, reminded)
            if n and n[1] <= now and in_gap(n[1]):
                out.append((t, n[0], n[1]))
        return out

    def mark_caught_up(self, items, now: datetime | None = None):
        """The catch-up told these: they count as given, so they never fire again (also after a restart)."""
        if not items:
            return
        now = now or datetime.now()
        reminded = self.store.get_state("todo_reminded", {}) or {}
        for t, stage, _at in items:
            reminded[str(t["id"])] = {"stage": stage + 1, "due": t.get("due_at"), "at": iso(now), "caught_up": True}
        self.store.set_state("todo_reminded", reminded)


class Reminders:
    """Background loop: calls on_due(task, text) when an item is due. held: see Todo.due_reminders."""

    def __init__(self, todo: Todo, on_due, every_s: float = 15.0, held=None):
        self.todo, self.on_due, self.every_s, self.held = todo, on_due, every_s, held
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="todo-reminders").start()
        return self

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(self.every_s):
            try:
                for t, text in self.todo.due_reminders(held=self.held):
                    self.on_due(t, text)
            except Exception:
                time.sleep(5)
