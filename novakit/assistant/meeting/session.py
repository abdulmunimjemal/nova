"""One meeting (Meeting) and the life of meetings (Meetings): offered, live, paused, ending, writing, done.

Nothing is transcribed, kept or sent before the yes to this call (unless meetings.assist says otherwise). Once on, hearing.py
makes the lines, moments.py decides when help is worth it, answers.py writes it, and the notes are written after the call.
A call that comes back within RETURN_S is the same meeting. Only Meetings changes the state. The parts come from Nova
(Parts), so tests, the bench and the demo give their own clock, models and sound."""
from __future__ import annotations

import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from novakit.assistant.meeting.answers import Answers
from novakit.assistant.meeting.ask import Ask
from novakit.assistant.meeting.brief import Briefs, for_call, view
from novakit.assistant.meeting.calls import event_key, event_now, goes_on_from, times
from novakit.assistant.meeting.context import FULL_TOKENS, Context, clock, render
from novakit.assistant.meeting.hearing import Hearing
from novakit.assistant.meeting.look import Look
from novakit.assistant.meeting.model import Model
from novakit.assistant.meeting.moments import Moments
from novakit.assistant.meeting.mute import Mute
from novakit.assistant.meeting.notes import Notes, open_items
from novakit.assistant.meeting.pages import Pages
from novakit.assistant.meeting.people import People
from novakit.assistant.meeting.record import PART, brief_text, index_line, parts, result
from novakit.assistant.meeting.record import text as record_text
from novakit.assistant.meeting.screens import Screens
from novakit.brain.memory.wiki import Wiki
from novakit.core.meetings import MeetingStore
from novakit.integrations.mailcal import Reading
from novakit.safety import redact
from novakit.settings import meetings as meetings_settings
from novakit.voice.listen.call_audio import CallAudio

SAVE_S = 2.0                     # the most that is lost when Nova stops
RETURN_S = 300.0                 # the same app within this time: the same meeting
NOTES_S = 90.0                   # after the call is gone this long its notes are written
OFFER_S = 30.0                   # the offer in the middle of the screen; after it help can still be started
WARM_S = 240.0                   # the provider forgets the call after five quiet minutes
WARM_FOR_S = 600.0               # no longer warmed when nobody said anything for this long
QUIET_S = 600.0                  # nobody said anything for this long: the window warns that the meeting ends soon
QUIET_LEFT_S = 180.0             # and it ends this much later
PAUSES_S = (10.0, 30.0, 60.0)    # automatic help after a model error
RETIRE_S = 3600.0
TICK_S = 0.2
BRIEF_S = 15.0                   # between two looks at what comes up in the calendar
RECAP = ("WANTED NOW: summarize the part of the call above, so that somebody who reads only this can go on: who said what that "
         "matters, numbers, dates, decisions, open questions, promises and who made them. At most 500 words.")
CONSENT = ("I use an assistant that turns this call into text on my computer, so that I can keep notes. Is that all right "
           "with everyone?")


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


