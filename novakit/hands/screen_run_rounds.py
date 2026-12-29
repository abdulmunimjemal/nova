"""The rounds of a screen run: starting and extending one, the round cap, side speech, the checklist, moving up, what each round ends with, and ending the run."""
from __future__ import annotations

import queue
import re
import threading
import time
from novakit.brain import think as think_mod
from novakit.brain.decide import decide as decide_mod
from novakit.brain.decide import heard_gate
from novakit.brain.decide import road as road_mod
from novakit.core import user as user_profile
from novakit.core.gate import Gate
from novakit.hands import verify as verify_mod
from novakit.hands import verify_steps as VS
from novakit.hands.screen_run_base import ADDRESSED_WAIT_S, quiet_gate, request_text, view_app


class ScreenRunRounds:
    """The rounds of a screen run: starting and extending one, the round cap, side speech, the checklist, moving up, what each round ends with, and ending the run."""

    # ------------------------------------------------------------------ one exchange
    def begin_run(self, user_content) -> verify_mod.TaskRun:
        if self.run is not None:
            self.end_run()
        self._same_calls = {}
        self._tried = []
        cfg = self._cfg("screen_tasks")
        self.worktasks.session = str(getattr(self, "session_id", "") or "")
        self.worktasks.leave_old()
        self.run = verify_mod.TaskRun(
            request_text(user_content), cfg, decider=self.decider, capturer=self.capturer, log=self._srlog,
            run_logs=bool(self._cfg("privacy").get("run_logs")), app_state=lambda: self.last_view or "",
            same_elements=self._same_elements)
        self.run.before = [t for _n, t, *_ in getattr(self, "said", [])[:-1]][-3:]
        self.find_road()
        return self.run

    def find_road(self):
        """How hard the running request is (novakit/brain/decide/road.py): asked beside it, read by move_up."""
        ask = getattr(getattr(self, "nova", None), "ask_road", None)
        self.road = ask(self.run.request) if ask else None

    def _same_elements(self) -> bool:
        """The app's element table is what this round planned on (replan skips changes inside a video)."""
        before = self.last_view or ""
        if not before:
            return False
        try:
            now = self.fast.see(view_app(before) if before.startswith("App: ") else "")
        except Exception:
            return False
        lines = lambda v: [ln for ln in v.splitlines() if re.match(r"^[we]\d+ ", ln)]   # noqa: E731
        return lines(now) == lines(before)

    def extend_run(self, more: str):
        if self.run is not None and more:
            self.run.request = (self.run.request + " " + more)[:1000]
            self.find_road()                         # the longer request may be a harder one

    def round_cap(self) -> int:
        """The outer bound of one exchange; the real limits are in TaskRun.begin_round (rounds since progress)."""
        try:
            most = int(self._cfg("screen_tasks").get("max_rounds") or 0)
            return most * 50 + 1 if most > 0 else 10 ** 9       # no step limit (verify.TaskRun.recover ends loops)
        except (TypeError, ValueError):
            return 10 ** 9

    def _addressed_p(self, text: str) -> float | None:
        """The quick check's probability that words were said to Nova; None when it gives no answer."""
        nova = getattr(self, "nova", None)
        try:
            return decide_mod.probability(self.decider, decide_mod.question("addressed_to_agent"), text=text,
                                          timeout_s=min(self._fast_timeout(), 3.0), log=self._srlog,
                                          state=heard_gate.state_for(nova, awake=True, user=user_profile.name()))
        except Exception:
            return None

    @staticmethod
    def _not_for_nova(box: dict) -> float | None:
        """After the quick check of a round (round_queue): its p when the words were clearly for someone else, else None."""
        box["event"].wait(ADDRESSED_WAIT_S)
        p = box["p"]
        return p if p is not None and p < 0.5 else None

    def side_speech_for_me(self, text: str) -> bool:
        """Speech heard while Nova works, without its name: for Nova only when the quick check says so. An unanswered check counts as for Nova."""
        run = self.run
        nova = getattr(self, "nova", None)
        said = (list(getattr(nova, "recent_said", None) or []) or [""])[-1]
        if heard_gate.just_asked(said, getattr(nova, "_said_at", 0.0)):
            return True                         # an answer to Nova's own question
        if not self._cfg("fast_model").get("addressed_check", True):
            return True
        task = run.request if run is not None else ""
        p = self._addressed_p(f"Nova is working on: {task}\nNova last said: {said or '(nothing)'}\n"
                              f"{user_profile.fill('{User}')} said: {text}")
        return p is None or p >= 0.5

    def checklist_left(self) -> str | None:
        """When the model ends while its checklist still has open items: a note that sends it on to the next
        one. None when there is nothing left, no checklist in this exchange, or it ended three times in a row
        without finishing an item (then the user hears what is left)."""
        run = self.run
        if run is None or not run.checklist:
            return None
        try:
            left = self.worktasks.open_count()
            done = self.worktasks.done_count()
        except Exception:
            return None
        if left <= 0:
            return None
        if done == run.nudged_at_done:
            run.nudges += 1
        else:
            run.nudges, run.nudged_at_done = 1, done
        if run.nudges > 3:
            return None
        a = self.worktasks.active()
        nxt = f" Next: #{a.id} {a.title}." if a else ""
        return (f"[checklist] {left} item{'s' if left != 1 else ''} still open.{nxt} Carry on without asking; mark "
                "each done with work_task done. If an item cannot be done, mark it done with the reason and go on.")

    def move_up(self):
        """Before each request: the smart model takes over when the request is hard (router.mode live) or the task is
        getting nowhere, and keeps it to the end. The history goes along as it is: each model reads what it can of it,
        and only the prompt cache starts again, once."""
        mode = road_mod.config(self.settings)["mode"]
        if mode == "off" or self.model_override:
            return
        got = self.road.wait() if self.road is not None else None
        run = self.run
        stuck = run is not None and (run.recoveries >= road_mod.STUCK_AFTER or run.pushes > 0)
        if not (stuck or (mode == "live" and got and got["road"] == "hard")):
            return
        model = think_mod.stronger_model(self)
        if not model or model == self.refused_model:
            return
        self.model_override = model
        self._srlog(f"  (the smart model takes over: {'getting nowhere' if stuck else 'a hard request'})")

    def round_start(self) -> str | None:
        run = self.run
        ended = run.begin_round() if run is not None else None
        if ended is None:
            self.move_up()
        return ended

    def round_queue(self, first_round: bool, no_name: bool, said_last: str, cancel: threading.Event,
                    result: dict) -> queue.Queue:
        """The round's sentence queue. Speech waits for the early done check after an acting round, and, for
        speech heard without Nova's name, for the quick "is this for me?" check."""
        run = self.run
        early = run is not None and not first_round and run.early_start()
        addressed = None
        nova = getattr(self, "nova", None)
        if heard_gate.just_asked(said_last, getattr(nova, "_said_at", 0.0)):
            no_name = False                     # a reply to what Nova just said: the model judges it
        if first_round and no_name and self._cfg("fast_model").get("addressed_check", True) and run is not None:
            box = {"event": threading.Event(), "p": None}
            text = f"Nova last said: {said_last or '(nothing)'}\n{user_profile.fill('{User}')} said: {run.request}"

            def ask():
                try:
                    box["p"] = self._addressed_p(text)
                finally:
                    box["event"].set()
            threading.Thread(target=ask, daemon=True, name="nova-addressed").start()
            addressed = result["addressed"] = box
        quiet = (run is not None and not first_round and (run.acted or run.on_screen)
                 and not self._cfg("screen_tasks").get("narrate", False))
        if not early and addressed is None:
            return quiet_gate(None, result, log=self._srlog, push=self.push_on) if quiet else queue.Queue()

        def gate():
            if addressed is not None:
                p = self._not_for_nova(addressed)
                if p is not None:                      # clearly for someone else: stay quiet (Freefall voice.py)
                    result["not_addressed"] = p
                    cancel.set()
                    return False
            if early and not run.hold():
                result["early_done"] = True
                cancel.set()
                return False
            return True
        return quiet_gate(gate, result, log=self._srlog, push=self.push_on) if quiet else Gate(opens=gate)

    def watch_round(self, result: dict, cancel: threading.Event) -> threading.Event:
        stop = threading.Event()
        run = self.run
        if run is not None and run.acted:
            def stop_round():
                result["replan"] = True
                cancel.set()
            run.watch_replan(time.monotonic(), stop_round, stop)
        return stop

    def round_notes(self) -> list[dict]:
        """Feedback for the next request of this exchange (stuck warning, no change, not done yet)."""
        run = self.run
        fb = run.take_feedback() if run is not None else []
        return [{"type": "text", "text": "[screen check] " + f} for f in fb]

    def round_end(self) -> str | None:
        run = self.run
        if run is None:
            return None
        if run.status == "refused":
            return run.status
        return run.end_round()

    def cancelled_round_note(self, result: dict) -> str:
        """After a round stopped for a replan or a restarted reply: what already ran, and the screen now."""
        parts = []
        if result.get("diverged"):
            parts.append(f"Your reply was asked again and {result['diverged']}, so that round was stopped.")
        parts.extend(self.run.take_feedback() if self.run is not None else [])
        ran = result.get("ran") or []
        if ran:
            parts.append("Already ran before the stop: " + "; ".join(
                f"{n}: {str(o).split(chr(10) + chr(10) + 'Now:', 1)[0][:200]}" for n, o in ran))
        try:
            view = self.private_view(self.fast.see()) or ""
        except Exception:
            view = ""
        if view:
            self.last_view = view
            parts.append("The screen now (ids work with act):\n" + view)
        return "[screen check] " + "\n".join(parts)

    def waits_for_yes(self) -> bool:
        """A step is waiting for the user's spoken yes: a reply asking for it is the task's next step, not a give-up."""
        ap = getattr(self, "approvals", None)
        return bool(ap is not None and getattr(ap, "pending", None))

    def done_check(self, spoken: str) -> str:
        """The model ended its reply. Returns "done", "continue" (feedback queued) or a failure status."""
        run = self.run
        if run is None or run.judged or not (run.acted or run.routine) or self.waits_for_yes():
            return "done"                      # nothing to check, or it was checked before it was said (push_on)
        most = int(run.cfg.get("max_rounds") or 0)
        left = most <= 0 or run.rounds < most
        if left and run.rounds_said_not_done >= 2:
            return "done"                      # the check and the model disagree twice in a row: no endless argument
        verdict, _ = run.check_done(spoken, left)
        run.rounds_said_not_done = run.rounds_said_not_done + 1 if verdict == "continue" else 0
        return verdict

    def quits_unacted(self, reply: str) -> bool:
        """The reply ended the request before anything was tried and gives up: True when the task goes on (verify.py)."""
        run = self.run
        return run is not None and not self.waits_for_yes() and run.quits_unacted(reply)

    def push_on(self, reply: str) -> bool:
        """The closing reply of a screen task, before it is said: True when the task goes on instead."""
        run = self.run
        if run is None or self.waits_for_yes():
            return False
        left = self.checklist_left()
        if left:
            run.feedback.append(left)
            return True
        return run.push_on(reply)

    def failure_text(self, status: str) -> str:
        return VS.failure_message(status)

    def end_run(self, interrupted: bool = False, paused: bool = False):
        run, self.run = self.run, None
        self.road = self.model_override = None
        self.notes_shown = set()
        self._same_calls = {}
        try:
            self.capturer.stop()
        except Exception:
            pass
        if run is None:
            return
        if interrupted and run.status is None:
            run.status = "stopped"
        run.finish()
        self.keep_working_routes(run)
        offered, self._offered = getattr(self, "_offered", None), None
        if offered and not paused:
            try:
                self.recipes.offer_result(offered, run.status in ("done", "answered") and not interrupted)
            except Exception:
                pass
        if run.screen_t0 is not None and run.status not in ("done", "answered"):
            self.rec_failed = True                        # a recipe is kept only after a verified run
        if interrupted and run.screen_t0 is not None:
            self.stopped_at = time.time()          # the next action first takes a fresh look
        tid = run.work_task
        waiting = self.handoff.pending
        if tid and waiting and waiting["task"] in (None, tid):
            waiting["task"] = tid
            try:
                self.worktasks.note(f"waiting for the user: {waiting['need'].kind}", tid)    # the kind only, never what they enter
            except Exception:
                pass
        elif tid:
            try:
                if paused:
                    self.worktasks.note("paused by the user", tid)
                elif run.status in ("done", "answered"):
                    self.worktasks.done(tid, "done" + (f" (checked, p={run.verified_p:.2f})"
                                                       if run.verified_p is not None else ""))
                else:
                    self.worktasks.done(tid, f"not finished ({run.status})")
            except Exception:
                pass
