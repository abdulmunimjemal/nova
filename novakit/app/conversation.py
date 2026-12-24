"""ConversationMixin: one conversation turn. converse and its model rounds, barge-in and the side worker that
hears the user while Nova talks, the context block and light chat."""

import json
import random
import threading
import time
from datetime import datetime
from pathlib import Path
from novakit.safety import redact
from novakit.assistant import todo as todo_mod   # "tomorrow" after midnight, read the same way
from novakit.hands import screen_run
from novakit.brain import chat as chat_mod  # everyday conversation: light context, speakable search answers
from novakit.core.log import log
from novakit.hands.displays import describe_layout, screen_layout
from novakit.voice.listen import own_voice
from novakit.voice.listen.wake import wake_match
from novakit.app.ahead import NOT_SAID, AheadMixin, HeldQueue
from novakit.brain import parallel
from novakit.brain.decide import heard_gate
from novakit.brain.decide import direct, intent as intent_mod, orders
from novakit.core import user as user_profile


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

def stage_line(heard, marks, result, words) -> str:
    """Where a turn's time went, from the end of the silence to the first word of the answer. "" when a step is
    missing (an instant answer, a filler only)."""
    marks = marks or {}
    steps = [heard, marks.get("checked"), result.get("request_at"), result.get("first_token_at"), words]
    if any(t is None for t in steps) or steps != sorted(steps):
        return ""
    ms = [round((b - a) * 1000) for a, b in zip(steps, steps[1:])]
    end = f"silence {marks['end_ms']:.0f}, " if marks.get("end_ms") else ""
    return f"  (time in ms: {end}hearing and checks {ms[0]}, screen and context {ms[1]}, model {ms[2]}, voice {ms[3]})"


