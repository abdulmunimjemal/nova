"""LoopMixin: Nova's main loop (run): wake, listen, answer, sleep; live mode; closing an idle conversation.
Also its timings (STALE_S, SESSION_GAP_S).

run takes one event at a time. What is not the user's words is handled in _not_speech; an utterance goes through the
steps of _heard_something, in that order: its words, who it is for, orders to Nova itself, then the request."""

import os
import queue
import random
import faulthandler
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from novakit.brain import compact
from novakit.speech.gate import Say, SayKind
from novakit.core.types import Origin, Turn
from novakit.integrations import mcp_server  # other agents use Nova's screen (off unless mcp.enabled)
from novakit.hands import kblayout
from novakit.brain import chat as chat_mod  # everyday conversation: light context, speakable search answers
from novakit.brain.decide import stop_word  # the one fixed phrase: stop
from novakit.brain.decide import heard_gate  # is this for us? the decision on every utterance (speech.decide)
from novakit.brain.decide import intent as intent_mod  # the local intent of short speech (decider.intent)
try:
    from novakit.voice import live as live_mod             # live speech-to-speech mode (off unless live.provider is set)
except Exception:
    live_mod = None
from novakit.app.ahead import ASLEEP_ALREADY, STILL_TALKING
from novakit.app.stageclock import StageClock
from novakit.brain import think as think_mod
from novakit.voice.listen import listen_mode
from novakit.core.log import log
from novakit.brain.prompts import said_block
from novakit.voice.listen import own_voice
from novakit.voice.listen.wake import called_in, names_it, wake_match, wake_maybe
from novakit.core import user as user_profile
from novakit.hands import notices as notices_mod
from novakit.safety import redact
from novakit.brain import providers
from novakit.core import autorelease, memguard, memwatch, paths, telemetry


LIVE_DUE = "something is due"           # why a live session is ended for the main loop
STALE_S = 15 * 60                       # a gap this long starts a fresh conversation, awake or not


SESSION_GAP_S = 180                    # asleep this long: next wake starts a fresh conversation


@dataclass
class Heard:
    """One utterance, or one typed line, on its way through the loop. Each step fills in what it finds."""
    audio: Any
    during_speech: bool                     # said while Nova was talking
    spec: dict | None                       # the listener's early transcript and its marks
    t_heard: float = 0.0
    ctx: dict = field(default_factory=dict)     # what _read_screen_early reads: the window list and the front app's view
    looking: tuple = ()                     # _read_screen_early's two threads
    text: str = ""                          # all the words
    said: str = ""                          # the same without the wake word and Nova's own voice
    query: str = ""                         # what is left of them to do
    gate_cfg: dict = field(default_factory=dict)
    voice_hint: str | None = None           # voice ID: whose voice it sounds like
    active: bool = False                    # listening to everything
    awake: bool = False
    named: bool = False                     # with the wake word; rest: what came after it
    rest: str | None = None
    near: bool = False                      # something like the wake word
    after_name: bool = False                # just after its name was said on its own ("Nova." ... "open my mail")
    tail: bool = False                      # the end of the sentence that sent Nova to sleep
    asked_line: str = ""                    # Nova's question, when these words may answer it
    order: Any = None                       # an order to Nova itself (novakit/brain/decide/orders.py)
    gated: bool = False                     # surely for Nova: no need to ask the decision model (again)
    yes: bool = False
    wrong: str = ""                         # the words say that the last step was not it
    chatting: bool = False
    was_fresh: bool = False                 # the front app's view was still to be given when these words came
    told_once: bool = False                 # the request carries something that is said only once (a stop, a drawing event)
    clock: Any = field(default_factory=StageClock)   # its StageClock (novakit/app/stageclock.py)

    def __post_init__(self):
        spec = self.spec or {}
        self.ahead = bool(spec.get("ahead"))    # its sentence goes on (novakit/app/ahead.py)
        self.typed = bool(spec.get("typed"))
        self.ptt = bool(spec.get("ptt"))        # push to talk or a Return/Esc answer: addressed to Nova


def _text(words: str) -> dict:
    return {"type": "text", "text": words}


PASSED_S = 600.0                # how long talk that was left alone still says what the next words are: a room, or a first half