class Meeting:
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
        return Hearing(self.app, self.p.transcribe, self.line, lambda text: self._partial("them", text), self._broken,
                       self.p.hears_user, self.p.audio, self.p.clock, self.p.log)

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

    def publish(self, kind: str, data: dict) -> None:
        self.p.publish(kind, data)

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
        if channel == "them" and self.problem_code in ("audio", "permission"):      # they are heard again
            self._problem("", "")
        self.publish("meeting.line", {"meeting_id": self.id, "line": ln})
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

    def _partial(self, channel: str, text: str) -> None:
        self.publish("meeting.partial", {"meeting_id": self.id, "channel": channel, "text": text})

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
        self.publish("meeting.speakers", {"meeting_id": self.id, "speakers": self.who()})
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

    def small_question(self, system: str, content, schema: dict, max_tokens: int = 300) -> dict | None:
        """Something about the call besides help: who is there, what is shown. None when the model did not answer."""
        try:
            return self.model.ask(system, content, schema=schema, max_tokens=max_tokens).data
        except Exception as e:
            self.p.log(f"  (meeting question: {type(e).__name__})")
            return None

    def away_since(self) -> str:
        """For "catch me up": since the user last touched the window, three to twenty minutes."""
        gone = min(max(self.p.clock() - self.touched, 180.0), 1200.0)
        return f"{int(max(0, self.now() - gone)) // 60:02d}:{int(max(0, self.now() - gone)) % 60:02d} in the call"

    # ---- the model's state
    @property
    def over_budget(self) -> bool:
        return 0 < self.cfg["max_cost_usd"] <= self.model.usd

    @property
    def may_help(self) -> bool:
        """May something run that nobody asked for?"""
        return self.helping and self.left is None and not self.over_budget and self.p.clock() >= self._resume_at

    def worked(self, reply) -> None:
        self._asked_at, self._errors, self._resume_at = self.p.clock(), 0, 0.0
        if self.problem_code in ("model", "account"):
            self._problem("", "")
        if reply.prompt_tokens > FULL_TOKENS and len(self.context.blocks) > 3 and not self._shortening:
            self._shortening = True
            self.spawn(self._shorten)

    def _shorten(self) -> None:
        half = len(self.context.blocks) // 2
        try:
            r = self.model.ask(self.context.system(), self.context.older_half() + "\n\n" + RECAP, max_tokens=1500)
            self.context.shorten(r.text, half)
        except Exception as e:
            self.p.log(f"  (meeting summary: {type(e).__name__})")
        finally:
            self._shortening = False

    def failed(self, e: Exception) -> None:
        """A model call failed: automatic help rests. With a bad key or no credit it stays off in this meeting."""
        account = self.p.problem_of(e)
        self._resume_at = float("inf") if account else \
            self.p.clock() + PAUSES_S[min(self._errors, len(PAUSES_S) - 1)]
        self._errors += 1
        self._problem(account or "The model cannot be reached. The transcript goes on.", "account" if account else "model")

    def _broken(self, text: str) -> None:
        self._problem(text, "permission" if "permission" in text else "audio")

    def _problem(self, text: str, code: str) -> None:
        self.problem, self.problem_code = text, code

    def warm(self) -> None:
        """Reads the fixed part and the call into the provider's cache, so the next answer begins at once."""
        self._asked_at = self.p.clock()
        try:
            self.model.ask(self.context.system(), self.context.content("Answer with the one word: ready"), max_tokens=5)
        except Exception as e:
            self.failed(e)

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


