"""Listening modes (settings listening.*): passive or active.

Design: one tap of Right Option switches Nova to listening to everything (active); another tap switches back to
passive (the wake word plus the "is it for me?" decision). The same switch works by voice, so no button is
needed, and the key is configurable.

passive (the default): the wake word, plus the quick "is it for me?" decision (novakit/brain/decide/heard_gate.py).
active: everything heard is for Nova. No wake word, no decision call (faster, and no money spent on it); every
        utterance is answered. Stop, cancel and pause words work as always.

Ways in and out, each logged as one line ("(listening: active, by Right Option)"):
- a tap of the talk key (hotkeys.talk, Right Option by default) toggles;
- by voice, in any words: the model's `listening` tool;
- the model's settings tool or the Nova window (listening.mode), noticed by sync();
- active goes back to passive by itself after listening.active_idle_min minutes with nothing heard (0 = never),
  and when the user ends the conversation (novakit/brain/decide/orders.py).

The mode is the setting itself, so the window, the menu bar and a restart all see the same thing.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

PASSIVE, ACTIVE = "passive", "active"
MODES = (PASSIVE, ACTIVE)
# The short spoken confirmation of each switch: made once per voice and replayed at once
# (novakit/voice/speak/player.py _load_acks; clip keys MODE_CLIPS).
LINES = {ACTIVE: "Listening to everything.", PASSIVE: "Only when you call me."}
MODE_CLIPS = {ACTIVE: "mode_active", PASSIVE: "mode_passive"}
DEFAULT_IDLE_MIN = 10


def _minutes(m: float) -> str:
    return f"{int(m)}" if float(m) == int(m) else f"{m:g}"


class ListenMode:
    """The listening mode of one Nova. Thread safe: the hotkey thread, the main loop and the side worker use it.
    on_change(mode, how) runs after every switch, whoever made it."""

    def __init__(self, settings, log: Callable[[str], None] | None = None, clock: Callable[[], float] = time.time):
        self.settings = settings
        self.log = log or (lambda line: None)
        self.clock = clock
        self.on_change: Callable[[str, str], None] | None = None
        self._lock = threading.Lock()
        self._seen = self._read()
        self.since = clock()               # when the current mode began (the idle timer starts here at most)

    # ------------------------------------------------------------------ reading
    def _cfg(self) -> dict:
        try:
            return (self.settings.get() or {}).get("listening") or {}
        except Exception:
            return {}

    def _read(self) -> str:
        m = str(self._cfg().get("mode") or PASSIVE)
        return m if m in MODES else PASSIVE

    @property
    def mode(self) -> str:
        return self._read()

    @property
    def active(self) -> bool:
        return self._read() == ACTIVE

    def idle_min(self) -> float:
        try:
            return max(0.0, float(self._cfg().get("active_idle_min", DEFAULT_IDLE_MIN)))
        except (TypeError, ValueError):
            return float(DEFAULT_IDLE_MIN)

    # ------------------------------------------------------------------ switching
    def set(self, mode: str, how: str, source: str = "listening") -> bool:
        """Switch to `mode`; True when it changed. Saves listening.mode (`source` goes to the change log), logs
        one line and calls on_change."""
        if mode not in MODES:
            return False
        with self._lock:
            if self._read() == mode:
                self._seen = mode
                return False
            try:
                r = self.settings.update({"listening.mode": mode}, source=source)
            except Exception:
                return False
            if not str(r).startswith("Changed"):
                return False
            self._seen = mode
            self.since = self.clock()
        self._changed(mode, how)
        return True

    def toggle(self, how: str, source: str = "listening") -> str:
        """Passive to active, active to passive. Returns the mode now."""
        new = PASSIVE if self.active else ACTIVE
        self.set(new, how, source)
        return self._read()

    def sync(self) -> str | None:
        """Notice a switch made elsewhere (the model's settings tool, the Nova window). Returns the new mode, or
        None when nothing changed."""
        with self._lock:
            now = self._read()
            if now == self._seen:
                return None
            self._seen = now
            self.since = self.clock()
        self._changed(now, "changed in settings")
        return now

    def _changed(self, mode: str, how: str) -> None:
        self.log(f"  (listening: {mode}, {how})")
        cb = self.on_change
        if cb is not None:
            try:
                cb(mode, how)
            except Exception:
                pass

    # ------------------------------------------------------------------ back to passive by itself
    def idle_expired(self, last_heard: float, now: float | None = None) -> bool:
        """Active, and nothing heard for listening.active_idle_min minutes (0 = never)."""
        if not self.active:
            return False
        m = self.idle_min()
        if m <= 0:
            return False
        now = self.clock() if now is None else now
        return now - max(float(last_heard or 0.0), self.since) >= m * 60

    def idle_note(self) -> str:
        return f"after {_minutes(self.idle_min())} min of quiet"
