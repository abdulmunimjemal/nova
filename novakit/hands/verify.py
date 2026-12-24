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
import re
import threading
import time
from datetime import datetime

from novakit.brain.decide import decide as dq
from novakit.safety import redact
from novakit.core import paths
from novakit.hands import capture as cap
from novakit.hands.act_state import MUTATING

LOG_DIR = paths.LOG_DIR / "runs"

COMPLETE_MEANS = ("Complete means that everything the task asks for, every part and every step, is visibly in its final "
                  "state. Something only started or halfway is not complete. Neither is a result with something wrong "
                  "left in it: duplicated, garbled or misplaced content, leftovers, placeholders, or more than was "
                  "asked.")
# No step limit: a task that stops moving gets another way to try, one after the other, each with a
# harder think (effort). Only when all of them changed nothing does Nova say so, in plain words.
RECOVERIES = 6
_HARMLESS = re.compile(r"changed since the last look|look again|is disabled|off_target_window|stale", re.I)
OTHER_WAYS = (
    "Change the way: if you used an element's id, click it by position from the picture, and the other way round.",
    "Change the way: use the keyboard (tab, return, arrows, a shortcut, the menu bar) instead of the pointer.",
    "Look at the whole picture again as if for the first time: does this control belong to the task at all? "
    "Work out what each part of the screen is for, then use another part, or the content itself.",
    "Reload the page or open it again, then start from its first state.",
    "Use another route to the same result: another page or app that does this.",
    "Think about what the user really wants and take the shortest way there that you have not tried.",
)
SAME_ROUNDS_LIMIT = 4         # the same actions this many rounds in a row: stuck, whatever the screen does

DEFAULTS = {
    "max_seconds": 0.0,              # 0: no time limit
    "max_rounds": 0,                 # 0: no limit (a number counts rounds since the last progress)
    "verify_done": True,
    "done_threshold": 0.5,
    "early_done_threshold": 0.8,     # 0 turns the early check off
    "replan_check": True,
    "replan_threshold": 0.6,
    "replan_min_area": 0.02,
    "settle_s": 0.8,
    "max_refusals": 2,
    "stream_steps": True,
    "fresh_after_stop_s": 5.0,
}

NO_CHANGE_CLICKS = {"click", "double_click", "click_xy", "right_click"}
RETURN_KEYS = {"return", "enter", "kp_enter"}