class Meetings:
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

    # ---- what the window and the voice ask for
    def command(self, what: str) -> dict:
        with self._lock:
            if what in ("start", "notes_only"):
                if self.state == "paused":
                    self.m.resume()
                    self._set("live")
                elif self.state == "live":
                    self.m.helping = what == "start"
                elif not self.app:
                    return {"ok": False, "error": "There is no call right now."}
                elif self.m is not None and self.m.app == self.app:      # ended by hand, and now wanted again
                    self.m.helping = what == "start"
                    self.m.resume()
                    self._set("live", ended=None)
                else:
                    self._begin(what == "start")
            elif what in ("decline", "not_a_call") and self.state == "offered":
                if what == "not_a_call":
                    self.sure = False
                    self._is_call(False)
                self._set("off")
            elif what == "pause" and self.state == "live":
                self.m.pause()
                self._set("paused")
            elif what == "resume" and self.state == "paused":
                self.m.resume()
                self._set("live")
            elif what == "keep_going" and self.state == "live":
                self.m.keep_going()
            elif what == "end" and self.state in ("live", "paused", "ending"):
                self._finish()
            else:
                return {"ok": False, "error": "That does not fit now."}
            self.changed()
            return {"ok": True, "state": self.state}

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

    # ---- what comes up
    def ahead(self, days: bool = False) -> list[dict]:
        """The meetings that are on or still to come, in order: today's, or with `days` those of the next days, read now."""
        now, out = self.p.clock(), {}
        if days:
            read = self.p.upcoming()
            self.unread = read.note()
        for ev in read.items if days else self.p.events():
            if (when := times(ev)) and when[1] > now:
                out.setdefault(event_key(ev), ev)
        return sorted(out.values(), key=lambda ev: times(ev)[0])

    def coming(self) -> list[dict]:
        """Today's, as the window lists them."""
        return [{"key": event_key(ev), "title": ev.get("title") or "", "starts": times(ev)[0], "ends": times(ev)[1],
                 "people": ev.get("attendees") or [], "link": ev.get("link") or "", "brief": view(self.p.store.brief(event_key(ev)))}
                for ev in self.ahead()]

    def brief(self, key: str = "") -> dict | None:
        """The brief of this event, or of the next one; None when there is none. It waits until it is made, and shows it."""
        events = self.ahead()
        if not any(not key or event_key(ev) == key for ev in events):
            events = self.ahead(days=True)
        ev = next((ev for ev in events if not key or event_key(ev) == key), None)
        if ev is None:
            return None
        brief = self.briefs.get(ev)
        self.briefs.show(brief)
        return self.p.store.brief(brief["key"])

    def _brief_wanted(self, key: str) -> None:
        """From the window, which waits for the card."""
        try:
            self.brief(key)
        except Exception as e:
            self.p.log(f"  (meeting: no calendar: {redact.error_text(e)[:120]})")

    def help(self, kind: str, origin: str = "press", text: str = "", card_id: int | None = None, screen: bool = False,
             length: str = "", think: bool = False, confirm_cost: bool = False) -> dict:
        m = self.m
        if m is None or self.state not in ("live", "paused", "ending"):
            return {"ok": False, "error": "No meeting is being followed."}
        parent = m.answers.cards.get(card_id)
        if kind == "follow" and parent is None:
            return {"ok": False, "error": "There is no such card."}
        again = parent if parent and parent["error_code"] == "cost" and confirm_cost else None
        card = m.answers.start(again["kind"] if again else kind, origin, text or (again["question"] if again else ""),
                               parent=None if again or not parent else parent["id"], card_id=again["id"] if again else None,
                               screen=screen, length=length, think=think, confirm=confirm_cost)
        m.touched = self.p.clock()
        return {"ok": True, "card_id": card["id"], "run": card["run"]}

    def handle(self, c: dict) -> dict:
        """One {"cmd": "meeting"} from the window (ui/meetings_api.py)."""
        m, do = self.m, c.get("do")
        if do == "live":
            return self.live()
        if do == "command":
            return self.command(c["what"])
        if do == "help":
            return self.help(c["kind"], "typed" if c.get("text") else "press",
                             **{k: c[k] for k in ("text", "card_id", "screen", "length", "think", "confirm_cost") if k in c})
        if do == "coming":
            return {"ok": True, "meetings": self.coming()}
        if do == "brief":
            threading.Thread(target=self._brief_wanted, args=(c.get("key") or "",), name="meeting-brief", daemon=True).start()
            return {"ok": True}
        if do == "brief_away":
            self.briefs.put_away()
            return {"ok": True}
        if do == "forget":
            return self._forget(c.get("meeting_id"))
        if do == "ask":
            answer_id = uuid.uuid4().hex[:12]
            threading.Thread(target=self.ask.stream, args=(answer_id, c["text"], c.get("meeting_id")), name="meeting-ask",
                             daemon=True).start()
            return {"ok": True, "answer_id": answer_id}
        if do == "rewrite":
            return self._rewrite(c["meeting_id"], c.get("instruction") or "")
        if do == "edited":                                  # the user changed notes or a name in a finished meeting
            if self.pages:
                threading.Thread(target=self.pages.write, args=(c["meeting_id"], None, bool(c.get("others"))), name="meeting-pages",
                                 daemon=True).start()
            return {"ok": True}
        if m is None or c.get("meeting_id", m.id) != m.id:
            return {"ok": False, "error": "That meeting is not running."}
        if do == "lines":
            return {"ok": True, "lines": [ln for ln in m.lines if ln["id"] > c.get("after", 0)][: c.get("limit", 300)]}
        if do == "mark":
            return {"ok": True, "mark": m.mark(c["text"], c.get("t"))}
        if do == "card" and c["card_id"] in m.answers.cards:
            m.touched = self.p.clock()
            card = m.answers.act(c["card_id"], c["action"])
            return {"ok": True, "card": card, "card_id": card["id"], "run": card["run"]}
        if do == "speaker" and c["speaker_id"] in m.speakers:
            return {"ok": True, "speakers": m.call_speaker(c["speaker_id"], c["name"])}
        if do == "change":
            m.know(**c["changes"])
            self.changed()
            return {"ok": True}
        return {"ok": False, "error": "There is no such thing in this meeting."}

    def _rewrite(self, mid: int, instruction: str) -> dict:
        m = self.p.store.get(mid)
        if m is None or m["state"] != "done":
            return {"ok": False, "error": "That meeting has no notes to rewrite yet."}
        if not self.p.store.lines(mid, limit=1) and self.p.store.notes(mid) is None:
            return {"ok": False, "error": "The transcript of that meeting is gone."}
        self.notes.write(mid, instruction=instruction or "Write them again from the transcript.")
        return {"ok": True}

    def _forget(self, mid: int | None) -> dict:
        """The user deletes this meeting, or all: a running one stops and writes nothing more."""
        with self._lock:
            if self.m is not None and mid in (None, self.m.id):
                self.m.hearing.stop()
                self.m.id, self.m = 0, None
                self._set("off")
        return {"ok": True}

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


