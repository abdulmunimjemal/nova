"""StepGateMixin: every step of act() passes the safety gate (novakit/safety) here, judged on what its target really is
and on the app that gets it. It fails closed: an error or a missing verdict asks."""
from __future__ import annotations

from novakit.hands import apps
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import computer
from novakit.hands import webpage

# What the gate calls each kind of step.
GATE_NAMES = {"click": "left_click", "type": "type", "key": "key", "drag": "left_click_drag",
              "double_click": "double_click", "right_click": "right_click", "middle_click": "middle_click",
              "triple_click": "triple_click", "move": "mouse_move", "scroll": "scroll",
              "hold": "hold_key", "hold_mouse": "left_mouse_down", "release_mouse": "left_mouse_up",
              "wait": "wait", "inspect": "zoom", "copy": "copy_region", "open": "open",
              "insert": "type"}
POINTED = {"click", "double_click", "right_click", "middle_click", "triple_click", "drag", "hold_mouse"}


def _is_web(step: dict) -> bool:
    return str(step.get("id") or "").startswith("w")


class StepGateMixin:
    """FastHands: the safety check of one step."""

    def _check(self, kind: str, step: dict, el: dict | None):
        """The safety gate for one step. An ask raises NeedsApproval carrying the step (its spoken yes approves
        that step only), a block raises ActionError."""
        if not self.safety:
            return
        name, inp = GATE_NAMES[kind], self._gate_input(kind, step)
        if el and _is_web(step) and el.get("description") and not el.get("dialog"):
            # web_describe puts the text of the dialog a page element sits in into "description"
            el = {**el, "dialog": el["description"], "description": ""}
        ctx = self._gate_context(step)
        if el and step.get("id"):
            el = {**el, "view_id": str(step["id"])}   # the line of the view it was chosen from (safety_glue._look_ahead)
        if el:
            ctx["target"] = el = self._with_frame(step, el)
            if kind == "type":
                ctx["focused"] = el              # judged on the field it will type into, not the old focus
        try:
            v = self.safety(name, inp, ctx) or {}
        except Exception as exc:
            v = {"verdict": "ask", "reason": f"safety check failed: {type(exc).__name__}"}
        if v.get("verdict") not in ("allow", "ask", "block"):
            v = {"verdict": "ask", "reason": v.get("reason") or "the safety check gave no verdict"}
        if v.get("verdict") == "block":
            raise computer.ActionError(f"Refused: {v.get('reason') or 'blocked by the safety rules'}")
        if v.get("verdict") == "ask" and not step.get("approved"):
            err = computer.NeedsApproval(v.get("reason") or "this step has consequences")
            err.step = dict(step)
            raise err

    def _gate_input(self, kind: str, step: dict) -> dict:
        """What the step would do, as the gate reads it: its text or keys, and where a pixel step lands."""
        text = str(step.get("text") or step.get("keys") or "")
        if kind == "type" and step.get("submit"):
            text += "\n"                         # Return after typing is judged too (it can send)
        inp = {"text": text}
        if not step.get("id") and "_global" not in step and "x" in step and "y" in step and kind in POINTED:
            # A pixel step from the last look image (not a point a grounding model found): the gate checks
            # that the screen there has not changed since the look and that a found element is near.
            try:
                pts = [self._to_global(float(step["x"]), float(step["y"]))]
                if kind == "drag" and "x2" in step and "y2" in step:
                    pts.append(self._to_global(float(step["x2"]), float(step["y2"])))
                inp["global_points"] = [[float(p[0]), float(p[1])] for p in pts]
            except Exception:
                pass
        return inp

    def _gate_context(self, step: dict) -> dict:
        """The app that gets the step, what has the focus there, and what earlier steps still hold down."""
        try:
            fa = apps.front_app()
            ctx = {"front_app": fa.get("name") or "", "front_bundle": fa.get("bundle_id") or "",
                   "window_title": fa.get("window_title") or "", "focused": axread.focused_element()}
        except Exception:
            ctx = {}
        if (self.web_only or _is_web(step)) and ctx.get("front_app") != webpage.CHROME:
            # Web ids act inside Chrome's page (through the page, even in the background), so the rules for the
            # app that gets the step are Chrome's, not those of whatever app is in front (a terminal there would
            # make a search box's Return look like running a command).
            ctx = {"front_app": webpage.CHROME, "window_title": "", "focused": {}, "web": True}
        held = getattr(self._live_input, "held", None)
        if held is not None and not held.empty:
            # Keys and the mouse button held by earlier steps: typing or a key under them is a chord.
            ctx["held"] = {("mouse" if str(k).startswith("mouse") else str(k)) for k in held.names}
        return ctx

    def _with_frame(self, step: dict, el: dict) -> dict:
        """Preview flight (Freefall dispatch): the companion flies to the element while the gate decides, so the
        target needs its screen frame; web ids are measured in the page, AX ids in the app."""
        sid = str(step.get("id") or "")
        if not sid or el.get("frame") or self.companion is None:
            return el
        try:
            f = webpage.web_frames([sid]).get(sid) if _is_web(step) else axtable.frame_of(sid)
        except Exception:
            f = None
        return {**el, "frame": f} if f else el
