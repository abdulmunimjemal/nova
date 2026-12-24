"""Run each streamed step once, while the model is still writing the next (ported from Freefall
brain/stream_guard.py and the streaming dispatch in brain/loop.py).

StreamGuard: a reply can reach Nova twice, when a key fails and the same round is asked again on the next key.
The guard passes on text and tool calls in order and once:
- a chunk already passed on (same offset, same text) is dropped; one that arrives ahead of a gap waits;
- a new attempt passes on only what lies beyond what already ran, after checking it starts the same way;
- a new attempt that disagrees with what already ran (other words, other steps) is a different plan: the guard
  says so (`diverged`) and the round stops, so the model looks again instead of running half of two plans.
Tool calls get the same treatment: the k-th call of a new attempt that equals the k-th call already run is not
run again (its earlier result is reused); a different one diverges.

StepParser and StreamedAct: the act tool's input streams as JSON (eager input streaming). Each complete step
object is dispatched as soon as its closing brace arrives, in order, by one worker; steps that complete while a
batch runs go out together as the next batch (one screen read per batch, not per step). Only safe steps go
early: a step aimed at an element id, or any step once the app is known; the first step that is not safe holds
itself and everything after it until the tool call is complete. A failed or stopped batch stops the rest.
"""
from __future__ import annotations

import json
import re
import threading

from novakit.hands import actgrammar

MAX_PENDING = 256


class Delta(str):
    """Text plus its offset in the reply and the attempt it belongs to."""

    def __new__(cls, text: str, offset: int, attempt: int = 0):
        s = super().__new__(cls, text)
        s.offset, s.attempt = offset, attempt
        return s


class StreamGuard:
    def __init__(self):
        self.text = ""              # what was passed on
        self.attempt = 0
        self._got = ""              # this attempt's text, contiguous from offset 0
        self._pending: dict[int, str] = {}
        self.repeats = self.reordered = self.restarts = 0
        self.diverged: str | None = None
        self.tools: list[tuple[str, str]] = []      # (name, canonical input) of tool calls already run
        self._attempt_tools = 0                     # tool calls seen in the current attempt

    # ---- text ------------------------------------------------------------------------------
    def feed(self, chunk) -> str:
        """The new text to pass on ("" when the chunk adds nothing yet)."""
        if self.diverged is not None:
            return ""
        if not isinstance(chunk, Delta):
            self._got += chunk
            return self._emit()
        if chunk.attempt < self.attempt:
            self.repeats += 1
            return ""
        if chunk.attempt > self.attempt:
            self.new_attempt(chunk.attempt)
        o, s = chunk.offset, str(chunk)
        if o < 0:
            return self._stop("a chunk with a negative offset")
        end, have = o + len(s), len(self._got)
        if end <= have:
            if self._got[o:end] != s:
                return self._stop("the same part of the reply arrived with different text")
            self.repeats += 1
            return ""
        if o > have:
            if self._pending.get(o, s) != s:
                return self._stop("the same part of the reply arrived with different text")
            if o in self._pending:
                self.repeats += 1
                return ""
            if len(self._pending) >= MAX_PENDING:
                return self._stop("too many chunks out of order")
            self._pending[o] = s
            self.reordered += 1
            return ""
        if self._got[o:] != s[: have - o]:
            return self._stop("the same part of the reply arrived with different text")
        self._got += s[have - o:]
        self._drain()
        return self._emit()

    def new_attempt(self, attempt: int | None = None):
        """The round is being asked again (another key): text and tools must agree with what already ran."""
        self.attempt = self.attempt + 1 if attempt is None else attempt
        self.restarts += 1
        self._got = ""
        self._pending.clear()
        self._attempt_tools = 0

    def _drain(self):
        while self._pending:
            have = len(self._got)
            ready = [o for o in self._pending if o <= have]
            if not ready:
                return
            for o in sorted(ready):
                s = self._pending.pop(o)
                if o + len(s) <= len(self._got):
                    if self._got[o: o + len(s)] != s:
                        self._stop("the same part of the reply arrived with different text")
                        return
                    continue
                if self._got[o:] != s[: len(self._got) - o]:
                    self._stop("the same part of the reply arrived with different text")
                    return
                self._got += s[len(self._got) - o:]

    def _emit(self) -> str:
        if self.diverged is not None:
            return ""
        n = len(self.text)
        if len(self._got) <= n:
            if self.text[: len(self._got)] != self._got:
                return self._stop("the model started its reply over with different words")
            return ""
        if self._got[:n] != self.text:
            return self._stop("the model started its reply over with different words")
        new = self._got[n:]
        self.text = self._got
        return new

    def _stop(self, why: str) -> str:
        self.diverged = why
        self._pending.clear()
        return ""

    # ---- tool calls ------------------------------------------------------------------------
    def tool(self, name: str, inp) -> tuple[str, int]:
        """("run", k) for a new call, ("skip", k) for the k-th call that already ran in an earlier attempt,
        ("diverged", k) when a new attempt plans a different call where one already ran."""
        if self.diverged is not None:
            return "diverged", -1
        try:
            sig = (name, json.dumps(inp, sort_keys=True, ensure_ascii=False))
        except (TypeError, ValueError):
            sig = (name, repr(inp))
        k = self._attempt_tools
        self._attempt_tools += 1
        if k < len(self.tools):
            if self.tools[k] == sig:
                self.repeats += 1
                return "skip", k
            self._stop("the model started its reply over with different steps")
            return "diverged", k
        self.tools.append(sig)
        return "run", k


