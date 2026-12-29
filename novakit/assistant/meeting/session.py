"""One meeting (Meeting) and the life of meetings (Meetings): offered, live, paused, ending, writing, done.

Nothing is transcribed, kept or sent before the yes to this call (unless meetings.assist says otherwise). Once on, hearing.py
makes the lines, moments.py decides when help is worth it, answers.py writes it, and the notes are written after the call.
A call that comes back within RETURN_S is the same meeting. Only Meetings changes the state. The parts come from Nova
(Parts), so tests, the bench and the demo give their own clock, models and sound."""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from novakit.assistant.meeting.answers import Answers
from novakit.assistant.meeting.ask import Ask
from novakit.assistant.meeting.brief import Briefs, for_call, view
from novakit.assistant.meeting.calls import event_key, event_now, goes_on_from
from novakit.assistant.meeting.context import Context, render
from novakit.assistant.meeting.hearing import Hearing
from novakit.assistant.meeting.look import Look
from novakit.assistant.meeting.model import Model
from novakit.assistant.meeting.moments import Moments
from novakit.assistant.meeting.mute import Mute
from novakit.assistant.meeting.notes import Notes, open_items
from novakit.assistant.meeting.pages import Pages
from novakit.assistant.meeting.people import People
from novakit.assistant.meeting.record import result
from novakit.assistant.meeting.screens import Screens
from novakit.brain.memory.wiki import Wiki
from novakit.core.meetings import MeetingStore
from novakit.integrations.mailcal import Reading
from novakit.safety import redact
from novakit.settings import meetings as meetings_settings
from novakit.voice.listen.call_audio import CallAudio
from novakit.assistant.meeting.meetings_asks import MeetingsAsks
from novakit.assistant.meeting.meeting_help import MeetingHelp
from novakit.assistant.meeting.pacing import (
    BRIEF_S,
    CONSENT,
    NOTES_S,
    OFFER_S,
    QUIET_LEFT_S,
    QUIET_S,
    RETIRE_S,
    RETURN_S,
    SAVE_S,
    TICK_S,
    WARM_FOR_S,
    WARM_S,
)


def offer_note(sure: bool, screens: bool) -> str:
    """The small line of the offer."""
    if not sure:
        return "Is this a call? Nova cannot tell, and will remember your answer."
    return f"Transcribed on this Mac. Text{' and shared screens go' if screens else ' goes'} to your model provider."


def _words(name: str) -> set[str]:
    return {w for w in re.split(r"\W+", name.casefold()) if len(w) > 1}


@dataclass
class Parts:
    """What a meeting needs from Nova."""
    settings: Any
    store: MeetingStore
    model: Callable[[], Model]
    transcribe: Callable[[Any], str]
    publish: Callable[[str, dict], None] = lambda kind, data: None
    choose: Callable[[str, dict], Any] = lambda state, questions: None
    user: Callable[[], str] = lambda: ""
    memory: Callable[[], str] = lambda: ""
    search_tool: Callable[[], dict | None] = lambda: None
    ask_agent: Callable[[str, Callable], str] | None = None
    picture: Callable[[], dict | None] = lambda: None
    outline: Callable[[str], list] = lambda app: []           # the call window's text tree (axread.outline)
    titles: Callable[[str], list] = lambda app: []            # the titles of the app's windows
    window_words: Callable[[str], list] = lambda app: []      # the text of the one window that is the call, [] when unsure
    window_picture: Callable[[str], Any] = lambda app: None   # and its picture (screens.py)
    voiceprint: Callable[[Any], Any] = lambda audio: None     # speech -> a unit vector (voiceid.py), None: too little of it
    events: Callable[[], list] = list                         # today's events from the calendar
    upcoming: Callable[[], Reading] = lambda: Reading([], {}, [])    # the events of the next days, read now, and what could not be
    lookups: Callable[[], list] = list                        # the places that can be searched (connectors/_common.Lookup)
    quiet: Callable[[], bool] = lambda: False                 # nothing should come up on the screen now
    judge: Callable[[str], Any] = lambda app: None            # is this app in a call? True, False or None: cannot tell
    answer_call: Callable[[str, bool], None] = lambda app, yes: None     # the user said whether this app is in a call
    hears_user: Callable[[], bool] = lambda: False
    problem_of: Callable[[Exception], str] = lambda e: ""     # a problem with the key or the account, in plain words
    notice: Callable[[str, int], None] = lambda text, mid: None    # a quiet line for the user about one meeting
    audio: type = CallAudio
    clock: Callable[[], float] = time.time
    log: Callable[[str], None] = print


