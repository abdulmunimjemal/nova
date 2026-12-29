"""Both sides of a call as finished lines, in the order they were said.

The others come from CallAudio in pieces, the user from Nova's own microphone as finished words. One worker transcribes
the pieces. The user's words wait a moment while the others' words from the same time are still being read: only then is
it clear what came first, and whether the microphone only heard the loudspeaker (on loudspeakers it hears the others too,
and other people may sit in the room). Times are wall clock times."""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from dataclasses import dataclass

from novakit.voice.listen.call_audio import CallAudio
from novakit.voice.listen.own_voice import own_share, word_count

HOLD_S = 3.0                # the longest the user's words wait for the others'
PARTIAL_S = 0.8
PARTIAL_MIN_S = 0.6         # shorter sound has no words yet
BEHIND_S = 30.0
ECHO_SHARE, ECHO_WORDS, ECHO_S = 0.7, 3, 8.0     # so much of the user's words are what the others said just before


@dataclass
class _Mine:
    text: str
    t0: float
    t1: float
    voice: str | None
    until: float


class Hearing:
    """on_line(channel, text, t0, t1, audio), on_partial(text), on_problem(text), all from its own threads or tick().
    busy(): Nova is hearing the user itself, so nothing optional is transcribed."""

    def __init__(self, app: str, transcribe, on_line, on_partial=lambda text: None, on_problem=lambda text: None,
                 busy=lambda: False, audio_cls=CallAudio, clock=time.time, log=print):
        self.transcribe, self.on_line, self.on_partial, self.busy, self.clock, self.log = \
            transcribe, on_line, on_partial, busy, clock, log
        self.partial = ""
        self._queue: queue.Queue = queue.Queue()
        self._reading: float | None = None            # when the piece being transcribed began
        self._held: list[_Mine] = []
        self._others: deque = deque(maxlen=12)        # (when it ended, words)
        self._partial_at = 0.0
        self._lock = threading.Lock()
        self.audio = audio_cls(app, on_piece=self.piece, on_problem=on_problem, on_gap=self.gap, log=log)
        threading.Thread(target=self._work, name="meeting-hearing", daemon=True).start()

    def start(self) -> bool:
        return self.audio.start()

    def stop(self) -> None:
        """No more sound; what was heard is still read."""
        self.audio.stop()
        self._queue.put(None)

    # ---- the others
    def piece(self, audio, t0: float, t1: float) -> None:
        self._queue.put((audio, t0, t1))

    def gap(self, t0: float, t1: float) -> None:
        self.on_line("gap", f"{t1 - t0:.0f} s of the call were not heard", t0, t1, None)

    def _work(self) -> None:
        while True:
            try:
                got = self._queue.get(timeout=0.2)
            except queue.Empty:
                self._part()
                continue
            if got is None:
                return
            audio, t0, t1 = got
            self._reading = t0
            try:
                self.others(self.transcribe(audio), t0, t1, audio)
            except Exception as e:
                self.log(f"  (meeting: could not read a piece: {type(e).__name__})")
            finally:
                self._reading = None

    def others(self, text: str, t0: float, t1: float, audio=None) -> None:
        """What somebody in the call said."""
        self.partial = ""
        self.on_partial("")
        if text:
            with self._lock:
                self._others.append((t1, text))
            self.on_line("them", text, t0, t1, audio)

    def _part(self) -> None:
        """The words so far of who is talking now, when nothing else needs the speech model."""
        now = time.monotonic()
        if now - self._partial_at < PARTIAL_S or self.busy():
            return
        open_ = self.audio.open_piece()
        if open_ is None or open_[1] < PARTIAL_MIN_S:
            return
        self._partial_at = now
        try:
            text = self.transcribe(open_[0])
        except Exception:
            return
        if text and text != self.partial and self._queue.empty():
            self.partial = text
            self.on_partial(text)

    # ---- the user
    def mine(self, text: str, t0: float, t1: float, voice: str | None = None) -> None:
        with self._lock:
            self._held.append(_Mine(text, t0, t1, voice, self.clock() + HOLD_S))
        self.tick()

    def tick(self) -> None:
        """Lets go of the user's words that have waited long enough."""
        now, out = self.clock(), []
        open_since = self.open_since()
        with self._lock:
            held, self._held = self._held, []
            for h in held:
                if open_since is not None and open_since < h.t1 and now < h.until:
                    self._held.append(h)
                    continue
                said = list(self._others) + ([(now, self.partial)] if self.partial else [])
                out.append((h, _channel(h.text, h.t0, h.voice, said)))
        for h, channel in out:
            if channel:
                self.on_line(channel, h.text, h.t0, h.t1, None)

    def open_since(self) -> float | None:
        """When the others began to say what is not read yet; None: everything they said is a line."""
        with self._queue.mutex:
            waiting = [x[1] for x in self._queue.queue if x]
        open_ = self.audio.open_piece()
        times = waiting + [t for t in (self._reading, open_ and open_[2]) if t is not None]
        return min(times, default=None)

    @property
    def behind(self) -> bool:
        """Lines come late: the speech model has too much to do."""
        t = self.open_since()
        return t is not None and not self._queue.empty() and self.clock() - t > BEHIND_S

    @property
    def talking(self) -> bool:
        return self.audio.open_piece() is not None


def _channel(text: str, t0: float, voice: str | None, others: list[tuple[float, str]]) -> str | None:
    """"me", "room" (voice ID is sure it is somebody else), or None: what the others just said coming back, to be dropped.
    others: (when it ended, words)."""
    if word_count(text) >= ECHO_WORDS:
        near = [said for t, said in others if t >= t0 - ECHO_S]
        if own_share(text, near + [" ".join(near)]) >= ECHO_SHARE:
            return None
    return "room" if voice == "other" else "me"