# ------------------------------------------------------------------ incremental act input
STEP_LISTS = ("steps", "then")      # an act call's step lists, run in this order


class StepParser:
    """Feeds the act tool's partial JSON; returns each complete step object of "steps" and then "then" as it
    closes."""

    def __init__(self):
        self.buf = ""
        self.i = 0
        self.stack: list[str] = []        # "{" / "["
        self.in_str = self.esc = False
        self.str_start = -1
        self.key = None                   # last key read at the top level
        self.expect_key = False
        self.steps_depth = None           # depth of the steps array once entered
        self.obj_start = -1
        self.app: str | None = None
        self.steps_closed = False
        self.bad = False

    def feed(self, chunk: str) -> list[dict]:
        out = []
        self.buf += chunk or ""
        while self.i < len(self.buf):
            c = self.buf[self.i]
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif c == "\\":
                    self.esc = True
                elif c == '"':
                    self.in_str = False
                    self._string_done(self.buf[self.str_start: self.i + 1])
                self.i += 1
                continue
            if c == '"':
                self.in_str, self.str_start = True, self.i
            elif c in "{[":
                if c == "[" and len(self.stack) == 1 and self.key in STEP_LISTS and not self.expect_key:
                    self.steps_depth = 2          # inside the steps array the stack is ["{", "["]
                if c == "{" and self.steps_depth is not None and len(self.stack) == self.steps_depth:
                    self.obj_start = self.i       # a step object directly inside the steps array
                self.stack.append(c)
                if c == "{" and len(self.stack) == 1:
                    self.expect_key = True
            elif c in "}]":
                if not self.stack:
                    self.bad = True
                    return out
                self.stack.pop()
                if c == "}" and self.obj_start >= 0 and self.steps_depth is not None \
                        and len(self.stack) == self.steps_depth:
                    try:
                        step = json.loads(self.buf[self.obj_start: self.i + 1])
                        out.append(step)
                    except ValueError:
                        self.bad = True
                    self.obj_start = -1
                if c == "]" and self.steps_depth is not None and len(self.stack) == self.steps_depth - 1:
                    self.steps_closed = True
                    self.steps_depth = None
            elif c == "," and len(self.stack) == 1:
                self.expect_key = True
            elif c == ":" and len(self.stack) == 1:
                self.expect_key = False
            self.i += 1
        return out

    def _string_done(self, raw: str):
        if len(self.stack) != 1:
            return
        try:
            s = json.loads(raw)
        except ValueError:
            return
        if self.expect_key:
            self.key = s
        elif self.key == "app":
            self.app = s


_FAIL = re.compile(r"^(?:Stopped|Refused|Needs a spoken yes|Not run|Skipped|Error)|could not|CHECK FAILED|"
                   r"instead of what I typed|\brefused\b|unknown step|not available", re.I | re.M)


def failed(out) -> bool:
    head = str(out).split("\n\nNow:\n", 1)[0]
    return bool(_FAIL.search(head))


def safe_early(step, app_known: bool) -> bool:
    """A step that may run before the rest of the call is written: aimed at an element id (its app is in the id),
    or any plain step once the app is known."""
    if not isinstance(step, dict):
        return False
    do = str(step.get("do") or step.get("action") or "")
    if do in ("window",):
        return app_known
    if str(step.get("id") or "")[:1] in ("w", "e"):
        return True
    if do in ("click_xy", "wait"):
        return True
    return app_known


