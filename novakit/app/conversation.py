"""ConversationMixin: one conversation turn. converse and its model rounds, barge-in and the side worker that
hears the user while Nova talks, the context block and light chat."""

import contextlib
import json
import random
import threading
import time
from functools import cached_property
from datetime import datetime
from pathlib import Path
from novakit.safety import redact
from novakit.agent import policy
from novakit.speech.outbox import Outbox
from novakit.core.types import Presence
from novakit.assistant import todo as todo_mod   # "tomorrow" after midnight, read the same way
from novakit.hands import screen_run
from novakit.hands import stepclock
from novakit.brain import chat as chat_mod  # everyday conversation: light context, speakable search answers
from novakit.core.log import log
from novakit.hands.displays import describe_layout, screen_layout
from novakit.voice.listen import own_voice
from novakit.voice.listen.wake import wake_match
from novakit.app.ahead import NOT_SAID, AheadMixin, held_gate
from novakit.app.stageclock import StageClock, stage_line  # noqa: F401  (stage_line: the turn's line, read by tests)
from novakit.brain import parallel
from novakit.brain.decide import heard_gate
from novakit.brain.decide import direct, intent as intent_mod, orders, stop_word
from novakit.core import user as user_profile
from novakit.core import autorelease, memwatch, telemetry


FILLER_AFTER_S = 0.5      # a reply with no sound by then, counted from the end of their words, gets the short word

ONCE_PER_REPLY = {"ask_agent", "agent_action", "think_hard"}     # long jobs: one per reply, whatever the wording


def duplicate_call(name: str, inp: dict, seen: set) -> str:
    """"" for a call to run, or the result for a repeat of a call already made in this reply."""
    try:
        key = (name, json.dumps(inp, sort_keys=True, default=str))
    except (TypeError, ValueError):
        key = (name, repr(inp))
    if key in seen or (name in ONCE_PER_REPLY and (name, None) in seen):
        return f"Not run: {name} was already called in this reply. Its first call is the one that counts."
    seen.add(key)
    if name in ONCE_PER_REPLY:
        seen.add((name, None))
    return ""


# Tools that work on the screen: after a round with one, later rounds of the exchange are quiet until the end.
SCREEN_TOOLS = {"act", "see", "look", "browser", "open_app", "open_url", "spotlight", "click", "type_text"}

def _nothing():
    return contextlib.nullcontext()


_NEXT = object()    # a round ends and the next one begins
_FALL = object()    # the reply is kept: go on to read what the model asked for


class _Turn:
    """What a turn's rounds share: when the user stopped, where the turn starts in the history, and the tally."""
    __slots__ = ("t_heard", "start_len", "tools_ran", "declined")

    def __init__(self, t_heard, start_len):
        self.t_heard, self.start_len = t_heard, start_len
        self.tools_ran, self.declined = False, 0


def filler_purpose(step: dict | None, road: str | None) -> str | None:
    """Which short word fits the request: "doing", "thinking" or None (none). Only from what the model on this Mac already
    judged for this turn: step is direct.pick's answer, road is quick, normal or hard. A judgment that is not in means none:
    a moment of silence is better than a wrong word."""
    if not step or step.get("to_me", 1.0) < 0.5:
        return None
    if step["talk"] >= direct.TALK_P and step.get("show", 0.0) < direct.SHOW_P:     # only an answer: at once, unless hard
        return "thinking" if road == "hard" else None
    if step.get("do"):
        return "doing"                  # one step, already known: nothing to think over
    return {"quick": "doing", "normal": "thinking", "hard": "thinking"}.get(road)


