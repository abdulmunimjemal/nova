"""StoppingMixin: when the hands must stop. Esc twice stops everything, the user's own mouse or keys stop Drive, and
so does another app coming to the front. Only this module talks to takeover.py, and it only reads key and pointer state.
"""
from __future__ import annotations

import os
import time

from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.hands import act_result
from novakit.hands import apps
from novakit.hands import inputs
try:
    from novakit.hands import takeover
except Exception:
    takeover = None

KEY_STEPS = {"type", "insert", "key", "paste_text"}     # what goes to the focus (steps are canonical by now)
USER_MOVED = "{User} started using the mouse or keyboard, so I stopped"


class StoppingMixin:
    """FastHands: the kill switch, the takeover check, and the report after a stop."""

    # ---------------------------------------------------- the kill switch
    def start_watch(self, enabled: bool = True):
        """The kill switch runs for the whole of Nova (Esc twice in 1 s stops everything), not only
        during act. Reads key state only (never posts input)."""
        if self.watch is not None or self.web_only or takeover is None or not hasattr(takeover, "watch"):
            return self.watch
        try:
            w = takeover.watch()
        except Exception:
            return None
        w.on_kill.append(self._killed)
        w.on_escape.append(self._escaped)
        w.enabled = bool(enabled)
        self.watch = w
        return w

    def _killed(self):
        self.killed_at = time.monotonic()
        try:
            if self._live_input is not None:
                self._live_input.release_all()
        except Exception:
            pass
        for cb in list(self.on_kill):
            try:
                cb()
            except Exception:
                pass

    def _escaped(self):
        if not self.esc_silences:
            return
        for cb in list(self.on_escape):
            try:
                cb()
            except Exception:
                pass

    # ---------------------------------------------------- reading the user
    def _mark(self):
        """The moment the user's input is compared with from now on (takeover.mark), or None."""
        return takeover.mark() if takeover and not self.web_only else None

    @staticmethod
    def _pointer():
        """Where the pointer is, in global points, or None."""
        return takeover.pointer() if takeover else None

    def _own_pids(self) -> set:
        own = {os.getpid()}
        try:
            proc = getattr(self.companion, "_proc", None)
            if proc is not None and proc.pid:
                own.add(int(proc.pid))
        except Exception:
            pass
        return own

    # ---------------------------------------------------- why to stop
    def _wrong_front(self, steps, named) -> str | None:
        """Keys and typing go to the front app. When that is not the app the model last looked at (and no app is
        named or opened by the batch), the model's picture is wrong: Nova once typed a command meant for one
        terminal into another that had stayed in front. Refuse before any key is sent."""
        if self.web_only or named or self.mode != "drive" or not self.last_pid:
            return None
        dos = {str(s.get("do") or "") for s in steps or [] if isinstance(s, dict)}
        if not dos & KEY_STEPS or "open" in dos:
            return None
        try:
            fa = apps.front_app()
        except Exception:
            return None
        if not fa.get("pid") or fa.get("pid") == self.last_pid:
            return None
        was = getattr(self, "last_app", "") or "the app you last looked at"
        return (f"Not run: {fa.get('name') or 'another app'} is in front, not {was}, so keys and typing would go "
                f"to {fa.get('name') or 'it'}. Bring {was} forward with open_app (or look at what is in front) first.")

    def _stop_reason(self, t_mark, expect_pid=None, deep=False) -> str | None:
        """Why the run must stop now, or None. Esc twice stops in every mode; the user's mouse and keys
        stop Drive and Dry run (Freefall's takeover rule per mode); the front app changing stops Drive."""
        if self.killed_at > self._run_started:
            return "Esc was pressed twice, so I stopped everything"
        if self.voice_stopped is not None and self.voice_stopped():
            return user_profile.fill("{User} said stop, so I stopped")
        if t_mark is not None and takeover is not None and inputs.takeover_on(self.mode) and self._user_moved(t_mark):
            return user_profile.fill(USER_MOVED)
        if deep and expect_pid and self.mode == "drive" and not self.web_only:
            try:
                fa = apps.front_app()
                fp = fa.get("pid")
                if fp and fp != expect_pid and fp not in self._own_pids():
                    return f"{fa.get('name') or 'another app'} came to the front, not the app I was working in, so I stopped"
            except Exception:
                pass
        return None

    def _user_moved(self, t_mark) -> bool:
        """The user used the mouse or keyboard after t_mark. False when it cannot be told."""
        try:
            tol = inputs.effective_tolerance(self.tolerance, self.mode)
            active = takeover.user_active_since(t_mark, tol)
            if active:
                self._log_takeover(t_mark, tol)
            return bool(active)
        except Exception:
            return False

    @staticmethod
    def _log_takeover(t_mark, tol):
        """What was seen, for the log (a false takeover is otherwise impossible to trace)."""
        try:
            a = takeover.activity(t_mark, tol) or {}
            log(f"  (takeover: {a.get('kind', '?')} {a.get('ago', '')}s ago"
                + (f", pointer moved {a['travel']} pt" if a.get("travel") is not None else "")
                + (f", {a['after_own']}s after my own" if a.get("after_own") is not None else "") + ")")
        except Exception:
            pass

    def _checker(self, t_mark):
        """A check for the input layer to call between events: raises Stopped when the run must stop."""
        def check():
            why = self._stop_reason(t_mark)
            if why:
                raise inputs.Stopped(why)
        return check

    def _sleep(self, seconds: float, t_mark):
        """A wait that the user (or Esc twice) can cut short."""
        end = time.monotonic() + max(0.0, seconds)
        check = self._checker(t_mark)
        while True:
            check()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.05, left))

    # ---------------------------------------------------- after a stop
    def _stopped(self, lines) -> act_result.ActResult:
        """What act returns when a run was stopped: what ran, and the screen as it is now."""
        msg = "Stopped: " + "; ".join(lines) + "."
        if self.resume_after_takeover and self.killed_at <= self._run_started and takeover is not None:
            # Freefall after an interrupt: wait until the user has been idle 1.5 s, then go on with a re-check.
            t0 = time.monotonic()
            while time.monotonic() - t0 < 10:
                try:
                    if takeover.idle_seconds() >= 1.5:
                        break
                except Exception:
                    break
                time.sleep(0.1)
            return act_result.ActResult(
                "stopped", msg + user_profile.fill(" {User} interrupted; they have been idle for 1.5 s now.") +
                " Re-check the screen below before acting again; do not repeat steps that already ran.",
                view=self._view_or_nothing())
        if self.web_only:
            return act_result.ActResult("stopped", msg + " Do not continue; tell the user in a few words and wait.")
        view = self._view_or_nothing()
        return act_result.ActResult("stopped", msg + " Do not continue; tell the user in a few words and wait. Any pixel "
                                    "step needs a new look first.", view=view or None)

    def _view_or_nothing(self) -> str:
        try:
            return self.see()
        except Exception:
            return ""
