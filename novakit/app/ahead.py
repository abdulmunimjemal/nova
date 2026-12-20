"""AheadMixin: Nova begins working while the user is still talking.

Every half second the sentence so far is transcribed, and the local model is asked at which of its last words the
sentence could have ended (the same question that ends a turn, novakit/brain/decide/turn.py). Everything up to the
last such word begins at once, like any request, even when nothing follows it yet. Each later part, and then the end
of the sentence, joins the running work the way speech during a task always does (ConversationMixin._side_worker).
No word lists: without the local model nothing begins early.

Working and talking are separate: tools run at once, but Nova says nothing until the user has stopped. An answer
written meanwhile is held; it is said if the sentence held nothing more, and dropped if more arrived, because the
model then answers all of it together. What cannot be undone (the safety gate says which) waits for the end too.

self._ahead is the sentence being worked on: {"utt": the listener's number for it, "text": the part begun, "named": it
opened with the wake word, "ptt": with the talk key, "ran": the begun part really was taken on, "settled": its end has
been read, "full", "rest": the finished sentence and what of it was left, "again": it came to nothing, so the finished
sentence is asked whole}."""

import queue
import threading
import time
from novakit.brain.decide import turn as turn_mod
from novakit.core.log import log
from novakit.voice.listen import clauses

REST_WAIT_S = 1.5               # after the user stops: the longest an answer waits for the rest of the words
STILL_TALKING = ("[They are still talking: this is the first part of what they want, and the rest arrives while you work. Begin "
                 "now with the tools it needs; if it is not a request yet, reply [silent]. If later words change it, put back what "
                 "you began and do the new thing, without asking or explaining. Nothing you write is spoken until they stop.]")
ASLEEP_ALREADY = ("[You went to sleep on the first part of their sentence; this is the rest of it, and it is meant for you. A task in it: do "
                  "it now with your tools, without a word. How long to sleep: call go_to_sleep again with the minutes. Only when it "
                  "is neither, reply [silent].]")
MORE_CAME = "Not run: they said more while you worked. Read it first; do this only if they still want it."
STOPPED = "Not run: they stopped you."
NOT_SAID = " [Your last reply was not spoken, because they were still talking: answer everything now.]"


WHOLE = '[They said it in one sentence: "{}". You began on its first words; these words are the end of it, not something new.]'


class HeldQueue(queue.Queue):
    """A round's sentences while the user talks: held, then said or dropped (see the module's text)."""

    def __init__(self, nova, source, result: dict):
        super().__init__()
        self.nova, self.source, self.result = nova, source, result
        self.held, self.out, self.ended = [], [], False
        self.free = False                            # the user is done and nothing more came: sentences pass

    def put(self, item, block=True, timeout=None):
        self.source.put(item)                        # the model's stream writes to the queue it was given

    def get(self, block=True, timeout=None):
        if self.out:
            return self.out.pop(0)
        if self.free:
            return None if self.ended else self.source.get()
        while not self.ended and (not self.held or self.nova.talking_ahead()):
            s = self.source.get()
            if s is None:
                self.ended = True
            elif isinstance(s, str):                 # "On it." and "Let me see." are not for now
                self.held.append(s)
        if not self.held:
            return None
        msg = self.result.get("message")
        mid_task = self.ended and getattr(msg, "stop_reason", "") == "tool_use"
        if mid_task or not self.nova.my_turn():
            if not mid_task:
                self.nova.unsaid = True
            log(f"  (not said, you were still talking: {' '.join(self.held)[:120]})")
            while not self.ended:
                self.ended = self.source.get() is None
            self.held = []
            return None
        self.free = True
        self.out, self.held = self.held + ([None] if self.ended else []), []
        return self.out.pop(0)