class Meeting(MeetingHelp):
    """A meeting that runs. Lines, cards and times are as in core/meetings.py; id 0 is a meeting that is not kept."""

    def __init__(self, parts: Parts, app: str, helping: bool, briefs: Briefs | None = None):
        self.p, self.app, self.helping, self.briefs = parts, app, helping, briefs
        self.cfg = meetings_settings.config(parts.settings)
        self.started, self.left = parts.clock(), None           # left: when the call was gone
        self.user, self.title, self.about, self.people = parts.user(), "", "", []
        self.agenda, self.before = "", []                       # from the calendar, and what the last one left open
        self.event: dict | None = None
        self.found = ""                                         # what was gathered about it before the call, or about the last one
        self.lines: list[dict] = []
        self.marks: list[dict] = []
        self.model = parts.model()
        self.problem, self.problem_code = "", ""
        self.id = parts.store.create(app=app, started=self.started, help="on" if helping else "notes_only") \
            if self.cfg["store"] != "nothing" else 0
        self.context = Context(self.lines, self.facts())
        self.moments, self.answers = Moments(self), Answers(self)
        self.mute = Mute(self.small_question, lambda: parts.outline(app))
        self.touched = self.started                             # when the user last did something in the window
        self.speakers: dict[int, dict] = {}                     # id -> {id, name, sure, source, quote}
        self.naming, self.screens = People(self), Screens(self)
        self.heard_at, self.quiet_s = self.started, QUIET_S     # the last word, and how long without one is too long
        self.ends_at: float | None = None                       # ends by itself then, because nobody talks
        self._stored, self._saved_at = 0, 0.0
        self.noted = (0, 0)                                     # lines and marks the last notes were written from
        self._asked_at, self._errors, self._resume_at = 0.0, 0, 0.0
        self._shortening = False
        self._helpers: set[threading.Thread] = set()
        self._lock = threading.RLock()
        self.hearing: Hearing = self._hear()

    def _hear(self) -> Hearing:
        def partial(text):
            self.p.publish("meeting.partial", {"meeting_id": self.id, "channel": "them", "text": text})
        return Hearing(self.app, self.p.transcribe, self.line, partial, lambda text: self._problem(text, "audio"), self.p.hears_user,
                       self.p.audio, self.p.clock, self.p.log)

    # ---- time and work
    def now(self) -> float:
        """Seconds since the meeting started."""
        return self.p.clock() - self.started

    def spawn(self, fn, *args) -> None:
        def run():
            try:
                fn(*args)
            finally:
                self._helpers.discard(t)
        t = threading.Thread(target=run, name="meeting-work", daemon=True)
        self._helpers.add(t)
        t.start()

    def wait_idle(self, timeout: float = 60.0) -> None:
        """Until no model is working for this meeting (the bench and tests)."""
        end = time.monotonic() + timeout
        while self._helpers and time.monotonic() < end:
            time.sleep(0.005)

    # ---- lines
    def line(self, channel: str, text: str, t0: float, t1: float, audio=None, flags=()) -> dict:
        """A finished line; t0 and t1 are wall clock times."""
        with self._lock:
            sid = self._speaker(audio, t0, t1) if channel == "them" and self.cfg["names"] else None
            ln = {"id": len(self.lines) + 1, "t0": round(max(0.0, t0 - self.started), 1),
                  "t1": round(max(0.0, t1 - self.started), 1), "channel": channel, "speaker_id": sid,
                  "speaker": self.speakers[sid]["name"] if sid else "", "text": text, "flags": list(flags)}
            self.lines.append(ln)
        if channel != "screen":
            self.heard_at = self.p.clock()
        if channel == "them" and self.problem_code == "audio":     # they are heard again
            self._problem("", "")
        self.p.publish("meeting.line", {"meeting_id": self.id, "line": ln})
        self.moments.heard(ln)
        self.answers.heard(ln)
        return ln

    def _speaker(self, audio, t0: float, t1: float) -> int | None:
        try:
            return self.naming.place(audio, t0, t1)
        except Exception as e:                                  # the words matter more than who said them
            self.p.log(f"  (meeting: no speaker: {type(e).__name__})")
            return None

    def said(self, text: str, t0: float, t1: float, voice: str | None) -> None:
        """What Nova's own microphone heard."""
        keep = self.cfg["my_words"]
        if keep == "never" or (keep == "when_unmuted" and self.mute.state):
            return
        self.hearing.mine(text, t0, t1, voice)

    def save(self) -> None:
        """New lines into the store."""
        with self._lock:
            new = self.lines[self._stored:]
            if new and self.id and self.cfg["store"] == "keep":
                self.p.store.add_lines(self.id, new)
            self._stored += len(new)
        self._saved_at = self.p.clock()

    def save_card(self, card: dict) -> None:
        if self.id and self.cfg["store"] == "keep":
            self.p.store.save_card(self.id, card)

    def call_speaker(self, sid: int, name: str) -> list[dict] | None:
        """The user says who this is ("" takes the name away, and nothing else names them again)."""
        return self.named(sid, name, bool(name), "user", "") if sid in self.speakers else None

    def named(self, sid: int, name: str, sure: bool, source: str, quote: str) -> list[dict]:
        """A name for a speaker, with its proof: it holds for the whole meeting."""
        with self._lock:
            self.speakers[sid].update(name=name, sure=sure, source=source, quote=quote)
            for ln in self.lines:
                if ln["speaker_id"] == sid:
                    ln["speaker"] = name
        return self.speakers_changed(sid)

    def speakers_changed(self, *ids: int) -> list[dict]:
        if self.id and self.cfg["store"] == "keep":
            for s in (self.speakers[i] for i in ids):
                self.p.store.save_speaker(self.id, s["id"], s["name"], s["sure"], s["source"], s["quote"])
        self.p.publish("meeting.speakers", {"meeting_id": self.id, "speakers": self.who()})
        return self.who()

    def who(self) -> list[dict]:
        """Everybody told apart so far, as the window shows them."""
        with self._lock:
            return [{**s, "lines": sum(ln["speaker_id"] == s["id"] for ln in self.lines)} for s in self.speakers.values()]

    def quiet(self) -> bool:
        """Is the meeting over because nobody talks? Sets ends_at a while before it answers yes."""
        now = self.p.clock()
        if self.hearing.partial or self.hearing.open_since() is not None:
            self.heard_at = now
        self.ends_at = self.heard_at + self.quiet_s + QUIET_LEFT_S if now - self.heard_at >= self.quiet_s else None
        return self.ends_at is not None and now >= self.ends_at

    def keep_going(self) -> None:
        self.heard_at, self.ends_at, self.quiet_s = self.p.clock(), None, self.quiet_s * 2

    def mark(self, text: str, t: float | None = None) -> dict:
        """The user's own note, kept as it was typed."""
        t = round(self.now() if t is None else t, 1)
        mark = {"id": self.p.store.add_mark(self.id, t, text) if self.id else len(self.marks) + 1, "t": t, "text": text}
        self.marks.append(mark)
        return mark

    # ---- what the model knows
    def facts(self) -> str:
        this = [f"Title: {self.title}"] * bool(self.title) + [f"People: {', '.join(self.people)}"] * bool(self.people) + \
            [f"App: {self.app}"] + [f"What the person says about it: {self.about}"] * bool(self.about) + \
            [f"From the invitation: {self.agenda}"] * bool(self.agenda) + \
            ["Left open last time:\n" + "\n".join(f"- {t}" for t in self.before)] * bool(self.before)
        me = [f"Name: {self.user}"] * bool(self.user) + [self.cfg["about_me"]] * bool(self.cfg["about_me"]) + [self.p.memory()]
        return "THE PERSON YOU HELP\n" + "\n".join(x for x in me if x) + "\n\n" + redact.fence("THIS CALL", "\n".join(this), 8000) + \
            (f"\n\n{self.found}" if self.found else "")

    def from_calendar(self) -> None:
        """Title, people and agenda of the event this call is, and what the last one of its series left open."""
        ev = event_now(self.p.events(), self.started, self.p.titles(self.app))
        if ev is None:
            return self.goes_on()
        self.event = ev
        if self.briefs and (brief := self.p.store.brief(event_key(ev))):
            self.take(brief)
        if self.title:                                          # the user was faster
            return
        key = str(ev.get("series") or "")
        last = self.p.store.previous(key, self.started)
        self.agenda = str(ev.get("about") or "").strip()[:2000]
        self.before = open_items(self.p.store.notes(last["id"]), self.p.store.actions(last["id"])) if last else []
        self.know(title=str(ev.get("title") or ""), title_by="calendar", event_id=str(ev.get("id") or ""), series_key=key,
                  people=[p for p in ev.get("attendees") or [] if p != self.user])

    def take(self, brief: dict) -> None:
        """What was gathered for the meeting goes into every answer of the call."""
        if self.id:
            self.p.store.save_brief(brief["key"], meeting_id=self.id)
        if brief["state"] != "failed":
            self.found = for_call(brief)
            self.context.facts = self.facts()

    def goes_on(self) -> None:
        """A call without an event: the last meeting it surely goes on from, when there is one."""
        rows = [r for r in self.p.store.page(before=self.started, limit=200) if r["id"] != self.id]
        last = goes_on_from(rows, self.p.titles(self.app), self.people)
        found = redact.fence(f"THE LAST MEETING LIKE THIS ONE: {last['title']}, {datetime.fromtimestamp(last['started']):%Y-%m-%d}",
                             result(self.p.store, last), 6000) if last else ""
        if found != self.found:
            self.found = found
            self.context.facts = self.facts()

    def know(self, **changes) -> None:
        """New facts about the meeting: title, title_by, about, people."""
        for k in ("title", "about", "people"):
            if k in changes:
                setattr(self, k, changes[k])
        if self.id:
            self.p.store.update(self.id, **changes)
        self.context.facts = self.facts()

    def met(self, names: list[str]) -> None:
        """People the window shows; one who was invited may be written a little differently there."""
        known = {w for p in self.people for w in _words(p)}
        if new := [n for n in names if not known & _words(n)]:
            self.know(people=[*self.people, *new])
            if self.event is None:
                self.goes_on()


    # ---- running
    def open(self) -> None:
        self.hearing.start()
        self.spawn(self._prepare)

    def _prepare(self) -> None:
        try:
            self.from_calendar()
        except Exception as e:
            self.p.log(f"  (meeting: no calendar: {type(e).__name__})")
        if self.helping:
            self.warm()
        if self.event and not self.found and self.briefs and self.cfg["brief"]:     # Nova started late, or the event is new
            self.take(self.briefs.get(self.event))
            if self.helping:
                self.warm()

    def tick(self) -> None:
        now = self.p.clock()
        self.hearing.tick()
        if self.problem_code == "behind" or self.hearing.behind:
            self._problem("Catching up with what was said." if self.hearing.behind else "", "behind" if self.hearing.behind else "")
        if now - self._saved_at >= SAVE_S:
            self.save()
        self.moments.tick()
        self.answers.tick()
        if self.may_help and now - self._asked_at >= WARM_S and self.lines and self.now() - self.lines[-1]["t1"] < WARM_FOR_S:
            self.spawn(self.warm)

    def look_mute(self) -> None:
        if self.cfg["my_words"] == "when_unmuted":
            self.mute.look(self.p.clock())

    def look_window(self) -> None:
        """Who speaks, and what is shown. It may wait for the model, so it has its own thread."""
        if self.cfg["names"]:
            self.naming.look(self.p.clock())
        if self.cfg["read_shared_screen"]:
            self.screens.look(self.p.clock())

    def pause(self) -> None:
        self.hearing.stop()

    def resume(self) -> None:
        """Listening again, after a pause or when the call came back."""
        self.left, self.ends_at, self.heard_at = None, None, self.p.clock()
        if self.problem_code in ("silence", "audio"):
            self._problem("", "")
        self.hearing = self._hear()
        self.hearing.start()

    def close(self) -> None:
        """No more sound. What is still waiting is read first."""
        self.hearing.stop()
        end = time.monotonic() + 10
        while self.hearing.open_since() is not None and time.monotonic() < end:
            time.sleep(0.05)
        self.hearing.tick()
        self.naming.from_talk()
        self.save()
        if self.id:
            self.p.store.update(self.id, cost_usd=round(self.model.usd, 4))