class ConversationMixin(AheadMixin):
    """Nova: one conversation turn."""
    turn_outcome = ""                    # how it ended when not "done", for the anonymous report

    def _barge_in(self):
        """The user started talking while Nova talks or works. Duplex: Nova stops talking at once but keeps
        working; what the user says is added to the running task (or stops it, if it is "stop")."""
        if self.audio.speaking:
            self.hush.set()
            self.audio.flush()
            log("  [stopped talking: you are speaking]")
        if self.paused or getattr(self, "busy", False):    # noise while working keeps the working face, and Stop with it
            self.outbox.rest(getattr(self, "ui_state", ""))
        else:
            self.overlay.state("listening")

    def _intent_ask(self, text: str, where: str, **state):
        """(question, decider settings): the local intent question on a short utterance, queued at once (never
        waits). (None, settings) when decider.intent is off, there is no decider, or anything fails. The same words
        in the same state, asked already by triage() and not used yet, get that question back."""
        d = getattr(self, "decider", None)
        if d is None:
            return None, {}
        try:
            cfg = d.config()
            if cfg.get("intent") == "off":
                return None, cfg
            ctx = intent_mod.context(**state)
            key = (" ".join(text.lower().split()), ctx, where)
            early, self._intent_early = getattr(self, "_intent_early", None), None
            if early is not None and early[0] == key:
                return early[1], cfg
            return d.ask(text, ctx, where), cfg
        except Exception:
            return None, {}

    def triage(self, text: str, awake: bool) -> None:
        """The local questions about the likely words, queued at once while the pause runs, in the order the turn
        needs them: is it an order (stop, yes); then, for idle talk that the turn would hold for it, is it meant for
        Nova; then the one step that would do it all and how hard it is. The model on this Mac answers one question at
        a time, and the turn waits for the intent before anything else, so the intent goes ahead of the step and the
        road instead of behind them. Each is asked once for the same words and state, and the turn takes the same
        questions back. Never waits."""
        self.ask_order(text, during=False)
        try:
            asked = self._asked_line()
            d = getattr(self, "decider", None)
            cfg = d.config() if d is not None else {}
            flags = dict(named=bool(wake_match(text) is not None), ptt=False, typed=False, near=False, asked=bool(asked))
            gate_next = heard_gate.needs_check(heard_gate.config(self._settings()), awake=awake,
                                               active=self.listening_active(), **flags)
            if awake and intent_mod.heard_may_drop(cfg, gate_next=gate_next, **flags) and intent_mod.worth_asking(text):
                ask, _ = self._intent_ask(text, "heard", awake=True, asked=asked)
                self._intent_early = ((" ".join(text.lower().split()), intent_mod.context(awake=True, asked=asked),
                                       "heard"), ask)
        except Exception:
            pass
        self.ask_step(text)
        self.ask_road(text)

    def _asked_line(self) -> str:
        """Nova's last line when it was a question asked just now, else ""."""
        last = (list(getattr(self, "recent_said", None) or []) or [""])[-1]
        return last if heard_gate.just_asked(last, getattr(self, "_said_at", 0.0)) else ""

    _order: tuple | None = None         # ((the words, Nova's state), the question asked about them)
    _halted = -1                        # the listener's number of the utterance that stopped Nova before it ended
    quiet_until = 0.0                   # told to be silent until then (time.time(); inf: until told)
    asleep_until = 0.0                  # told to sleep until then (time.time(); inf: until called)
    halted_at = 0.0                     # the last stop, wait, quiet or sleep (time.time())
    paused = False                      # listening paused from the menu bar
    stop_at = 0.0                       # the last stop (time.time())
    waits_ended_at = 0.0                # the last stop or asked-for sleep: a resume queued before it is dropped
    reminders_wake = False              # told to sleep, but their reminders and timers may still speak; it sleeps on after

    def ask_order(self, text: str, during: bool = False):
        """Ask the model on this Mac whether these words are for Nova itself: stop, be quiet, yes (novakit/brain/decide/orders.py).
        Returns at once; the same words in the same state are asked once. during: said while Nova talked or worked."""
        state = dict(speaking=bool(self.audio.speaking) or (during and not self.busy), working=bool(self.busy), asked=self._asked_line())
        key = (" ".join(text.lower().split()).strip(" .,!?"), *state.values())
        if self._order is None or self._order[0] != key:
            self._order = (key, self.decider.ask_choice(orders.situation(text, **state), orders.QUESTIONS))
        return self._order[1]

    def order(self, text: str, during: bool = False) -> orders.Order | None:
        """The answer to ask_order. None: no words, or the model on this Mac is not there or did not answer in time."""
        if not text.strip():
            return None
        try:
            ask = self.ask_order(text, during)
            got = orders.read(ask.wait(orders.WAIT_S)) if ask is not None else None
        except Exception as e:                       # it never stands in the way of the request
            log(f"  (no quick check of the words: {type(e).__name__})")
            got = None
        return got

    def _question_waiting(self) -> bool:
        """Nova asked something and the next words answer it: a step waiting for a yes that was said since, or a draft of
        this request with a question just asked."""
        brain = getattr(self, "brain", None)
        ap = getattr(brain, "approvals", None)
        p = ap.pending if ap is not None else None
        if p and not ap.expired() and getattr(self, "_said_at", 0.0) >= p["at"]:
            return True
        drafts = getattr(brain, "pending_drafts", None)
        return bool(drafts and brain.user_turns in drafts.values() and self._asked_line())

    def is_quiet(self) -> bool:
        """Told to be silent: only its name, the talk key and the command box reach Nova."""
        return time.time() < self.quiet_until

    def told_asleep(self) -> bool:
        """Sent to sleep and not called since: only its name, the talk key and the command box reach Nova, also right after
        something it said on its own."""
        return time.time() < self.asleep_until and not self.listening_active()

    def presence(self) -> Presence:
        """This moment, for the speak gate (novakit/speech/gate.py): what Nova was told, and who else is listening."""
        return Presence(asleep=self.told_asleep(), quiet=self.is_quiet(), quiet_is_sleep=self.quiet_until == self.asleep_until,
                        reminders_wake=self.reminders_wake, in_call=bool(self.quiet_for_call()),
                        other_listener=bool(self.other_listener()), quiet_hours=bool(self.quiet_hours_now()))

    @cached_property
    def outbox(self) -> Outbox:
        """The one way a line Nova says on its own is spoken or shown (novakit/speech/outbox.py)."""
        return Outbox(self)

    def after_own_words(self) -> None:
        """After Nova spoke on its own: their answer is listened for, unless they told it to sleep; then it sleeps on."""
        self.last_active = time.time()
        if self.paused or self.told_asleep():
            self.listener.show_level = False
            self.overlay.state("sleeping")
            return
        self.awake_until = time.time() + self.follow_up_s()
        self.listener.show_level = True
        self.overlay.state("listening")

    def called(self) -> None:
        """Its name, the talk key or the command box: the sleep it was told to take is over, and its silence with it."""
        if self.quiet_until == self.asleep_until < float("inf"):
            self.quiet_until = 0.0
        self.asleep_until = 0.0
        self.reminders_wake = False
        self.overlay.show()                 # called: back, even if hidden for an hour

    def halt(self, text: str, what: str):
        """Stop, wait, be quiet or go to sleep, at once: the voice and the running task end here."""
        log(f"you: {text}   ({what})")
        self.stop_note, self.halted_at = what, time.time()
        self.injected = []                  # added to what is stopped; what comes after the stop is kept
        self.brain.drop_approval(what)     # a yes after a stop approves nothing
        self.interrupt.set()
        self.audio.flush()
        if getattr(self.brain, "guide", None) is not None:
            self.brain.guide.stop()        # a guide walking them through steps ends too: no next line, no nudge
        if what == "stop":
            self.stop_at = self.halted_at       # background jobs end too (integrations/delegate_run.should_stop_for)
        if what in ("stop", "sleep"):
            self._end_waits(what)
        if what == "sleep":
            self.brain.sleep_requested = True
        self.outbox.rest()

    def _end_waits(self, why: str) -> None:
        """A stop, or a sleep they asked for: nothing that waits for them goes on later."""
        self.waits_ended_at = time.time()
        end = getattr(self.brain, "end_waits", None)
        if end is not None:
            end(why)

    def _side_worker(self):
        """Speech heard while Nova works: stop, or add to the task without cancelling it."""
        while True:
            _, audio, _, spec = self.side_q.get()
            try:
                with autorelease.pool():
                    self._side_speech(audio, spec)
            except Exception as e:
                log(f"  (side speech error: {type(e).__name__})")
            finally:
                self.settle(spec)                       # the end of a sentence Nova began ahead of it

    def call_words(self, text: str, audio, spec) -> None:
        """Words said in a call, to nobody but the people in it: a meeting that is followed gets them."""
        meetings, vid = getattr(self, "meetings", None), self.voiceid
        voice = None
        if meetings is not None:
            if vid is not None and vid.enrolled and audio is not None:
                voice = heard_gate.voice_check(vid, audio, False, "hint", log)[1]
            meetings.said(text, (spec or {}).get("said"), voice)
        log(f"  (in a call: not a request, {len(text.split())} words)")

    def _side_speech(self, audio, spec):
        text = None
        if spec is not None and spec["done"].wait(0.6):
            text = spec["text"]
        if text is None:
            try:
                text = self._transcribe(audio)
            except Exception as e:
                self._speech_failed(e, awake=False)       # Nova is working: the mascot shows it
                return
        text = self.brain.hearing.apply(text)
        if len(text) < 2:
            return
        # A stop first, before voice ID, the echo check and the bigger model: 19 Dec, "Stop. Go to sleep." mixed with
        # Nova's own sentences was added to the task five times over. Anyone's stop counts.
        mine = own_voice.without_own(text, list(getattr(self, "recent_said", None) or [])[-8:])
        ptt = bool(spec and spec.get("ptt"))
        rest = wake_match(mine)
        words = rest or mine
        asked = self._question_waiting()            # before a stop or anything else changes it
        key = (spec or {}).get("answer")            # Return or Esc: a yes or a no, never read as anything else
        order = None if key is not None else stop_word.order(words, busy=True) or self.order(words, during=True)
        if order and order.halt:
            if not order.sure and self.side_step(words):      # "go back": sounds like a stop, is a step
                return
            self.halt(text, order.halt)
            if order.goes_on and not self.paused:     # paused: nothing is heard but a stop
                self.add_words(words, ptt=True)
            return
        if self.paused:
            return
        if getattr(self, "call_app", "") and not ptt and rest is None:
            return self.call_words(text, audio, spec)
        drop, voice = (False, None) if ptt else self.whose_voice(audio, True)
        if drop:
            return
        yes = asked and (key if key is not None else bool(order and order.yes) and voice != "other")
        # A yes may repeat words of the question ("yes, go ahead"): only words that are nearly all Nova's own are echo.
        echo = key is None and (own_voice.own_share(text, list(self.recent_said)[-6:]) >= 0.8 if yes else self._is_echo(text))
        if not mine or echo:
            return
        text = mine
        # Speech near the Mac without Nova's name (a call, a video, someone in the room) is not added to the task
        # unless it is for Nova (garbled room speech turned a three-part task into apologies and questions).
        begun = self.begun(spec) is not None           # Nova works on its first part: judged there
        if not ptt and not yes and (voice == "other" or not rest and not begun):
            ask, icfg = self._intent_ask(text, "side", speaking=bool(self.audio.speaking), working=True,
                                         awake=True, asked=self._asked_line())
            res = ask.wait(intent_mod.WAIT_S) if ask is not None and icfg.get("intent") == "live" else None
            if intent_mod.not_for_nova(res, icfg):
                log(f"  (heard while working, not for me: local check p={res['p']:.2f}, {len(text.split())} words)")
                ask.done("dropped: not for me", alone=True)
                return
            for_me = getattr(self.brain, "side_speech_for_me", lambda t: True)(text)
            if ask is not None:
                ask.done("added to the task" if for_me else "cloud check: not for me")
            if not for_me:
                log(f"  (heard while working, not for me: {text[:80]})")
                return
        if not begun and self.side_step(words):
            return
        text = words
        log(f"you (while I work): {text}")
        self.brain.archive("user", text)
        self.last_active = time.time()
        text = self.rest_of(spec, text)
        if not begun and text:
            end_guide = getattr(self.brain, "end_guide", None)     # a new request ends a guide
            if end_guide is not None:
                end_guide()
        if text:
            counted = (lambda: self.brain.note_user_turn(words, yes)) if asked else None   # their answer to the question
            self.add_words(text, counted=counted, ptt=True)

    def side_step(self, text: str) -> bool:
        """One small step asked for while Nova works ("louder"): done beside the task, which is told about it."""
        own = None if self.was_wrong(text) else self.own_step(text)
        if not own or own[0] == "learned" or not self.do_step(own, text, beside=True):
            return False
        with self.inject_lock:
            if self.busy:
                self.injected.append(f'[They said "{text}". That is done already, beside your task. Carry on; nothing to say about it.]')
        return True

    def _is_echo(self, text):
        """Nova hearing its own voice through the speakers."""
        import difflib
        t = text.lower()
        said = list(self.recent_said)[-6:]
        for s in said:
            if difflib.SequenceMatcher(None, t, s.lower()).ratio() > 0.6 or (len(t) > 12 and t in s.lower()):
                return True
        return own_voice.own_share(text, said) >= 0.8

    def take_injected(self):
        """What was added to the running task. Nothing from a stopped one: words said with the stop become a request of
        their own once it has ended (between_events)."""
        with self.inject_lock:
            if self.interrupt.is_set():
                return []
            out, self.injected = self.injected, []
        return out

    # -------------------------------------------------------- one exchange, with tool rounds
    def own_turn(self, content) -> str | None:
        """A turn no words of theirs end (scheduled, a program's task, the end of a guide or a handoff, live): the face
        rests after it, however it ended."""
        try:
            return self.converse(content)
        finally:
            self.outbox.rest()

    def converse(self, user_content, t_heard=None):
        # A stop from before these words is over; one pressed while the request was being prepared is for this
        # request, so it never starts (clearing it here once let the stop shortcut or menu Stop be erased).
        if t_heard and self.interrupt.is_set() and self.halted_at > time.time() - (time.perf_counter() - t_heard):
            log("  (stopped before it began)")
            return None
        self.interrupt.clear()
        self.busy = True
        self.turn_outcome = ""           # "failed" or "refused" when the turn ends so (novakit/core/telemetry.py)
        try:
            return self._converse(user_content, t_heard)
        finally:
            self.busy = False

    def _turn_clock(self, t_heard) -> StageClock:
        """This turn's clock: the loop's, when it timed this turn from the same end of speech, else a fresh one."""
        clock = getattr(self, "stage_clock", None)
        if clock is None or t_heard is None or clock.heard != t_heard:
            clock = StageClock(t_heard)
        return clock

    def _converse(self, user_content, t_heard):
        with self._turn_clock(t_heard).wait("begin run") if t_heard else _nothing():
            self.brain.begin_run(user_content)    # limits, done checks, stuck guard (novakit/hands/screen_run.py)
        self._turn_start = len(self.brain.history)
        r = "interrupted"
        try:
            r = self._converse_rounds(user_content, t_heard)
            return r
        finally:
            self.brain.end_run(interrupted=(r == "interrupted"))

    def _converse_rounds(self, user_content, t_heard):
        self.acked_this_turn = self.unsaid = False
        self.first_audio_at = None
        self.first_words_at = None        # the answer itself (first_audio_at may be a "Sure." filler)
        turn = _Turn(t_heard, len(self.brain.history))
        if self._ahead_running:                  # the sentence went on while this turn was prepared: ask it all at once
            more = self.take_injected()
            if more:
                user_content = [*user_content, {"type": "text", "text": f"[{user_profile.fill("{User}")} went on] {" ".join(more)} {self.whole_of(more)}".rstrip()}]
                self.brain.extend_run(" ".join(more))
        self.brain.history.append({"role": "user", "content": user_content})
        self.overlay.state("thinking")
        for i in range(self.brain.round_cap()):  # tool rounds (a computer task takes as many as it needs)
            with autorelease.pool(), memwatch.watch("a model round"):   # the round's screen reads are freed with it
                out = self._one_round(turn, i == 0)
            if out is not _NEXT:
                return out

    def _one_round(self, turn, first: bool):
        """One request to the model and what follows: _NEXT to go on to the next round, else what the turn returns."""
        if self.interrupt.is_set():
            return "interrupted"
        with self._turn_clock(turn.t_heard).wait("round start") if turn.t_heard else _nothing():
            ended = self.brain.round_start()  # the task time limit and the round limit
        if ended:
            self._gave_up(ended)
            return
        result, spoken, interrupted, th = self._stream_round(turn, first)
        out = self._settle_round(turn, result, spoken, interrupted, th)
        if out is not _FALL:
            return out
        msg = result.get("message")
        if msg.stop_reason != "tool_use":
            return self._after_reply(result, spoken)
        return self._run_tools(turn, msg, result)

    def _gave_up(self, why: str) -> None:
        """The task could not be finished: say why."""
        self.turn_outcome = "failed"
        screen_run.say_end(self, self.brain.failure_text(why))

    _judging: tuple | None = None       # (the one step, the road): this turn's questions to the model on this Mac
    _last_filler = ""                   # the clip said last, so it is not said twice in a row

    def _start_filler(self, t_heard) -> None:
        """A person answers while still thinking. If the model has not spoken within half a second of the user
        finishing, say a short word that fits the request (filler_purpose), so there is no dead air."""
        step, road = self._judging or (None, None)
        self._judging = None

        def filler(by=t_heard + FILLER_AFTER_S):
            left = lambda: max(0.0, by - time.perf_counter())
            if not getattr(self, "wake_named", False):     # called by name: said as soon as it is judged
                time.sleep(left())
            got = step.wait(left()) if step is not None else None
            how = road.wait(left()) if road is not None else None
            purpose = filler_purpose(got, how["road"] if how else None)
            clips = (self.fillers or {}).get(purpose)
            if clips and self.first_audio_at is None and not self.interrupt.is_set() and not self.hush.is_set() \
                    and not self.acked_this_turn:
                self.acked_this_turn = True
                self.first_audio_at = time.perf_counter()
                self._last_filler, clip = random.choice([x for x in clips if x[0] != self._last_filler] or clips)
                self.audio.play(clip)
        threading.Thread(target=filler, daemon=True).start()

    def _stream_round(self, turn, first: bool):
        """Ask the model and speak its words as they come. Returns (result, spoken, interrupted, stream thread)."""
        result: dict = {}
        cancel = threading.Event()
        sentences = self.brain.round_queue(first, self.no_name, (list(self.recent_said) or [""])[-1], cancel, result)
        self.hush.clear()
        if self.holding():                   # work begun before the sentence ended: quiet until it does
            sentences = held_gate(self, sentences, result)
        if turn.t_heard and first and self.fillers and not self.no_name:
            self._start_filler(turn.t_heard)
        th = threading.Thread(target=self.brain._stream, args=(sentences, result, cancel), daemon=True)
        t_build = time.perf_counter()
        th.start()
        watch = self.brain.watch_round(result, cancel)       # an unexpected screen change stops the round
        # A reply that goes on to act does not wait for its own words to be heard: the tools and the next
        # request run while Nova talks (1.5 s lost in each such turn).
        spoken, interrupted = self.speak_stream(
            sentences, cancel,
            wait=lambda: getattr(result.get("message"), "stop_reason", "") != "tool_use")
        watch.set()
        if turn.t_heard and self.first_audio_at:
            self._log_first_sound(turn.t_heard, result, t_build)
            turn.t_heard = None
        return result, spoken, interrupted, th

    def _log_first_sound(self, t_heard, result, t_build) -> None:
        words = getattr(self, "first_words_at", None)
        log(f"  (first sound {self.first_audio_at - t_heard:.2f}s after you stopped talking"
            + (f"; the answer {words - t_heard:.2f}s)" if words else ")"))
        clock = self._turn_clock(t_heard)
        if result.get("request_at"):        # the request itself: tools, system blocks, history
            clock.waits["request build"] = (result["request_at"] - t_build) * 1000
        sent, token = result.get("request_at"), result.get("first_token_at")
        telemetry.emit("nova_first_sound", first_sound_ms=(self.first_audio_at - t_heard) * 1000,
                       model_ms=(token - sent) * 1000 if sent and token else None,
                       voice_ms=(words - token) * 1000 if words and token else None)
        line = clock.line(result, words)
        if line:
            log(line)
            if clock.detail():
                log(clock.detail())

    def _settle_round(self, turn, result, spoken, interrupted, th):
        """What the stream ended in: a cut, a silence, an error or a refusal end or repeat the round (_NEXT, or what the
        turn returns); a reply that went through is kept in the history and _FALL goes on to read it."""
        if interrupted and not spoken and not turn.tools_ran:
            # The user was only pausing: drop this exchange, the next speech continues the question.
            del self.brain.history[turn.start_len:]
            return "continued"
        if interrupted:
            self.brain.archive("nova", f"{spoken} [cut off]" if spoken else "")
            note = f"{spoken} [cut off here by {user_profile.name()}]" if spoken else f"[cut off by {user_profile.name()} before speaking]"
            self.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": note}]})
            return "interrupted"
        if screen_run.needs_cut(result):     # early done, replan, restarted reply, not said to Nova
            cut = screen_run.round_cut(self, result, spoken, th)
            if cut != "continue":
                return cut
            turn.tools_ran = True
            return _NEXT
        msg = result.get("message")
        if result.get("silent") and msg is not None and msg.stop_reason != "tool_use":
            self.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": "[silent]"}]})
            log("  (not for me; stayed quiet)")
            return "silent"
        if msg is None:
            del self.brain.history[turn.start_len:]   # roll back the failed exchange
            self.ahead_failed()
            log(f"  [error] {result.get('error')}")
            self.turn_outcome = "failed"
            telemetry.error("model", result.get("exception"))
            self.overlay.state("error")
            self.model_failed(result.get("problem"), result.get("cause"), asked=self.brain.turn.trusted)
            return
        self._keep_reply(msg, spoken)
        return self._refusal_or_pause(turn, msg)

    def _keep_reply(self, msg, spoken) -> None:
        self.problem("brain", None)
        self.brain.history.append({"role": "assistant", "content": msg.content})
        try:
            u = msg.usage
            self.brain.ctx_tokens = (u.input_tokens + (u.cache_read_input_tokens or 0)
                                     + (u.cache_creation_input_tokens or 0) + u.output_tokens)
        except Exception:
            pass
        self.brain.archive("nova", spoken)
        try:
            for note in chat_mod.search_notes(msg.content, getattr(msg, "web_searches", None)):
                # sources stay in the transcript, never spoken
                self.brain.archive("tool", note[:2000], {"tool": "web_search"})
        except Exception:
            pass

    def _refusal_or_pause(self, turn, msg):
        if msg.stop_reason == "refusal" and turn.tools_ran and turn.declined < 2 and not self.interrupt.is_set():
            # A safety filter stops a harmless step now and then. The same request is asked
            # again as it is, nothing reworded; a second no stands.
            turn.declined += 1
            log(f"  (the model declined this step, {getattr(getattr(msg, 'stop_details', None), 'category', None) or 'no reason given'}"
                "; asking again)")
            self.brain.history.pop()
            return _NEXT
        if msg.stop_reason == "refusal":
            self.turn_outcome = "refused"
            self._say("Sorry, I can't help with that one.")
            return
        if msg.stop_reason == "pause_turn":
            # The provider paused a long server-side turn (web searches): send it back as is to continue.
            return _NEXT
        return _FALL

    def _after_reply(self, result, spoken):
        """The model finished its reply without a tool: done, or one more round when something is left."""
        if self.interrupt.is_set():
            return "interrupted"
        if self.brain.sleep_requested:              # told to sleep: no checks, no more words
            return
        if result.get("pushed"):                    # it gave up too early: not said, another way instead
            self.brain.history.append({"role": "user", "content": self.brain.round_notes()})
            return _NEXT
        more = self.take_injected()
        if more and not self.interrupt.is_set():   # the user kept talking while Nova finished: carry on
            self.brain.history.append({"role": "user", "content": [{"type": "text", "text":
                                       f"[{user_profile.fill("{User}")}, while you were working] {" ".join(more)} {self.whole_of(more)}".rstrip()
                                       + (NOT_SAID if self.unsaid else "")}]})
            self.unsaid = False
            self.brain.extend_run(" ".join(more))
            return _NEXT
        left = getattr(self.brain, "checklist_left", lambda: None)()   # open checklist items: go on
        if left and not self.interrupt.is_set():
            log("  (checklist: items left; carrying on)")
            self.brain.history.append({"role": "user", "content": [{"type": "text", "text": left}]})
            return _NEXT
        if getattr(self.brain, "quits_unacted", lambda _s: False)(spoken):   # stopped short, nothing done yet
            self.brain.history.append({"role": "user", "content": self.brain.round_notes()})
            return _NEXT
        verdict = self.brain.done_check(spoken)     # a quick look at the screen before it counts as done
        if verdict == "continue":
            self.brain.history.append({"role": "user", "content": self.brain.round_notes()})
            return _NEXT
        if verdict != "done":
            self._gave_up(verdict)

    def _run_tools(self, turn, msg, result):
        """Run the tools the model asked for, answer them in the history, and go on to the next round."""
        results = []
        comp = [b for b in msg.content if b.type == "tool_use" and getattr(b, "toolset_name", None) == "computer"]
        if comp:
            self.overlay.state("acting")
            results.extend(self.brain.run_computer(comp, self.interrupt, result.get("cstate")))
            self.brain.archive("tool", "computer: " + ", ".join(b.name for b in comp), {"tool": "computer"})
        if comp or any(b.type == "tool_use" and b.name in SCREEN_TOOLS for b in msg.content):
            if self.brain.run is not None:
                self.brain.run.on_screen = True        # later rounds speak only their closing reply
        seen_calls: set = set()
        calls = [b for b in msg.content if b.type == "tool_use" and getattr(b, "toolset_name", None) != "computer"]
        for b, inp, out, repeat in parallel.run_calls(self.brain, calls, result, self.interrupt,
                                                      lambda name, inp: duplicate_call(name, inp, seen_calls)):
            if not repeat:                  # a call the model repeated in one reply ran once
                kept = "[not kept]" if b.name in policy.PRIVATE_RESULTS else out if isinstance(out, str) else "[image]"
                self.brain.archive("tool", f"{b.name}: {kept}"[:2000],
                                   {"tool": b.name, "input": redact.safe_input(b.name, inp)})
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": out})
        ended = self.brain.round_end()          # stuck guard and the refusal limit
        results.extend(self.brain.round_notes())
        show = getattr(self.brain, "with_picture", None)
        if show is not None and not ended and not self.interrupt.is_set():
            show([b.name for b in calls], results)
        more = self.take_injected()
        if more:
            results.append({"type": "text", "text": f"[{user_profile.fill("{User}")}, while you were working] {" ".join(more)} {self.whole_of(more)}".rstrip()
                            + (NOT_SAID if self.unsaid else "")})
            self.unsaid = False
            self.brain.extend_run(" ".join(more))
        self.brain.history.append({"role": "user", "content": results})
        stepclock.mark(self.brain, "ready")     # the step's results go with the next request
        turn.tools_ran = True
        if ended:
            self._gave_up(ended)
            return
        if self.interrupt.is_set():
            return "interrupted"
        if self.brain.sleep_requested:
            return
        self.overlay.state("thinking")
        return _NEXT

    # -------------------------------------------------------- context
    def context_block(self, include_screenshot):
        now = datetime.now()
        lines = [f"[context] {now:%A %d %B %Y, %H:%M}"]
        if now.hour < todo_mod.EARLY_HOURS_END:     # the same reading the reminder times use
            lines.append(f"It is past midnight: 'tomorrow' and 'tomorrow morning' mean the day just starting, "
                         f"{now:%A %d %B}, and reminder times given as 'tomorrow' are set for that day.")
        if getattr(self, "location", None):
            try:
                loc_line = self.location.context_line()      # city level only, for "near me" questions
            except Exception:
                loc_line = ""
            if loc_line:
                lines.append(loc_line)
        alert = Path.home() / "Library/Application Support/Nova/nightly/alert.txt"
        if alert.exists():                    # last night's self-check found a problem: mention it once
            try:
                lines.append("[your nightly self-check] " + alert.read_text()[:600] +
                             " (tell " + user_profile.name() + " in one sentence, and that the developer will look at it)")
                alert.rename(alert.with_suffix(".seen"))
                self.problem("selfcheck", None)
            except Exception:
                pass
        lay = screen_layout()
        self.brain.target_attention(lay)         # look where the person is (capture.display: the mouse's monitor)
        layout = describe_layout(self.brain.visible_layout(lay))     # private mode and hidden apps left out
        if layout:
            lines.append(layout)
        lines.extend(self.brain.context_lines(self.brain.front_app_name()))   # working tasks, app notes
        try:
            d, (w, h) = self.brain.computer.display, self.brain.computer.size
            lines.append(f"look and click_xy use monitor {d['index']} ({w}x{h} pixels).")
        except Exception:
            pass
        turn = getattr(self, "mic_turn", None)
        if turn is not None and turn.app and turn.ours:
            lines.append(f"{turn.app} is recording, and you started it: you hear {user_profile.name()} beside it, and what you say aloud can be "
                         "heard in the recording. Their words may be for you or for the recording.")
        open_now = self.schedules.waiting_line() if getattr(self, "schedules", None) else ""
        if open_now:
            lines.append(open_now)
        cu = getattr(self, "catch_up", None)
        if cu is not None:                    # while you were away: held in quiet hours, or a fresh conversation
            try:
                missed = cu.context_for_turn(self.brain.history)
            except Exception:
                missed = ""
            if missed:
                lines.append(missed)
        if self.pending_notices:
            notes, self.pending_notices = self.pending_notices[-5:], []
            lines.append("Notifications you showed since you last talked: " + " | ".join(
                f"{n.get('title')}: {(n.get('body') or '')[:300]}" for n in notes))
            for n in notes:
                for a in (n.get("meta") or {}).get("approvals") or []:
                    lines.append(f"Draft waiting for approval: account {a.get('account')}, draft_id {a.get('draft_id')}, "
                                 f"to {a.get('to')}, subject {a.get('subject')}.")
        blocks = [{"type": "text", "text": "\n".join(lines)}]
        if include_screenshot:
            try:
                view = self.brain.private_view(self.brain.fast.see(max_items=60))
                blocks.append({"type": "text", "text": "The front app right now (ids work with act):\n" + view} if view
                              else {"type": "text", "text": "The front app is private right now: it is not read."})
            except Exception:
                pass
        return blocks

    def light_chat(self, query: str) -> bool:
        """Plain conversation that needs nothing from the screen (chat.light_context, on by default): the model on this Mac
        says so when it looks for the one step (direct.py). Wanting to be shown something is never that: showing is drawn
        on the screen, with the tools. Only a request to Nova counts as that: talk to someone else stays light."""
        try:
            if not (self.brain.settings.get().get("chat") or {}).get("light_context", True):
                return False
            if not self._seen():
                self._look()
            ask = self.ask_step(query)
            got = ask.wait() if ask is not None else None
        except Exception:
            return False
        shown = got.get("show", 0.0) >= direct.SHOW_P and got.get("to_me", 1.0) >= 0.5 if got else False
        return bool(got) and got["talk"] >= direct.TALK_P and not shown
