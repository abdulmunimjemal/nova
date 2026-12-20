"""When the model on this Mac does a step itself and when it hands over, learned from how it went.

It starts with one limit for everything (direct.SURE). After that each step, each app and each size of screen moves a little:
- A step it did was not what the person wanted: the same model hears that in their next words, whatever they are (QUESTIONS), or the
  step failed. The bigger model takes it from there, and this step goes to it next time.
- It did a step and the person went on: it does that step a little sooner.
- It was not sure, handed over, and the bigger model then did the very step it had in mind: next time it does it by itself.
Nothing here knows an app, a site or a phrase. What is kept are numbers: a step is stored as a hash, never its name or the words said.
What a step may do is not decided here: sending, deleting and paying ask first as always. bench/after_bench.py measures the
question, bench/handover_bench.py the learning."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import threading
from pathlib import Path

from novakit.core import paths
from novakit.hands import actgrammar

FINE = "Nova did what they wanted: these words are the next thing, the same step once more, or thanks"
WRONG = "Nova did the wrong thing: these words correct it, take it back or complain about it"
APART = "These words have nothing to do with what Nova did"
QUESTIONS = {"went": ("What do the person's next words say about what Nova did?", (FINE, WRONG, APART))}
WRONG_P = 0.5                 # from here it was wrong: 16 of 17 noticed, 1 of 19 fine ones taken for wrong
LISTEN_S = 60                 # words later than this say nothing about the step
SHARE, SPILL = 0.1, 0.2       # of a lesson, for the app and for how full the screen is, and the most each; the very step gets the rest
STEP = 1.0                    # the most one good turn moves
MOST = {"step": 1.5, "app": 0.3, "crowd": 0.3}      # sooner only a little: talk that is nobody's request stays far below the limit
LEAST = {"step": -14.0, "app": -1.5, "crowd": -1.5}
CLEAR = 0.5                   # after one lesson the step is this far on the other side of the limit
KEEP = 3000                   # numbers kept, the oldest go first


def situation(asked: str, did: str, then: str) -> str:
    return f'The person said: "{asked}"\nNova did this: {did}\nThe person then said: "{then}"'


def wrong(answers: dict) -> float:
    return answers["went"][WRONG]


def crowd(n: int) -> int:
    """How full a screen is, in doublings of its number of controls."""
    return int(math.log2(n + 1))


def same_step(pick: dict, moves: list, line, candidates) -> bool:
    """Did the bigger model do, as its only step, the very one this Mac's model had in mind? pick: direct.pick's answer;
    moves: (tool, input, the view it was chosen from); line and candidates come from local.py."""
    if len(moves) != 1:
        return False
    (tool, inp, view), (kind, what) = moves[0], pick["best"]
    if tool == "open_app":
        return kind == "step" and what[0] == "open_app" and str(inp.get("name") or "").casefold() == str(what[1]).casefold()
    steps, bad = actgrammar.normalize(inp.get("steps") or []) if tool == "act" else ([], [])
    if bad or len(steps) != 1 or not isinstance(steps[0], dict):
        return False
    s = steps[0]
    do, keys = s.get("do"), frozenset(str(s.get("keys") or "").lower().replace("alt", "option").replace(" ", "").split("+"))
    if kind == "menu":
        path = s.get("path") or s.get("name") or s.get("menu") or ""
        path = path if isinstance(path, (list, tuple)) else str(path).split(">")
        same = [str(p).strip(" .\u2026").casefold() for p in path] == [str(p).strip(" .\u2026").casefold() for p in what]
        own = str(pick.get("keys") or "")
        return (do == "menu_pick" and same) or (do == "key" and bool(own) and keys == frozenset(own.split("+")))
    if kind == "click":
        return do == "click" and any(c["id"] == str(s.get("id")) and "On the screen: " + line(c) == pick["what"] for c in candidates(view))
    if kind == "step" and what[0] == "key":
        return do == "key" and keys == frozenset(str(what[1]).replace("alt", "option").split("+"))
    return kind == "step" and what[0] == "scroll" and do == "scroll" and str(s.get("direction")) == str(what[1][0])


class Handover:
    """How much sooner or later than the usual limit this Mac's model does a step itself."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else paths.data_dir() / "decider" / "handover.json"
        self.lock = threading.Lock()
        try:
            self.by = {str(k): float(v) for k, v in json.loads(self.path.read_text())["by"].items()}
        except Exception:
            self.by = {}

    @staticmethod
    def _names(app: str, what: str, controls: int) -> dict[str, str]:
        step = hashlib.sha256(f"{app}\n{what}".encode()).hexdigest()[:16]
        return {"step": "step:" + step, "app": "app:" + hashlib.sha256(app.encode()).hexdigest()[:16], "crowd": f"crowd:{crowd(controls)}"}

    def lean(self, app: str, what: str, controls: int) -> float:
        """Added to how sure the model is: above 0 it does the step sooner, below 0 it hands over sooner."""
        with self.lock:
            return min(MOST["step"], sum(self.by.get(n, 0.0) for n in self._names(app, what, controls).values()))

    def learn(self, app: str, what: str, controls: int, over: float, good: bool, plain: bool = True):
        """over: how far past the limit the step was, lean included. plain: the bigger model or the person showed it, so one
        time is enough; else (they only went on) it counts a little."""
        p = 1 / (1 + math.exp(-max(-30.0, min(30.0, over))))
        if good:
            move = max(STEP * (1 - p), min(CLEAR - over, 2 * MOST["step"]) if plain else 0.0)
        else:
            move = min(-STEP * p, -CLEAR - over)
        with self.lock:
            names = self._names(app, what, controls)
            for kind in ("app", "crowd", "step"):
                part = move if kind == "step" else max(-SPILL, min(SPILL, move * SHARE))
                was = self.by.pop(names[kind], 0.0)                         # put back last: the newest are kept
                self.by[names[kind]] = round(max(LEAST[kind], min(MOST[kind], was + part)), 3)
                move -= self.by[names[kind]] - was
            while len(self.by) > KEEP:
                self.by.pop(next(iter(self.by)))
            self._save()

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".handover-", suffix=".tmp")
            with os.fdopen(fd, "w") as f:
                json.dump({"version": 1, "by": self.by}, f)
            os.replace(tmp, self.path)
        except OSError:
            pass                                     # it still counts until Nova restarts
