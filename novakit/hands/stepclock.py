"""StepClock: where one screen step's time goes, from the last input it sent to the model's next call written.

A step is one act call (all its streamed batches). The hands mark when the last input went out, when the screen
answered and when it stood still, and each read of the view; the turn marks when the results were ready; the model
stream marks when the next request was built and sent, its first output and the next call written. The line lists
the marks in the order they really happened, each with the time since the one before, so a wait that sits in the
wrong place shows where it is:

  (step time in ms: before input 900, page wait 400, view read 2, reaction 30, settled 120, results ready 4, request built
   12, sent 0, model 750, call written 280)

"before input" is the time from the act call starting to run (the checks and the safety gate) to its last input.

Marks are time.monotonic() seconds (the screen capture's frames use the same clock). bench/stage_bench.py --from-log
reads the line back."""
from __future__ import annotations

import time

NAMES = {"acted": "acted", "reacted": "reaction", "still": "still", "page_wait": "page wait", "downloads": "downloads", "view": "view read",
         "view_again": "view read again", "settled": "settled", "ready": "results ready", "built": "request built",
         "sent": "sent", "first_out": "model", "written": "call written"}
ENDS = "written"            # the mark that completes a step


class StepClock:
    """Marks of one step. Hands marks may repeat (a later batch acts again); the line starts at the last input sent.
    Never raises from a mark."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.events: list[tuple[str, float]] = []
        self.done = False

    def mark(self, name: str, t: float | None = None) -> None:
        if self.done:
            return
        self.events.append((name, self.clock() if t is None else t))

    def sent_back(self) -> bool:
        """The step's results are on their way to the model (marked ready), and it is not finished."""
        return not self.done and any(n == "ready" for n, _ in self.events)

    def start(self) -> float | None:
        """When the last input of the step went out, or None: the step sent nothing."""
        ts = [t for n, t in self.events if n == "acted"]
        return max(ts) if ts else None

    def parts(self) -> list[tuple[str, float]]:
        """(name, ms since the mark before) for every mark after the last input, in time order; a mark of a kind
        already listed (a second reaction) is left out unless it is a view read, which counts each time."""
        t0 = self.start()
        if t0 is None:
            return []
        begun = [t for n, t in self.events if n == "begun" and t <= t0]
        out, seen, last = ([("before input", round((t0 - begun[0]) * 1000))] if begun else []), set(), t0
        for name, t in sorted((e for e in self.events if e[1] >= t0 and e[0] not in ("acted", "begun")),
                              key=lambda e: e[1]):
            if name in seen and name not in ("view", "view_again"):
                continue
            seen.add(name)
            label = NAMES.get(name, name)
            if name == "view" and any(n == "view read" for n, _ in out):
                label = NAMES["view_again"]
            out.append((label, round((t - last) * 1000)))
            last = t
        return out

    def line(self) -> str:
        """The step's log line, once it is complete (the next call written); "" before that or without an input."""
        names = [n for n, _ in self.events]
        if ENDS not in names or self.start() is None:
            return ""
        return "  (step time in ms: " + ", ".join(f"{n} {ms}" for n, ms in self.parts()) + ")"

    def finish(self) -> str:
        """The line, and no more marks after it (the next act call starts a new clock)."""
        line = self.line()
        self.done = True
        return line


def mark(owner, name: str, t: float | None = None) -> None:
    """Mark the step clock an object carries (the hands, the brain), when it has one."""
    c = getattr(owner, "step_clock", None)
    if c is not None:
        try:
            c.mark(name, t)
        except Exception:
            pass