_BEFORE = (
    "BEFORE. brief: what the next meeting is about, where it was left, what is open; it also shows on a card. For another one "
    "than the next, coming lists the meetings of the next days with their event, then brief with that event. ")
_AHEAD = ("brief", "coming")                             # they need a calendar
TOOL = {
    "name": "meeting",
    "description": (
        "The user's meetings: before, during and after. " + _BEFORE +
        "DURING a call, silent help on the screen. start: help in this call, also a yes to the offer; notes_only, pause, resume, "
        "end; decline: no help in this call; not_a_call: the user says this app is not in a call. help: a card, with kind say "
        "(words they can say now), catch_up (what they missed), recap, questions (worth asking), explain or ask, and text for what "
        "it is about. transcript: what was said in the last minutes, for you. note: keep text as the user's own note. "
        "AFTER. find: which meeting they mean, text is how they refer to it, empty for the newest; when more than one fits, ask "
        "which, never guess. read: the whole record of one meeting, by its number: notes, decisions, actions, people, brief, "
        "help, linked pages and the transcript, in parts. With it you can do anything they want about a meeting: a summary, "
        "minutes, an analysis, a comparison, a follow-up draft, a document. Read every part before you write about the whole. "
        "Only what stands in the record; write what they want yourself with your other tools, or hand it over with ask_agent, with "
        "what you read and the file paths. ask: a quick answer to a question about any past meetings, text is the question. "
        "Keep to the same meeting in follow-up questions. Settings meetings.* say how help starts and how much it does."),
    "input_schema": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["brief", "coming", "start", "notes_only", "decline", "not_a_call", "pause", "resume", "end",
                                              "help", "transcript", "note", "find", "read", "ask"]},
        "kind": {"type": "string", "enum": ["say", "catch_up", "recap", "questions", "explain", "ask"]},
        "text": {"type": "string"},
        "event": {"type": "string", "description": "for brief: from coming, empty for the next meeting"},
        "meeting": {"type": "integer", "description": "for read: the number from find"},
        "part": {"type": "integer", "description": "for read: 1 when left out"},
        "minutes": {"type": "number", "description": "for transcript: how far back, 5 when left out"}},
        "required": ["action"]},
}


def tool(calendar: bool) -> dict:
    """The tool as it is offered: without a connected calendar there is nothing to come for it to list."""
    if calendar:
        return TOOL
    schema = TOOL["input_schema"]
    props = {k: v for k, v in schema["properties"].items() if k != "event"}
    props["action"] = {**props["action"], "enum": [a for a in props["action"]["enum"] if a not in _AHEAD]}
    return {**TOOL, "description": TOOL["description"].replace(_BEFORE, ""), "input_schema": {**schema, "properties": props}}


