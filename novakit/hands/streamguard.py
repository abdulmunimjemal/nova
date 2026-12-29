"""Run each streamed step once, while the model is still writing the next (ported from Freefall
brain/stream_guard.py and the streaming dispatch in brain/loop.py).

StreamGuard: a reply can reach Nova twice, when a key fails and the same round is asked again on the next key.
A new attempt passes on only the text beyond what was already passed on, after checking that it starts the same
way. Tool calls get the same treatment: the k-th call of a new attempt that equals the k-th call already run is
not run again (its earlier result is reused). A new attempt that disagrees with what already ran (other words,
other steps) is a different plan: the guard says so (`diverged`) and the round stops, so the model looks again
instead of running half of two plans.

StepParser and StreamedAct: the act tool's input streams as JSON (eager input streaming). Each complete step
object is dispatched as soon as its closing brace arrives, in order, by one worker; steps that complete while a
batch runs go out together as the next batch (one screen read per batch, not per step). Only safe steps go
early: a step aimed at an element id, or any step once the app is known; the first step that is not safe holds
itself and everything after it until the tool call is complete. A failed or stopped batch stops the rest.
"""
from __future__ import annotations

import json
import threading

from novakit.hands import act_result
from novakit.hands import actgrammar_space as AGS

SKIPPED_REPEAT = "Skipped: you already ran exactly these actions twice without progress. Do something different."


def step_list(steps):
    """An act call's steps as a list; the model sometimes sends them as a JSON string. None when unreadable."""
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            return None
    return steps if isinstance(steps, list) else None


class StreamGuard:
    def __init__(self):
        self.text = ""              # what was passed on
        self.attempt = 0
        self._got = ""              # this attempt's text so far
        self.diverged: str | None = None
        self.tools: list[tuple[str, str]] = []      # (name, canonical input) of tool calls already run
        self._attempt_tools = 0                     # tool calls seen in the current attempt

    def feed(self, chunk: str) -> str:
        """The new text to pass on ("" when the chunk adds nothing yet)."""
        if self.diverged is not None:
            return ""
        self._got += chunk
        n = len(self.text)
        if self._got[:n] != self.text[:len(self._got)]:
            return self._stop("the model started its reply over with different words")
        if len(self._got) <= n:
            return ""
        new, self.text = self._got[n:], self._got
        return new

    def new_attempt(self):
        """The round is being asked again (another key): text and tools must agree with what already ran."""
        self.attempt += 1
        self._got = ""
        self._attempt_tools = 0

    def _stop(self, why: str) -> str:
        self.diverged = why
        return ""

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
                    self.steps_depth = None       # the step list closed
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


def safe_early(step, app_known: bool) -> bool:
    """A step that may run before the rest of the call is written: aimed at an element id (its app is in the id),
    a click by position or a wait, or any plain step once the app is known. A window step always needs the app."""
    if not isinstance(step, dict):
        return False
    do = str(step.get("do") or step.get("action") or "")
    if do != "window" and (str(step.get("id") or "")[:1] in ("w", "e") or do in ("click_xy", "wait")):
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
        self.outputs: list[act_result.ActResult] = []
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
        self.outputs.append(out)
        if out.failed:
            self.stopped = True

    def finish(self, final_input: dict) -> act_result.ActResult:
        """The call is complete: wait for the running batch, run whatever is left, combine the results."""
        with self._cv:
            self._closed = True
            self._cv.notify_all()
            while self._busy:
                self._cv.wait(0.05)
        if self._worker is not None:
            self._worker.join(timeout=0.1)
        steps = step_list(AGS.with_then(final_input or {}).get("steps"))
        if steps is not None:
            if steps[: self.sent] != self.steps[: self.sent] and self.log:
                self.log("  (streamed steps differ from the final call; ran the streamed ones)")
            self.steps = list(steps) if len(steps) >= self.sent else self.steps
        app = str((final_input or {}).get("app") or self.parser.app or "")
        rest = self.steps[self.sent:]
        if rest and not self.stopped and not self.interrupted() and self.hold():
            self._run(rest, app, final=True)
        elif rest and self.outputs:
            self.outputs.append(act_result.note("not_run", f"Not run: the remaining {len(rest)} "
                                                f"step{'s' if len(rest) != 1 else ''} (an earlier step failed or the "
                                                "task was stopped)."))
        return self.combined()

    def close(self):
        """The round was cancelled: run nothing more (a batch already running finishes)."""
        with self._cv:
            self._closed = True
            self.stopped = True
            self._cv.notify_all()

    def combined(self) -> act_result.ActResult:
        if not self.outputs:
            return act_result.note("not_run", SKIPPED_REPEAT if self.skipped else "Not run: nothing to do.")
        return act_result.combine(self.outputs, len(self.skipped))