def step_sig(step) -> str:
    if not isinstance(step, dict):
        return repr(step)
    s = {k: v for k, v in step.items() if k not in ("approved", "label")}
    try:
        return json.dumps(s, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(s)


def step_desc(step) -> str:
    """A step for feedback and logs: never the text it types."""
    if not isinstance(step, dict):
        return "a step"
    do = str(step.get("do") or step.get("action") or "?")
    bits = [do]
    if step.get("id"):
        bits.append(str(step["id"]))
    if do == "type":
        bits.append(redact.chars(len(str(step.get("text") or ""))))
        if step.get("submit"):
            bits.append("then return")
    elif do == "key":
        bits.append(str(step.get("keys") or ""))
    elif do == "click_xy":
        bits.append(f"{step.get('x')},{step.get('y')}")
    elif do == "scroll":
        bits.append(str(step.get("direction") or ""))
    return " ".join(b for b in bits if b)


def presses_return(step) -> bool:
    if not isinstance(step, dict):
        return False
    do = str(step.get("do") or "")
    if do == "type" and step.get("submit"):
        return True
    return do == "key" and str(step.get("keys") or "").strip().lower() in RETURN_KEYS


def failure_message(status: str, rounds: int = 0, reason: str = "", summary: str = "") -> str:
    """What Nova says when a screen task ends without done (session.py failure_message, in spoken words)."""
    reason = " ".join(redact.redact(reason or "").split())
    if status == "refused":
        text = "I'm not allowed to do that step, so I left it there."
    elif status in ("max_rounds", "stuck"):                 # never a count of steps, never typed text
        text = "I think I'm going in circles on this one. I tried it several ways and it isn't moving. Any hint?"
    elif status == "timeout":
        text = "That took longer than the time you gave me, so I stopped."
    elif status == "stopped":
        text = "Task stopped." + (f" {summary}" if summary and summary != "stopped" else "")
    elif status == "unverified":
        text = "I'm not sure that worked: the screen doesn't show it yet." + (f" {reason}" if reason else "")
    elif status == "no_frame":
        text = "I couldn't get a fresh look at the screen after the stop, so I didn't act."
    else:
        text = "The task failed" + (f": {reason}" if reason else ".")
    return text[:300]


class TaskRun:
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
        self.recoveries = 0              # other ways tried since things last moved
        self._seen_rounds: set = set()
        self.visual = False              # working by the picture (look, inspect, clicks by position)
        self.rounds_said_not_done = 0    # done checks in a row that disagreed with the model
        self.judged = self.doubted = False   # the closing reply was checked; it was sent back once as not done yet
        self.before: list[str] = []      # what the user said just before this request ("yes, do it" says little alone)
        self.pushes = 0                  # closing replies that gave up and were sent back to work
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
        self.early_seq: int | None = None
        self.verified_p: float | None = None
        self.replans = 0
        self.replans_skipped = 0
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

    def recover(self, why: str) -> str | None:
        """Things are not moving: the next request says so with another way to try. "stuck" only when every way
        was tried."""
        self.recoveries += 1
        self._prev_actions, self._round_hist = [], []
        self._repeat_streak = self._same_rounds = self.refusals = 0
        if self.recoveries > RECOVERIES:
            return self._end("stuck")
        self.log(f"  (not moving: trying another way, {self.recoveries})")
        self.event("recover", n=self.recoveries)
        self.feedback.append(f"{why} {OTHER_WAYS[self.recoveries - 1]} Do it yourself; do not ask the user to.")
        return None

    def effort(self, normal: str) -> str:
        """The thinking effort for the next request: one step up after a second failed way, high near the end."""
        order = ["low", "medium", "high", "xhigh", "max"]
        want = "high" if self.recoveries >= 4 else "medium" if self.recoveries >= 2 else normal
        return max(normal, want, key=lambda e: order.index(e) if e in order else 0)

    def quits_unacted(self, reply: str) -> bool:
        """A reply that ends the request before anything was tried (asks them for what could be looked up, or says it
        cannot from what is in view). It is already said: a quick reply is never held for a check. True: the task goes
        on, once, and as with any give-up the smart model takes it from here."""
        if self.acted or self.pushes or getattr(self, "short_checked", False) or not self.cfg["verify_done"] \
                or self.decider is None or not (reply or "").strip():
            return False
        self.short_checked = True                       # once a request
        f = self._frame()
        got = dq.ask(self.decider, [dq.stops_short()], images=[f.jpeg] if f is not None and f.jpeg else [], log=self.log,
                     text=self._talk_text() + f"Task: {self.request}\nNothing was done on the screen yet (a web search or an opened page only looks)."
                     + self._state_text() + f"\nThe assistant's closing reply: {reply[:800]}")
        quits = {a.name: a.probability for a in got or []}.get("stops_short")
        if quits is None or quits < 0.5:
            return False
        self.pushes += 1
        self.log(f"  (the reply stops short before trying, p={quits:.2f}: going on)")
        self.feedback.append("That reply was said, but it stopped short before trying: it gave up, asked them for something, or "
                             "answered from only part of what is needed. What a task needs is usually in their apps, mail, files, "
                             "documents or other pages, or further on in this one: look there now and finish it, then say the "
                             "result in a few words, correcting the earlier reply if it was wrong.")
        return True

    def push_on(self, reply: str) -> bool:
        """The one check of a closing reply, before it is said: the fast model looks at the screen and judges whether the
        task is done and whether the reply gives up or hands back work that Nova could do. True: it is not said and the
        task goes on. False: it is said once, and nothing after it is checked again (judged)."""
        if not (self.acted or self.visual) or not self.cfg["verify_done"] or self.decider is None:
            return False
        self.judged = True
        if self.refusals or self._refused_round or self.refused_prev:
            self._end("unverified")                    # a refused step is always said, never worked around
            return False
        f = self._frame()
        if f is None or not f.jpeg:
            return False
        dead = self.no_change if self.acted and not self.done_refused_for_no_change else None
        got = dq.ask(self.decider, [dq.step_done(), dq.gives_up()], images=[f.jpeg], log=self.log,
                     text=self._talk_text() + f"Task: {self.request}\nExpected effect: the task is complete. {COMPLETE_MEANS}"
                     + self._actions_text() + self._state_text() + f"\nThe assistant's closing reply: {reply[:800]}")
        p = {a.name: a.probability for a in got or []}
        done, quits = p.get("step_done"), p.get("gives_up")
        self.verified_p = done
        if done is None or done >= float(self.cfg["done_threshold"]):
            if done is not None:
                self._end("done")
            self.event("done_check", ok=None if done is None else True, p=done)
            return False
        self.event("done_check", ok=False, p=done)
        if quits is not None and quits >= 0.5 and self.pushes < 3:
            self.pushes += 1
            way = OTHER_WAYS[min(self.pushes + self.recoveries, len(OTHER_WAYS)) - 1]
            self.log(f"  (the closing reply gives up, p={quits:.2f}: going on)")
            self.feedback.append("Not said to the user: that reply gives up or leaves them work you can do yourself. "
                                 f"{way} Go on now.")
            return True
        if not self.doubted and self.pushes < 3:       # once: after it the model, which knows more, has the last word
            self.doubted = self.done_refused_for_no_change = True
            self.log(f"  (not done yet by the screen, p={done:.2f}: looking again before saying it)")
            self.feedback.append("Not said to the user yet: the screen does not show the task as done"
                                 + (", and your last action changed nothing" if dead else "") + ". Look at it as it is now. If "
                                 "something is missing, do it. If it is done, or the user only wanted to talk, give the same closing "
                                 "reply again.")
            return True
        self._end("unverified")
        return False

    def _talk_text(self) -> str:
        return "".join(f"They said before this: {t}\n" for t in self.before)

    def _end(self, status: str) -> str:
        self.status = status
        self.event("task_end", status=status, rounds=self.rounds)
        return status

    # ------------------------------------------------------------------ stuck guard (loop.py _repeats)
    def repeats(self, step) -> bool:
        """Record an action; True when it must not run: the last two rounds ran these same actions and this
        round is starting a third copy."""
        i = len(self._turn_actions)
        sig = step_sig(step)
        self._turn_actions.append(sig)
        blocked = self._repeat_streak >= 1 and self._turn_actions == self._prev_actions[: i + 1]
        if blocked:
            self._repeat_blocked.append(step_desc(step))
        return blocked

    def _cycling(self, cycles: int) -> bool:
        """The last rounds alternate between two different action sets, `cycles` times each (A, B, A, B...)."""
        h = self._round_hist
        if len(h) < 2 * cycles:
            return False
        tail = h[-2 * cycles:]
        a, b = tail[0], tail[1]
        return a != b and all(r == (a if i % 2 == 0 else b) for i, r in enumerate(tail))

    def end_round(self) -> str | None:
        """After a round's tools ran: update the repeat streak, warn on the first repeat. Returns "stuck" when
        the round only tried to repeat itself again (every action was skipped)."""
        acts = self._turn_actions
        if not acts:
            return None
        c0, c1 = self._changes0, self._changes()
        moved = c0 is not None and c1 is not None and c1 > c0
        if acts == self._prev_actions and not moved:
            self._repeat_streak += 1
        else:
            self._repeat_streak = 0
        # Identical actions round after round end the task even when something else on screen keeps moving (a
        # page animation once let one broken click repeat 25 times).
        self._same_rounds = self._same_rounds + 1 if acts == self._prev_actions else 0
        self._prev_actions = list(acts)
        self._round_hist = (self._round_hist + [tuple(acts)])[-8:]
        if moved and tuple(acts) not in self._seen_rounds:
            self.recoveries = max(0, self.recoveries - 1)         # something new happened: things move again
        self._seen_rounds.add(tuple(acts))
        if self._same_rounds >= SAME_ROUNDS_LIMIT - 1 or self._cycling(3):
            return self.recover("The same actions keep repeating and the task is not moving.")
        if self._cycling(2) and not self._same_rounds:
            self.feedback.append("You keep alternating between the same two sets of actions, and that loop is not "
                                 "finishing the task. Do something different.")
        if self._repeat_blocked and len(self._repeat_blocked) == len(acts):
            return self.recover("You planned the same actions a third time; they were skipped.")
        if self._repeat_streak == 1:
            self.feedback.append("You ran exactly the same actions as last round and the screen did not change. "
                                 "They did not finish the task. Do something different. The same actions "
                                 "again will be skipped.")
        return None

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
            do = str((s or {}).get("do") or "") if isinstance(s, dict) else ""
            if do in MUTATING:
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
        if ring is None or t is None or not getattr(self.capturer, "running", True):
            self.mutation_t = None
            return out
        if getattr(self.capturer, "refused", None):          # private mode with nothing to show: cannot tell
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
            do = str(cmd.get("do") or "")
            if presses_return(cmd):
                out["no_change"] = (f"No visible screen change after {step_desc(cmd)}. In web pages Return may not "
                                    "submit the form: try clicking the Search or Submit button, or focus the field "
                                    "first.")
            elif do in NO_CHANGE_CLICKS:
                out["missed_click"] = True
                out["no_change"] = (f"No visible screen change after {step_desc(cmd)}. Check the target, or try a "
                                    "different control.")
        if f is not None and view_t is not None:
            later = ring.changed_after(max(view_t, t))
            out["stale_view"] = later is not None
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
        if head.startswith("Refused") or " refused" in head.lower() or head.lower().startswith("refused"):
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

    def early_start(self) -> bool:
        """At the start of the round after one that acted: judge the whole task on the settled frame while this
        round's reply streams."""
        thr = float(self.cfg["early_done_threshold"] or 0)
        self._early = None
        if not (thr and self.acted_prev and not self.refused_prev and self.decider is not None):
            return False
        if self.one_action is False:
            return False                 # goes on for a while, or wants an answer: the model says when it is done
        f = self._frame()
        if f is None or not f.jpeg:
            return False
        box = {"event": threading.Event(), "p": None, "seq": f.seq}
        self._early = box
        text = (f"Task: {self.request}\nExpected effect: everything the task asks for is complete. {COMPLETE_MEANS}"
                + self._state_text())

        def work():
            try:
                got = dq.ask(self.decider, [dq.step_done(), dq.one_action()], text=text, images=[f.jpeg],
                             log=self.log)
                p = {a.name: a.probability for a in got or []}
                if p.get("one_action") is not None:
                    self.one_action = p["one_action"] >= 0.5
                if self.one_action is not False:
                    box["p"] = p.get("step_done")
            finally:
                box["event"].set()
        threading.Thread(target=work, daemon=True, name="nova-early-done").start()
        return True

    def early_answer(self, timeout: float = dq.TIMEOUT_S + 0.5) -> float | None:
        box = self._early
        if box is None:
            return None
        box["event"].wait(timeout)
        p = box["p"]
        if p is not None:
            self.early_p, self.early_seq = p, box["seq"]
        return p

    def hold(self) -> bool:
        """Steps (and speech) of the round after an acting round wait for the early check. False: the task is
        verified complete, so they must not run."""
        if self._early is None:
            return True
        p = self.early_answer()
        thr = float(self.cfg["early_done_threshold"] or 0)
        return not (p is not None and thr and p >= thr)

    def early_done(self) -> bool:
        if self._early is None or not self._early["event"].is_set():
            return False
        p, thr = self._early["p"], float(self.cfg["early_done_threshold"] or 0)
        if p is not None and thr and p >= thr:
            self.verified_p = p
            self.event("early_done", p=p, round=self.rounds)
            self.log(f"  (early done check: p={p:.2f}, the task is complete)")
            self._end("done")
            return True
        return False

    # ------------------------------------------------------------------ done check (loop.py _verify_done)
    def check_done(self, summary: str, rounds_left: bool) -> tuple[str, float | None]:
        """The model ended its reply after acting in this exchange. Returns ("done" | "continue" |
        "unverified", p). "continue" means the feedback says why and the model should go on."""
        if not (self.acted or self.routine) or not self.cfg["verify_done"]:
            return "done", None
        if self.acted and self.no_change and not self.done_refused_for_no_change:
            self.done_refused_for_no_change = True
            self.event("done_check", ok=False, reason="no visible change after the last action")
            if rounds_left:
                self.feedback.append("You said it is done, but your last action changed nothing on screen, so it "
                                     "did not take effect. If the task was already complete before it, say so in "
                                     "one sentence; otherwise try another way.")
                return "continue", 0.0
            return self._end("unverified"), 0.0
        f = self._frame()
        if f is None or not f.jpeg:
            return "done", None             # nothing to judge (capture unavailable): the model's word stands
        if self.early_p is not None and self.early_seq is not None and self.ring is not None \
                and self.ring.changed_after(self._seq_time(self.early_seq)) is None:
            p = self.early_p                 # same settled frame the early check judged
        else:
            p = dq.probability(self.decider, dq.step_done(),
                               text=f"Task: {self.request}\nExpected effect: {summary or 'the task is complete'}. "
                               f"{COMPLETE_MEANS}" + self._actions_text()
                               + self._state_text(), images=[f.jpeg], log=self.log)
        self.verified_p = p
        if p is None:
            self.event("done_check", ok=None, reason="no verdict")
            self.log("  (done check gave no verdict; taking the model's word)")
            return "done", None
        self.log(f"  (done check: p={p:.2f})")
        if p < float(self.cfg["done_threshold"]):
            self.event("done_check", ok=False, p=p)
            if rounds_left:
                self.feedback.append(f"A quick check of the screen says the task is not done yet (p={p:.2f}). Check "
                                     "the screen and continue, or say what went wrong.")
                return "continue", p
            return self._end("unverified"), p
        self.event("done_check", ok=True, p=p)
        self._end("done")
        return "done", p

    def _seq_time(self, seq: int) -> float:
        r = self.ring
        for f in (r.latest(64) if r is not None else []):
            if f.seq == seq:
                return f.t
        return self.clock()

    # ------------------------------------------------------------------ replan (loop.py _replan_watch)
    MAX_REPLANS = 2                      # a screen that keeps changing is the task itself, not a surprise

    def watch_replan(self, request_t: float, cancel, stop: threading.Event):
        """While a round streams: an unexpected change asks needs_replan; at the threshold cancel() stops the
        round and the feedback tells the model to plan again. Runs until `stop` is set."""
        if not (self.cfg["replan_check"] and self.decider is not None and self.ring is not None and self.acted) \
                or self.replans >= self.MAX_REPLANS:
            return None
        if self._areas is None:
            self._areas = cap.ChangingAreas()
        ring, base = self.ring, self.ring.newest()

        def work():
            checked = 0
            while not stop.wait(0.1):
                f = ring.newest()
                if f is None or not f.changed or f.t <= request_t or f.seq <= checked:
                    continue
                if self.last_dispatch_t is not None and f.t - self.last_dispatch_t < 1.0:
                    continue
                checked = f.seq
                if cap.small_change(f, base, float(self.cfg["replan_min_area"])):
                    continue
                if self._areas.already(f) and self.same_elements is not None and self._same():
                    self.replans_skipped += 1
                    continue
                if not f.jpeg:
                    continue
                plan = "; ".join(self.confirmed[-6:]) or self.request
                p = dq.probability(self.decider, dq.needs_replan(),
                                   text=f"Task: {self.request}\nPlan so far: {plan}", images=[f.jpeg], log=self.log)
                if stop.is_set():
                    return
                if p is not None and p >= float(self.cfg["replan_threshold"]):
                    self.replans += 1
                    self.log(f"  (needs replan p={p:.2f}: stopping this round)")
                    self.event("replan", p=p)
                    self.feedback.append("The screen changed unexpectedly; plan again from the new screen.")
                    cancel()
                    return
        t = threading.Thread(target=work, daemon=True, name="nova-replan")
        t.start()
        return t

    def _same(self) -> bool:
        try:
            return bool(self.same_elements())
        except Exception:
            return False

    def finish(self):
        if self.status is None:
            self._end("done" if self.acted else "answered")
