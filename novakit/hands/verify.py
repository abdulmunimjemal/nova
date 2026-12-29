"""Planning and verification for one spoken request that works on the screen (ported from Freefall brain/loop.py
and server/session.py, server/dispatch.py).

One TaskRun per exchange. Nova's rounds (one model reply and its tool calls) stand in for Freefall's turns.
- Limits: no time limit by default (max_seconds 0; a task runs until it is done, 18 Dec: twenty tasks had been
  cut at 120 s). The round cap counts rounds since the last progress (a checklist item done, see work_task), so a
  long checklist never runs out of rounds while a task that goes nowhere still ends; max_total_rounds is the
  outer bound. Plain reasons when they end it.
- Stuck guard: the same actions as the last round, on an unchanged screen, get a warning; a third copy is
  skipped, and a round that only tried to repeat itself ends the task as stuck.
- Settle: after acting, wait (up to 1.5 s) for a captured frame that changed after the action. A click or a
  Return that changed nothing is reported to the model, and a "done" written after it is refused once.
- Early done check: after a round that acted, the fast model judges the whole task on the settled frame while
  the next round starts; the next round's steps and speech wait for that answer, and at 0.8 or more the task
  ends verified without that round running anything.
- Done check: one, before the closing reply is said (push_on). The fast model judges the frame, the talk before it and
  the reply. A reply that gives up too early is not said and the task goes on; a task that does not look done is looked
  at once more. What is said ends the task.
- Replan: while a round streams, an unexpected screen change (not right after Nova's own action, not small,
  not an area that was already changing) is put to the fast model; at 0.6 or more the round stops and the
  model plans again from the new screen.
- Refusal limit: after a refused step the model may try twice more; a third refusal in a row stops the task.
- Run logs: one JSONL line per event, only when the run-logs setting is on (off by default). Typed text and
  keys never reach them.
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from novakit.safety import redact
from novakit.core import paths
from novakit.hands.act_state import MUTATING
from novakit.hands.verify_done import TaskRunDone
from novakit.hands.verify_push import TaskRunPush
from novakit.hands.verify_steps import DEFAULTS, NO_CHANGE_CLICKS, _HARMLESS, presses_return, step_desc

LOG_DIR = paths.LOG_DIR / "runs"


class TaskRun(TaskRunPush, TaskRunDone):
    def __init__(self, request: str, cfg: dict | None = None, decider=None, capturer=None, clock=time.monotonic,
                 log=None, run_logs: bool = False, app_state=lambda: "", same_elements=None):
        self.request = " ".join(str(request or "").split())[:1000]
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.decider, self.capturer, self.clock = decider, capturer, clock
        self.log = log or (lambda *_: None)
        self.run_logs = run_logs
        self.app_state, self.same_elements = app_state, same_elements
        self.t0 = clock()
        self.screen_t0: float | None = None
        self.rounds = 0
        self.progress_round = 0          # the round of the last progress (a checklist item done)
        self.status: str | None = None
        self.feedback: list[str] = []
        self.confirmed: list[str] = []     # what ran, as plain descriptions (replan context)
        # stuck guard
        self._turn_actions: list[str] = []
        self._prev_actions: list[str] = []
        self._repeat_streak = 0
        self._same_rounds = 0
        self._round_hist: list[tuple] = []   # each round's actions: an A, B, A, B loop is stuck too
        self._repeat_blocked: list[str] = []
        self._changes0 = None
        self._changes_after_act = None   # the screen's change count when the last acting round ended (end_round)
        self.recoveries = 0              # other ways tried since things last moved
        self._seen_rounds: set = set()
        self.visual = False              # working by the picture (look, inspect, clicks by position)
        self.rounds_said_not_done = 0    # done checks in a row that disagreed with the model
        self.judged = self.doubted = False   # the closing reply was checked; it was sent back once as not done yet
        self.before: list[str] = []      # what the user said just before this request ("yes, do it" says little alone)
        self.pushes = 0                  # closing replies that gave up and were sent back to work
        self.short_checked = False       # quits_unacted asked once for this request
        self.on_screen = False           # the task works on the screen: later rounds say only their closing reply
        self.last_shot = None            # the picture sent back after the last act (screen_run.with_picture)
        # checklist (work_task plan, screen_run.checklist_left)
        self.checklist = False
        self.work_task: int | None = None    # the working task this request became
        self.nudges = 0
        self.nudged_at_done: int | None = None
        self.one_action: bool | None = None   # the fast model's word on the request; None: not asked yet
        self._late_s = 0.0               # how late this screen answers an action, learned as the task goes
        self._seen_t: float | None = None
        self._late_window = (None, None, None)
        self.wait_s = 0.0                # a wait at the end of a batch: how long the settle may take
        # refusals
        self.refusals = 0
        self._refused_round = False
        # settle
        self.last_dispatch_t: float | None = None
        self.mutation_t: float | None = None
        self.last_mutating: dict | None = None
        self.no_change: str | None = None
        self.acted = False               # any mutating step in this exchange
        self.opened: list[str] = []      # apps and pages opened in this exchange
        self.routine = ""                # a saved skill this request runs (its steps), for the done check
        self.acted_round = False         # in the current round
        self.acted_prev = False          # in the round before it (the early check judges that one)
        self.refused_prev = False
        self.done_refused_for_no_change = False
        # early done
        self._early: dict | None = None
        self.early_p: float | None = None
        self.early_t: float | None = None     # when the frame the early check judged was captured
        self.verified_p: float | None = None
        self.replans = 0
        self._areas = None

    # ------------------------------------------------------------------ helpers
    @property
    def ring(self):
        return getattr(self.capturer, "ring", None)

    def _changes(self):
        r = self.ring
        return getattr(r, "changes", None) if r is not None else None

    def event(self, kind: str, **fields):
        if not self.run_logs:
            return
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            row = {"ts": datetime.now().isoformat(timespec="milliseconds"), "kind": kind,
                   **{k: (redact.log_line(v) if isinstance(v, str) else v) for k, v in fields.items()}}
            with open(LOG_DIR / f"{datetime.now():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def take_feedback(self) -> list[str]:
        out, self.feedback = self.feedback, []
        return out

    # ------------------------------------------------------------------ limits
    def screen_started(self):
        """The first screen tool of this exchange: the task clock starts and capture starts watching."""
        if self.screen_t0 is None:
            self.screen_t0 = self.clock()
            self.event("task_start", request=self.request)
        if self.capturer is not None:
            try:
                self.capturer.start()
            except Exception:
                pass

    def begin_round(self) -> str | None:
        """Start a round. Returns a status that ends the task (timeout, max_rounds) or None."""
        limit = float(self.cfg.get("max_seconds") or 0)
        if limit > 0 and self.screen_t0 is not None and self.clock() - self.screen_t0 > limit:
            return self._end("timeout")
        most = int(self.cfg.get("max_rounds") or 0)
        if most > 0 and self.rounds - self.progress_round >= most:
            return self._end("max_rounds")
        self.rounds += 1
        self._turn_actions, self._repeat_blocked = [], []
        self._changes0 = self._changes()
        self.acted_prev, self.refused_prev = self.acted_round, self._refused_round   # for the early check
        self.acted_round = False
        self._refused_round = False
        return None

    def note_progress(self):
        """A checklist item was finished: the counts start again from here."""
        self.progress_round = self.rounds
        self.recoveries = self.pushes = 0


    # ------------------------------------------------------------------ dispatch and settle (loop.py _settle)
    def changed_since(self, t: float, seconds: float = 0.0) -> bool | None:
        """Did the screen change after `t` (waits up to `seconds` for it)? None when nothing can tell: no capture,
        private mode, or no look at the screen since."""
        ring, c = self.ring, self.capturer
        if ring is None or not getattr(c, "running", True) or getattr(c, "refused", None):
            return None
        if (ring.last_changed_t or 0.0) > t:
            return True
        if seconds > 0:
            hurry = getattr(c, "hurry", None)
            if hurry is not None:
                hurry()
            if ring.wait_change_after(t, seconds) is not None:
                return True
        f = ring.newest()
        return False if f is not None and max(f.t, f.meta.get("verified_t", f.t)) > t else None

    def note_dispatch(self, steps):
        now = self.clock()
        if self._seen_t is not None:                    # what moved since the last picture: _learn_lateness
            self._late_window, self._seen_t = (self.last_dispatch_t, self._seen_t, now), None
        self.last_dispatch_t = now
        for s in steps or []:
            if isinstance(s, dict) and str(s.get("do") or "") in MUTATING:
                self.acted = self.acted_round = True
                self.last_mutating = s
                if self.mutation_t is None:
                    self.mutation_t = now
                self.confirmed = (self.confirmed + [step_desc(s)])[-12:]
        self.event("dispatch", steps=[step_desc(s) for s in steps or []])

    def note_done_dispatch(self):
        self.last_dispatch_t = self.clock()

    def _learn_lateness(self) -> None:
        """Changes seen while the model was deciding, after the picture it decided from: how long after the action
        they came. A screen that never stops moving teaches nothing."""
        ring, (began, seen, until) = self.ring, self._late_window
        self._late_window = (None, None, None)
        if began is None or seen is None or ring is None:
            return
        late = [f.t - began for f in ring.latest(64) if f.changed and seen < f.t < until]
        if 0 < len(late) <= 3 and max(late) <= 2.0:
            self._late_s = max(self._late_s, min(max(late) + 0.1, 1.2))

    def settle(self, view_t: float | None = None) -> dict:
        """After an act call: wait (bounded) until a frame shows a reaction to it. Returns {no_change: feedback
        or None, stale_view: a changed frame arrived after the act's text view was read, missed_click: what changed
        nothing was a click}."""
        out = {"no_change": None, "stale_view": False, "missed_click": False}
        ring, t = self.ring, self.mutation_t
        if ring is None or t is None or not getattr(self.capturer, "running", True) \
                or getattr(self.capturer, "refused", None):          # private mode with nothing to show: cannot tell
            self.mutation_t = None
            return out
        wait, self.wait_s = self.wait_s, 0.0
        left = max(float(self.cfg["settle_s"]), wait) - (self.clock() - (self.last_dispatch_t or t))
        f = ring.changed_after(t) or (ring.wait_change_after(t, max(0.0, left)) if left > 0 else None)
        # Until the screen is still: a short pause, longer when the model asked to wait (the other side's move).
        # How late this screen answers is learned from it: a change that came after the last pictures went out (another
        # player's move, a list that fills in) is waited for from then on.
        self._learn_lateness()
        began = self.last_dispatch_t or t
        quiet, end = (0.45 if wait else 0.12), time.monotonic() + max(0.0, min(left, wait or 1.0))
        while f is not None and float(self.cfg["settle_s"]) > 0 and time.monotonic() < end:
            due = began + self._late_s - self.clock()
            later = ring.wait_change_after(f.t, max(quiet, due))
            if later is None:
                break
            f = later
        self._seen_t = self.clock()
        cmd = self.last_mutating
        if f is None and cmd is not None:
            if presses_return(cmd):
                out["no_change"] = (f"No visible screen change after {step_desc(cmd)}. In web pages Return may not "
                                    "submit the form: try clicking the Search or Submit button, or focus the field "
                                    "first.")
            elif str(cmd.get("do") or "") in NO_CHANGE_CLICKS:
                out["missed_click"] = True
                out["no_change"] = (f"No visible screen change after {step_desc(cmd)}. Check the target, or try a "
                                    "different control.")
        if f is not None:
            out["reacted_t"] = f.t                     # the first frame that showed a reaction (StepClock)
        if f is not None and view_t is not None:
            out["stale_view"] = ring.changed_after(max(view_t, t)) is not None
        self.no_change = out["no_change"]
        if out["no_change"]:
            self.done_refused_for_no_change = False
            self.event("no_change", step=step_desc(cmd))
        self.mutation_t, self.last_mutating = None, None
        return out

    # ------------------------------------------------------------------ refusals (dispatch.py MAX_RECOVERIES)
    def refusal(self, out) -> str | None:
        """Count refused act results in a row. Returns "refused" when the task must stop."""
        head = str(out).split("\n\nNow:\n", 1)[0]
        low = head.lower()
        if low.startswith("refused") or " refused" in low:
            self._refused_round = True
            self.refusals += 1
            if self.refusals > int(self.cfg["max_refusals"]):
                # A changed screen or a greyed-out control: another way. Refused for safety: it ends here, never
                # a push to get around it.
                return self.recover("Your steps keep missing.") if _HARMLESS.search(head) else self._end("refused")
            return None
        if head.startswith("Done"):
            self.refusals = 0
        return None

    # ------------------------------------------------------------------ early done check (loop.py _early_done)
    def _frame(self):
        r = self.ring
        return r.newest() if r is not None else None

    def note_open(self, what: str):
        """An app or page opened (open_app, browser open, open_url): listed for the done check."""
        if what and what not in self.opened:
            self.opened = (self.opened + [what])[-12:]

    def note_routine(self, body: str):
        """The request runs a saved skill: its steps are what done means, and the done check runs even when
        the steps only open apps and pages."""
        self.routine = (body or "")[:1200]

    def _actions_text(self) -> str:
        """What ran: screen actions (clicks, typing, keys, scrolls) and apps and pages opened. A step the task
        asks for that is missing here, such as a scroll or opening a page, did not happen."""
        out = ""
        if self.routine:
            out += f"\nThe request runs this saved routine; done means every step of it: {self.routine}"
        if self.confirmed:
            out += "\nScreen actions that ran: " + "; ".join(self.confirmed[-12:]) + "."
        if self.opened:
            out += "\nApps and pages opened: " + "; ".join(self.opened) + "."
        if out:
            out += " A step the task asks for that is not listed here did not happen."
        return out

    def _state_text(self) -> str:
        try:
            s = self.app_state() or ""
        except Exception:
            s = ""
        return f"\nApp state from accessibility (untrusted app text): {s[:1500]}" if s else ""


    # ------------------------------------------------------------------ replan (loop.py _replan_watch)
    MAX_REPLANS = 2                      # a screen that keeps changing is the task itself, not a surprise