class AheadMixin:
    """Nova: work begun before the sentence ends."""

    _ahead: dict | None = None
    _ahead_running = ""             # a begun part is "queued" for the main loop or "running" on it
    unsaid = False
    _ahead_lock = threading.Lock()

    def talking_ahead(self) -> bool:
        """The user is still saying the sentence Nova already works on."""
        a = self._ahead
        return bool(a and not a["settled"] and self.listener.in_speech and self.listener.utt == a["utt"]
                    and not self.interrupt.is_set())

    def my_turn(self) -> bool:
        """Wait for the user to finish and for the rest of their words. True: nothing more came, so Nova may talk."""
        while self.talking_ahead():
            time.sleep(0.03)
        a, until = self._ahead, time.monotonic() + REST_WAIT_S
        while a and not a["settled"] and time.monotonic() < until and not self.interrupt.is_set():
            time.sleep(0.02)
        if a:
            a["settled"] = True                          # its end never came (a cancelled talk key): wait once only
        with self.inject_lock:
            return not self.injected

    def holding(self) -> bool:
        """Nova works on a sentence whose end it has not read yet."""
        a = self._ahead
        return bool(a and a["ran"] and not a["settled"] and not self.interrupt.is_set())

    def until_they_stop(self) -> str | None:
        """Before something that cannot be undone: wait until the user has finished the sentence Nova works on.
        None: go on. Text: why it must not run."""
        if not self.holding():
            return STOPPED if self._ahead and self.interrupt.is_set() else None
        with self.inject_lock:
            more = bool(self.injected)
        if more or not self.my_turn():
            return STOPPED if self.interrupt.is_set() else MORE_CAME
        return STOPPED if self.interrupt.is_set() else None

    def ready_part(self, query: str, begun: str = "") -> str:
        """The longest start of an unfinished sentence that could be a whole one, by the local model, or ""."""
        d = getattr(self, "decider", None)
        if d is None:
            return ""
        for part in clauses.cuts(query, len(clauses.words(begun))):
            p = d.turn(part)
            if p is None:                                # off, not loaded, busy or late
                return ""
            if p >= turn_mod.FINISHED_P:
                return part
        return ""

    def begin_ahead(self, query: str, named: bool):
        """From a partial transcript: begin what is complete by now."""
        utt = self.listener.utt
        seen = self._ahead if self._ahead and self._ahead["utt"] == utt else None
        if getattr(self, "call_app", "") or getattr(self, "paused", False) \
                or (seen is None and (self.busy or self._ahead_running)):
            return                                       # talk during an older task: handled at its end, as always
        if seen is None and not named and not self.listener.ptt_active and self.other_listener():
            return                                       # another app hears them too: first know whom they talk to
        part = self.ready_part(query, seen["text"] if seen else "")
        if not part:
            return
        with self._ahead_lock:
            if not self.listener.in_speech or self.listener.utt != utt:
                return                                   # the sentence ended meanwhile: handled whole
            a = self._ahead if self._ahead and self._ahead["utt"] == utt else None
            if a is None and (self.busy or self._ahead_running):
                return                                   # talk during an older task: handled at its end, as always
            new = clauses.remainder(part, a["text"]) if a else part
            if not new or (a and len(clauses.words(part)) <= len(clauses.words(a["text"]))):
                return
            if a and not a["ran"] and not self._ahead_running:
                return                                   # the earlier part came to nothing: the whole sentence, when it ends
            if a:
                a["text"] = part
                a["parts"].append(new)
            else:
                a = self._ahead = {"utt": utt, "text": part, "named": named, "ran": False, "settled": False, "parts": [],
                                   "ptt": self.listener.ptt_active}
            log(f"  (begun while you are talking: {new[:100]})")
            self.add_words(new, ahead=True, named=a["named"], ptt=self.listener.ptt_active)

    def add_words(self, text: str, **spec):
        """Words for Nova: into the running task, or to the main loop when nothing runs."""
        with self.inject_lock:
            if self.busy or self._ahead_running:
                self.injected.append(text)
                return
            if spec.get("ahead"):
                self._ahead_running = "queued"
        done = threading.Event()
        done.set()
        if spec.pop("named", False):
            text = "Hey Nova, " + text                   # the wake word opened this sentence
        self.events.put(("speech", None, False, {"done": done, "text": text, **spec}))

    def between_events(self):
        """The main loop is free: words that came too late for the last task become a request of their own."""
        with self.inject_lock:
            if self._ahead_running == "queued":
                return                                   # its turn comes next: the words still belong to it
            self._ahead_running = ""
            late, self.injected = " ".join(self.injected), []
        a = self._ahead
        if a and a.pop("again", False) and a.get("full"):
            self.add_words(a["full"], ptt=a["ptt"], named=a["named"])     # the begun part was never done: all of it
        elif late:
            self.add_words(late, ptt=True, named=bool(a and a.get("rest") and late.endswith(a["rest"]) and a["named"]))

    def begun(self, spec: dict | None) -> dict | None:
        """self._ahead when it is this finished sentence."""
        with self._ahead_lock:
            a = self._ahead
        return a if a and (spec or {}).get("utt") == a["utt"] else None

    def rest_of(self, spec: dict | None, query: str) -> str:
        """A finished sentence without the part Nova already began. Unchanged when none of it was."""
        a = self.begun(spec)
        if a is None:
            return query
        a["settled"] = True
        if not a["ran"] and not self._ahead_running:
            return query                                 # dropped or failed: the whole sentence counts
        rest = clauses.remainder(query, a["text"])
        if rest is None or clauses.changed(query, a["text"]):
            rest = f"{query} [You began this on an early hearing: \"{a['text']}\". Keep what still fits, correct the rest.]"
        a["full"], a["rest"] = query, rest
        a["parts"].append(rest)
        return rest

    def whole_of(self, said: list[str]) -> str:
        """For words that are a later part of a sentence Nova began on: that sentence, for the model. Alone they can read as
        something else ("to drink some water", after "in one minute, tell me", was answered as chat)."""
        a = self._ahead
        if not a or not any(s and s in a["parts"] for s in said):
            return ""
        return WHOLE.format(a.get("full") or a["text"])

    def ahead_failed(self):
        """The running turn came to nothing (no answer from the model, not for Nova): its part was not done."""
        if self._ahead_running and self._ahead:
            self._ahead.update(ran=False, again=True)

    def drop_injected(self):
        """The turn was not for Nova: what was said along with it goes too, unless it is the rest of a sentence Nova
        began too early. That sentence is then asked whole (between_events), or comes whole when it ends."""
        a = self._ahead if self._ahead_running else None
        if not (a and a["settled"]):
            self.take_injected()

    def settle(self, spec: dict | None):
        a = self.begun(spec)
        if a is not None:
            a["settled"] = True
