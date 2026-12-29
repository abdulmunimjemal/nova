"""Screen-task wiring for Nova's Brain (a mixin, so the Brain only calls in at a few places).

Brings Freefall's planning and verification, working tasks and notes, capture and privacy into Nova's direct
path (see/act tools): verify.TaskRun per exchange, streamed act steps (streamguard.py), the fast model for quick
judgments (novakit/brain/decide/decide.py), change-gated capture with private mode and hidden apps (capture.py), per-app notes
(novakit/brain/memory/app_notes.py), working tasks (worktasks.py), key and typed-text scrubbing (novakit/safety/redact.py) and the one-time "what
leaves your Mac" notice (novakit/safety/disclosure.py).
"""
from __future__ import annotations

import time

from novakit.brain.decide import decide as decide_mod
from novakit.brain.decide import road as road_mod
from novakit.brain.memory import app_notes as app_notes_mod
from novakit.hands import act_result
from novakit.hands import actgrammar
from novakit.hands import actgrammar_space as AGS
from novakit.hands import attempts as attempts_mod
from novakit.hands import capture as capture_mod
from novakit.hands import clickstats
from novakit.hands import computer
from novakit.hands import notices
from novakit.hands import displays
from novakit.hands import handoff as handoff_mod
from novakit.hands import stepclock
from novakit.hands import streamguard
from novakit.hands import worktasks as worktasks_mod
from novakit.hands.act_state import SHORT_WAIT_S
from novakit.safety import redact
from novakit.hands.screen_run_view import ScreenRunView
from novakit.hands.screen_run_rounds import ScreenRunRounds
from novakit.hands.screen_run_handoff import ScreenRunHandoff
from novakit.hands.screen_run_streams import ScreenRunStreams
from novakit.hands.screen_run_tools import ScreenRunTools
from novakit.hands.screen_run_base import new_lines
from novakit import settings
from novakit.core.log import log


