"""Wires the model's drawings and the companion's pills and bubble into Nova, so the Brain only calls in.

    w = companion_wiring.attach(nova)     # after nova.companion and nova.brain exist; None without a companion
    w.drawer                              # draw.Drawer: the draw and show_answer tools, guide show
    w.state(name)                         # the mascot's state: "acting" shows the stop pill
    w.transcript(text) / w.reply(text)    # the bubble beside the companion
    w.feedback_blocks()                   # drawing events for the next user turn

The confirmation pill follows the one action waiting for a yes (novakit.safety.approvals.Approvals): it appears when Nova
asks, Now and Cancel answer exactly like Return and Esc (Nova._key_answer, the same path as a spoken yes or
no), and it goes when the question is answered, dropped or expired. Its countdown running out only takes the
pill away: the spoken question keeps its own time.
"""
from __future__ import annotations

import threading
import time

from novakit.hands import draw as draw_mod
from novakit.hands import draw_screen
from novakit.hands import guide as guide_mod
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC
from novakit.hands import actgrammar_space as AGS
from novakit.hands import capture
from novakit.ui import native

POLL = 0.25          # the approvals watcher
PREVIEW_ACTIONS = {"left_click", "right_click", "double_click", "triple_click", "middle_click", "left_click_drag",
                   "left_mouse_down"}


