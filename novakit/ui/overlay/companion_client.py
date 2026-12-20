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

What the user does on the overlay comes back as events, one dict each, on a background thread, to
on_event (set it in the constructor or later): {"event": "draw", "kind": "dismissed"|"cleared"|"paused"|
"resumed", "ids": [...], "names": [...], "by": "user"|"client"}, {"event": "insert", "text": ...},
{"event": "confirm", "id": ..., "approved": bool}, {"event": "stop"}.

All coordinates are global screen points, top-left origin, the same space
CGEvent and Quartz use (any monitor, Retina or not). Every method returns
immediately: commands go to a writer thread and the companion animates on its
own (flights take 120 to 200 ms), so Nova never waits for it.

Nothing here ever raises into the caller. If the companion cannot start or
crashes, every method quietly becomes a no-op.
"""

from __future__ import annotations

import atexit
import json
import math
import os
import subprocess
import sys
import threading
from collections import deque

from novakit.core import paths

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "companion.py")


def _n(v):
    try:
        f = float(v)
    except Exception:
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, 2)


class Companion:
    def __init__(self, enabled: bool = True, debug_capturable: bool = False,
                 python: str | None = None, script: str | None = None, on_event=None):
        self._proc = None
        self.on_event = on_event
        self._alive = False
        self._closing = False
        self._cv = threading.Condition()
        self._queue: deque = deque(maxlen=256)
        if not enabled or sys.platform != "darwin":
            return
        try:
            cmd = [python or paths.python(), script or _SCRIPT]
            if debug_capturable:
                cmd.append("--debug-capturable")
            debug = bool(os.environ.get("NOVA_COMPANION_DEBUG"))
            if debug:
                cmd.append("--debug")
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None if debug else subprocess.DEVNULL,
                close_fds=True,
            )
            self._alive = True
            threading.Thread(target=self._writer, name="nova-companion-writer", daemon=True).start()
            threading.Thread(target=self._reader, name="nova-companion-events", daemon=True).start()
            atexit.register(self.close)
        except Exception:
            self._proc = None
            self._alive = False

    # ---- public API ---------------------------------------------------------------
    @property
    def alive(self) -> bool:
        try:
            return bool(self._alive and self._proc is not None and self._proc.poll() is None)
        except Exception:
            return False

    @property
    def pid(self):
        try:
            return self._proc.pid if self._proc is not None else None
        except Exception:
            return None

    def send(self, msg: dict) -> None:
        """Any command (draw, erase, move, shift, settings, ...). Never blocks, never raises."""
        if isinstance(msg, dict) and msg.get("cmd"):
            self._send(dict(msg))

    def point(self, x, y, label: str | None = None, hold: float | None = None) -> None:
        """Fly the companion to (x, y), with an optional short label. hold: stay there that many seconds
        (Guide pointing) instead of fading after the usual idle time."""
        m = {"cmd": "point", "x": _n(x), "y": _n(y), "label": label}
        if hold:
            m["hold"] = _n(hold)
        self._send(m)

    def erase(self, name: str | None = None, rect=None) -> None:
        self._send({"cmd": "erase", "name": name} if name else {"cmd": "erase", "rect": [_n(v) for v in rect or ()]})

    def clear_drawings(self, by_user: bool = False) -> None:
        """Every drawing and card goes; the cursor stays."""
        self._send({"cmd": "clear_drawings", "by": "user" if by_user else "model"})

    def status(self, state: str, text: str | None = None) -> None:
        """Nova's state: the stop pill shows under the companion while it is acting."""
        self._send({"cmd": "status", "state": str(state or ""), "text": text})

    def confirm(self, cid: str, summary: str, seconds: float | None = None) -> None:
        """The confirmation pill: countdown, summary, Cancel and Now. The answer comes back as a confirm event."""
        self._send({"cmd": "confirm", "id": str(cid), "summary": str(summary or ""), "seconds": _n(seconds)})

    def confirm_done(self) -> None:
        """Take the confirmation pill away (answered another way)."""
        self._send({"cmd": "confirm_done"})

    def preview(self, x, y) -> None:
        """Fly to where an action will land while the safety check decides; no ripple."""
        self._send({"cmd": "preview", "x": _n(x), "y": _n(y)})

    def cancel_preview(self) -> None:
        """The previewed action will not run: go back to the pointer."""
        self._send({"cmd": "cancel_preview"})

    def transcript(self, text: str) -> None:
        self._send({"cmd": "bubble", "style": "transcript", "text": str(text or "")[:400]})

    def say(self, text: str) -> None:
        self._send({"cmd": "bubble", "style": "say", "text": str(text or "")[:400]})

    def notice(self, text: str) -> None:
        self._send({"cmd": "notice", "text": str(text or "")})

    def click_pulse(self, x, y) -> None:
        """A small ripple where Nova clicked."""
        self._send({"cmd": "click", "x": _n(x), "y": _n(y)})

    def highlight(self, x, y, w, h, label: str | None = None, seconds: float = 3) -> None:
        """Rounded rectangle around (x, y, w, h); the companion points at it."""
        self._send({"cmd": "highlight", "x": _n(x), "y": _n(y), "w": _n(w), "h": _n(h),
                    "label": label, "seconds": _n(seconds)})

    def circle(self, x, y, r, label: str | None = None, seconds: float = 3) -> None:
        """A hand-drawn loop around (x, y) with radius r."""
        self._send({"cmd": "circle", "x": _n(x), "y": _n(y), "r": _n(r),
                    "label": label, "seconds": _n(seconds)})

    def arrow(self, x0, y0, x1, y1, label: str | None = None, seconds: float = 3) -> None:
        """An arrow from (x0, y0) to (x1, y1); the label sits at the tail."""
        self._send({"cmd": "arrow", "x0": _n(x0), "y0": _n(y0), "x1": _n(x1), "y1": _n(y1),
                    "label": label, "seconds": _n(seconds)})

    def typing(self, x, y) -> None:
        """A soft caret pulse at (x, y) while Nova types. Fades 1.5 s after the last call."""
        self._send({"cmd": "typing", "x": _n(x), "y": _n(y)})

    def hide(self) -> None:
        """Fade everything out now."""
        self._send({"cmd": "hide"})

    def clear(self) -> None:
        """Remove drawings, ripples and the caret at once."""
        self._send({"cmd": "clear"})

    def close(self, timeout: float = 1.5) -> None:
        """Ask the companion to quit, then make sure it is gone."""
        proc = self._proc
        if proc is None:
            return
        try:
            self._send({"cmd": "quit"})
            with self._cv:
                self._closing = True
                self._cv.notify()
            try:
                proc.wait(timeout=timeout)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            self._alive = False
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    # ---- internals --------------------------------------------------------------------
    def _reader(self) -> None:
        """User events from the companion's stdout, handed to on_event."""
        proc = self._proc
        try:
            for raw in proc.stdout:
                try:
                    evt = json.loads(raw)
                except Exception:
                    continue
                cb = self.on_event
                if isinstance(evt, dict) and "event" in evt and cb is not None:
                    try:
                        cb(evt)
                    except Exception:
                        pass
        except Exception:
            pass

    def _send(self, msg: dict) -> None:
        if not self._alive:
            return
        if msg.get("label") is not None:
            msg["label"] = " ".join(str(msg["label"]).split())[:60] or None
        try:
            with self._cv:
                self._queue.append(msg)
                self._cv.notify()
        except Exception:
            pass

    def _writer(self) -> None:
        """Only this thread touches the pipe, so callers never block on it."""
        proc = self._proc
        try:
            while True:
                with self._cv:
                    while not self._queue:
                        if self._closing:
                            return
                        self._cv.wait(0.5)
                        if not self._queue and proc.poll() is not None:
                            self._alive = False
                            return
                    msgs = list(self._queue)
                    self._queue.clear()
                data = "".join(json.dumps(m, separators=(",", ":")) + "\n" for m in msgs)
                proc.stdin.write(data.encode("utf-8"))
                proc.stdin.flush()
                if any(m.get("cmd") == "quit" for m in msgs):
                    return
        except Exception:
            self._alive = False
