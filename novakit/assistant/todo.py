"""Reminders for the to-do list, and the spoken times they use.

Items live in the store's tasks table (the same list the Nova window shows; the model's tasks tool adds and changes
them). Nova reminds at the due time, and asks once more the next day if an item is still open ("done, move it, or
drop it?").
"""
from __future__ import annotations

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

    def set_due(self, tid: int, due: datetime | None):
        """A new due time: it reminds again at that time."""
        self.store.update_task(tid, due_at=iso(due) if due else None)
        r = self.store.get_state("todo_reminded", {}) or {}
        if r.pop(str(tid), None) is not None:
            self.store.set_state("todo_reminded", r)

    # ---- reminders -------------------------------------------------------------------------
    def _next(self, t: dict, reminded: dict):
        """(stage, when it fires, text) for the item's next nudge, or None: at the due time, then once a day later."""
        d = to_dt(t.get("due_at"))
        if not d:
            return None
        last = reminded.get(str(t["id"]))
        last = last if isinstance(last, dict) else {}
        stage = last.get("stage", 0) if last.get("due") == t.get("due_at") else 0     # a new due time starts over
        if stage == 0:
            return 0, d, f"Reminder: {t['title']}. Done, snooze, or drop it?"
        if stage == 1:
            return 1, d + timedelta(hours=24), (f"{t['title']} is overdue since {d:%A}. Do you want to do it, "
                                                "move it, or drop it?")
        return None

    def due_reminders(self, now: datetime | None = None, held=None) -> list[tuple[dict, str, bool]]:
        """(item, words, asked) for each item that needs a nudge now, each once: at the due time (asked: the time the user
        chose), then once a day later if still open.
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
            out.append((t, text, stage == 0))      # the first is at the time the user chose: it rings in quiet hours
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
    """Background loop: calls on_due(task, text, asked) when an item is due (asked: at the time the user chose, not a
    later nudge). held: see Todo.due_reminders."""

    def __init__(self, todo: Todo, on_due, every_s: float = 15.0, held=None):
        self.todo, self.on_due, self.every_s, self.held = todo, on_due, every_s, held
        self._job = None

    def start(self, clock):
        self._job = clock.every("to-do reminders", self.every_s, self.tick)
        return self

    def stop(self):
        if self._job is not None:
            self._job.cancel()

    def tick(self):
        for t, text, asked in self.todo.due_reminders(held=self.held):
            self.on_due(t, text, asked)
