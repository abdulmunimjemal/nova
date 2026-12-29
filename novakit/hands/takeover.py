"""Did the user touch the mouse or keyboard? Without Input Monitoring.

Reads macOS's own "seconds since the last event of this type" counters for
the HID system state (CGEventSourceSecondsSinceLastEventType with
kCGEventSourceStateHIDSystemState). No event tap, so no Input Monitoring
permission, and nothing the user types is ever seen: only when the last
event of each kind happened.

Measured on this Mac (2026-12-16): events Nova sends to one app with
CGEventPostToPid do NOT touch these counters; events posted to the HID
stream with CGEventPost DO (whatever the event source). So Nova calls
note_posted() for every event it posts with CGEventPost, and activity within
OWN_EVENT_SLACK of one of those is taken as Nova's own. A key can be counted later than it was
posted, when an app holds it back to look at it first (a screenshot app and its shortcut, 20 Dec:
Nova took its own key for the user's, twice): OWN_KEY_LATE.

The rule is Freefall's takeover arbiter (FreefallCore/Safety.swift,
InputArbiter and PointerTolerance, MIT, github.com/walidboulanouar/freefall):
- a key press, mouse button, scroll, drag or modifier change by the user
  is a takeover at once;
- pointer motion counts only past a tolerance: Freefall's Standard is
  3 motion events in 0.25 s (any distance); a counter cannot count events,
  so here motion counts when the pointer is at least `min_travel` points
  (default 3, Assistive 48) away from where it was at `t` (or where Nova
  last put it);
- Esc twice within 1 s (kill_switch) stops everything.

Each call is about 0.002 ms per counter (measured: 0.18 ms for 1,000 calls).
"""

from __future__ import annotations

import math
import threading
import time
from novakit.core import autorelease

try:
    import Quartz as Q
except ImportError:  # not macOS, or pyobjc missing: never reports activity
    Q = None

# Freefall's PointerTolerance: moveThreshold / moveWindow / minTravel.
TOLERANCES = {
    "sensitive": dict(min_travel=1.0),
    "standard": dict(min_travel=3.0),
    "assistive": dict(min_travel=48.0),
}
OWN_EVENT_SLACK = 0.06  # s: HID activity this close to Nova's own post is Nova's
OWN_KEY_LATE = 0.4  # s: a key counted up to this long after Nova posted one is Nova's
ESC_WINDOW = 1.0  # s: Esc twice within this stops everything (Freefall's KillSwitch)

if Q is not None:
    _HID = Q.kCGEventSourceStateHIDSystemState
    # Kinds that interrupt at once (Freefall: keyDown, mouseDown, scroll, drag, flagsChanged).
    _INSTANT = {
        "key": (Q.kCGEventKeyDown,),
        "click": (Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown),
        "scroll": (Q.kCGEventScrollWheel,),
        "drag": (Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged),
        "modifier": (Q.kCGEventFlagsChanged,),
    }
    _MOVE = Q.kCGEventMouseMoved
else:
    _HID = None
    _INSTANT = {}
    _MOVE = None

_lock = threading.Lock()
_own: dict[str, float] = {}  # kind -> monotonic time Nova last posted one with CGEventPost
# kind -> Nova's recent post times. A drag posts a mouse down, then a mouse up of the same kind: keeping only
# the last time made macOS's "last mouse down" look like the user's own click and stopped the task.
_own_recent: dict[str, list[float]] = {}
OWN_RECENT_S = 30.0
_own_point: tuple[float, float] | None = None
_marks: dict[float, tuple[float, float] | None] = {}
_mark_flags: dict[float, int] = {}
_flag_moves: set[float] = set()
_MOD_MASK = 0x00020000 | 0x00040000 | 0x00080000 | 0x00100000 | 0x00800000 | 0x00010000  # shift ctrl opt cmd fn caps


def _since(event_type) -> float:
    return float(Q.CGEventSourceSecondsSinceLastEventType(_HID, event_type))