def run_tool(meetings: Meetings | None, inp: dict) -> str:
    """The voice's way in; the answer is for the model."""
    if meetings is None:
        return "Help in calls is not available."
    action, text = inp.get("action"), str(inp.get("text") or "").strip()
    if action in _AHEAD:
        return _coming(meetings, action, str(inp.get("event") or "").strip())
    if action == "help":
        r = meetings.help(inp.get("kind") or ("ask" if text else "say"), "voice", text)
        return "The card is on the screen." if r["ok"] else r["error"]
    if action == "find":
        return _find(meetings, text)
    if action == "read":
        return _read(meetings, int(inp.get("meeting") or 0), int(inp.get("part") or 1))
    if action == "ask":
        got = meetings.ask.answer(text)
        proof = "; ".join(f"{s['title']} {clock(s['t'])}" for s in got["sources"])
        return redact.fence("FROM THE MEETINGS", got["text"] + (f"\nFrom: {proof}" if proof else ""), 6000)
    if action in ("transcript", "note"):
        if meetings.m is None:
            return "No meeting is being followed, so there is nothing to read or add to."
        if action == "note":
            meetings.m.mark(text)
            return "Noted."
        return redact.fence("CALL", meetings.recent(max(1.0, min(120.0, float(inp.get("minutes") or 5)))), 30000)
    r = meetings.command(str(action))
    return f"Done: the meeting is {r['state']}." if r["ok"] else r["error"]


def _coming(meetings: Meetings, action: str, event: str) -> str:
    meetings.unread = ""
    try:
        if action == "coming":
            rows = [f"event {event_key(ev)} | {datetime.fromtimestamp(times(ev)[0]):%A %Y-%m-%d %H:%M} | {ev.get('title')} | "
                    f"{', '.join(ev.get('attendees') or [])}" for ev in meetings.ahead(days=True)]
            none = meetings.unread or "There is no meeting in the next days."
            return redact.fence("MEETINGS TO COME", "\n".join(rows), 12_000) + ("\n" + meetings.unread).rstrip() if rows else none
        brief = meetings.brief(event)
    except Exception as e:
        return f"The calendar could not be read: {redact.error_text(e, 200)}"
    if brief is None:
        return meetings.unread or ("There is no such meeting in the next days." if event else "There is no meeting in the next days.")
    ev = brief["event"]
    head = f"{ev.get('title')}, {datetime.fromtimestamp(brief['starts']):%A %Y-%m-%d %H:%M}, with " \
           f"{', '.join(ev.get('attendees') or []) or 'nobody named'}"
    return "It is on the screen, with a source at each point. Tell the points that matter, in a few sentences.\n" + \
        redact.fence("BRIEF", f"{head}\n{brief_text(brief)}", 8000)


def _find(meetings: Meetings, words: str) -> str:
    rows, clear = meetings.ask.which(words)
    if not rows:
        return "No meeting fits that. Say so, or ask what else they remember of it."
    there = redact.fence("MEETINGS", "\n".join(map(index_line, rows)), 12_000)
    if words and not clear:
        return (f"{len(rows)} meetings fit, and nothing the user said tells which.\n{there}\nYour reply now is one short question: which of "
                "them do they mean? Name what tells them apart, like the day. Do not read one, do not answer for one, do not take the newest.")
    say = "The newest first." if not words else "It is this one." if len(rows) == 1 else "The first one is meant; the others are near it."
    return f"{say} Read one with read and its number.\n{there}"


def _read(meetings: Meetings, mid: int, part: int) -> str:
    """One part of a record. The first line says how many there are."""
    wiki = meetings.pages.wiki if meetings.pages else None
    if not (whole := record_text(meetings.p.store, mid, wiki)):
        return f"There is no meeting {mid}. Use find."
    some = parts(whole)
    if not 0 < part <= len(some):
        return f"The record of meeting {mid} has {len(some)} part{'s' if len(some) > 1 else ''}."
    more = f" Read part {part + 1} too before you write about the whole of it." if part < len(some) else ""
    page = meetings.p.store.get(mid)["page"]
    files = [str(p) for p in (Path(page), wiki.path(f"raw/{mid}.md")) if p.exists()] if page and wiki else []
    return f"MEETING {mid}, part {part} of {len(some)}.{more}" + (f" Files, for another agent: {', '.join(files)}" if files else "") + \
        "\n" + redact.fence("RECORD OF THE MEETING", some[part - 1], PART + 100)