class LoopMixin:
    """Nova: the main loop and sleep."""
    name_only_at = 0.0                      # when its name was last said on its own, with nothing after it


    def run_live(self) -> str:
        """Live mode (live.provider set): one realtime speech-to-speech session takes the microphone until it
        ends; the normal listener pauses meanwhile so the two never split the audio. After a failure it is tried
        again in a minute; after a sleep request or a closed connection, at the next wake."""
        self.listener.suspend()
        self.brain.drop_approval("live mode")
        done = threading.Event()

        def watch():                  # the main loop says what is due: the session makes way and comes back after
            while not done.wait(0.5):
                session = getattr(self, "live_session", None)
                if session is not None and self._due():
                    session.stop(LIVE_DUE)
                    return
        threading.Thread(target=watch, daemon=True, name="live-due").start()
        try:
            reason = str(live_mod.run(self, log=log) or "ended")
        except Exception as e:
            reason = f"error: {type(e).__name__}"
        finally:
            done.set()
            self.listener.resume()
            self.outbox.rest()
        if reason.startswith(("could not", "error")):
            self._live_retry_at = time.time() + 60
        elif reason != LIVE_DUE:
            self._live_armed = False
        return reason

    def _end_live(self, why: str):
        """A running live session ends, and none starts until Nova is called again."""
        self._live_armed = False
        session = getattr(self, "live_session", None)
        if session is not None:
            session.stop(why)

    def _due(self) -> bool:
        """Something waits for the main loop: a reminder, a timer, a scheduled request, a typed line."""
        return not self.events.empty() or bool(self._later and self.free_for_work())

    def idle_close(self):
        """Close the conversation once Nova has been asleep and quiet for SESSION_GAP_S, so its reflection
        (a model call of several seconds) runs now, in the background, and is done long before the next
        conversation's first request needs the system prompt. The history stays: when the user speaks again,
        the wake logic still decides between a fresh conversation and carrying on."""
        b = self.brain
        if not b.session_id or self.awake_until or self.busy:
            return False
        if getattr(self.audio, "speaking", False) or getattr(self.listener, "in_speech", False):
            return False
        if time.time() - self.last_active <= SESSION_GAP_S:
            return False
        b.end_session()
        return True

    def listening_active(self) -> bool:
        """Listening to everything (listening.mode active): no wake word and no decision; every utterance is for Nova."""
        lm = getattr(self, "listen_mode", None)
        try:
            return bool(lm is not None and lm.active)
        except Exception:
            return False

    def active_idle_check(self) -> bool:
        """Active listening with nothing heard for listening.active_idle_min minutes: back to passive, and asleep.
        True when it switched."""
        lm = getattr(self, "listen_mode", None)
        if lm is None or self.busy or getattr(self.audio, "speaking", False) or getattr(self.listener, "in_speech", False):
            return False
        try:
            heard = max(float(getattr(self, "last_speech_at", 0.0) or 0.0), float(self.last_active or 0.0))
            if not lm.idle_expired(heard):
                return False
            if lm.set(listen_mode.PASSIVE, lm.idle_note(), source="listening"):
                self.go_to_sleep()
                log("  (asleep)")
                return True
        except Exception:
            pass
        return False

    def go_to_sleep(self, why: str = "the conversation ended"):
        lm = getattr(self, "listen_mode", None)
        if lm is not None:                # ending the conversation ends listening to everything too
            try:
                if lm.active:
                    lm.set(listen_mode.PASSIVE, why, source="listening")
            except Exception:
                pass
        if self.brain.sleep_requested:    # told to: until called, or for the time they said, and silent for that time
            minutes = float(getattr(self.brain, "sleep_minutes", 0) or 0)
            if minutes > 0:
                self.quiet_for(minutes)
            self._end_waits("sleep")        # also when the model's tool sent it to sleep
            self.asleep_until = self.quiet_until if minutes > 0 else float("inf")
            self.reminders_wake = bool(getattr(self.brain, "sleep_reminders", False))
        if self.brain.sleep_requested or self.paused:
            self._mode_before_call = None       # told to: the end of a call brings nothing back
            self._end_live("asked to sleep")
        self.awake_until = 0
        self.listener.show_level = False
        self.overlay.state("sleeping")
        self.brain.sleep_requested, self.brain.sleep_minutes, self.brain.sleep_reminders = False, 0.0, False

    def _watch_loop(self, every: float = 10.0, stall: float = 90.0, sleep=time.sleep, dump=None):
        """The main loop takes every request. If it has not come round for `stall` seconds and Nova is not in
        the middle of a task, write where it is stuck to the log once, so a frozen Nova can be fixed."""
        dump = dump or (lambda: faulthandler.dump_traceback(all_threads=True))
        reported = 0.0
        while True:
            sleep(every)
            beat = getattr(self, "_beat", None)
            if beat is None:
                continue
            late = time.monotonic() - beat
            if late > stall and not getattr(self, "busy", False) and beat != reported:
                reported = beat
                log(f"(the main loop has not come round for {late:.0f}s; where it is:)")
                try:
                    dump()
                except Exception:
                    pass

    def _busy_for_restart(self) -> bool:
        """A call, a followed meeting, someone talking, Nova talking or a task running: a restart for memory waits for a
        free moment."""
        return bool(getattr(self, "call_app", "") or self.audio.speaking or self.meeting_on() or self.owner_occupied())

    def _restart_for_memory(self):
        """Close the audio helper in order (Apple's call processing undone), then exit: Nova.app starts Nova again."""
        try:
            self.audio.close()
        except Exception:
            pass
        telemetry.flush()
        os._exit(memguard.RESTART_CODE)

    def run(self):
        self.listener.start()
        if self.proactive:
            self.proactive.start(self.clockwork)
        # a warm-up is a model call: each check runs on its own short thread
        self.clockwork.every("keep warm", 5, self.brain.keep_warm, slow=True, first=0)
        self.memguard = memguard.MemGuard(               # memory can never run away (core/memguard.py)
            lambda: self._settings().get().get("memory_limit_gb", 8), self._busy_for_restart,
            self._restart_for_memory, paths.LOG_DIR).start()
        if hasattr(self.brain, "handoff_tick"):        # a brain with screen work: watch a task waiting for the user
            self.clockwork.every("handoff watch", 2.0, self.brain.handoff_tick, slow=True)
        log('\nAsleep. Say "Hey Nova" to wake me. Ctrl+C to quit.\n')
        self._beat = time.monotonic()
        threading.Thread(target=self._watch_loop, daemon=True, name="loop-watch").start()
        while True:
            with autorelease.pool(), memwatch.watch("a main loop pass"):   # macOS objects freed; a jump named
                self._cycle()

    def _cycle(self):
        """One pass of the main loop: the checks between events, then the next event if one comes."""
        self._beat = time.monotonic()
        self._sleep_if_told()
        self.between_events()
        if self._later and self.free_for_work():
            self._free_to_speak()
            self.on_schedule(*self._later.pop(0))     # its time came during a call or a dictation
        self._live_when_due()
        self._checks_between()
        try:
            ev = self.events.get(timeout=0.5)
        except queue.Empty:
            self._nothing_heard()
            return
        self._free_to_speak()
        if self._not_speech(ev):
            return
        if ev[0] == "typed":            # the menu bar command box: the same path as speech, already text
            done = threading.Event()
            done.set()
            ev = ("speech", None, False, {"done": done, "text": ev[1], "ptt": True, "typed": True})
        self._heard_something(ev)

    def _free_to_speak(self):
        """A stop is over once the work it stopped has ended. Left set, these keep everything said next silent while it
        is still recorded as said (novakit/voice/speak/player.py)."""
        if not self.busy:
            self.interrupt.clear()
            self.hush.clear()

    def _sleep_if_told(self):
        """"Go to sleep" in a turn that no words of theirs end (scheduled, handoff, guide, live): now, not after their next
        request. What was said along with it goes too."""
        if self.brain.sleep_requested and not self.busy:
            self.injected = []
            self.go_to_sleep()
            log("  (asleep)")

    # ---- between two events ---------------------------------------------------------------------------------
    def _live_when_due(self):
        """Live mode, when it is on and armed: returns when its session is over."""
        if not (live_mod and self._live_armed and time.time() >= self._live_retry_at and not self.busy):
            return
        if self.paused or self.told_asleep() or getattr(self, "call_app", "") or self._due():
            return
        try:
            on = live_mod.enabled(self.brain.settings.get())
        except Exception:
            on = False
        if on:
            reason = self.run_live()
            log(f"(live mode ended: {reason})")

    def _checks_between(self):
        """Every two seconds, whatever else goes on: a steady stream of events cannot starve these."""
        if time.monotonic() - self._kb_checked <= 2.0:
            return
        self._kb_checked = time.monotonic()     # a changed input source is picked up here (main thread)
        try:
            kblayout.refresh()
        except Exception:
            pass
        self.idle_close()

    def _nothing_heard(self):
        """Half a second with no event: asleep once the follow-up window (stay_awake_min) is over, so after a quiet while,
        or after talk that was not for Nova, only its name wakes it. Being at the Mac no longer holds it awake (that kept
        an evening of room talk going to the model, 20 Dec 2026)."""
        if self.active_idle_check():
            return
        if not (self.awake_until and time.time() > self.awake_until and not self.audio.speaking
                and not self.listener.in_speech and not self.busy):
            return
        if self.listening_active():    # listening to everything: stays awake until idle
            self.awake_until = time.time() + 30
            return
        log("  (asleep)")
        self.go_to_sleep()

    def _not_speech(self, ev: tuple) -> bool:
        """An event that is not the user's words (a notice, a timer, a task from outside): done here, True."""
        kind = ev[0]
        if kind == "mcp_task":
            mcp_server.handle_event(self, ev)
        elif kind == "offer":                    # a line Nova says on its own: a notice, a timer, a guide's next step
            self.outbox.offer(ev[1])
        elif kind == "first_talk":               # setup is done: Nova speaks first (novakit/app/first_run.py)
            self.start_first_talk()
        elif kind == "schedule":                 # what the user scheduled (novakit/assistant/schedule.py)
            self.on_schedule(*ev[1])
        elif kind == "catch_up":                 # what came due while the Mac slept or Nova was off, once
            self.on_catch_up(ev[1])
        elif kind == "guide_done":               # its end starts a turn, unless they stopped it or Nova keeps quiet
            res = ev[1] or {}
            telemetry.emit("nova_turn", path="guide",
                           outcome={"done": "shown", "stopped": "stopped"}.get(res.get("status"), "failed"))
            if res.get("status") not in ("done", "stopped") and res.get("at", time.time()) > self.halted_at \
                    and not self.outbox.quiet_for(Say("", SayKind.GUIDE)):
                self.brain.turn = Turn(Origin.GUIDE)     # nobody asked for this turn: it may only read
                self.own_turn([{"type": "text", "text": f"[guide ended: {res.get('status')}] {res.get('reason', '')}"}])
        elif kind == "handoff_done":             # the user did the secret or approval step: the same task goes on (handoff.py)
            if (ev[2] if len(ev) > 2 else time.time()) > self.waits_ended_at and not self.told_asleep():
                self.brain.turn = Turn(Origin.SCHEDULED)     # the request is the user's own words, said before the pause
                self.own_turn([{"type": "text", "text": ev[1]}])
        elif kind == "voice_test":
            self._voice_test(ev[1])
        else:
            return False
        return True

    # ---- one utterance --------------------------------------------------------------------------------------
    def _heard_something(self, ev: tuple):
        """The user's words, spoken or typed, from the microphone to the answer. Each step below fills in h; one that
        returns False has finished with the utterance."""
        _, audio, during_speech, spec = ev
        h = Heard(audio, during_speech, spec)
        if h.ahead:
            self._ahead_running = "running"
        elif self._ahead_running == "queued" and self.begun(spec):
            self.events.put(ev)                       # its first part is still behind it in the queue
            return
        self.brain.turn = Turn(Origin.TYPED if h.typed else Origin.PTT if h.ptt else Origin.VOICE)
        if self.paused and not h.typed:
            return
        h.t_heard = time.perf_counter()
        h.clock = self.stage_clock = StageClock(h.t_heard, (spec or {}).get("end_ms"))
        if not self._get_words(h) or not self._may_answer(h) or not self._take_order(h) or not self._for_nova(h):
            return
        self._fresh_if_stale(h)
        if not self._find_request(h):
            return
        self._note_request(h)
        content = self._content_for(h)
        with h.clock.wait("ready brain"):
            self._ready_brain()
        if self._done_without_model(h, content):
            return
        try:
            r = self.converse(content, None if h.ahead else h.t_heard)
        finally:
            self.brain.model_override = None
        self._after_turn(h, r)

    def _read_screen_early(self, ctx: dict) -> tuple[threading.Thread, threading.Thread]:
        """Reads the window list and the front app's controls while we transcribe."""
        grab = threading.Thread(target=lambda: ctx.update(blocks=self.context_block(False)))
        grab.start()
        pre = self._pre
        if pre and time.time() - pre["t"] < 40 and pre["thread"]:
            ctx["_pre"] = pre              # started when the user began talking
            return grab, pre["thread"]
        vgrab = threading.Thread(target=lambda: ctx.update(view=self._front_view()), daemon=True)
        vgrab.start()
        return grab, vgrab

    def _get_words(self, h: Heard) -> bool:
        """h.text: the words. False: there are none, or they belong to the call."""
        # In a call: what is said is the call, never a request, and never sent to the decision model, unless it
        # comes with Nova's name, the talk key or the command box.
        in_call = bool(getattr(self, "call_app", "")) and not (h.ptt or h.typed)
        if not in_call:
            h.looking = self._read_screen_early(h.ctx)
        text, spec = None, h.spec
        with h.clock.wait("transcript"):
            got = spec is not None and spec["done"].wait(0.6)
        if got and spec["text"] is not None:
            text = spec["text"]           # transcribed during the pause: no wait here
        if text is None:
            try:
                with h.clock.wait("transcribe"):
                    text = self._transcribe(h.audio)
            except Exception as e:
                self._speech_failed(e, awake=h.ptt or time.time() < self.awake_until)
                return False
            self.problem("speech", None)
        h.text = text if h.typed else self.brain.hearing.apply(text)
        if len(h.text) < 2:
            return False
        if in_call:
            if wake_match(h.text) is None:
                self.call_words(h.text, h.audio, spec)
                return False
            h.looking = self._read_screen_early(h.ctx)
        return True

    # Is this for us? (speech.decide, speech.voice_id): voice ID as a hint and the wake word in _may_answer, an order
    # to Nova itself in _take_order, then the decision in _for_nova.
    def _may_answer(self, h: Heard) -> bool:
        """Who spoke, and did they say its name. False: another voice, or Nova was told to sleep or to be quiet."""
        h.gate_cfg = heard_gate.config(self._settings())
        with h.clock.wait("voice id"):
            drop, h.voice_hint = (False, None) if h.ptt else self.whose_voice(h.audio, h.during_speech)
        if drop:                            # speech.voice_id "gate": another voice is dropped (the old rule)
            return False
        h.active = self.listening_active()          # listening to everything: every utterance is for Nova
        h.awake = h.active or time.time() < self.awake_until or h.during_speech or self.started_awake or h.ptt
        self._heard = {"voice": h.voice_hint, "awake": h.awake}      # context for the quick checks
        self.started_awake = False
        # Asleep, its name counts anywhere in the words. Not while another app listens: then it may be dictated text.
        h.rest = wake_match(h.text) if h.awake or h.typed or self.other_listener() else called_in(h.text)
        h.named = h.rest is not None
        if h.named:
            self._live_armed = True           # live mode (if on) takes over again after this utterance
        maybe = None if (h.named or h.awake) else wake_maybe(h.text)
        h.near = maybe is not None
        if h.near and not maybe.strip():
            h.rest, h.named, h.near = "", True, False        # just "Hey no." on its own: that was the wake word
        elif h.near:
            h.text = maybe                           # near miss: answered only if it is for Nova
        # The end of a sentence whose first part sent Nova to sleep ("... for ten minutes") still counts.
        h.tail = bool(self.told_asleep() and (self.begun(h.spec) or {}).get("ran"))
        if h.named or h.ptt or h.typed:
            self.called()
        elif self.told_asleep() and not h.tail:            # asleep, only its name wakes it, never a near miss
            log(f"  (told to sleep: not answered, {len(h.text.split())} words)")
            return False
        elif self.is_quiet() and not h.tail:
            log(f"  (told to be quiet: not answered, {len(h.text.split())} words)")
            return False
        return True

    def _take_order(self, h: Heard) -> bool:
        """An order to Nova itself (novakit/brain/decide/orders.py), in any words: stop, wait, be quiet, go to sleep, yes.
        Stop and sleep are done here. False: that was all they said."""
        h.asked_line = self._asked_line()
        h.said = (h.rest if h.named else h.text).strip()
        halted = bool(h.spec) and h.spec.get("utt") is not None and h.spec["utt"] == self._halted
        over = h.during_speech or halted or self.audio.speaking
        if over:                                    # Nova's own sentences in the same transcript are no orders
            h.said = own_voice.without_own(h.said, list(self.recent_said)[-8:]) or h.said
        if stop_word.only(h.said) and not over:      # a lone stop while quiet: never a request, and whatever waits ends
            self.halt(h.said, "stop")
            self.stop_note, self.unfinished = None, ""        # nothing was cut: the next request is not told it was
            if self.companion:
                self.companion.hide()
            return False
        with h.clock.wait("order"):
            h.order = order = None if h.ahead else (stop_word.order(h.said, over) or self.order(h.said, during=over))
        halt = order.halt if order and over else "sleep" if order and h.awake and order.surely("sleep") else None
        if halt:
            self.halt(h.said, halt)
            self.unfinished = ""
            if not order.goes_on:               # else the turn below keeps them
                self.brain.archive("user", h.said)
            self.last_active = time.time()
            if self.companion:
                self.companion.hide()
            if halt == "sleep":
                self.go_to_sleep("you ended the conversation")
                log("  (asleep)")
                return False
            self.listener.show_level = True
            self.overlay.state("listening")
            self.awake_until = time.time() + self.follow_up_s()
            if not order.goes_on:
                return False
            self._free_to_speak()                   # the rest of their words is answered aloud
        h.gated = bool(halt or h.tail or (order and order.surely("quiet")))     # for Nova, whoever else is talking
        return True

    def _for_nova(self, h: Heard) -> bool:
        """Every utterance without the wake word, push to talk or the command box goes to the fast decision model; only
        what is for Nova goes on to the brain. Activation itself (wake word, follow-up window) is unchanged here."""
        gate_next = not h.gated and heard_gate.needs_check(
            h.gate_cfg, awake=h.awake, named=h.named and h.voice_hint != "other", near=h.near, ptt=h.ptt, typed=h.typed,
            during_speech=h.during_speech, active=h.active, asked=bool(h.asked_line), stranger=h.voice_hint == "other")
        # The local intent (decider.intent), asked of every utterance without the wake word: sure room talk
        # is dropped before the cloud check (about 690 ms and a call saved); anything else, late or unsure goes
        # on as before. Answers to Nova's question pass through; their intent is only recorded.
        ask, icfg = (None, {}) if (h.named or h.ptt or h.typed or h.active or h.gated) else self._intent_ask(
            h.text, "heard", awake=h.awake, asked=h.asked_line)
        flags = dict(named=h.named, ptt=h.ptt, typed=h.typed, near=h.near, asked=bool(h.asked_line), gate_next=gate_next)
        stranger, accepted = h.voice_hint == "other", False
        if ask is not None and intent_mod.heard_may_drop(icfg, **flags):
            with h.clock.wait("intent"):
                res = ask.wait(intent_mod.WAIT_S)   # waited only when a sure "other" would drop it
            action = intent_mod.heard_action(res, icfg, stranger=stranger, **flags)
            if action == "drop":
                log(f"  (not for me: local check p={float(res.get('p') or 0):.2f} in "
                    f"{float(res.get('ms') or 0):.0f} ms, {len(h.text.split())} words)")
                ask.done("dropped: not for me", alone=True)
                return False
            if action == "accept":                      # sure enough: the cloud check is not needed for this one
                log(f"  (for me: local check p={float(res.get('p') or 0):.2f} in "
                    f"{float(res.get('ms') or 0):.0f} ms, {len(h.text.split())} words)")
                gate_next, h.gated, accepted = False, True, True
        if gate_next:
            with h.clock.wait("for me check"):
                verdict = heard_gate.check(self, h.text, h.awake, h.voice_hint, h.near, log, user_profile.name())
            if not verdict.for_us:
                if ask is not None:
                    ask.done("cloud check: not for me")
                return False
            h.gated = True
        if not h.awake and not h.named and not h.near and not h.gated:
            log(f"  (ignored speech, no wake word, {len(h.text.split())} words)")
            if ask is not None:
                ask.done("ignored: no wake word")
            return False
        if ask is not None:
            ask.done("local check: for me" if accepted else "cloud check: for me" if h.gated else "to the brain")
        return True

    def _fresh_if_stale(self, h: Heard):
        """A fresh conversation after a long gap; the last one is reflected on."""
        quiet_s = time.time() - self.last_active
        # History this old would make Nova pick up things the user moved on from, awake or not.
        if (self.brain.history and quiet_s > STALE_S) or (quiet_s > SESSION_GAP_S and (not h.awake or h.near)):
            self.brain.begin_session()
            self.fresh_session = True

    def _find_request(self, h: Heard) -> bool:
        """h.query: what is left to do. False: nothing, because it was done already, was the yes to a waiting step, or was
        only Nova's name."""
        query = h.said
        if h.ahead and self._ahead:
            self._ahead["ran"] = True                 # past the gates: Nova takes it on
        if query and not h.ahead:
            query = self.rest_of(h.spec, query)
            if not query:
                log(f"you: {h.text}   (done while you were talking)")
                self.last_active = time.time()
                if not h.tail:
                    self.awake_until = time.time() + self.follow_up_s()
                return False
        # For Nova: fillers at once, no re-check, and never marked "without your name".
        # Its name on its own ("Nova."), then the request: that request was called for by name too.
        h.after_name = time.time() - self.name_only_at < self.follow_up_s() and not h.named
        self.name_only_at = 0.0
        self.no_name = not (h.named or h.after_name or h.ptt or h.typed or h.gated or h.active or names_it(h.said))
        self.wake_named = h.named and not h.near and not h.typed       # "Hey Nova, ...": the filler plays with no wait
        self.keep_voice(h.audio)
        key = (h.spec or {}).get("answer")           # Return or Esc
        h.yes = key if key is not None else bool(h.order and h.order.yes and h.asked_line)
        yes_inst = self.instant_yes(h.yes) if query else None
        if yes_inst and self.run_instant(yes_inst, query, approved=True):
            return False
        if self.unfinished and h.during_speech:
            query = f"{self.unfinished} {query}".strip()
        self.unfinished = ""
        self.listener.show_level = not h.tail
        if not query:                 # just "Hey Nova"
            log(f"you: {h.text}")
            self.name_only_at = time.time()
            self.overlay.state("waking")
            wake_clips = [c for c in (self.ack, getattr(self, "here", None)) if c is not None]
            if wake_clips:                     # made ahead of time: plays at once, before any model call
                self.audio.play(random.choice(wake_clips))
            self.overlay.state("listening")
            self.awake_until = time.time() + self.follow_up_s()
            return False
        h.query = query
        return True

    def _note_request(self, h: Heard):
        log(f"you: {h.query}   (heard in {(time.perf_counter() - h.t_heard) * 1000:.0f} ms)")
        # Beside everything below; usually answered before the turn ended. The short filler word is picked from them.
        self._judging = (self.ask_step(h.query), self.ask_road(h.query))
        h.clock.mark("checked")
        self.brain.note_user_turn(h.query, h.yes)  # counts the turn and keeps the words (yes check, task words)
        if getattr(self, "wiring", None):
            self.wiring.transcript(h.query)       # what was heard, in the companion's bubble
        self.brain.archive("user", h.query)

    def _content_for(self, h: Heard) -> list[dict]:
        """What the model reads with the request: the screen, what the user was doing, and the words. Each block is
        noted on the turn's clock under its name: these are the part of the request the prompt cache has not seen."""
        grab, vgrab = h.looking
        ctx, clock = h.ctx, h.clock
        with clock.wait("context read"):
            grab.join()
        content = ctx.get("blocks") or self.context_block(False)
        with clock.wait("was it wrong"):
            h.wrong = self.was_wrong(h.query)   # the last step was not it: the bigger model gets this, with the whole screen
        with clock.wait("light chat"):
            h.chatting = not h.wrong and self.light_chat(h.query)
        if h.chatting:
            # Plain conversation: no window list, no screen view, so the reply starts sooner (chat.*).
            content = chat_mod.light_context(content)
        for b in content:
            clock.block("context", b)
        tail: list[tuple[str, dict]] = []           # (name, block) after the context, in order

        def put(name, text):
            tail.append((name, _text(text)))
        if not h.chatting:
            with clock.wait("view read"):
                vgrab.join(1.0)
            if ctx.get("_pre"):
                ctx["view"] = ctx["_pre"].get("view")
            if ctx.get("view"):
                self.brain.last_view = ctx["view"]
                put("view", "The front app right now (ids work with act):\n" + ctx["view"])
            h.was_fresh, self.fresh_session = self.fresh_session, False     # the next real request still gets the front app's view
            put("activity", "What " + user_profile.name() + " had in front of them lately (app: window "
                "or page):\n" + self.activity.recent(20, 6))
        if heard := self.notification_context():
            put("notifications", heard)
        note = getattr(self, "stop_note", None)
        self.stop_note = None
        if note == "wait":
            put("stop note", f"[{user_profile.fill("{User}")} paused you mid-task. Keep that task; if they now "
                "say go on, resume exactly where you stopped.]")
        elif note:
            put("stop note", f"[{user_profile.fill("{User}")} stopped you. Drop what you were doing unless "
                "they ask for it again. If these words ask for nothing else, reply [silent].]")
        drawn = self.wiring.feedback_blocks() if getattr(self, "wiring", None) else []   # drawings cleared, dismissed or moved
        tail.extend(("drawings", d) for d in drawn)
        h.told_once = bool(note or drawn)
        with clock.wait("recall"):
            found = self.recall_ahead(h.query)
        if found:
            put("recall", found)
        with clock.wait("screen ahead"):
            tail.extend(("screen ahead", b) for b in self.screen_ahead(h.query, h.chatting))
        if before := self.passed_words():
            put("passed words", before)
        if h.ahead:
            put("still talking", STILL_TALKING)
        elif self.whole_of([h.query]):              # Nova is done with the first words: what these belong to
            put("whole sentence", self.whole_of([h.query]))
        if h.tail:
            put("asleep already", ASLEEP_ALREADY)
        # The words come last; what is said about them goes right before them.
        put("said", said_block(h.query, self.no_name and note != "wait", typed=h.typed,
                               called=h.named or h.after_name or h.ptt and h.audio is not None,
                               stranger=h.voice_hint == "other"))
        for name, b in tail:
            clock.block(name, b)
        return list(content) + [b for _, b in tail]

    def _ready_brain(self):
        """The turn is the user's: the screen in use is the one to act on, and old history is cut down."""
        self.brain.target_attention()
        self.brain.compact_now_if_ready()
        try:
            compact.prune_stale(self.brain.history)
        except Exception:
            pass

    def _done_without_model(self, h: Heard, content: list[dict]) -> bool:
        """The quick ways: a routine it learned, one step the model on this Mac knows, the quick router. True: the request
        is done. Else the bigger model gets it, with what was tried added to content."""
        routine = None
        self._picked = None
        try:
            if not h.wrong and not providers.is_scripted((self.brain.settings.get().get("provider") or {}).get("name")):
                with h.clock.wait("routines"):
                    routine = self.brain.recipes.match(h.query)  # the Demo model never replays (never acts)
        except Exception:
            routine = None
        with h.clock.wait("one step"):
            own = None if routine else self.own_step(h.query)
        if h.wrong:
            own = None
            content.insert(-1, _text(h.wrong))
            h.clock.block("was wrong", h.wrong)
        if own and own[0] == "learned":                      # said in other words: the model knew it again
            routine = (own[1], {})
        elif own and self.do_step(own, h.query):
            return True
        if routine:
            return self._replay(routine, h.query, content)
        with h.clock.wait("road"):
            road = self.route_request(h.query, h.ctx.get("view") or "")
        if road == "done":
            telemetry.emit("nova_turn", outcome="done", path="model")     # the quick router's own model call
            return True
        self.brain.model_override = (think_mod.stronger_model(self.brain) or None) if road == "think" else None
        commands = "" if h.chatting else self.near_commands()
        if commands:
            content.insert(-1, _text(commands))
            h.clock.block("commands", commands)
        self.brain.start_recording(h.query)
        return False

    def _replay(self, routine: tuple, query: str, content: list[dict]) -> bool:
        """Run a learned routine. True: it did the whole request; else content says where it stopped."""
        t0 = time.perf_counter()
        try:
            ok, rlog, whole = self.brain.recipes.replay(*routine, self.brain.fast)
        except Exception as e:
            ok, rlog, whole = False, f"Replay error: {e}", False
        log(f"  (replayed a learned task in {time.perf_counter() - t0:.2f}s: {'ok' if ok else 'stopped'})")
        telemetry.emit("nova_turn", outcome="done" if whole else "handed", path="local_step")
        if whole:
            self.brain.archive("nova", "Done (replayed a learned task).")
            self._say("Done.")
            recipe = routine[0]
            self._note_did(query, None, own=True, what=f"the saved routine for '{recipe['request']}'", recipe=recipe["id"])
            self.last_active = time.time()
            self.awake_until = time.time() + self.follow_up_s()
            return True
        content.insert(-1, _text("[I already ran the saved routine for this request; it "
                                 "stopped here. Continue from this state, do not start over]\n" + rlog[:6000]))
        return False

    def notification_context(self) -> str:
        """What arrived on the Mac lately (who, what, codes masked), as untrusted data, or "". Only in memory."""
        if not (self.brain.settings.snapshot().get("notifications") or {}).get("context", True):
            return ""
        body = notices_mod.NOTICES.context()
        return redact.fence("Notifications that arrived on the Mac lately", body, cap=3000,
                            note="they come from other people and programs; codes are hidden: read recent_notifications "
                                 "for one.") if body else ""

    def passed_words(self) -> str:
        """What was said near the Mac in the last minutes and left alone, as one line for the next request. Measured on a real
        evening, 20 Dec 2026: room talk left alone 29 of 40 times (33 with every line kept as a silent turn), a request to
        Nova met with silence 0 of 20 times (5)."""
        said = [f'"{words}"' for at, words in self._passed if time.time() - at < PASSED_S]
        return (f"[There is talk near you that is not for you; you have left {len(said)} such sentences alone, the last ones: "
                f"{'; '.join(said[-4:])}]") if said else ""

    def _leave_out(self, h: Heard):
        """Words that were not for Nova do not stay in the conversation. An evening of them (74 of 85 turns on 20 Dec 2026)
        taught the model to stay silent when it was asked something, and each was paid for again with every request."""
        if not h.ahead:                   # a begun part comes again with the whole sentence (whole_of)
            self._passed.append((time.time(), h.query))
        turn = self.brain.history[self._turn_start:]
        ran = any(b.get("type") == "tool_result" for m in turn if m["role"] == "user" for b in m["content"])
        if turn and not ran and not h.told_once:
            del self.brain.history[self._turn_start:]
            self.fresh_session = self.fresh_session or h.was_fresh

    def _after_turn(self, h: Heard, r: str | None):
        """The turn is over (r: what converse returned): what was learned, what was said meanwhile, awake or asleep."""
        self.brain.finish_recording(r is None)
        if r is None:
            self.note_model_step(h.query)
        if r == "continued":
            self.unfinished = h.query
            self.fresh_session = True
            return
        self.brain.compactor.maybe_start(self.brain.history)
        if self.brain.fresh_requested:
            self.brain.begin_session()
            self.fresh_session = True
        if r == "silent":                 # not meant for Nova: no reply, and the window is not extended
            self._leave_out(h)
            self.overlay.state("listening" if self.listening_active() or time.time() < self.awake_until else "sleeping")
            self.ahead_failed()
            self.drop_injected()          # and nothing said along with it
            if h.awake and h.order and h.order.rest:      # nothing to answer, and it sounds like "leave me alone"
                self.brain.sleep_requested = True
                self.go_to_sleep("you asked to be left alone")
                log("  (asleep)")
            return
        telemetry.emit("nova_turn", path="light_chat" if h.chatting else "model",
                       outcome="stopped" if r == "interrupted" else self.turn_outcome or "done")
        self._passed.clear()
        self.last_active = time.time()
        for _ in range(3):                # said while Nova was finishing: handle it now
            if r == "interrupted" or self.brain.sleep_requested:
                break
            leftover = self.take_injected()
            if not leftover:
                break
            r = self.converse([_text(" ".join(leftover))], None)
        self._sleep_if_told()
        if h.tail:
            self.go_to_sleep()
        elif self.paused or self.told_asleep():       # paused or sent to sleep from the menu while it worked
            self.awake_until = 0
            self.overlay.state("sleeping")
        else:
            self.awake_until = time.time() + self.follow_up_s()
            self.overlay.state("listening")
