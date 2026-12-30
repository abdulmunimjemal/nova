"""Handing the screen to the person: the state, pausing, the gate before an act, and the tick that watches for them to be done."""
from __future__ import annotations

import time

from novakit.core.log import log
from novakit.hands import act_result
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axread
from novakit.hands import handoff as handoff_mod


class ScreenRunHandoff:
    """Handing the screen to the person: the state, pausing, the gate before an act, and the tick that watches for them to be done."""

    # ------------------------------------------------------------------ login and approval handoff (handoff.py)
    def handoff_state(self) -> dict:
        """What the screen shows now that matters to a handoff: the front app, its window, Secure Event Input and the
        focused element's structure (never a value). {} when it cannot be read."""
        try:
            fa = apps.front_app()
            return {"bundle": fa.get("bundle_id") or "", "title": fa.get("window_title") or "",
                    "secure_input": ax.secure_input_on(), "focused": axread.focused_element()}
        except Exception:
            return {}

    def handoff_pause(self, out) -> bool:
        """A step was refused for a secret field, or a system prompt is in front: pause the task for the user and say
        so (the overlay card; the model speaks the line). True when the task is now waiting."""
        run = self.run
        if self.handoff.expired():
            self.handoff.end(resume=False)
        if self.handoff.pending:
            return True
        state = self.handoff_state()
        need = handoff_mod.refused_need(state, out.text() if isinstance(out, act_result.ActResult) else str(out))
        if need is None:
            return False
        self.handoff.begin(need, state, run.request if run is not None else "", getattr(run, "work_task", None),
                           getattr(self, "user_turns", 0))
        log(f"  (paused for the user: {need.kind})")
        outbox = getattr(getattr(self, "nova", None), "outbox", None)
        if outbox is not None:
            try:
                outbox.show(need.line, keep=True)
            except Exception:
                pass
        return True

    def handoff_gate(self, inp: dict) -> act_result.ActResult | None:
        """Before an act step: a system prompt in front pauses the task; a task already waiting stays paused until the
        screen shows it was done or the user spoke, then the step is not run blind: the fresh view goes back."""
        if self.handoff.expired():                   # left too long: it is dropped, and this step is a new one
            self.handoff.end(resume=False)
        if not self.handoff.pending:
            need = handoff_mod.system_need(self.handoff_state())
            if need is not None and self.handoff_pause(act_result.note("refused", "")):
                return act_result.note("needs_user", handoff_mod.paused_text(self.handoff.pending["need"]))
            return None
        state = self.handoff_state()
        why = self.handoff.finished(state, getattr(self, "user_turns", 0))
        if not why:
            need = self.handoff.pending["need"]
            return act_result.note("needs_user", f"Still waiting for the user: {need.kind}. Nothing ran. Do not enter it "
                                   "yourself; say once that you are waiting, and stop.")
        done = self.handoff.end()
        try:
            view = self.private_view(self.fast.see("")) or ""
        except Exception:
            view = ""
        if view:
            self.last_view = view
        happened = (f"The user finished the {done['need'].kind} step" if why == "screen" else
                    f"The user spoke while a task waited for them at the {done['need'].kind} step")
        head = (f"{happened}. Not run: these steps were planned before it. Plan again from the screen as it is now and "
                "go on with that task, unless their words ask for something else.")
        return act_result.ActResult("not_run", head, view=view or None)

    def handoff_tick(self):
        """Every few seconds (the clockwork): a waiting task whose screen shows it was done goes on by itself, as a
        new turn from a fresh view; one the user left for too long is let go."""
        p = self.handoff.pending
        nova = getattr(self, "nova", None)
        if not p or nova is None or self.run is not None:
            return
        at = time.time()                             # a stop after this drops the resume (LoopMixin._not_speech)
        why = self.handoff.finished(self.handoff_state(), getattr(self, "user_turns", 0))
        if why != "screen":
            if why == "timeout":
                self.handoff.end(resume=False)
                try:
                    self.worktasks.note("the user did not come back to the step in time", p["task"])
                except Exception:
                    pass
            return                                      # "spoke": the user's own turn is already going on
        try:
            view = self.private_view(self.fast.see("")) or ""
        except Exception:
            view = ""
        done = self.handoff.end()
        if done is None:
            return                                   # stopped while the screen was read
        if view:
            self.last_view = view
        nova.events.put(("handoff_done", handoff_mod.resume_text(done["need"], done["request"], view), at))
