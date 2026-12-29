"""StageClock: one turn's clock, from the end of speech to the first word heard.

The main loop (novakit/app/loop.py) and the turn (novakit/app/conversation.py) mark it at each stage and wrap each
place that waits; the content it sends is noted block by block, since those blocks are the part of the request the
prompt cache has not seen. Two log lines come from here, after the first word:

  (time in ms: silence 320, hearing and checks 12, screen and context 90, model 780, voice 110)
  (turn waits in ms: order 8, context read 40, road 3; new prompt in tokens: context 60, view 700, said 30)

bench/stage_bench.py --from-log reads both lines back into medians and p90s."""
from __future__ import annotations

import time
from contextlib import contextmanager

TOKEN_CHARS = 4             # about four characters a token: enough to rank the blocks, not to bill them


def stage_line(heard, marks, result, words) -> str:
    """Where a turn's time went, from the end of the silence to the first word of the answer. "" when a step is
    missing (an instant answer, a filler only)."""
    marks = marks or {}
    steps = [heard, marks.get("checked"), (result or {}).get("request_at"), (result or {}).get("first_token_at"), words]
    if any(t is None for t in steps) or steps != sorted(steps):
        return ""
    ms = [round((b - a) * 1000) for a, b in zip(steps, steps[1:])]
    end = f"silence {marks['end_ms']:.0f}, " if marks.get("end_ms") else ""
    return f"  (time in ms: {end}hearing and checks {ms[0]}, screen and context {ms[1]}, model {ms[2]}, voice {ms[3]})"


def _text_of(block) -> str:
    if isinstance(block, dict):
        if block.get("type") == "text":
            return str(block.get("text") or "")
        return ""
    return str(block or "")


class StageClock:
    """Marks, waits and new prompt blocks of one turn. Never raises from a mark; reading it is pure."""

    def __init__(self, heard: float | None = None, end_ms: float | None = None, clock=time.perf_counter):
        self.clock = clock
        self.heard = clock() if heard is None else heard
        self.end_ms = end_ms
        self.marks: dict[str, float] = {}
        self.waits: dict[str, float] = {}           # name -> ms, summed when a wait happens twice
        self.blocks: dict[str, int] = {}            # name -> tokens (estimated), summed per name

    def mark(self, name: str, t: float | None = None) -> float:
        t = self.clock() if t is None else t
        self.marks.setdefault(name, t)
        return t

    @contextmanager
    def wait(self, name: str):
        t0 = self.clock()
        try:
            yield
        finally:
            self.waits[name] = self.waits.get(name, 0.0) + (self.clock() - t0) * 1000

    def block(self, name: str, block) -> None:
        """A content block sent with this turn: its estimated size is kept under name."""
        n = len(_text_of(block))
        if n:
            self.blocks[name] = self.blocks.get(name, 0) + max(1, round(n / TOKEN_CHARS))

    def line(self, result: dict | None, words: float | None) -> str:
        """The "(time in ms: ...)" line, as it always read."""
        return stage_line(self.heard, {"checked": self.marks.get("checked"), "end_ms": self.end_ms}, result, words)

    def detail(self) -> str:
        """The waits and the new prompt blocks, largest first. "" when nothing was noted."""
        waits = ", ".join(f"{k} {round(v)}" for k, v in sorted(self.waits.items(), key=lambda kv: -kv[1]))
        blocks = ", ".join(f"{k} {v}" for k, v in sorted(self.blocks.items(), key=lambda kv: -kv[1]))
        parts = ([f"turn waits in ms: {waits}"] if waits else []) + ([f"new prompt in tokens: {blocks}"] if blocks else [])
        return f"  ({'; '.join(parts)})" if parts else ""
