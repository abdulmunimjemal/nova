"""Acts started while the model is still speaking: streamed acts, their guard text, early tools, and closing them."""
from __future__ import annotations

import threading
from novakit.agent import policy
from novakit.hands import act_result
from novakit.hands import streamguard
from novakit.hands.screen_run_base import HOLD_TOOLS


class ScreenRunStreams:
    """Acts started while the model is still speaking: streamed acts, their guard text, early tools, and closing them."""

    def streamed_act(self):
        """A StreamedAct for an act call that is starting to stream, or None when streaming is off or unsafe."""
        run = self.run
        if run is None or policy.refused(self, "act", {}):
            return None
        if not self._cfg("screen_tasks").get("stream_steps", True):
            return None
        nova = getattr(self, "nova", None)
        self._new_act()
        return streamguard.StreamedAct(
            run_batch=lambda steps, app, final: self.act_guarded({"steps": steps, "app": app}, final=False,
                                                                 guarded=True),
            hold=run.hold, skip=run.repeats,
            interrupted=lambda: bool(nova and nova.interrupt.is_set()), log=self._srlog)

    # ------------------------------------------------------------------ the streamed reply (_stream)
    def stream_attempt(self, result: dict) -> bool:
        """Before each try of a round's request (keys rotate on account errors). A retried reply's text and
        tools must agree with what already ran (Freefall stream_guard.py)."""
        g = result.get("guard")
        if g is None:
            result["guard"] = streamguard.StreamGuard()
            result["tool_outs"] = {}
            return True
        g.new_attempt()
        self.close_streams(result)
        result["acts"] = {}
        return g.diverged is None

    def guard_text(self, result: dict, piece: str) -> str:
        g = result.get("guard")
        if g is None:
            return piece
        out = g.feed(piece)
        if g.diverged is not None:
            result["diverged"] = g.diverged
        return out

    def start_streamed_act(self, index, result: dict):
        g = result.get("guard")
        if index is None or (g is not None and g.attempt > 0):
            return                                   # a retried reply never streams steps (they may have run)
        sa = self.streamed_act()
        if sa is not None:
            result.setdefault("acts", {})[index] = sa

    def feed_streamed_act(self, index, partial: str, result: dict):
        sa = (result.get("acts") or {}).get(index)
        if sa is not None and partial:
            try:
                sa.feed(partial)
            except Exception:
                sa.close()

    def early_tool(self, block, index, inp: dict, result: dict, cancel: threading.Event):
        """A tool call that closed while the reply still streams: run it now (guarded against retries)."""
        g = result.get("guard")
        outs = result.setdefault("tool_outs", {})
        if g is not None:
            verdict, k = g.tool(block.name, inp)
            if verdict == "skip" and k in outs:
                return outs[k]
            if verdict == "diverged":
                result["diverged"] = g.diverged
                cancel.set()
                return "Not run: the reply was asked again and planned different steps."
        else:
            k = len(outs)
        sa = (result.get("acts") or {}).pop(index, None) if index is not None else None
        if not hasattr(self, "worktasks"):        # a bare Brain (tests, benches): plain tools
            out = self.run_tool(block.name, inp) if sa is None else self.finish_streamed(sa, inp)
            outs[k] = out
            return out
        run = self.run
        if block.name in HOLD_TOOLS and run is not None and sa is None and not run.hold():
            result["early_done"] = True
            cancel.set()
            return "Not run: a check of the screen says the task is already complete."
        box = result.get("addressed")
        p = self._not_for_nova(box) if box is not None else None     # heard without the name: act only once it is for Nova
        if p is not None:
            if sa is not None:
                sa.close()
            result["not_addressed"] = p
            cancel.set()
            return "Not run: this was not said to you."
        if sa is not None:
            out = self.after_screen_tool("act", inp, self.finish_streamed(sa, inp))
            if sa.stopped and run is not None and not run.hold():
                result["early_done"] = True
        else:
            out = self.run_tool(block.name, inp)
        outs[k] = out
        result.setdefault("ran", []).append((block.name, out))
        return out

    def close_streams(self, result: dict):
        for sa in (result.get("acts") or {}).values():
            sa.close()

    def finish_streamed(self, sa, inp: dict) -> act_result.ActResult:
        out = sa.finish(inp if isinstance(inp, dict) else {})
        if sa.early_batches:
            self._srlog(f"  (ran {sa.early_batches} batch{'es' if sa.early_batches != 1 else ''} of steps while the "
                        "model was still writing)")
        return self.settle_act(out, str((inp or {}).get("app") or ""))