class Wiring:
    def __init__(self, nova, start_threads: bool = True):
        self.nova = nova
        self.brain = nova.brain
        self.companion = nova.companion
        b = self.brain
        self.drawer = draw_mod.Drawer(
            companion=self.companion, settings=b.settings.get,
            mapper=draw_screen.Mapper(b.computer, space=self.space), act=self._act, type_text=self._type,
            guide_active=self.guide_active, forward=self._forward, own_pids=self._own_pids,
            start_tracker=start_threads)
        self.drawer.settings_store = b.settings
        if self.companion is not None:
            self.companion.on_event = self.drawer.on_event
        self._pill = None            # (pill id, approvals pending identity)
        self._seq = 0
        self._answered = None        # the pending identity whose pill was clicked or ran out
        self._stop = threading.Event()
        self.drawer.sync_settings()
        if start_threads:
            threading.Thread(target=self._watch, name="nova-confirm-pill", daemon=True).start()

    # ---- the model's coordinate space and guide mode -------------------------------------------------------
    def space(self) -> str:
        try:
            f = self.brain.fast
            return AGS.coordinate_space(getattr(f, "coord_space", "auto"), getattr(f, "model_name", ""))
        except Exception:
            return "pixels"

    def guide_active(self) -> bool:
        """Guide mode: the hands' input mode is guide, a guide walk runs, or this request started one."""
        b = self.brain
        try:
            if getattr(b.fast, "mode", "") == "guide":
                return True
            g = getattr(b, "guide", None)
            if g is not None and g.status().get("running"):
                return True
        except Exception:
            pass
        return getattr(b, "guide_turn", None) is not None and b.guide_turn == b.user_turns

    def refuses(self, name: str, inp: dict) -> str | None:
        """Guide never acts, enforced here for every tool call (Brain._run_tool asks first)."""
        return guide_mod.refuses(name, inp) if self.guide_active() else None

    def zoom(self, inp: dict):
        x, y, w, h = (inp.get(k) for k in ("x", "y", "w", "h"))
        if self.space() == "norm1000":
            try:
                s = AGS.step_to_pixels({"do": "inspect", "x": x, "y": y, "w": w, "h": h},
                                              *self.brain.computer.size)
                x, y, w, h = s["x"], s["y"], s["w"], s["h"]
            except Exception:
                pass
        return guide_mod.zoom(self.brain.fast, x, y, w, h)

    def show(self, inp: dict) -> str:
        return guide_mod.show(self.drawer, str(inp.get("answer") or ""), inp.get("marks") or [],
                              turn=self.brain.user_turns)

    # ---- the drawer's hands ---------------------------------------------------------------------------------
    def _act(self, steps):
        """In-app drawing: hold, move and release steps through the model's act path (the gate, the yes)."""
        return self.brain.run_act({"steps": steps})

    def _type(self, text: str, approved: bool):
        """Insert from the answer card: one clean line at the focus, through the hands and the safety gate.
        approved only after the user clicked Now on its confirmation pill."""
        step = {"do": "insert", "text": text}
        if approved:
            step["approved"] = True
        return self.brain.fast.act([step])

    def _own_pids(self):
        try:
            return capture.own_pids()
        except Exception:
            return ()

    # ---- companion events Nova handles ----------------------------------------------------------------------
    def _forward(self, ev: dict) -> None:
        kind = ev.get("event")
        if kind == "stop":
            self.nova._hotkey_stop()                    # the stop pill: like saying stop
            return
        if kind == "confirm":
            pill = self._pill
            if pill is None or ev.get("id") != pill[0]:
                return
            self._pill, self._answered = None, pill[1]     # it stays gone while that question is still open
            if ev.get("approved"):
                self.nova._key_answer(True)             # Now: a yes, the same path as Return or a spoken yes
            elif not ev.get("timeout"):
                self.nova._key_answer(False)            # Cancel: a no
            # A countdown that ran out only withdraws the pill; the spoken question keeps its own time.

    # ---- the confirmation pill follows Approvals ------------------------------------------------------------
    def check_pill(self) -> None:
        """One step of the watcher (tests call it directly)."""
        c = self.companion
        ap = getattr(self.brain, "approvals", None)
        if c is None or ap is None:
            return
        p = ap.pending
        try:
            if p and ap.expired():
                p = None
        except Exception:
            pass
        ident = (p.get("key"), p.get("at")) if p else None
        if self._pill is not None and (ident is None or self._pill[1] != ident):
            self._pill = None
            c.confirm_done()
        if ident is None or self._pill is not None or ident == self._answered:
            return
        settings = self.brain.settings.get()["companion"]
        if not settings["confirm_pill"]:
            return
        self._seq += 1
        pid = f"ask-{self._seq}"
        self._pill = (pid, ident)
        c.confirm(pid, summary(p.get("reason") or ""), float(settings["confirm_seconds"]))

    def _watch(self):
        while not self._stop.is_set():
            try:
                self.check_pill()
            except Exception:
                pass
            time.sleep(POLL)

    def close(self):
        self._stop.set()

    # ---- preview flight (Freefall dispatch: the buddy flies to the target while the check runs) -------------
    def preview_point(self, name: str, inp: dict, ctx: dict):
        """The global point an action is about to hit, or None."""
        if name not in PREVIEW_ACTIONS:
            return None
        inp = inp if isinstance(inp, dict) else {}
        pts = inp.get("global_points")
        if pts:
            return float(pts[0][0]), float(pts[0][1])
        if inp.get("coordinate") is not None:
            try:
                p = self.brain.computer.to_global(inp["coordinate"])
                return float(p.x), float(p.y)
            except Exception:
                return None
        t = (ctx or {}).get("target") if isinstance(ctx, dict) else None
        f = (t or {}).get("frame") if isinstance(t, dict) else None
        if isinstance(f, dict) and {"x", "y", "w", "h"} <= set(f):
            return f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
        return None

    def preview_start(self, name: str, inp: dict, ctx: dict) -> bool:
        c = self.companion
        if c is None:
            return False
        p = self.preview_point(name, inp, ctx)
        if p is None:
            return False
        try:
            c.preview(*p)
            return True
        except Exception:
            return False

    def preview_end(self, verdict: str) -> None:
        """Allowed: the action itself lands the companion (its click ripple). Asked or blocked: it is withdrawn."""
        if verdict != "allow" and self.companion is not None:
            try:
                self.companion.cancel_preview()
            except Exception:
                pass

    # ---- state, bubble, feedback ----------------------------------------------------------------------------
    def state(self, name: str) -> None:
        c = self.companion
        if c is not None:
            try:
                c.status(str(name))
            except Exception:
                pass

    def _tell(self, kind: str, text: str) -> None:
        """The native app's panel shows the words: "heard" and "said" events on the window server."""
        ui = getattr(self.nova, "ui", None)
        if ui is not None and text and native.binary():
            try:
                ui.publish(kind, {"text": str(text)[:600]})
            except Exception:
                pass

    def transcript(self, text: str) -> None:
        self._tell("heard", text)
        if self.companion is not None and text:
            try:
                self.companion.transcript(text)
            except Exception:
                pass

    def reply(self, text: str) -> None:
        self._tell("said", text)
        if self.companion is not None and text:
            try:
                self.companion.say(text)
            except Exception:
                pass

    def feedback_blocks(self) -> list:
        lines = self.drawer.take_feedback()
        return [{"type": "text", "text": "[drawing event] " + "; ".join(lines)}] if lines else []

    def settings_changed(self) -> None:
        self.drawer.sync_settings()


def summary(reason: str) -> str:
    """The pill's words: what waits for a yes, short (Freefall summarize: a few words, never mid-word)."""
    s = " ".join(str(reason or "").split()).rstrip(".")
    s = s[:1].upper() + s[1:] if s else "Go ahead"
    return KC.fit(s, K.NOTICE_LIMIT)


def attach(nova, start_threads: bool = True):
    """The wiring for a running Nova, or None without a companion (no overlay)."""
    if getattr(nova, "companion", None) is None:
        return None
    return Wiring(nova, start_threads=start_threads)
