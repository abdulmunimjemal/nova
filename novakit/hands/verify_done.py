"""Deciding a task is done: the early start and early finish, holding for a reply, the check against the screen, and watching for a new plan."""
from __future__ import annotations

import threading
from novakit.brain.decide import decide as dq
from novakit.hands import capture as cap
from novakit.hands.verify_steps import COMPLETE_MEANS


class TaskRunDone:
    """Deciding a task is done: the early start and early finish, holding for a reply, the check against the screen, and watching for a new plan."""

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
        box = {"event": threading.Event(), "p": None, "t": f.t}
        self._early = box
        text = (f"Task: {self.request}\nExpected effect: everything the task asks for is complete. {COMPLETE_MEANS}"
                + self._state_text())

        def work():
            try:
                got = dq.ask(self.decider, [dq.question("step_done"), dq.question("one_action")], text=text, images=[f.jpeg],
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

    def _early_complete(self, p) -> bool:
        thr = float(self.cfg["early_done_threshold"] or 0)
        return bool(p is not None and thr and p >= thr)

    def hold(self) -> bool:
        """Steps (and speech) of the round after an acting round wait for the early check. False: the task is
        verified complete, so they must not run."""
        box = self._early
        if box is None:
            return True
        box["event"].wait(dq.TIMEOUT_S + 0.5)
        p = box["p"]
        if p is not None:
            self.early_p, self.early_t = p, box["t"]
        return not self._early_complete(p)

    def early_done(self) -> bool:
        if self._early is None or not self._early["event"].is_set():
            return False
        p = self._early["p"]
        if self._early_complete(p):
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
        if self.early_p is not None and self.early_t is not None and (self.ring.last_changed_t or 0.0) <= self.early_t:
            p = self.early_p                 # nothing changed since the frame the early check judged
        else:
            p = dq.probability(self.decider, dq.question("step_done"),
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
                    continue
                if not f.jpeg:
                    continue
                plan = "; ".join(self.confirmed[-6:]) or self.request
                p = dq.probability(self.decider, dq.question("needs_replan"),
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