def pointer() -> tuple[float, float] | None:
    """The pointer in global top-left points."""
    if Q is None:
        return None
    loc = Q.CGEventGetLocation(Q.CGEventCreate(None))
    return (float(loc.x), float(loc.y))


def note_posted(kind: str, at: tuple[float, float] | None = None) -> None:
    """Nova posted an event with CGEventPost (the HID stream). kind: key,
    click, scroll, drag, modifier or move; `at`: where the pointer now is."""
    global _own_point
    with _lock:
        now = _own[kind] = time.monotonic()
        recent = [x for x in _own_recent.get(kind, []) if now - x <= OWN_RECENT_S][-40:]
        recent.append(now)
        _own_recent[kind] = recent
        if kind in ("move", "click", "drag") and at is not None:
            _own_point = (float(at[0]), float(at[1]))


def mod_flags() -> int:
    """The modifier keys held right now (device-independent CGEventFlags bits), 0 if unknown."""
    if Q is None:
        return 0
    try:
        return int(Q.CGEventSourceFlagsState(_HID)) & _MOD_MASK
    except Exception:
        return 0


def mark() -> float:
    """Remember the pointer and the held modifiers now; returns t for user_active_since(t)."""
    t = time.monotonic()
    with _lock:
        _marks[t] = pointer()
        _mark_flags[t] = mod_flags()
        while len(_marks) > 32:
            k = next(iter(_marks))
            _marks.pop(k)
            _mark_flags.pop(k, None)
    return t


def flags_changed_since(t: float) -> None:
    """A watcher (KillWatch) saw the modifier state differ from the mark at t: a real modifier
    press or release by the user, even if it is let go again before the next check."""
    with _lock:
        _flag_moves.add(t)


def _last(kind: str, types, now: float) -> float | None:
    """Monotonic time of the user's last event of this kind, or None when
    it is Nova's own (or there was none)."""
    when = now - min(_since(et) for et in types)
    late = OWN_KEY_LATE if kind in ("key", "modifier") else OWN_EVENT_SLACK
    for own in _own_recent.get(kind) or ([_own[kind]] if kind in _own else []):
        if -OWN_EVENT_SLACK <= when - own <= late:
            return None
    return when


def _watching() -> bool:
    """The KillWatch thread is polling the modifier state, so a quick press and release by the user
    is seen as a flag move; only then can a flagsChanged event with unchanged flags be a no-op."""
    w = globals().get("_watch")
    return bool(w is not None and getattr(w, "running", False))


def activity(t: float, tolerance: str = "standard") -> dict | None:
    """What the user did after t (time.monotonic()), or None:
    {"kind": key|click|scroll|drag|modifier|move, "ago": seconds}."""
    if Q is None:
        return None
    now = time.monotonic()
    with _lock:
        for kind, types in _INSTANT.items():
            when = _last(kind, types, now)
            if when is not None and when > t:
                if kind == "modifier" and _watching() and t in _mark_flags and t not in _flag_moves \
                        and mod_flags() == _mark_flags[t]:
                    # Freefall's modifier no-op filter (InputArbiter): a flagsChanged event that
                    # leaves the modifier state as it was (keyboard remappers such as Karabiner post
                    # these when the front app changes) changes nothing and is ignored.
                    continue
                return {"kind": kind, "ago": round(now - when, 3), "after_own": round(when - _own[kind], 2) if kind in _own else None}
        when = _last("move", (_MOVE,), now)
        if when is None or when <= t:
            return None
        start = _own_point if _own.get("move", -1) > t or _own.get("click", -1) > t else _marks.get(t)
    here = pointer()
    if start is None or here is None:
        return {"kind": "move", "ago": round(now - when, 3)}  # no reference point: any motion counts
    travel = math.dist(start, here)
    if travel >= TOLERANCES.get(tolerance, TOLERANCES["standard"])["min_travel"]:
        return {"kind": "move", "ago": round(now - when, 3), "travel": round(travel, 1)}
    return None


