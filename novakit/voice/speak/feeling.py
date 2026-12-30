"""The feeling on the mascot's face while Nova says a line: the decision model on this Mac reads the line, and what the
person said before it, and picks one. No word lists: it reads the meaning, in any language. Asked when the line is
handed to the voice, so the answer is in long before the line plays; shown from the moment it plays.

The face changes calmly: a plain line, or one the model is not sure of, keeps the face it has; a new feeling replaces
the last one only after HOLD_S; the springs on the mascot ease every change; the turn's end brings the plain face back.
The question waits behind the ones that decide what Nova does (NORMAL priority), and is asked while the voice is still
being made, so it never delays a word.

Turned off with the setting mascot.feelings."""
from __future__ import annotations

import threading
import time

QUESTION = "Which feeling should Nova's face show while it says this line?"
OPTIONS = {                       # the words the model reads -> the face (macapp MascotPage Feeling)
    "None, a plain line: information, a step, a question": "",
    "Happy: good news, glad to help, pleased": "happy",
    "Laughing: something is funny, a joke": "laughing",
    "Sad: bad news, a loss, sympathy for something hard": "sad",
    "Surprised: something unexpected or amazing": "surprised",
    "Curious: wondering, interested, asking to learn more": "curious",
    "Sorry: apologising for a mistake or for not being able to": "sorry",
    "Proud: a job well done, confident it is right": "proud",
    "Loving: warm thanks, care, affection": "loving",
}
SURE = 0.5                        # below this the face stays plain (bench/feelings_bench.py, 29 Dec: 30 of 34 right, 3 wrong shown)
WAIT_S = 2.0                      # how long a late answer may still be shown
HOLD_S = 3.0                      # a feeling stays at least this long before another one replaces it
# How each feeling colours the voice: (speed, pitch in semitones, loudness). Gentle on purpose: a tone, not acting.
TONES = {"happy": (1.04, 0.8, 1.0), "laughing": (1.06, 1.2, 1.0), "surprised": (1.05, 1.5, 1.0),
         "curious": (1.02, 0.6, 1.0), "proud": (1.0, 0.4, 1.0), "loving": (0.96, 0.3, 0.9),
         "sorry": (0.96, -0.5, 0.88), "sad": (0.93, -1.0, 0.85)}


def situation(line: str, asked: str = "") -> str:
    return (f'The person said: "{asked}"\n' if asked else "") + f'Nova says: "{line}"'


def pick(answer: dict | None, sure: float = SURE) -> str:
    """The face for the model's answer {"feel": {option: probability}}, or "" when it is not sure."""
    probs = (answer or {}).get("feel") or {}
    if not probs:
        return ""
    best = max(probs, key=probs.get)
    return OPTIONS.get(best, "") if probs[best] >= sure else ""


class Feelings:
    """One per Nova. ask(line) when the line goes to the voice; show(line, starts_in) when it is queued to play."""

    def __init__(self, decider, face, enabled=lambda: True, asked=lambda: "", prio=None, clock=time.monotonic):
        self.decider, self.face, self.enabled, self.asked = decider, face, enabled, asked
        self.prio, self.clock = prio, clock
        self._asks: dict[str, object] = {}
        self._shown, self._since = "", -HOLD_S
        self._lock = threading.Lock()

    def ask(self, line: str) -> None:
        """Never raises: a face is never worth a stalled voice."""
        try:
            if not line or self.decider is None or not self.enabled():
                return
            kw = {"prio": self.prio} if self.prio is not None else {}
            a = self.decider.ask_choice(situation(line, self.asked()), {"feel": (QUESTION, list(OPTIONS))}, **kw)
        except Exception:
            a = None
        if a is not None:
            self._asks[line] = a

    def tone(self, line: str) -> tuple[float, float, float] | None:
        """The voice's tone for the line if the model has already picked its feeling; None (plain) otherwise. Never
        waits: the first line of a reply is made before its feeling is known, and plays plain."""
        a = self._asks.get(line)
        if a is None or not getattr(a, "done", None) or not a.done.is_set():
            return None
        return TONES.get(pick(a.result))

    def show(self, line: str, starts_in: float) -> None:
        """Change the face when the line starts to play, if the model picked a feeling and the last one had its time."""
        a = self._asks.pop(line, None)
        if a is None:
            return
        due = self.clock() + max(0.0, starts_in)

        def run():
            name = pick(a.wait(WAIT_S + max(0.0, starts_in)))
            left = due - self.clock()
            if left > 0:
                time.sleep(left)
            self.feel(name)

        threading.Thread(target=run, name="nova-feeling", daemon=True).start()

    def feel(self, name: str) -> bool:
        """Show a picked feeling now. "" (plain, or not sure) keeps the face; a change waits out HOLD_S. True: shown."""
        with self._lock:
            now = self.clock()
            if not name or name == self._shown or now - self._since < HOLD_S:
                return False
            self._shown, self._since = name, now
        self._face(name)
        return True

    def clear(self) -> None:
        """The turn is over: back to the plain face, and the next turn starts fresh."""
        self._asks.clear()
        with self._lock:
            if not self._shown:
                return
            self._shown, self._since = "", -HOLD_S
        self._face("")

    def _face(self, name: str) -> None:
        try:
            self.face(name)
        except Exception:
            pass