class StreamedAct:
    """Dispatches one act call's steps while the model writes the rest. `run_batch(steps, app, final)` runs a
    batch and returns the act text. `hold()` blocks until steps may run and returns False when they must not
    (an early done check said the task is complete). `skip(step)` is the stuck guard: True to skip the step."""

    def __init__(self, run_batch, hold=lambda: True, skip=lambda step: False, interrupted=lambda: False, log=None):
        self.run_batch, self.hold, self.skip, self.interrupted, self.log = run_batch, hold, skip, interrupted, log
        self.parser = StepParser()
        self.steps: list = []           # parsed so far
        self.sent = 0                   # steps handed to a batch (or skipped)
        self.outputs: list[str] = []
        self.skipped: list = []
        self.stopped = False
        self.early_batches = 0
        self._cv = threading.Condition()
        self._busy = False
        self._worker: threading.Thread | None = None
        self._closed = False

    def feed(self, partial_json: str):
        new = self.parser.feed(partial_json)
        if self.parser.bad:
            return
        if new:
            with self._cv:
                self.steps.extend(new)
                self._cv.notify_all()
            self._kick()

    def _ready(self) -> list:
        """The contiguous run of steps after `sent` that may go now."""
        app_known = self.parser.app is not None
        out = []
        for s in self.steps[self.sent:]:
            if not safe_early(s, app_known):
                break
            out.append(s)
        return out

    def _kick(self):
        if self._worker is None and not self._closed:
            self._worker = threading.Thread(target=self._work, daemon=True, name="nova-streamed-act")
            self._worker.start()

    def _work(self):
        while True:
            with self._cv:
                if self._closed or self.stopped:
                    return
                batch = self._ready()
                if not batch:
                    self._cv.wait(0.05)
                    if self._closed:
                        return
                    continue
                self._busy = True
            try:
                if not self.hold() or self.interrupted():
                    with self._cv:
                        self.stopped = True
                    return
                self._run(batch, self.parser.app or "", final=False)
                self.early_batches += 1
            finally:
                with self._cv:
                    self._busy = False
                    self._cv.notify_all()

    def _run(self, batch, app, final):
        keep = []
        for s in batch:
            if self.skip(s):
                self.skipped.append(s)
            else:
                keep.append(s)
        with self._cv:
            self.sent += len(batch)
        if not keep:
            return
        out = self.run_batch(keep, app, final)
        self.outputs.append(str(out))
        if failed(out):
            self.stopped = True

    def finish(self, final_input: dict) -> str:
        """The call is complete: wait for the running batch, run whatever is left, combine the results."""
        with self._cv:
            self._closed = True
            self._cv.notify_all()
            while self._busy:
                self._cv.wait(0.05)
        if self._worker is not None:
            self._worker.join(timeout=0.1)
        steps = actgrammar.with_then(final_input or {}).get("steps")
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except ValueError:
                steps = None
        if isinstance(steps, list):
            if steps[: self.sent] != self.steps[: self.sent] and self.log:
                self.log("  (streamed steps differ from the final call; ran the streamed ones)")
            self.steps = list(steps) if len(steps) >= self.sent else self.steps
        app = str((final_input or {}).get("app") or self.parser.app or "")
        rest = self.steps[self.sent:]
        if rest and not self.stopped and not self.interrupted() and self.hold():
            self._run(rest, app, final=True)
        elif rest and self.outputs:
            self.outputs.append(f"Not run: the remaining {len(rest)} step{'s' if len(rest) != 1 else ''} "
                                "(an earlier step failed or the task was stopped).")
        return self.combined()

    def close(self):
        """The round was cancelled: run nothing more (a batch already running finishes)."""
        with self._cv:
            self._closed = True
            self.stopped = True
            self._cv.notify_all()

    def combined(self) -> str:
        if not self.outputs:
            if self.skipped:
                return ("Skipped: you already ran exactly these actions twice without progress. Do something "
                        "different, or tell the user what is blocking you.")
            return "Not run: nothing to do."
        if len(self.outputs) == 1 and not self.skipped:
            return self.outputs[0]
        heads, view = [], ""
        for o in self.outputs:
            head, _, now = o.partition("\n\nNow:\n")
            heads.append(head.removeprefix("Done: "))
            view = now or view
        if self.skipped:
            heads.append(f"skipped {len(self.skipped)} repeated step{'s' if len(self.skipped) != 1 else ''}")
        first = self.outputs[0]
        lead = "Done: " if first.startswith("Done: ") else ""
        return lead + "; ".join(h for h in heads if h) + (f"\n\nNow:\n{view}" if view else "")
