"""Client for the Nova companion cursor (novakit/ui/overlay/companion.py).

    from novakit.ui.overlay.companion_client import Companion
    comp = Companion()
    comp.point(640, 320, "Send")     # right before Nova clicks there
    comp.click_pulse(640, 320)       # right after the click
    comp.highlight(100, 80, 240, 40, "This field")
    comp.circle(400, 300, 30, "Here")
    comp.arrow(200, 500, 400, 310, "Click this")
    comp.typing(300, 220)            # call while typing, every keystroke or line
    comp.hide(); comp.clear(); comp.close()

Drawings, cards and the companion's pills (see novakit/hands/draw.py and novakit/ui/overlay/drawkit.py for the specs):

    comp.send({"cmd": "draw", "spec": {...}})     comp.erase(name="save")   comp.clear_drawings()
    comp.status("acting")             # the stop pill shows while Nova works
    comp.confirm("c1", "Send the email")          comp.confirm_done()
    comp.preview(640, 320); comp.cancel_preview()   # fly there while the safety check decides
    comp.transcript("what the user said"); comp.say("Nova's reply")
    comp.notice("Insert did not run")             # 40 characters, never cut mid-word

What the user does on the overlay comes back as events (listed in companion.py), one dict each, on a background
thread, to on_event (set it in the constructor or later).

All coordinates are global screen points, top-left origin, the same space
CGEvent and Quartz use (any monitor, Retina or not). Every method returns
immediately: commands go to a writer thread and the companion animates on its
own (flights take 120 to 200 ms), so Nova never waits for it.

Nothing here ever raises into the caller. If the companion cannot start or
crashes, every method quietly becomes a no-op. The companion checks and trims every
value itself (messages.py), so this side only sends.
"""

from __future__ import annotations

import math
import os
import sys

from novakit.core import paths
from novakit.ui.overlay.client import Child

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "companion.py")


def _n(v):
    try:
        f = float(v)
    except Exception:
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, 2)


class Companion(Child):
    QUIT = {"cmd": "quit"}
    QUEUE = 256

    def __init__(self, enabled: bool = True, debug_capturable: bool = False,
                 python: str | None = None, script: str | None = None, on_event=None):
        debug = bool(os.environ.get("NOVA_COMPANION_DEBUG"))
        cmd = None
        if enabled and sys.platform == "darwin":
            cmd = [python or paths.python(), script or _SCRIPT]
            if debug_capturable:
                cmd.append("--debug-capturable")
            if debug:
                cmd.append("--debug")
        super().__init__(cmd, debug, on_event)

    def send(self, msg: dict) -> None:
        """Any command (draw, erase, move, shift, settings, ...). Never blocks, never raises."""
        if isinstance(msg, dict) and msg.get("cmd"):
            self._push(dict(msg))

    def point(self, x, y, label: str | None = None, hold: float | None = None) -> None:
        """Fly the companion to (x, y), with an optional short label. hold: stay there that many seconds
        (Guide pointing) instead of fading after the usual idle time."""
        m = {"cmd": "point", "x": _n(x), "y": _n(y), "label": label}
        if hold:
            m["hold"] = _n(hold)
        self._push(m)

    def erase(self, name: str | None = None, rect=None) -> None:
        self._push({"cmd": "erase", "name": name} if name else {"cmd": "erase", "rect": [_n(v) for v in rect or ()]})

    def clear_drawings(self, by_user: bool = False) -> None:
        """Every drawing and card goes; the cursor stays."""
        self._push({"cmd": "clear_drawings", "by": "user" if by_user else "model"})

    def status(self, state: str, text: str | None = None) -> None:
        """Nova's state: the stop pill shows under the companion while it is acting."""
        self._push({"cmd": "status", "state": str(state or ""), "text": text})

    def confirm(self, cid: str, summary: str, seconds: float | None = None) -> None:
        """The confirmation pill: countdown, summary, Cancel and Now. The answer comes back as a confirm event."""
        self._push({"cmd": "confirm", "id": str(cid), "summary": str(summary or ""), "seconds": _n(seconds)})

    def confirm_done(self) -> None:
        """Take the confirmation pill away (answered another way)."""
        self._push({"cmd": "confirm_done"})

    def preview(self, x, y) -> None:
        """Fly to where an action will land while the safety check decides; no ripple."""
        self._push({"cmd": "preview", "x": _n(x), "y": _n(y)})

    def cancel_preview(self) -> None:
        """The previewed action will not run: go back to the pointer."""
        self._push({"cmd": "cancel_preview"})

    def transcript(self, text: str) -> None:
        self._push({"cmd": "bubble", "style": "transcript", "text": str(text or "")})

    def say(self, text: str) -> None:
        self._push({"cmd": "bubble", "style": "say", "text": str(text or "")})

    def notice(self, text: str) -> None:
        self._push({"cmd": "notice", "text": str(text or "")})

    def click_pulse(self, x, y) -> None:
        """A small ripple where Nova clicked."""
        self._push({"cmd": "click", "x": _n(x), "y": _n(y)})

    def highlight(self, x, y, w, h, label: str | None = None, seconds: float = 3) -> None:
        """Rounded rectangle around (x, y, w, h); the companion points at it."""
        self._push({"cmd": "highlight", "x": _n(x), "y": _n(y), "w": _n(w), "h": _n(h),
                    "label": label, "seconds": _n(seconds)})

    def circle(self, x, y, r, label: str | None = None, seconds: float = 3) -> None:
        """A hand-drawn loop around (x, y) with radius r."""
        self._push({"cmd": "circle", "x": _n(x), "y": _n(y), "r": _n(r), "label": label, "seconds": _n(seconds)})

    def arrow(self, x0, y0, x1, y1, label: str | None = None, seconds: float = 3) -> None:
        """An arrow from (x0, y0) to (x1, y1); the label sits at the tail."""
        self._push({"cmd": "arrow", "x0": _n(x0), "y0": _n(y0), "x1": _n(x1), "y1": _n(y1),
                    "label": label, "seconds": _n(seconds)})

    def typing(self, x, y) -> None:
        """A soft caret pulse at (x, y) while Nova types. Fades 1.5 s after the last call."""
        self._push({"cmd": "typing", "x": _n(x), "y": _n(y)})

    def hide(self) -> None:
        """Fade everything out now."""
        self._push({"cmd": "hide"})

    def clear(self) -> None:
        """Remove drawings, ripples and the caret at once."""
        self._push({"cmd": "clear"})