def user_active_since(t: float, tolerance: str = "standard") -> bool:
    """True when the user pressed a key, clicked, scrolled, dragged, changed
    a modifier, or moved the pointer past the tolerance after t
    (time.monotonic(); take t from mark() so motion has a reference point)."""
    return activity(t, tolerance) is not None


def idle_seconds() -> float:
    """Seconds since the user's last input of any kind (HID)."""
    if Q is None:
        return math.inf
    return _since(Q.kCGAnyInputEventType)


class EscWatch:
    """Freefall's kill switch without an event tap: call poll() often (every
    50-100 ms while a task runs); it returns True once Esc went down twice
    within ESC_WINDOW. Esc is key code 53. A counter only says when the last
    key went down, not which key, so this reads the Esc key's state too
    (CGEventSourceKeyState) and counts presses it saw."""

    ESC = 53

    def __init__(self, window: float = ESC_WINDOW):
        self.window = window
        self.presses: list[float] = []
        self.was_down = False

    def poll(self) -> bool:
        if Q is None:
            return False
        down = bool(Q.CGEventSourceKeyState(_HID, self.ESC))
        now = time.monotonic()
        if down and not self.was_down:
            self.presses = [p for p in self.presses if now - p <= self.window] + [now]
        self.was_down = down
        return len(self.presses) >= 2


# ------------------------------------------------------------------ the kill switch, always on
ESC_POLL = 0.05  # s between polls of the Esc key and the modifier state


class KillWatch:
    """Freefall's kill switch and Esc handling for the whole of Nova, without an event tap.

    A daemon thread polls the Esc key state (EscWatch) and the modifier state every 50 ms:
    - Esc twice within 1 s: every on_kill listener runs (stop the act, release held input,
      silence speech). Works in every input mode.
    - Esc once: every on_escape listener runs (silence speech, clear drawings), as Freefall's
      ClientSession.escapePressed.
    - a modifier change while a run is marked feeds the modifier filter (flags_changed_since).
    Reading key state needs no permission beyond what Nova has; nothing typed is seen."""

    def __init__(self, window: float = ESC_WINDOW, poll: float = ESC_POLL):
        self.esc = EscWatch(window)
        self.poll = poll
        self.on_kill: list = []
        self.on_escape: list = []
        self.killed_at = 0.0
        self.escaped_at = 0.0
        self.enabled = True
        self._thread = None
        self._stop = threading.Event()
        self._last_flags = None

    def start(self):
        if Q is None or (self._thread and self._thread.is_alive()):
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="nova-killwatch", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def tick(self, now: float | None = None) -> str | None:
        """One poll; returns "kill", "escape" or None. Public for tests (fake EscWatch)."""
        if not self.enabled:
            return None
        now = time.monotonic() if now is None else now
        fl = mod_flags()
        if self._last_flags is not None and fl != self._last_flags:
            with _lock:
                live = [t for t in _marks if t <= now]
            for t in live:
                flags_changed_since(t)
        self._last_flags = fl
        last_before = self.esc.presses[-1] if self.esc.presses else None
        killed = self.esc.poll()
        last_after = self.esc.presses[-1] if self.esc.presses else None
        pressed = last_after is not None and last_after != last_before
        if killed:
            self.esc.presses = []
            self.killed_at = now
            for cb in list(self.on_kill):
                try:
                    cb()
                except Exception:
                    pass
            return "kill"
        if pressed:
            self.escaped_at = now
            for cb in list(self.on_escape):
                try:
                    cb()
                except Exception:
                    pass
            return "escape"
        return None

    def _run(self):
        while not self._stop.wait(self.poll):
            try:
                with autorelease.pool():
                    self.tick()
            except Exception:
                pass


_watch: KillWatch | None = None


def watch() -> KillWatch:
    """The process-wide kill switch (started on first use)."""
    global _watch
    if _watch is None:
        _watch = KillWatch()
    return _watch.start()