class ScreenRunMixin(ScreenRunTools, ScreenRunStreams, ScreenRunHandoff, ScreenRunRounds, ScreenRunView):
    run = None                  # verify.TaskRun of the exchange in progress
    stopped_at = None           # when the user last stopped an action (wall clock)
    notes_shown: set = frozenset()
    # ------------------------------------------------------------------ setup
    model_override: str | None = None       # the smart model, while it has the request
    road: road_mod.Ask | None = None        # how hard the request is, once the decider says
    refused_model = ""

    def _init_screen_run(self, log=print):
        self._srlog = log
        self.worktasks = worktasks_mod.TaskStore()
        self.handoff = handoff_mod.Handoff()
        self.app_notes = app_notes_mod.AppNotes()
        self.attempts = attempts_mod.Ledger()
        self.decider = decide_mod.FastDecider(lambda: self.keys.client, self.fast_model_id,
                                              timeout_s=self._fast_timeout(), log=log,
                                              vendor_fn=lambda: getattr(self.keys, "vendor", "anthropic"))
        self.capturer = capture_mod.Capturer(self.work_display, self._capture_cfg)
        self.run = None
        self.stopped_at = None
        self.notes_shown: set = set()
        self._shortcuts_told: set = set()       # (conversation, app): its shortcuts are in the history already
        self._scales: dict = {}
        self._work = {"at": 0.0, "d": None}
        comp = getattr(self, "computer", None)
        if comp is not None:                      # private mode and hidden apps apply to every screenshot
            inner, zoom = comp.screenshot, comp.zoom

            def screenshot():
                if not self._filtering():
                    return inner()
                jpeg = self.screenshot_private()
                frames = getattr(self, "frames", None)
                if frames is not None:
                    try:
                        frames.record(jpeg, (comp.display or {}).get("id"), comp.size)
                    except Exception:
                        pass
                return jpeg

            def zoomed(region):
                if self._filtering():
                    raise computer.ActionError("Zoom is off while private mode or hidden apps are on; use look.")
                return zoom(region)
            comp.screenshot, comp.zoom = screenshot, zoomed


    def _screen_tool_started(self):
        run = self.run
        if run is None:
            return
        first = run.screen_t0 is None
        run.screen_started()
        if first:
            notices.NOTICES.task_began()        # a one-time code is offered only if it arrived after this
            self.disclose_once()
            try:
                resumed = self.handoff.adopt()
                if resumed is not None and self.worktasks.active() is not None and self.worktasks.active().id == resumed:
                    run.work_task = resumed                  # the task the user's handoff paused goes on as itself
                elif self.worktasks.active() is None and run.request:
                    run.work_task = self.worktasks.add(run.request, activate=True).id
            except Exception:
                pass

    # ------------------------------------------------------------------ act
    def _new_act(self):
        """A new act call, all its streamed batches together: its clicks are watched and counted from here."""
        f = self.fast
        self._view_before = self.last_view or ""
        f.changed_since = self.run.changed_since if self.run is not None else None
        f.stepped = self.run.note_done_dispatch if self.run is not None else None
        f.clicked_at, f.missed_click, f.clicks, f.acted_at = None, None, [0, 0], None
        self.step_clock = f.step_clock = stepclock.StepClock()     # where this step's time goes, to the next call
        self.step_clock.mark("begun")

    def act_guarded(self, inp: dict, final: bool = True, guarded: bool = False) -> act_result.ActResult:
        """run_act inside the screen-task checks: private mode, a fresh look after a stop, the stuck guard, the
        refusal limit, settle on a real screen change and changed-nothing feedback (verify.py)."""
        inp = AGS.with_then(dict(inp or {}))
        app = str(inp.get("app") or "")
        run = self.run
        self._screen_tool_started()
        why = self.private_why(app or self.front_app_name())
        if why:
            return act_result.note("refused", "Not run: " + why)
        held = self.handoff_gate(inp)
        if held is not None:
            return held
        if self.stopped_at and getattr(self, "last_view_t", 0.0) < self.stopped_at:
            got = None
            try:
                got = self.capturer.fresh(time.monotonic() - (time.time() - self.stopped_at),
                                          float(self._cfg("screen_tasks").get("fresh_after_stop_s") or 5.0))
            except Exception:
                pass
            self.stopped_at = None
            try:
                view = self.private_view(self.fast.see(app)) or ""
            except Exception:
                view = ""
            if view:
                self.last_view = view
            head = ("Not run: you were stopped since your last look at the screen, so these steps were planned on an "
                    "old view. Plan again from the screen as it is now.")
            if got is None and self.capturer.last_error:
                head += " (A fresh screenshot could not be taken; the text view below is fresh.)"
            return act_result.ActResult("not_run", head, view=view or None)
        steps = streamguard.step_list(inp.get("steps") or [])
        if steps is not None:
            for st in steps:
                if isinstance(st, dict) and st.get("do") == "type" and isinstance(st.get("text"), str):
                    st["text"] = redact.strip_invisible(st["text"])
            if run is not None and not guarded:
                keep = [st for st in steps if not run.repeats(st)]
                if steps and not keep:
                    return act_result.note("not_run", streamguard.SKIPPED_REPEAT)
                steps = keep
            inp["steps"] = steps
            if run is not None:
                steps = inp["steps"] = self.last_wait(steps, run)
                run.note_dispatch(steps)
                if AGS.uses_position(steps):          # dicts and plain lines alike
                    run.visual = True
                hurry = getattr(self.capturer, "hurry", None)
                if hurry is not None:
                    hurry()
        if final:
            self._new_act()
        self._no_change = False
        view_before = self.last_view or ""
        out = self.run_act(inp)
        if run is not None and getattr(self.fast, "missed_click", None):
            run.last_mutating = self.fast.missed_click         # the keys after it never went out: the click is judged
        if out.status == "stopped":
            self.stopped_at = time.time()
        if out.failed and self.handoff_pause(out):
            return act_result.note("needs_user", handoff_mod.paused_text(self.handoff.pending["need"]))
        if run is not None:
            run.refusal(out)
            if final:
                out = self.settle_act(out, app)
            self.note_attempt(inp, out, view_before, app)
        return out


    def note_attempt(self, inp: dict, out, view: str, app: str = ""):
        """Write what this act call tried to the attempt ledger (novakit/hands/attempts.py), after the step, in code."""
        ledger, run = getattr(self, "attempts", None), self.run
        if ledger is None or run is None or not isinstance(out, act_result.ActResult):
            return
        if not hasattr(self, "_tried"):
            self._tried = []
        try:
            steps, _bad = actgrammar.normalize(inp.get("steps") or [])      # the list the hands ran, so indexes agree
            where, pairs = attempts_mod.route_steps(steps, view)
            where = where or app
            routes = [r for _i, r in pairs]
            for route, outcome, reason in attempts_mod.outcomes_for(
                    routes, out.status, getattr(self, "_no_change", False), [i for i, _r in pairs], out.broke_at,
                    out.why):
                ledger.note(where, run.request, route, outcome, reason)
                if outcome in ("failed", "refused") and getattr(self, "rec", None) is not None:
                    self.rec.fail(route)                     # a routine keeps what did not work on the way
                if outcome == "worked":
                    self._tried.append((where, route))
        except Exception as e:
            self._srlog(f"  (attempt ledger: {type(e).__name__})")

    def keep_working_routes(self, run):
        """A task that ended checked and done: the routes it used become what last worked in their app."""
        tried, self._tried = getattr(self, "_tried", []), []
        ledger = getattr(self, "attempts", None)
        if ledger is None or run.status not in ("done", "answered") or not tried:
            return
        for where in dict.fromkeys(w for w, _r in tried):
            ledger.verified(where, [r for w, r in tried if w == where])

    @staticmethod
    def last_wait(steps: list, run) -> list:
        """Steps without a short wait at their end: instead of sleeping it out, the settle after the batch watches
        the screen for up to that long and goes on as soon as it is still."""
        st = steps[-1] if len(steps) > 1 else None
        if not (isinstance(st, dict) and st.get("do") == "wait"):
            return steps
        try:
            s = float(st["seconds"]) if st.get("seconds") is not None else float(st.get("ms") or 500) / 1000
        except (TypeError, ValueError):
            return steps
        if s > SHORT_WAIT_S:
            return steps                          # a real wait (a download, a timer)
        run.wait_s = max(run.wait_s, s)
        return steps[:-1]

    def with_picture(self, names: list[str], results: list) -> None:
        """After a round that acted by the picture: the screen as it is now goes back with the results, so the next
        move needs no look of its own. 19 Dec: a look after every click made each move of a game two requests."""
        run = self.run
        if run is None or not run.visual or "act" not in names or names[-1] == "look" \
                or not self._cfg("screen_tasks").get("picture_after_act", True):
            return
        try:
            shot = self.computer.screenshot()
            if shot == run.last_shot:
                results.append({"type": "text", "text": "[screen now] The screen is exactly the same as before your steps, "
                                "so they changed nothing you can see. No look needed: try something else."})
                return
            run.last_shot = shot
            d, (w, h) = self.computer.display, self.computer.size
            results.append({"type": "text", "text": f"[screen now] Monitor {d['index']} ({w}x{h} pixels), after your "
                            "steps. Click on it by position; no look needed."})
            results.append(displays.image_block(shot))
        except Exception as e:
            self._srlog(f"  (no picture after the step: {type(e).__name__})")
            results.append({"type": "text", "text": "[screen now] The picture could not be taken: call look."})

    def settle_act(self, out: act_result.ActResult, app: str) -> act_result.ActResult:
        run = self.run
        if run is None or not isinstance(out, act_result.ActResult):
            return out
        s = run.settle(view_t=time.monotonic())
        if s.get("reacted_t") is not None:
            stepclock.mark(self, "reacted", s["reacted_t"])
        stepclock.mark(self, "settled")
        if not getattr(self.fast, "web_only", False):
            clicks, bad = getattr(self.fast, "clicks", (0, 0))
            clickstats.note(getattr(self.fast, "model_name", ""), clicks, int(s["missed_click"]), bad)
        if s["stale_view"] and out.view is not None:
            try:
                out = out.with_view(self.private_view(self.fast.see(app)) or out.view)
                self.last_view = out.view
                stepclock.mark(self, "view")
            except Exception:
                pass
        self._no_change = bool(s["no_change"])
        if s["no_change"]:
            out = out.with_line(s["no_change"])
        elif out.view is not None and (new := new_lines(getattr(self, "_view_before", ""), out.view)):
            out = out.with_line(f"New or changed since your last look (the rest was there before): {new}")
        return out


    # ------------------------------------------------------------------ tools
    REPEAT_TOOLS = {"see", "open_app", "browser", "open_url", "spotlight", "look", "tasks", "use_skill"}
    REPEAT_LIMIT = 2            # the same call (tool and input) runs at most this many times in one exchange


