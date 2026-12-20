"""How hard is this request? One decision, made beside the request, that picks the model for it.

  quick   done at once with a click, a key or a menu: the quick router may run it (novakit/brain/decide/router.py)
  normal  the fast model
  hard    the smart model (smart_model.model)

The decider is anything with ask_road(text, app) -> Ask or None. It must return at once: the answer arrives on the
Ask while the turn goes on, and the first request never waits for it. Today that is the model on this Mac
(novakit/brain/decide/questions.py), the same one that makes the quick decisions. To compare an online decision model,
add it to DECIDERS and name it in router.by. bench/road_bench.py measures any of them on the same labelled requests.

router.mode: live (the answer picks the model), compare (it is only logged) or off. A task that is getting nowhere
moves to the smart model in every mode but off: that is seen in the work, not guessed.

Why compare is the default: on 19 Dec 2026 d1-2B, on 62 requests it was never tuned on, was right when it said hard 15 of
15 times, but missed 5 hard ones, and it called 12 of 22 ordinary ones quick. What is quick is settled better by direct.py."""
from __future__ import annotations

import threading
import time
from typing import Protocol

ROADS = ("quick", "normal", "hard")
LETTERS = ("A", "B", "C")
MODES = ("live", "compare", "off")
MAX_TEXT = 600
STUCK_AFTER = 2                  # failed ways before the smart model takes over a running task

SYSTEM = """You sort one spoken request to a computer assistant by how much thinking it takes to do it well.
A quick: one small step on what is already open, like a click, a key, a menu or a scroll
B normal: ordinary help: opening and finding things, reading something out, a short message, a fact, a chat
C hard: real thinking: many steps that depend on each other, working with numbers, formulas or data, comparing
  options, planning, solving a problem, writing something long or careful, code
Judge the work, not the words: a short request can be hard and a long one can be normal.
Answer with one letter."""


class Ask:
    """One question to a decider. The answer is {"road", "p", "ms"} once it is in."""

    def __init__(self, text: str):
        self.text, self.result = text, None
        self._done = threading.Event()
        self._t0 = time.perf_counter()

    def answer(self, result: dict | None):
        if not self._done.is_set():
            self.result = result
            self._done.set()

    def wait(self, timeout: float = 0.0) -> dict | None:
        """The answer, or None when it is not in yet or there is none."""
        if not self._done.wait(max(0.0, timeout)):
            return None
        return self.result if (self.result or {}).get("road") in ROADS else None


class RoadDecider(Protocol):
    def ask_road(self, text: str, app: str = "") -> Ask | None: ...


DECIDERS = {"local": lambda nova: getattr(nova, "decider", None)}


DEFAULTS = {"enabled": True, "mode": "compare", "by": "local"}


def config(settings) -> dict:
    try:
        c = (settings.get() or {}).get("router") or {}
    except Exception:
        c = {}
    mode = str(c.get("mode") or DEFAULTS["mode"]).lower()
    return {"mode": "off" if not c.get("enabled", True) else mode if mode in MODES else DEFAULTS["mode"],
            "by": str(c.get("by") or DEFAULTS["by"])}


def validate(key: str, value) -> tuple[object, str | None]:
    low = " ".join(str(value if value is not None else "").lower().split())
    if key == "router.enabled":
        on = {"true": True, "on": True, "yes": True, "1": True, "false": False, "off": False, "no": False, "0": False}
        return (on[low], None) if low in on else (None, "router.enabled must be on or off.")
    if key == "router.mode":
        m = {"on": "live", "use it": "live", "shadow": "compare", "log": "compare", "only log": "compare",
             "none": "off", "disabled": "off"}.get(low, low)
        return (m, None) if m in MODES else (None, "router.mode must be live, compare or off.")
    if key == "router.by":
        return (low, None) if low in DECIDERS else (None, f"router.by must be one of: {', '.join(sorted(DECIDERS))}.")
    return None, f"{key} cannot be changed this way."


def prompt(text: str, app: str, tail: str) -> str:
    """What follows the cached system text: the app, the words, the template's closing part and "Answer:"."""
    t = " ".join(str(text or "").split())[:MAX_TEXT]
    return f"In front: {app or 'nothing'}\nRequest: {t}{tail.split("<think>", 1)[0]}Answer:"
