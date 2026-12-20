"""While you were away: what came due while the Mac slept or Nova was not running, told once, grouped.

Before this, a sleep or a restart made every reminder that came due meanwhile fire one after another, timers rang late or not at all, and meetings that
started were never mentioned. Now:

1. Away notices the gap. A heartbeat ticks every few seconds; when the wall clock jumped more than
   catch_up.grace_min since the last tick, that span was a gap (the Mac asleep when the monotonic clock, which
   stops in sleep on macOS, did not move with it; Nova stalled otherwise). At start, the last heartbeat kept in
   the store (state "alive_at") tells how long Nova was not running.
2. Each source holds back what fell in the gap: Todo, Schedules, Timers and the proactive engine ask held(when)
   before firing, so nothing late fires on its own. Anything less than grace_min late fires as normal.
3. CatchUp collects those items from every source, marks them as given in their source (so nothing repeats,
   also after a restart), and keeps them in the store (state "catch_up") until they are told.
4. Told once, when the user is at the Mac (the screen is on): one short spoken line, most important first, with
   how late each is, and the whole list in the model's context, so the user decides what happens to each and
   the model acts with its tools (tasks with a due time, schedule, morning_brief). Nova does nothing on its own.
5. Quiet hours: what the user set (reminders at their time, schedules, timers) is still spoken; Nova's own items
   (overdue nudges, meetings, the brief) are shown and kept for when quiet hours end or the user next talks.

catch_up.enabled off: no gap is ever recorded, so every source fires as before.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from novakit.assistant import proactive as pro
from novakit.assistant import todo as todo_mod
from novakit.settings import catchup as catchup_settings

K_ALIVE = "alive_at"              # epoch seconds of the last heartbeat
K_STATE = "catch_up"              # {"pending": [...], "told": [...], "last": {...}, "seq": n}
SLACK_S = 60                      # a loop may not have fired what came due just before the gap began
BEAT_SAVE_S = 15                  # how often the heartbeat is written to the store
TICK_S = 5                        # the watch's pace
CONTEXT_FOR_S = 60 * 60           # after this, an announcement is no longer added to a fresh conversation
MARK = "[while you were away"

# Most important first: what still needs doing now, then what the user set, then what has passed.
RANK = {"meeting_on": 1, "schedule": 2, "reminder": 2, "timer": 3, "meeting_past": 5,
        "brief": 6, "nudge": 7}
WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}
LEADS = {"asleep": "While your Mac was asleep", "off": "While I was off", "away": "While I was away"}
REASONS = {"asleep": "the Mac was asleep", "off": "Nova was not running", "away": "Nova was stalled"}


# --------------------------------------------------------------------------- the gap
class Away:
    """Notices gaps: a sleep (wall clock jumped, monotonic clock did not) or time when Nova was not running.
    held(when) is what the sources ask before firing something; thread-safe."""

    def __init__(self, store, settings=None, clock: Callable[[], float] = time.time,
                 mono: Callable[[], float] = time.monotonic, log: Callable[[str], Any] | None = None):
        self.store, self.settings, self.clock, self.mono = store, settings, clock, mono
        self.log = log or (lambda s: None)
        self._lock = threading.Lock()
        self._last, self._last_mono = clock(), mono()
        self._gaps: list[dict] = []
        self._saved_at = 0.0
        self.changed = threading.Event()

    def config(self) -> dict:
        return catchup_settings.config(self.settings) if self.settings is not None else \
            {"enabled": True, "grace_s": catchup_settings.DEFAULTS["catch_up"]["grace_min"] * 60}

    def startup(self) -> dict | None:
        """At start: the time since the last heartbeat (Nova was not running) is a gap when longer than grace."""
        now = self.clock()
        try:
            last = float(self.store.get_state(K_ALIVE, 0) or 0)
        except (TypeError, ValueError):
            last = 0.0
        gap = None
        cfg = self.config()
        with self._lock:
            self._last, self._last_mono = now, self.mono()
            if cfg["enabled"] and last and cfg["grace_s"] < now - last < 30 * 86400:
                gap = {"start": last, "end": now, "reason": "off"}
                self._gaps.append(gap)
                self.changed.set()
        self._save(now, force=True)
        return gap

    def beat(self) -> dict | None:
        """One heartbeat. Returns the gap it found, if the wall clock jumped since the last one."""
        now, m = self.clock(), self.mono()
        cfg = self.config()
        gap = None
        with self._lock:
            dw, dm = now - self._last, m - self._last_mono
            prev = self._last
            self._last, self._last_mono = now, m
            if cfg["enabled"] and dw > cfg["grace_s"]:
                reason = "asleep" if dw - dm > min(60.0, dw / 2) else "away"
                gap = {"start": prev, "end": now, "reason": reason}
                self._gaps.append(gap)
                self.changed.set()
            waiting = bool(self._gaps)
        if not waiting:                 # while a gap waits to be collected, the stored heartbeat keeps its start
            self._save(now)
        return gap

    def _save(self, now: float, force: bool = False):
        if force or now - self._saved_at >= BEAT_SAVE_S:
            self._saved_at = now
            try:
                self.store.set_state(K_ALIVE, now)
            except Exception:
                pass

    def gaps(self) -> list[dict]:
        with self._lock:
            return [dict(g) for g in self._gaps]

    def clear(self, gaps: list[dict]):
        """These gaps were collected."""
        with self._lock:
            self._gaps = [g for g in self._gaps if not any(g["start"] == x["start"] and g["end"] == x["end"]
                                                           for x in gaps)]
            waiting = bool(self._gaps)
        if not waiting:
            self._save(self.clock(), force=True)

    def in_gaps(self, when, gaps: list[dict]) -> bool:
        """when (a datetime or epoch seconds) fell inside one of gaps and was more than grace late at its end."""
        ts = when.timestamp() if isinstance(when, datetime) else float(when)
        grace = self.config()["grace_s"]
        return any(g["start"] - SLACK_S < ts and g["end"] - ts > grace for g in gaps)

    def held(self, when) -> bool:
        """Asked by a source before it fires something due at when: True leaves it for the catch-up."""
        try:
            self.beat()
            return self.in_gaps(when, self.gaps())
        except Exception:
            return False


# --------------------------------------------------------------------------- spoken words
def _clock(dt: datetime, now: datetime) -> str:
    s = f"{dt:%-I} o'clock" if dt.minute == 0 else f"{dt:%-I:%M}"
    if dt.date() == now.date():
        return s
    if dt.date() == (now - timedelta(days=1)).date():
        return f"{s} yesterday"
    return f"{s} on {dt:%A}"


def _ago(dt: datetime, now: datetime) -> str:
    m = int((now - dt).total_seconds() // 60)
    if m < 2:
        return "a moment ago"
    if m < 55:
        return f"{m} minutes ago"
    if m < 90:
        return "about an hour ago"
    if m < 20 * 60:
        return f"about {round(m / 60)} hours ago"
    return "yesterday" if m < 48 * 60 else f"{m // 1440} days ago"


def _soft(title: str) -> str:
    """'Call Omar' -> 'call Omar' for the middle of a sentence; acronyms stay."""
    t = (title or "").strip().rstrip(".")
    return t[:1].lower() + t[1:] if len(t) > 1 and t[1:2].islower() else t


def _dt(v) -> datetime:
    return datetime.fromisoformat(v) if isinstance(v, str) else v


def phrase(i: dict, now: datetime) -> str:
    """One item in a few spoken words, with how late it is."""
    at, k = _dt(i["at"]), i["kind"]
    if k == "reminder":
        return f"your {_clock(at, now)} reminder, {_soft(i['title'])}, {_ago(at, now)}"
    if k == "nudge":
        return f"{_soft(i['title'])}, still open since {_dt(i['due']):%A}"
    if k == "timer":
        return f"the {i['title']} timer, done {_ago(at, now)}"
    if k == "schedule":
        return f"{_soft(i['title'])} at {_clock(at, now)}" + (f", {_soft(i['say'])}" if i.get("say") else "") + f", {_ago(at, now)}"
    if k == "meeting_on":
        return f"{i['title']} at {_clock(at, now)}, still going"
    if k == "meeting_past":
        return f"{i['title']} at {_clock(at, now)}"
    if k == "brief":
        return "your morning brief, ready when you want it"
    return i.get("title") or "something"


def _join(parts: list[str]) -> str:
    if len(parts) == 1:
        return parts[0]
    return "; ".join(parts[:-1]) + "; and " + parts[-1]


def _reason(items: list[dict]) -> str:
    reasons = {i.get("reason") for i in items}
    return "off" if "off" in reasons else "asleep" if "asleep" in reasons else "away"


def _lead(items: list[dict]) -> str:
    return LEADS[_reason(items)]


def spoken(items: list[dict], now: datetime, later: bool = False) -> str:
    """The one line Nova says: grouped, most important first, at most three named."""
    items = sorted(items, key=lambda i: (i["rank"], _dt(i["at"])))
    lead = _lead(items)
    if later:
        lead = "From earlier: " + lead[:1].lower() + lead[1:]
    parts = [phrase(i, now) for i in items[:3]]
    if len(items) > 3:
        parts.append(f"{len(items) - 3} more")
    if len(items) == 1:
        i = items[0]
        ask = {"reminder": " Done, snooze, or drop it?", "nudge": " Do it, move it, or drop it?",
               "brief": " Want it now?"}.get(i["kind"], "")
        if i["kind"] == "meeting_on" and i.get("link"):
            ask = " Say open it to join."
        return f"{lead}, one thing came up: {parts[0]}.{ask}"
    n = WORDS.get(len(items), str(len(items)))
    return f"{lead}, {n} things came up: {_join(parts)}."      # no "want me to...?": the user asks if they want more


def _detail(i: dict, now: datetime, user: str) -> str:
    at, k = _dt(i["at"]), i["kind"]
    late = f"{_ago(at, now)}"
    if k == "reminder":
        return (f"Reminder, task id {i['task_id']}: \"{i['title']}\", due {at:%H:%M} ({late}). It was not said at "
                "its time.")
    if k == "nudge":
        return (f"Overdue to-do, task id {i['task_id']}: \"{i['title']}\", due {_dt(i['due']):%A %H:%M}; its daily "
                f"nudge came due {at:%H:%M}.")
    if k == "timer":
        return f"Timer \"{i['title']}\" ended at {at:%H:%M} ({late}); it did not ring."
    if k == "schedule":
        return (f"Scheduled, schedule id {i['schedule_id']}: \"{i['title']}\" at {at:%H:%M} ({late}), not said at its time"
                + (f"; its words: \"{i['say']}\"." if i.get("say") else "."))
    if k in ("meeting_on", "meeting_past"):
        state = "still going" if k == "meeting_on" else "over"
        return (f"Meeting \"{i['title']}\" started at {at:%H:%M} ({late}), {state}."
                + (f" Call link: {i['link']}" if i.get("link") else ""))
    if k == "brief":
        return f"Morning brief: due at {at:%H:%M}, not given yet. Give it (morning_brief) only if they want it."
    return i.get("title") or ""


def context(items: list[dict], now: datetime, said: str, seq: int, user: str = "the user",
            told: bool = True) -> str:
    """The items for the model: what each is, how late, and how to act on it when the user decides."""
    items = sorted(items, key=lambda i: (i["rank"], _dt(i["at"])))
    starts = [_dt(i["gap_start"]) for i in items if i.get("gap_start")]
    ends = [_dt(i["gap_end"]) for i in items if i.get("gap_end")]
    why = REASONS[_reason(items)]
    why = why[:1].upper() + why[1:]
    span = f" from {min(starts):%H:%M} to {max(ends):%H:%M}" if starts and ends else ""
    head = f"{MARK} {seq}] {why}{span}. These came due meanwhile and were not said at their time. "
    if told:
        head += f"You told {user} once, grouped: \"{said}\" "
    else:
        head += (f"They came during quiet hours and were only shown, not spoken: mention them briefly once in your "
                 f"reply, grouped, and ask what {user} wants to do. ")
    head += (f"{user[:1].upper() + user[1:]} decides what happens to each one: do nothing about them on your own. "
             "When they say, use your tools: tasks update with the task id and due to snooze or move a to-do (like "
             "'in an hour'), status done or dropped; schedule with its id, done when they say they did it; morning_brief for the "
             "brief. If they ask what else, go through the rest in order.")
    return head + "\n" + "\n".join(f"{n}. {_detail(i, now, user)}" for n, i in enumerate(items, 1))


def _line(i: dict) -> str:
    """One item for the Nova window, with clock times (it is read later, so no "minutes ago")."""
    at, k = _dt(i["at"]), i["kind"]
    t = lambda d: f"{d:%-I:%M %p}"          # noqa: E731
    if k == "reminder":
        return f"Reminder: {i['title']}, due {t(at)}"
    if k == "nudge":
        return f"Still open: {i['title']}, due {_dt(i['due']):%A}"
    if k == "timer":
        return f"Timer: {i['title']}, ended {t(at)}"
    if k == "schedule":
        return f"{i['title']}, {t(at)}"
    if k in ("meeting_on", "meeting_past"):
        return f"Meeting: {i['title']}, started {t(at)}"
    if k == "brief":
        return f"Morning brief, due {t(at)}: ask for it with Brief me now"
    return i.get("title") or ""


def notice_body(items: list[dict], now: datetime) -> str:
    items = sorted(items, key=lambda i: (i["rank"], _dt(i["at"])))
    return "\n".join(f"- {_line(i)}" for i in items)


# --------------------------------------------------------------------------- the catch-up
class CatchUp:
    """Collects what fell in a gap from every source and tells it once.

    emit(payload): say it now (payload: spoken, context, asked, items, todo_id). show(payload): quiet hours,
    show it without speaking. present() -> bool: the user is at the Mac (screen on). quiet() -> bool."""

    def __init__(self, store, settings, away: Away, *, todo=None, schedules=None, timers=None, proactive=None,
                 emit: Callable[[dict], Any] | None = None, show: Callable[[dict], Any] | None = None,
                 present: Callable[[], bool] | None = None, quiet: Callable[[], bool] | None = None,
                 now: Callable[[], datetime] = datetime.now, user: Callable[[], str] | None = None,
                 log: Callable[[str], Any] | None = None):
        self.store, self.settings, self.away = store, settings, away
        self.todo, self.schedules, self.timers, self.proactive = todo, schedules, timers, proactive
        self.emit, self.show = emit or (lambda p: None), show or (lambda p: None)
        self.present = present or (lambda: True)
        self.quiet = quiet or (lambda: False)
        self.now, self.user = now, user or (lambda: "the user")
        self.log = log or (lambda s: None)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._waiting_logged = False

    # ---- state
    def _state(self) -> dict:
        try:
            s = self.store.get_state(K_STATE, {}) or {}
        except Exception:
            s = {}
        s.setdefault("pending", [])
        s.setdefault("told", [])
        s.setdefault("seq", 0)
        return s

    def _save(self, s: dict):
        s["told"] = s["told"][-200:]
        try:
            self.store.set_state(K_STATE, s)
        except Exception:
            pass

    def pending(self) -> list[dict]:
        with self._lock:
            return list(self._state()["pending"])

    # ---- collecting
    def collect(self) -> list[dict]:
        """Take what fell in the gaps from every source; mark it given there; keep it until it is told."""
        gaps = self.away.gaps()
        if not gaps:
            return []
        with self._lock:
            now = self.now()
            in_gap = lambda when: self.away.in_gaps(when, gaps)     # noqa: E731
            last = max(gaps, key=lambda g: g["end"])
            base = {"reason": "off" if any(g["reason"] == "off" for g in gaps) else last["reason"],
                    "gap_start": datetime.fromtimestamp(min(g["start"] for g in gaps)).isoformat(timespec="seconds"),
                    "gap_end": datetime.fromtimestamp(last["end"]).isoformat(timespec="seconds")}
            found: list[dict] = []
            for fn in (self._todos, self._scheduled, self._timers, self._meetings, self._brief):
                try:
                    found.extend(fn(in_gap, now))
                except Exception as e:
                    self.log(f"  (catch-up: could not read {fn.__name__.strip('_')}: {type(e).__name__})")
            s = self._state()
            known = set(s["told"]) | {i["key"] for i in s["pending"]}
            new = []
            for i in found:
                if i["key"] in known:
                    continue
                known.add(i["key"])
                new.append({**base, **i, "at": _dt(i["at"]).isoformat(timespec="seconds")})
            s["pending"].extend(new)
            self._save(s)
            self.away.clear(gaps)
            if new:
                self.log(f"  (catch-up: {len(new)} missed while {REASONS[base['reason']]}, "
                         f"{_dt(base['gap_start']):%H:%M} to {_dt(base['gap_end']):%H:%M})")
            return new

    def _todos(self, in_gap, now) -> list[dict]:
        if self.todo is None:
            return []
        got = self.todo.missed(in_gap, now)
        self.todo.mark_caught_up(got, now)
        out = []
        for t, stage, at in got:
            due = t.get("due_at")
            out.append({"key": f"todo:{t['id']}:{stage}:{due}", "kind": "reminder" if stage == 0 else "nudge",
                        "rank": RANK["reminder" if stage == 0 else "nudge"], "title": t["title"], "at": at,
                        "due": todo_mod.to_dt(due).isoformat() if due else None,
                        "task_id": t["id"], "asked": stage == 0})
        return out

    def _scheduled(self, in_gap, now) -> list[dict]:
        if self.schedules is None:
            return []
        return [{"key": f"schedule:{i['id']}:{at:%Y%m%dT%H%M}", "kind": "schedule", "rank": RANK["schedule"],
                 "title": i["title"], "say": say, "schedule_id": i["id"], "at": at, "asked": True}
                for i, at, say in self.schedules.missed(in_gap)]

    def _timers(self, in_gap, now) -> list[dict]:
        if self.timers is None:
            return []
        return [{"key": f"timer:{t['label']}:{t['end']:.0f}", "kind": "timer", "rank": RANK["timer"],
                 "title": t["label"], "at": datetime.fromtimestamp(t["end"]), "asked": True}
                for t in self.timers.missed(in_gap)]

    def _meetings(self, in_gap, now) -> list[dict]:
        cal = self.store.get_state(pro.K_CALENDAR, {}) or {}
        if cal.get("date") != now.date().isoformat():
            return []
        out = []
        for ev in cal.get("events") or []:
            if ev.get("all_day") or ev.get("declined") or not pro.event_is_meeting(ev):
                continue
            start, end = pro._parse_dt(ev.get("start")), pro._parse_dt(ev.get("end"))
            if start is None or start > now or not in_gap(start):
                continue
            on = now < (end or start + timedelta(minutes=30))
            kind = "meeting_on" if on else "meeting_past"
            out.append({"key": f"meeting:{ev.get('id') or ev.get('title')}@{ev.get('start')}", "kind": kind,
                        "rank": RANK[kind], "title": ev.get("title") or "A meeting", "at": start,
                        "link": ev.get("link") or "", "asked": False})
        return out

    def _brief(self, in_gap, now) -> list[dict]:
        if self.proactive is None:
            return []
        at = self.proactive.brief_missed(in_gap, now)
        if at is None:
            return []
        self.proactive.offer_brief(now)
        return [{"key": f"brief:{now.date()}", "kind": "brief", "rank": RANK["brief"], "title": "Morning brief",
                 "at": at, "asked": False}]

    # ---- telling
    def _payload(self, s: dict, items: list[dict], now: datetime, later: bool = False, told: bool = True) -> dict:
        s["seq"] = int(s.get("seq") or 0) + 1
        line = spoken(items, now, later)
        todos = [i for i in items if i["kind"] in ("reminder", "nudge")]
        return {"spoken": line, "context": context(items, now, line, s["seq"], self.user(), told=told),
                "asked": all(i.get("asked") for i in items), "items": items, "seq": s["seq"],
                "todo_id": todos[0]["task_id"] if len(todos) == 1 else None}

    def _notice(self, items: list[dict], now: datetime):
        """The Nova window's Today page lists it under "Needs your attention"."""
        try:
            self.store.add_notice("nudge", "While you were away", notice_body(items, now), urgency="normal",
                                  meta={"catch_up": [i["key"] for i in items]})
        except Exception:
            pass

    def deliver(self) -> dict | None:
        """Tell what is waiting, once the user is at the Mac. Returns the payload emitted, if any."""
        with self._lock:
            s = self._state()
            pending = s["pending"]
            if not pending:
                self._waiting_logged = False
                return None
            try:
                here = bool(self.present())
            except Exception:
                here = True
            if not here:
                if not self._waiting_logged:
                    self._waiting_logged = True
                    self.log(f"  (catch-up: {len(pending)} waiting until you are back at the Mac)")
                return None
            self._waiting_logged = False
            now = self.now()
            try:
                quiet = bool(self.quiet())
            except Exception:
                quiet = False
            shown = None
            if quiet:
                say = [i for i in pending if i.get("asked")]          # what the user set rings in quiet hours too
                own = [i for i in pending if not i.get("asked") and not i.get("shown")]
                for i in own:                                        # Nova's own: shown now, told later
                    i["shown"] = True
                s["pending"] = [i for i in pending if not i.get("asked")]
                if own:
                    shown = self._payload(s, own, now, told=False)
                    self._notice(own, now)
                later = False
            else:
                say = pending
                later = all(i.get("shown") for i in pending)
                s["pending"] = []
            out = None
            if say:
                say = sorted(say, key=lambda i: (i["rank"], _dt(i["at"])))
                s["told"].extend(i["key"] for i in say)
                out = self._payload(s, say, now, later=later)
                fresh = [i for i in say if not i.get("shown")]
                if fresh:
                    self._notice(fresh, now)
                s["last"] = {"seq": out["seq"], "at": now.isoformat(timespec="seconds"), "context": out["context"]}
            self._save(s)
            if shown:
                self.show(shown)
            if out:
                self.emit(out)
            return out

    def context_for_turn(self, history: list | None = None) -> str:
        """For the next request: items held in quiet hours (taken now, so they are not spoken later), and the
        last announcement when this conversation does not have it (a fresh conversation began since)."""
        with self._lock:
            s = self._state()
            now = self.now()
            lines = []
            held = [i for i in s["pending"] if i.get("shown")]
            if held:
                s["pending"] = [i for i in s["pending"] if not i.get("shown")]
                s["told"].extend(i["key"] for i in held)
                s["seq"] = int(s.get("seq") or 0) + 1
                lines.append(context(held, now, "", s["seq"], self.user(), told=False))
                self._save(s)
            last = s.get("last") or {}
            try:
                fresh = last and (now - _dt(last["at"])).total_seconds() < CONTEXT_FOR_S
            except Exception:
                fresh = False
            seen = bool(last) and _has(history, f"{MARK} {last.get('seq')}]")
            if seen and not last.get("handled"):
                last["handled"] = True       # the user is answering in the conversation that has it: dealt with
                s["last"] = last
                self._save(s)
            if fresh and not seen:
                ctx = last.get("context") or ""
                if last.get("handled"):
                    ctx = ""                 # already answered: a model told "do not repeat" still repeated it
                elif ctx:
                    last["handled"] = True   # the user's next request carries it once; after that it is answered
                    s["last"] = last
                    self._save(s)
                lines.append(ctx)
            return "\n".join(x for x in lines if x)

    # ---- the watch
    def tick(self):
        self.away.beat()
        self.collect()
        return self.deliver()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="catch-up").start()
        return self

    def stop(self):
        self._stop.set()
        self.away.changed.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:
                self.log(f"  (catch-up failed: {type(e).__name__})")
            self.away.changed.wait(TICK_S)
            self.away.changed.clear()


def _has(history: list | None, marker: str) -> bool:
    for m in history or []:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, str):
            if marker in c:
                return True
            continue
        for b in c or []:
            if isinstance(b, dict) and marker in str(b.get("text") or ""):
                return True
    return False