def own_windows_on() -> bool:
    """capture.own_windows: Nova's own overlay windows are visible to captures (read at start; a restart
    applies a change)."""
    try:
        return bool((settings.Settings().get().get("capture") or {}).get("own_windows"))
    except Exception:
        return False


def say_end(nova, text: str):
    """Speak a closing line, and keep it in the thread and the conversation."""
    if not text:
        return
    nova._say(text)
    nova.brain.archive("nova", text)
    nova.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": text}]})


def round_cut(nova, result: dict, spoken: str, thread=None):
    """A round the screen checks stopped before it finished. Returns "continue" to run another round, or the
    value _converse returns."""
    brain = nova.brain
    brain.close_streams(result)
    if thread is not None:
        thread.join(timeout=30)                 # a tool already running finishes before the next round
    if result.get("not_addressed") is not None:
        brain.history.append({"role": "assistant", "content": [{"type": "text", "text": "[silent]"}]})
        getattr(brain, "_srlog", log)(f"  (not for me, p={result['not_addressed']:.2f}; stayed quiet)")
        return "silent"
    if result.get("early_done"):
        run = brain.run
        if run is not None:
            run.early_done()
            if run.status is None:
                run.status = "done"
        say_end(nova, "Done.")
        return None
    if spoken:
        brain.archive("nova", spoken)
    brain.history.append({"role": "assistant", "content": [{"type": "text", "text": spoken or
                                                            "(stopped to look at the screen again)"}]})
    brain.history.append({"role": "user", "content": [{"type": "text", "text": brain.cancelled_round_note(result)}]})
    return "continue"


def needs_cut(result: dict) -> bool:
    return bool(result.get("early_done") or result.get("replan") or result.get("diverged")
                or result.get("not_addressed") is not None)
