"""The clients Nova drives its overlay processes with: Child (any helper process spoken to in JSON lines) and Overlay
(the mascot, nova_overlay.py or the native app). The companion's client is companion_client.py.

    from novakit.ui.overlay.client import Overlay
    ov = Overlay(on_event=handle)   # the mascot's events (double-click, drag, snooze): see nova_overlay.py
    ov.state("listening")
    ov.level(0.4)                   # call as often as you like, never blocks
    ov.caption("Opening your notes")
    ov.mode("active")               # listening to everything: a steady ring
    ov.close()

Nothing here ever raises into the caller. If a process cannot start or crashes, every method quietly becomes a
no-op; the mascot is started again (with a growing wait) and told its state, look, mode and alarm again. on_event is called with one dict per event on a background thread (hop to your own thread or loop if you need
to); exceptions it raises are swallowed.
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

import numpy as np

from novakit.core import paths
from novakit.core.log import log
from novakit.ui import native
from novakit.ui.overlay.drawkit_cards import fit

MODES = ("passive", "active")
_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nova_overlay.py")



MOUTH_EVERY = 0.04            # how often the mouth moves with Nova's voice: 25 times a second


def loudness(samples, every: float = MOUTH_EVERY, rate: int = 48000) -> list[float]:
    """The loudness 0..1 of each `every` seconds of a 48 kHz sound, on the scale the mascot has always used."""
    a = np.asarray(samples, dtype=np.float32).ravel()
    if not len(a):
        return []
    step = max(1, int(rate * every))
    n = -(-len(a) // step)
    a = np.pad(a, (0, n * step - len(a)))
    return [round(min(1.0, float(v) * 8), 3) for v in np.sqrt(np.mean(a.reshape(n, step) ** 2, axis=1))]

class Child:
    """A helper process: commands go to its stdin as JSON lines from one writer thread, so callers never wait on the
    pipe; events come back on its stdout and go to on_event."""
    QUIT: dict                 # the command that asks the process to quit (each client sets it)
    QUEUE = 64
    RESPAWN = False            # start the process again when it ends on its own
    BACKOFF = (1.0, 60.0)      # seconds before the first restart, and the most between two
    STEADY_S = 60.0            # a process that lasted this long starts the backoff over

    def __init__(self, cmd: list[str] | None, debug: bool = False,
                 on_event: Optional[Callable[[dict], None]] = None):
        self.on_event = on_event
        self._proc = None
        self._alive = False
        self._closing = False
        self._cv = threading.Condition()
        self._queue: deque = deque(maxlen=self.QUEUE)
        self._closed = threading.Event()
        self._cmd, self._debug = cmd, debug
        self._started, self._delay = 0.0, 0.0
        if cmd is not None and self._start():
            atexit.register(self.close)

    def _start(self) -> bool:
        try:
            proc = subprocess.Popen(self._cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=None if self._debug else subprocess.DEVNULL, close_fds=True)
        except Exception:
            return False
        with self._cv:
            if self._closing:
                proc.kill()
                return True
            self._proc, self._alive, self._started = proc, True, time.monotonic()
            self._queue.clear()
            self._queue.extend(self._replay())          # a new process is told what the old one knew
            self._cv.notify_all()
        threading.Thread(target=self._writer, args=(proc,), name=f"{type(self).__name__}-writer", daemon=True).start()
        threading.Thread(target=self._reader, args=(proc,), name=f"{type(self).__name__}-events", daemon=True).start()
        return True

    def _replay(self) -> list[dict]:
        return []

    def _ended(self, proc) -> None:
        """The process closed its end without being asked: start another, waiting longer each time it fails."""
        with self._cv:
            if self._closing or proc is not self._proc:
                return
            self._alive = False
            self._cv.notify_all()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        steady = time.monotonic() - self._started >= self.STEADY_S
        while True:
            first, most = self.BACKOFF
            self._delay = first if steady or not self._delay else min(self._delay * 2, most)
            steady = False
            log(f"(the mascot stopped; starting it again in {self._delay:g}s)")
            if self._closed.wait(self._delay) or self._start():
                return

    @property
    def alive(self) -> bool:
        try:
            return bool(self._alive and self._proc is not None and self._proc.poll() is None)
        except Exception:
            return False

    def close(self, timeout: float = 1.5) -> None:
        """Ask the process to quit, then make sure it is gone."""
        proc = self._proc
        if proc is None:
            return
        self._push(dict(self.QUIT))
        with self._cv:
            self._closing = True
            proc = self._proc
            self._cv.notify_all()
        self._closed.set()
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

    # ---- the pipe -------------------------------------------------------------------------------------------
    def _push(self, msg: dict) -> None:
        if not self._alive:
            return
        with self._cv:
            self._queue.append(msg)
            self._cv.notify()

    def _take(self) -> list[dict]:
        """What to write now (called with the lock held): everything queued."""
        msgs = list(self._queue)
        self._queue.clear()
        return msgs

    def _wait_time(self) -> float:
        """How long the writer sleeps when there is nothing to write (it also wakes on every push)."""
        return 0.5

    def _reader(self, proc) -> None:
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
        if self.RESPAWN:
            self._ended(proc)

    def _writer(self, proc) -> None:
        try:
            while True:
                with self._cv:
                    while True:
                        if proc is not self._proc:
                            return
                        msgs = self._take()
                        if msgs:
                            break
                        if self._closing:
                            return
                        self._cv.wait(self._wait_time())
                        if proc.poll() is not None:
                            if proc is self._proc:
                                self._alive = False
                            return
                proc.stdin.write("".join(json.dumps(m, separators=(",", ":")) + "\n" for m in msgs).encode("utf-8"))
                proc.stdin.flush()
                if self.QUIT in msgs:
                    return
        except Exception:       # broken pipe or the process died
            if proc is self._proc:
                self._alive = False
                if self.RESPAWN and not self._closing:
                    proc.kill()   # so the reader sees it end and starts another


class Overlay(Child):
    """The mascot near the top of the screen."""
    QUIT = {"quit": True}
    LEVEL_INTERVAL = 1.0 / 30.0
    RESPAWN = True
    STICKY = ("look", "state", "mode", "feel", "alarm")   # what the mascot must still know after a restart

    def __init__(self, enabled: bool = True, debug_capturable: bool = False, python: str | None = None,
                 on_event: Optional[Callable[[dict], None]] = None, state_file: str | None = None):
        self._level = None                     # latest level not yet sent
        self._last_level_sent = None
        self._last_level_time = 0.0
        self._sticky: dict = {}
        self._lost = False                     # the queue overflowed: something sticky may be gone
        debug = bool(os.environ.get("NOVA_OVERLAY_DEBUG"))
        cmd = None
        if enabled and sys.platform == "darwin":
            app = native.binary()            # the native app speaks the same lines (novakit/ui/native.py)
            cmd = [str(app), "--pipe"] if app else [python or paths.python(), _SCRIPT]
            if debug_capturable:
                cmd.append("--debug-capturable")
            if state_file and not app:
                cmd += ["--state-file", state_file]
            if debug:
                cmd.append("--debug")
        super().__init__(cmd, debug, on_event)

    def _push(self, msg: dict) -> None:
        with self._cv:
            for key in self.STICKY:
                if key in msg:
                    self._sticky[key] = msg
            self._lost = self._lost or len(self._queue) == self.QUEUE
        super()._push(msg)

    def _replay(self) -> list[dict]:
        self._last_level_sent, self._lost = None, False
        return [self._sticky[k] for k in self.STICKY if k in self._sticky]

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

    def voice(self, samples, starts_in: float) -> None:
        """A sound Nova plays `starts_in` seconds from now (48 kHz): the mouth follows its loudness."""
        levels = loudness(samples)
        if levels and max(levels) > 0:
            self._push({"talk": {"in": round(float(starts_in), 3), "every": MOUTH_EVERY, "levels": levels}})

    def feel(self, name: str) -> None:
        """The feeling on the mascot's face (happy, sad, ...); "" for none."""
        self._push({"feel": str(name or "")})

    def look(self, look: dict) -> None:
        """How Nova looks on screen: the mascot's colour and parts, or the avatar's (settings/drawing.py mascot_look)."""
        self._push({"look": look})

    def caption(self, text: str) -> None:
        """Short line under the mascot (auto-hides). Empty string hides it."""
        self._push({"caption": fit(text, 60)})

    def alarm(self, text: str) -> None:
        """Something is wrong: Nova turns red with a short reason until alarm("") clears it."""
        self._push({"alarm": fit(text, 120)})

    def show(self) -> None:
        """Bring Nova back early after the user chose "Hide for an hour"."""
        self._push({"show": True})

    def _take(self) -> list[dict]:
        """The queue, plus the latest level once a frame (and only when it changed)."""
        msgs = super()._take()
        if self._lost:
            msgs += self._replay()
        lvl = self._level
        if lvl is not None and time.monotonic() - self._last_level_time >= self.LEVEL_INTERVAL:
            self._level = None
            if self._last_level_sent is None or abs(lvl - self._last_level_sent) > 0.004:
                msgs.append({"level": round(lvl, 3)})
                self._last_level_sent = lvl
            self._last_level_time = time.monotonic()
        return msgs

    def _wait_time(self) -> float:
        if self._level is None:
            return 0.5
        return max(0.001, self.LEVEL_INTERVAL - (time.monotonic() - self._last_level_time))