class ConversationMixin(AheadMixin):
    """Nova: one conversation turn."""

    def _barge_in(self):
        """The user started talking while Nova talks or works. Duplex: Nova stops talking at once but keeps
        working; what the user says is added to the running task (or stops it, if it is "stop")."""
        if self.audio.speaking:
            self.hush.set()
            self.audio.flush()
            log("  [stopped talking: you are speaking]")
        self.overlay.state("listening")

    def _intent_ask(self, text: str, where: str, **state):
        """(question, decider settings): the local intent question on a short utterance, queued at once (never
        waits). (None, settings) when decider.intent is off, there is no decider, or anything fails."""
        d = getattr(self, "decider", None)
        if d is None:
            return None, {}
        try:
            cfg = d.config()
            if cfg.get("intent") == "off":
                return None, cfg
            return d.ask(text, intent_mod.context(**state), where), cfg
        except Exception:
            return None, {}

    def _asked_line(self) -> str:
        """Nova's last line when it was a question asked just now, else ""."""
        last = (list(getattr(self, "recent_said", None) or []) or [""])[-1]
        return last if heard_gate.just_asked(last, getattr(self, "_said_at", 0.0)) else ""

    _order: tuple | None = None         # ((the words, Nova's state), the question asked about them)
    _halted = -1                        # the listener's number of the utterance that stopped Nova before it ended
    quiet_until = 0.0                   # told to be silent until then (time.time(); inf: until told)
    asleep_until = 0.0                  # told to sleep until then (time.time(); inf: until called)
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
        """The answer to ask_order. None: no words, or the model is not there (then only the bare word "stop" counts)."""
        if not text.strip():
            return None
        try:
            ask = self.ask_order(text, during)
            got = orders.read(ask.wait(orders.WAIT_S)) if ask is not None else None
        except Exception as e:                       # it never stands in the way of the request
            log(f"  (no quick check of the words: {type(e).__name__})")
            got = None
        return got or orders.without_model(text)

    def is_quiet(self) -> bool:
        """Told to be silent: only its name, the talk key and the command box reach Nova."""
        return time.time() < self.quiet_until

    def told_asleep(self) -> bool:
        """Sent to sleep and not called since: only its name, the talk key and the command box reach Nova, also right after
        something it said on its own."""
        return time.time() < self.asleep_until and not self.listening_active()

    def held_back(self, reminder: bool = False, wakes: bool = False) -> bool:
        """What Nova would say on its own now is shown, not spoken: told to be quiet, or told to sleep. A reminder speaks
        in its sleep only when the user said so (wakes: this one; reminders_wake: all of them, said when it went to sleep).
        A quiet they asked for apart from the sleep still holds it."""
        asleep = self.told_asleep()
        may_wake = asleep and (wakes or reminder and self.reminders_wake)
        quiet = self.is_quiet() and not (may_wake and self.quiet_until == self.asleep_until)
        return quiet or asleep and not may_wake

    def after_own_words(self) -> None:
        """After Nova spoke on its own: their answer is listened for, unless they told it to sleep; then it sleeps on."""
        self.last_active = time.time()
        if self.told_asleep():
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

    def halt(self, text: str, what: str):
        """Stop, wait, be quiet or go to sleep, at once: the voice and the running task end here."""
        log(f"you: {text}   ({what})")
        self.stop_note = what
        self.brain.drop_approval(what)     # a yes after a stop approves nothing
        self.interrupt.set()
        self.audio.flush()
        if what == "sleep":
            self.brain.sleep_requested = True

    def _side_worker(self):
        """Speech heard while Nova works: stop, or add to the task without cancelling it."""
        while True:
            _, audio, _, spec = self.side_q.get()
            try:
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
        order = self.order(words, during=True)
        if order and order.halt:
            if not order.sure and self.side_step(words):      # "go back": sounds like a stop, is a step
                return
            self.halt(text, order.halt)
            if order.goes_on:
                self.add_words(words, ptt=True)
            return
        if getattr(self, "call_app", "") and not ptt and rest is None:
            return self.call_words(text, audio, spec)
        drop, voice = (False, None) if ptt else self.whose_voice(audio, True)
        if drop:
            return
        if not mine or self._is_echo(text):
            return
        text = mine
        # Speech near the Mac without Nova's name (a call, a video, someone in the room) is not added to the task
        # unless it is for Nova (garbled room speech turned a three-part task into apologies and questions).
        begun = self.begun(spec) is not None           # Nova works on its first part: judged there
        if not ptt and (voice == "other" or not rest and not begun):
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
        if text:
            self.add_words(text, ptt=True)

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
        with self.inject_lock:
            out, self.injected = self.injected, []
        return out

    # -------------------------------------------------------- one exchange, with tool rounds
    def converse(self, user_content, t_heard=None):
        self.interrupt.clear()
        self.busy = True
        try:
            return self._converse(user_content, t_heard)
        finally:
            self.busy = False

    def _converse(self, user_content, t_heard):
        self.brain.begin_run(user_content)        # limits, done checks, stuck guard (novakit/hands/screen_run.py)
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
        start_len = len(self.brain.history)
        tools_ran, declined = False, 0
        if self._ahead_running:                  # the sentence went on while this turn was prepared: ask it all at once
            more = self.take_injected()
            if more:
                user_content = [*user_content, {"type": "text", "text": f"[{user_profile.fill("{User}")} went on] {" ".join(more)} {self.whole_of(more)}".rstrip()}]
                self.brain.extend_run(" ".join(more))
        self.brain.history.append({"role": "user", "content": user_content})
        self.overlay.state("thinking")
        for _ in range(self.brain.round_cap()):  # tool rounds (a computer task takes as many as it needs)
            if self.interrupt.is_set():
                return "interrupted"
            ended = self.brain.round_start()     # the task time limit and the round limit
            if ended:
                screen_run.say_end(self, self.brain.failure_text(ended))
                return
            result: dict = {}
            cancel = threading.Event()
            sentences = self.brain.round_queue(_ == 0, self.no_name, (list(self.recent_said) or [""])[-1],
                                               cancel, result)
            self.hush.clear()
            if self.holding():                   # work begun before the sentence ended: quiet until it does
                sentences = HeldQueue(self, sentences, result)
            if t_heard and _ == 0 and self.fillers and not self.no_name:
                # A person answers while still thinking. If the model has not spoken within half a second
                # of the user finishing, say a short "Sure." so there is no dead air.
                def filler(t0=t_heard):
                    wait = 0.0 if getattr(self, "wake_named", False) else 0.5
                    time.sleep(max(0.0, wait - (time.perf_counter() - t0)))
                    if self.first_audio_at is None and not self.interrupt.is_set() and not self.hush.is_set() \
                            and not self.acked_this_turn:
                        self.acked_this_turn = True
                        self.first_audio_at = time.perf_counter()
                        self.audio.play(random.choice(self.fillers))
                threading.Thread(target=filler, daemon=True).start()
            th = threading.Thread(target=self.brain._stream, args=(sentences, result, cancel), daemon=True)
            th.start()
            watch = self.brain.watch_round(result, cancel)       # an unexpected screen change stops the round
            # A reply that goes on to act does not wait for its own words to be heard: the tools and the next
            # request run while Nova talks (1.5 s lost in each such turn).
            spoken, interrupted = self.speak_stream(
                sentences, cancel,
                wait=lambda: getattr(result.get("message"), "stop_reason", "") != "tool_use")
            watch.set()
            if t_heard and self.first_audio_at:
                words = getattr(self, "first_words_at", None)
                log(f"  (first sound {self.first_audio_at - t_heard:.2f}s after you stopped talking"
                    + (f"; the answer {words - t_heard:.2f}s)" if words else ")"))
                line = stage_line(t_heard, getattr(self, "stage_marks", None), result, words)
                if line:
                    log(line)
                t_heard = None
            if interrupted and not spoken and not tools_ran:
                # The user was only pausing: drop this exchange, the next speech continues the question.
                del self.brain.history[start_len:]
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
                tools_ran = True
                continue
            msg = result.get("message")
            if result.get("silent") and msg is not None and msg.stop_reason != "tool_use":
                self.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": "[silent]"}]})
                log("  (not for me; stayed quiet)")
                return "silent"
            if msg is None:
                del self.brain.history[start_len:]   # roll back the failed exchange
                self.ahead_failed()
                log(f"  [error] {result.get('error')}")
                self.overlay.state("error")
                self.model_failed(result.get("problem"), result.get("cause"),
                                  asked=getattr(self.brain, "turn_from_user", False))
                return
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
            if msg.stop_reason == "refusal" and tools_ran and declined < 2 and not self.interrupt.is_set():
                # A safety filter stops a harmless step now and then. The same request is asked
                # again as it is, nothing reworded; a second no stands.
                declined += 1
                log(f"  (the model declined this step, {getattr(getattr(msg, 'stop_details', None), 'category', None) or 'no reason given'}"
                    "; asking again)")
                self.brain.history.pop()
                continue
            if msg.stop_reason == "refusal":
                self._say("Sorry, I can't help with that one.")
                return
            if msg.stop_reason == "pause_turn":
                # The provider paused a long server-side turn (web searches): send it back as is to continue.
                continue
            if msg.stop_reason != "tool_use":
                if self.interrupt.is_set():
                    return "interrupted"
                if self.brain.sleep_requested:              # told to sleep: no checks, no more words
                    return
                if result.get("pushed"):                    # it gave up too early: not said, another way instead
                    self.brain.history.append({"role": "user", "content": self.brain.round_notes()})
                    continue
                more = self.take_injected()
                if more and not self.interrupt.is_set():   # the user kept talking while Nova finished: carry on
                    self.brain.history.append({"role": "user", "content": [{"type": "text", "text":
                                               f"[{user_profile.fill("{User}")}, while you were working] {" ".join(more)} {self.whole_of(more)}".rstrip()
                                               + (NOT_SAID if self.unsaid else "")}]})
                    self.unsaid = False
                    self.brain.extend_run(" ".join(more))
                    continue
                left = getattr(self.brain, "checklist_left", lambda: None)()   # open checklist items: go on
                if left and not self.interrupt.is_set():
                    log("  (checklist: items left; carrying on)")
                    self.brain.history.append({"role": "user", "content": [{"type": "text", "text": left}]})
                    continue
                if getattr(self.brain, "quits_unacted", lambda _s: False)(spoken):   # stopped short, nothing done yet
                    self.brain.history.append({"role": "user", "content": self.brain.round_notes()})
                    continue
                verdict = self.brain.done_check(spoken)     # a quick look at the screen before it counts as done
                if verdict == "continue":
                    self.brain.history.append({"role": "user", "content": self.brain.round_notes()})
                    continue
                if verdict != "done":
                    screen_run.say_end(self, self.brain.failure_text(verdict))
                return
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
                    self.brain.archive("tool", f"{b.name}: {out if isinstance(out, str) else '[image]'}"[:2000],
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
            tools_ran = True
            if ended:
                screen_run.say_end(self, self.brain.failure_text(ended))
                return
            if self.interrupt.is_set():
                return "interrupted"
            if self.brain.sleep_requested:
                return
            self.overlay.state("thinking")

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
        if lay.get("active"):
            try:     # act where the user is working (capture.display: front window, pointer, main or a number)
                self.brain.computer.target_display_id((self.brain.pick_display(lay) or lay["active"])["id"])
            except Exception:
                pass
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
        says so when it looks for the one step (direct.py)."""
        try:
            if not (self.brain.settings.get().get("chat") or {}).get("light_context", True):
                return False
            if not self._seen():
                self._look()
            ask = self.ask_step(query)
            got = ask.wait() if ask is not None else None
        except Exception:
            return False
        return bool(got) and got["talk"] >= direct.TALK_P