class Meetings(MeetingsAsks):
    """One per Nova: follows the calls, answers the window (handle) and the voice (tool)."""

    def __init__(self, parts: Parts, wiki: Wiki | None = None):
        self.p = parts
        self.pages = Pages(parts, wiki) if wiki else None
        self.notes = Notes(parts, self.pages)
        self.briefs = Briefs(parts, Look(parts, wiki))
        self.m: Meeting | None = None
        self.app, self.state = "", "off"                # app: the call there is now, followed or not
        self.unread = ""                                # what the last look at the next days could not read, for the model
        self.sure = True                                # is it a call at all? not sure: the offer asks
        self.ask = Ask(parts, lambda: self.m)
        self._offered_at, self._retired_at, self._shown = 0.0, 0.0, None
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ---- threads
    def start(self) -> "Meetings":
        for m in self.p.store.unfinished():             # Nova stopped in the middle of it
            lines = self.p.store.lines(m["id"])
            self.p.store.update(m["id"], ended=m["ended"] or m["started"] + (lines[-1]["t1"] if lines else 0))
            self._write(m["id"])
        self.notes.resume()
        for work, every in ((self.tick, TICK_S), (self.briefs.tick, BRIEF_S), (lambda: self._look("look_mute"), 1.0),
                            (lambda: self._look("look_window"), 1.0)):
            threading.Thread(target=self._loop, args=(work, every), name="meetings", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self.m is not None:
            self.m.save()

    def _loop(self, work, every: float) -> None:
        while not self._stop.wait(every if self.m is not None or self.state != "off" else 1.0):
            try:
                work()
            except Exception as e:
                self.p.log(f"  (meeting: {type(e).__name__}: {e})")

    def _look(self, what: str) -> None:
        if self.m is not None and self.state == "live":
            getattr(self.m, what)()

    def tick(self) -> None:
        now = self.p.clock()
        with self._lock:
            m = self.m
            if m is not None:
                if self.state in ("live", "ending"):
                    m.tick()
                if self.state == "live" and m.quiet():
                    m.ends_at, m.problem, m.problem_code = None, "Nobody was talking, so the meeting ended.", "silence"
                    self._finish()
                if self.state == "ending" and now - m.left >= NOTES_S:
                    self._finish()
                elif self.state == "done" and not self.app and now - (m.left or now) >= RETURN_S:
                    self.m, self.state = None, "off"
        if now - self._retired_at >= RETIRE_S:
            self._retired_at = now
            self.p.store.retire(meetings_settings.config(self.p.settings)["keep_transcript_days"])
            if self.pages:
                self.pages.retire()
        self.notes.tick()
        self.changed()

    # ---- the call
    def call_started(self, app: str, sure: bool = True) -> None:
        with self._lock:
            m, self.app, self.sure = self.m, app, sure
            if m is not None and m.left is not None and m.app == app and self.p.clock() - m.left < RETURN_S:
                m.resume()
                return self._set("live", ended=None)
            if self.state == "ending":
                self._finish()
            self.m, self.state = None, "off"
            mode = meetings_settings.config(self.p.settings)["assist"]
            if sure and mode in ("always", "notes_only"):
                self._begin(mode == "always")
            elif mode != "off":
                self._offered_at = self.p.clock()
                self._set("offered")

    def call_ended(self) -> None:
        with self._lock:
            self.app = ""
            if self.state in ("live", "paused"):
                self.m.left = self.p.clock()
                self.m.hearing.stop()
                self._set("ending", ended=self.m.left)
            elif self.state == "offered":
                self._set("off")

    def _set(self, state: str, **fields) -> None:
        self.state = state
        if self.m is not None and self.m.id:
            self.p.store.update(self.m.id, state=state, **fields)
        self.changed()

    def _is_call(self, yes: bool) -> None:
        """The user's answer to "Is this a call?"."""
        if not self.sure:
            self.sure = True
            threading.Thread(target=self.p.answer_call, args=(self.app, yes), name="meeting-work", daemon=True).start()

    def _begin(self, helping: bool) -> None:
        self._is_call(True)
        self.m = Meeting(self.p, self.app, helping, self.briefs)
        self.m.open()
        self.briefs.put_away()
        self._set("live")
        self.p.log(f"  (meeting help on: {self.app})")

    def _finish(self) -> None:
        """The meeting is over: what is left is saved, then the notes are written."""
        m = self.m
        self._set("writing", ended=m.left or self.p.clock())
        m.left = m.left or self.p.clock()

        def work():
            m.close()
            had, m.noted = m.noted, (len(m.lines), len(m.marks))
            if m.id and had == m.noted and m.lines:             # came back and nothing was said: the notes stay
                self.p.store.update(m.id, state="done")
            elif m.id:
                self._write(m.id, None if m.cfg["store"] == "keep" else m.lines)
            with self._lock:
                if self.m is m and self.state == "writing":
                    self.state = "done"
            self.changed()
        m.spawn(work)

    def _write(self, mid: int, lines: list[dict] | None = None) -> None:
        """The meeting is done; its notes follow. lines: a transcript that is not stored."""
        self.p.store.update(mid, state="done")
        self.notes.write(mid, lines)


    def snapshot(self) -> dict:
        m, offered, cfg = self.m, self.state == "offered", meetings_settings.config(self.p.settings)
        helping = m.helping if m else True
        them = bool(m and self.state == "live" and m.hearing.talking)
        return {"id": m.id if m else None, "state": self.state, "app": m.app if m else self.app, "title": m.title if m else "",
                "mode": "help" if helping else "notes_only", "started": m.started if m else None,
                "channels": {"them": them, "me": bool(m and self.state == "live" and self.p.hears_user())},
                "muted": m.mute.state if m else None, "problem": m.problem if m else "",
                "problem_code": m.problem_code if m else "", "sure": self.sure, "note": offer_note(self.sure, cfg["read_shared_screen"]) if offered else "",
                "offer_left": max(0, round(self._offered_at + OFFER_S - self.p.clock())) if offered else 0,
                "consent_text": CONSENT, "reading_screen": bool(m and self.state == "live" and m.screens.seen), "ends_at": m.ends_at if m else None}

    def changed(self) -> None:
        """Tells the window when something it shows is different."""
        now = self.snapshot()
        if now != self._shown:
            self._shown = now
            self.p.publish("meeting.state", now)

    def live(self) -> dict:
        m = self.m
        return {"ok": True, **self.snapshot(), "meeting": self.p.store.get(m.id) if m and m.id else None,
                "partial": {"them": m.hearing.partial if m else "", "me": ""}, "speakers": m.who() if m else [],
                "cards": list(m.answers.cards.values()) if m else [], "brief": view(self.briefs.card)}


    def listens_to_user(self) -> bool:
        """The user asked Nova to follow this meeting with their own words in it: it needs the microphone too."""
        m = self.m
        return m is not None and self.state == "live" and m.cfg["my_words"] != "never"

    def said(self, text: str, when: tuple | None, voice: str | None = None) -> None:
        """Words from Nova's microphone while a call runs."""
        if self.m is not None and self.state == "live":
            t0, t1 = when or (self.p.clock(), self.p.clock())
            self.m.said(text, t0, t1, voice)

    def recent(self, minutes: float) -> str:
        m = self.m
        if m is None:
            return ""
        return render([ln for ln in m.lines if ln["t1"] >= m.now() - minutes * 60])


