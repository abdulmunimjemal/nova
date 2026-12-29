"""Pushing a task on: recovering from a stall, noticing an unacted reply, repeated steps and cycles, and what to say at the end of a round."""
from __future__ import annotations

from novakit.brain.decide import decide as dq
from novakit.hands.verify_steps import (
    COMPLETE_MEANS,
    OTHER_WAYS,
    RECOVERIES,
    SAME_ROUNDS_LIMIT,
    VERY_UNLIKELY,
    step_desc,
    step_sig,
)


class TaskRunPush:
    """Pushing a task on: recovering from a stall, noticing an unacted reply, repeated steps and cycles, and what to say at the end of a round."""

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
        if self.acted or self.pushes or self.short_checked or not self.cfg["verify_done"] \
                or self.decider is None or not (reply or "").strip():
            return False
        self.short_checked = True                       # once a request
        f = self._frame()
        got = dq.ask(self.decider, [dq.question("stops_short")], images=[f.jpeg] if f is not None and f.jpeg else [], log=self.log,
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
        got = dq.ask(self.decider, [dq.question("step_done"), dq.question("gives_up")], images=[f.jpeg], log=self.log,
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
            if done < VERY_UNLIKELY:
                self.log(f"  (the screen shows almost nothing of the task, p={done:.2f}: fixing what is missing)")
                self.feedback.append(
                    "Not said to the user: the check looked at the screen as it is now and found the task very unlikely "
                    "to be done" + (", and your last action changed nothing" if dead else "") + "."
                    + (self._actions_text() or "") + " Do not start the task again and do not undo what is already in place: "
                    "compare the screen with each part of the request and do only the part that is missing or wrong. If "
                    "everything is there, give the same closing reply again.")
                return True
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
        same = acts == self._prev_actions
        # The same actions again: the screen counts as moved only if it changed since the last copy ended, so the
        # rounds between (a look, the model thinking) are included, not just this round's own steps.
        base = self._changes_after_act if same and self._changes_after_act is not None else c0
        moved = base is not None and c1 is not None and c1 > base
        self._changes_after_act = c1
        if same and not moved:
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
            return self.recover("You planned the same actions a third time; they were skipped because the screen did "
                                "not change after the first two.")
        if self._repeat_streak == 1:
            self.feedback.append("You ran exactly the same actions as last round and the screen did not change at all "
                                 "since then, so they did nothing. A look will show the same screen. Do something "
                                 "different. The same actions again will be skipped, and the task stops trying them.")
        return None
