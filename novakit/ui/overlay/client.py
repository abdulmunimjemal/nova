"""Small client the assistant uses to drive the Nova overlay process.

    from novakit.ui.overlay.client import Overlay
    ov = Overlay()
    ov.state("listening")
    ov.level(0.4)            # call as often as you like, never blocks
    ov.caption("Opening Safari")
    ov.mode("active")        # listening to everything: a steady ring
    ov.close()

Nothing here ever raises into the caller. If the overlay cannot start or
crashes, every method quietly becomes a no-op.

The user can drag Nova around (the position is remembered), double-click it,
or right-click it for a small menu. Those actions arrive as events: pass
on_event=callback and it is called with one dict per event, on a background
thread (hop to your own thread or loop if you need to):

    {"event": "open_window"}                 double-click on Nova
    {"event": "snooze", "minutes": 60}       "Hide for an hour" (the overlay
                                             already hid itself; ov.show()
                                             brings it back early)
    {"event": "moved", "x": 754, "y": 33, "screen": "Built-in Retina Display"}
                                             drag ended, top-left in global
                                             screen points
    {"event": "reset_position"}              "Move back to top"

Exceptions raised by the callback are swallowed.
"""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Callable, Optional

from novakit.core import paths
from novakit.ui import native

try:
    from novakit.ui.overlay.drawkit import fit as _drawkit_fit
except ImportError:  # run from inside novakit/ui/overlay/
    from drawkit import fit as _drawkit_fit


def _fit(text, limit: int) -> str:
    """One line of at most `limit` characters, cut at a word with an ellipsis (Freefall CompanionNotice.fit)."""
    return _drawkit_fit(str(text), limit) if str(text).strip() else ""

STATES = ("sleeping", "waking", "listening", "thinking", "speaking", "acting", "error")
MODES = ("passive", "active")
_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nova_overlay.py")


class Overlay:
    LEVEL_INTERVAL = 1.0 / 30.0

    def __init__(self, enabled: bool = True, debug_capturable: bool = False,
                 python: str | None = None,
                 on_event: Optional[Callable[[dict], None]] = None,
                 state_file: str | None = None):
        self._proc = None
        self._alive = False
        self._cv = threading.Condition()
        self._queue: deque = deque(maxlen=64)   # state / caption / quit messages
        self._level = None                     # latest level not yet sent
        self._last_level_sent = None
        self._last_level_time = 0.0
        self._closing = False
        self._on_event = on_event
        if not enabled or sys.platform != "darwin":
            return
        try:
            app = native.binary()            # the native app speaks the same lines (novakit/ui/native.py)
            cmd = [str(app), "--pipe"] if app else [python or paths.python(), _SCRIPT]
            if debug_capturable:
                cmd.append("--debug-capturable")
            if state_file and not app:
                cmd += ["--state-file", state_file]
            debug = bool(os.environ.get("NOVA_OVERLAY_DEBUG"))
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
            threading.Thread(target=self._writer, name="nova-overlay-writer", daemon=True).start()
            threading.Thread(target=self._reader, name="nova-overlay-events", daemon=True).start()
            atexit.register(self.close)
        except Exception:
            self._proc = None
            self._alive = False

    # ---- public API -----------------------------------------------------------
    @property
    def alive(self) -> bool:
        try:
            return bool(self._alive and self._proc is not None and self._proc.poll() is None)
        except Exception:
            return False

    def state(self, name: str) -> None:
        """Set the mascot state: sleeping, waking, listening, thinking, speaking, acting, error."""
        if isinstance(name, str):
            self._push({"state": name})

    def mode(self, name: str) -> None:
        """The listening mode: "active" (everything heard is for Nova) shows a steady ring; "passive" none."""
        if name in MODES:
            self._push({"mode": name})

    def level(self, x: float) -> None:
        """Live audio level 0..1. Coalesced and sent at most ~30 times a second."""
        if not self._alive:
            return
        try:
            v = max(0.0, min(1.0, float(x)))
        except Exception:
            return
        with self._cv:
            self._level = v
            self._cv.notify()

    def caption(self, text: str) -> None:
        """Short line under the mascot (auto-hides). Empty string hides it."""
        try:
            self._push({"caption": "" if text is None else _fit(text, 60)})
        except Exception:
            pass

    def alarm(self, text: str) -> None:
        """Something is wrong: Nova turns red with a short reason until alarm("") clears it."""
        try:
            self._push({"alarm": "" if text is None else _fit(text, 120)})
        except Exception:
            pass

    def show(self) -> None:
        """Bring Nova back early after the user chose "Hide for an hour"."""
        self._push({"show": True})

    def close(self, timeout: float = 1.5) -> None:
        """Ask the overlay to quit, then make sure it is gone."""
        proc = self._proc
        if proc is None:
            return
        try:
            self._push({"quit": True})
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

    # ---- internals --------------------------------------------------------------
    def _push(self, msg: dict) -> None:
        if not self._alive:
            return
        try:
            with self._cv:
                self._queue.append(msg)
                self._cv.notify()
        except Exception:
            pass

    def _reader(self) -> None:
        """Read user events from the overlay's stdout and hand them to on_event."""
        proc = self._proc
        try:
            for raw in proc.stdout:
                try:
                    evt = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(evt, dict) or "event" not in evt:
                    continue
                cb = self._on_event
                if cb is not None:
                    try:
                        cb(evt)
                    except Exception:
                        pass
        except Exception:
            pass

    def _writer(self) -> None:
        """Only this thread touches the pipe, so callers never block on it."""
        proc = self._proc
        try:
            while True:
                with self._cv:
                    while True:
                        if self._queue:
                            break
                        if self._closing:
                            return
                        if self._level is not None:
                            wait = self.LEVEL_INTERVAL - (time.monotonic() - self._last_level_time)
                            if wait <= 0:
                                break
                            self._cv.wait(wait)
                        else:
                            self._cv.wait(0.5)
                            if proc.poll() is not None:
                                self._alive = False
                                return
                    msgs = list(self._queue)
                    self._queue.clear()
                    lvl = self._level
                    if lvl is not None and time.monotonic() - self._last_level_time >= self.LEVEL_INTERVAL:
                        self._level = None
                        if self._last_level_sent is None or abs(lvl - self._last_level_sent) > 0.004:
                            msgs.append({"level": round(lvl, 3)})
                            self._last_level_sent = lvl
                        self._last_level_time = time.monotonic()
                if not msgs:
                    continue
                data = "".join(json.dumps(m, separators=(",", ":")) + "\n" for m in msgs)
                proc.stdin.write(data.encode("utf-8"))
                proc.stdin.flush()
                if any(m.get("quit") for m in msgs):
                    return
        except Exception:
            # Broken pipe or the overlay died: go quiet for good.
            self._alive = False
