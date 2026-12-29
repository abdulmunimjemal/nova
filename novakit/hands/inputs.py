"""How Nova's hands post input: plans of OS events, held keys and buttons, and the input modes.

Ported from Freefall (FreefallCore/EventPlan.swift EventPlanner and HeldState, act/quartz.py,
FreefallClient/Executor.swift modes and releaseAll; MIT, github.com/walidboulanouar/freefall).

A step becomes a plan: a list of plain event dicts. The same plan is posted in every mode:

    drive       real CGEventPost to the HID stream (the pointer moves, like the user)
    background  CGEventPostToPid to the target app: the real pointer never moves and the
                app is not raised (fasthands tries Accessibility first, as Freefall does)
    dry_run     recorded, never posted
    guide       never acts (refused before planning)

Held keys and the held mouse button are tracked from the events actually posted. When a
plan fails part way (the user took over, Esc twice, an error, a refusal), everything held
is let go: the mouse button is dragged back to where it went down and released there (a
button fires where it is released), then keys go up in reverse press order.

Every event Nova posts carries EVENT_TAG in kCGEventSourceUserData, like Freefall's tag, so
any listen-only tap can tell Nova's input from the user's.

Event dicts:
    {"kind": "move"|"down"|"up"|"drag", "x", "y", "button", "click_state", "flags"}
        (x, y None = at the pointer)
    {"kind": "key_down"|"key_up", "key": canonical key name, "flags"}
    {"kind": "unicode", "text", "flags"}
    {"kind": "scroll", "x", "y", "dx", "dy", "flags"}   (pixels; dy > 0 scrolls down)
    {"kind": "sleep", "ms"}
"""
from __future__ import annotations

import time

from novakit.hands import keynames
from novakit.hands import computer
from novakit.hands import kblayout
from novakit.hands import mousefields
from novakit.hands import ax

EVENT_TAG = computer.EVENT_TAG  # "NOVA" on every event Nova posts
MODES = ("drive", "background", "dry_run", "guide")
GUIDE_REFUSAL = "guide mode: Nova never acts in Guide mode; point, explain or use the guide tool instead"
TYPE_CHUNK = 20                 # UTF-16 units per CGEventKeyboardSetUnicodeString
DRAG_STEPS = 18                 # Nova's measured drag: hold, a small nudge, 18 moves 12 ms apart
DRAG_HOLD_MS = 120


def normalize_mode(mode) -> str:
    m = str(mode or "drive").strip().lower().replace("-", "_").replace(" ", "_")
    m = {"dry": "dry_run", "dryrun": "dry_run", "live": "drive", "foreground": "drive"}.get(m, m)
    return m if m in MODES else "drive"


def takeover_on(mode: str) -> bool:
    """Freefall ClientSession.interruptsOnInput: the user's mouse or keys stop a run in Drive and
    Dry run; in Background the user keeps working while Nova acts, and Guide never acts.
    Esc twice stops everything in every mode."""
    return normalize_mode(mode) in ("drive", "dry_run")


def effective_tolerance(tolerance: str, mode: str) -> str:
    """Freefall PointerTolerance.effective: the chosen tolerance in Drive and Dry run, Standard in Background."""
    t = str(tolerance or "standard").lower()
    t = t if t in ("sensitive", "standard", "assistive") else "standard"
    return "standard" if normalize_mode(mode) == "background" else t


class Stopped(Exception):
    """Input stopped part way (takeover, Esc twice, front app changed). Held input was released."""


class Held:
    """Keys and the mouse button Nova is holding, in press order (Freefall HeldState)."""

    def __init__(self):
        self.keys: list[str] = []
        self.button: str | None = None
        self.pressed_at: tuple[float, float] | None = None

    @property
    def modifiers(self) -> list[str]:
        return [k for k in self.keys if k in keynames.MODIFIERS]

    @property
    def flags(self) -> int:
        return keynames.flags_for(self.modifiers)

    @property
    def empty(self) -> bool:
        return not self.keys and self.button is None

    @property
    def names(self) -> list[str]:
        return self.keys + ([f"mouse_{self.button}"] if self.button else [])


# ------------------------------------------------------------------ plans (EventPlanner)
def _ev(kind, **kw) -> dict:
    return {"kind": kind, **kw}


def plan_move(x, y, held: Held) -> list[dict]:
    f = held.flags
    if held.button:
        return [_ev("drag", x=x, y=y, button=held.button, flags=f)]
    return [_ev("move", x=x, y=y, flags=f)]


def plan_click(x, y, held: Held, button="left", count=1, mods=()) -> list[dict]:
    f = held.flags | keynames.flags_for(mods)
    evs = [_ev("move", x=x, y=y, flags=f), _ev("sleep", ms=15)]
    extra = [m for m in mods if m not in held.keys]
    for m in extra:                     # modifier keys go down first, like a person holding cmd
        evs.append(_ev("key_down", key=m, flags=f))
    for n in range(1, max(1, min(int(count), 3)) + 1):
        evs.append(_ev("down", x=x, y=y, button=button, click_state=n, flags=f))
        evs.append(_ev("up", x=x, y=y, button=button, click_state=n, flags=f))
        if n < count:
            evs.append(_ev("sleep", ms=20))
    for m in reversed(extra):
        evs.append(_ev("key_up", key=m, flags=held.flags))
    return evs


def plan_drag(x1, y1, x2, y2, held: Held, mods=(), button="left", steps=DRAG_STEPS) -> list[dict]:
    """Press, hold, nudge, move in steps, let the drop target notice, release. Freefall's plan is
    down, 50 ms, 8 moves 12 ms apart, up; Nova keeps its measured hold and nudge (pages and apps
    start a drag only after a short hold and a nudge) and the same 12 ms spacing."""
    f = held.flags | keynames.flags_for(mods)
    extra = [m for m in mods if m not in held.keys]
    evs = [_ev("key_down", key=m, flags=f) for m in extra]
    evs += [_ev("move", x=x1, y=y1, flags=f), _ev("sleep", ms=20),
            _ev("down", x=x1, y=y1, button=button, click_state=1, flags=f), _ev("sleep", ms=DRAG_HOLD_MS),
            _ev("drag", x=x1 + 3, y=y1 + 3, button=button, flags=f)]
    for i in range(1, steps + 1):
        t = i / steps
        evs.append(_ev("drag", x=x1 + (x2 - x1) * t, y=y1 + (y2 - y1) * t, button=button, flags=f))
        evs.append(_ev("sleep", ms=12))
    evs += [_ev("sleep", ms=60), _ev("up", x=x2, y=y2, button=button, click_state=1, flags=f)]
    for m in reversed(extra):
        evs.append(_ev("key_up", key=m, flags=held.flags))
    return evs


def plan_scroll(x, y, dx, dy, held: Held, unit="pixel") -> list[dict]:
    """dy > 0 scrolls down, dx > 0 right. unit "pixel" (exact amounts) or "line" (wheel notches)."""
    f = held.flags
    evs = [] if x is None else [_ev("move", x=x, y=y, flags=f), _ev("sleep", ms=20)]
    return evs + [_ev("scroll", x=x, y=y, dx=int(round(dx)), dy=int(round(dy)), flags=f,
                      unit="line" if unit == "line" else "pixel")]


def plan_press(keys: list[str], held: Held, repeat=1, hold_ms=0) -> list[dict]:
    """Freefall EventPlanner .press: modifiers down in order (flags accumulate), each main key
    down and up with all flags, modifiers up in reverse. Held modifiers apply to every key."""
    base = held.flags
    mods = [k for k in keys if k in keynames.MODIFIERS]
    mains = [k for k in keys if k not in keynames.MODIFIERS]
    allf = base | keynames.flags_for(mods)
    once: list[dict] = []
    acc = base
    for m in mods:
        if m in held.keys:
            continue                    # already held: never pressed twice
        acc |= keynames.MODIFIER_FLAGS[m]
        once.append(_ev("key_down", key=m, flags=acc))
    for k in mains:
        once.append(_ev("key_down", key=k, flags=allf))
        if hold_ms:
            once.append(_ev("sleep", ms=int(hold_ms)))
        once.append(_ev("key_up", key=k, flags=allf))
    if not mains and hold_ms:
        once.append(_ev("sleep", ms=int(hold_ms)))
    for m in reversed(mods):
        if m in held.keys:
            continue
        acc &= ~keynames.MODIFIER_FLAGS[m] | base
        once.append(_ev("key_up", key=m, flags=acc))
    evs: list[dict] = []
    for r in range(max(1, min(int(repeat or 1), 100))):
        if r:
            evs.append(_ev("sleep", ms=10))
        evs.extend(dict(e) for e in once)
    return evs


def plan_type(text: str, held: Held) -> list[dict]:
    """Unicode chunks of 20 UTF-16 units (any layout); a newline is the Return key."""
    f = held.flags
    evs: list[dict] = []
    for i, line in enumerate(str(text).split("\n")):
        if i:
            evs += [_ev("key_down", key="return", flags=f), _ev("key_up", key="return", flags=f)]
        chunk, units = "", 0
        for ch in line:
            u = len(ch.encode("utf-16-le")) // 2
            if units + u > TYPE_CHUNK:
                evs += [_ev("unicode", text=chunk, flags=f), _ev("sleep", ms=8)]
                chunk, units = "", 0
            chunk += ch
            units += u
        if chunk:
            evs += [_ev("unicode", text=chunk, flags=f), _ev("sleep", ms=8)]
    return evs


def plan_hold(key: str, held: Held) -> list[dict]:
    if key == "mouse":
        raise ValueError("use plan_hold_mouse")
    if key in held.keys:
        return []
    return [_ev("key_down", key=key, flags=held.flags | keynames.MODIFIER_FLAGS.get(key, 0))]


def plan_release(key: str, held: Held) -> list[dict]:
    if key == "all":
        return plan_release_all(held)
    if key not in held.keys:
        return []
    rest = Held()
    rest.keys = [k for k in held.keys if k != key]
    return [_ev("key_up", key=key, flags=rest.flags)]


def plan_hold_mouse(button: str, held: Held) -> list[dict]:
    if held.button:
        return []
    return [_ev("down", x=None, y=None, button=button, click_state=1, flags=held.flags)]


def plan_release_mouse(held: Held) -> list[dict]:
    if not held.button:
        return []
    return [_ev("up", x=None, y=None, button=held.button, click_state=1, flags=held.flags)]


def plan_release_all(held: Held) -> list[dict]:
    """Mouse button first (dragged back to where it went down, released there), then keys in
    reverse press order (EventPlanner.releaseAll)."""
    evs: list[dict] = []
    h = Held()
    h.keys = list(held.keys)
    if held.button:
        if held.pressed_at:
            x, y = held.pressed_at
            evs.append(_ev("drag", x=x, y=y, button=held.button, flags=h.flags))
            evs.append(_ev("up", x=x, y=y, button=held.button, click_state=1, flags=h.flags))
        else:
            evs.append(_ev("up", x=None, y=None, button=held.button, click_state=1, flags=0))
    while h.keys:
        k = h.keys.pop()
        evs.append(_ev("key_up", key=k, flags=h.flags))
    return evs


def describe(e: dict) -> str:
    k = e["kind"]
    if k in ("move", "down", "up", "drag"):
        at = "pointer" if e.get("x") is None else f"{e['x']:.0f},{e['y']:.0f}"
        return f"{k}({at}{' ' + e.get('button', '') if k != 'move' else ''})"
    if k in ("key_down", "key_up"):
        return f"{k}({e.get('key')})"
    if k == "unicode":
        return f"type({len(e.get('text', ''))} chars)"
    if k == "scroll":
        return f"scroll({e.get('dx')},{e.get('dy')})"
    return f"sleep({e.get('ms')}ms)"


# ------------------------------------------------------------------ posters
class RecordingPoster:
    """Dry run and tests: records events, posts nothing."""
    name = "dry-run"

    def __init__(self):
        self.posted: list[dict] = []

    def post(self, e: dict):
        if e["kind"] == "sleep":
            return
        self.posted.append(dict(e))


class _QuartzPoster:
    """Quartz events built from plan events (mouse types per button, key codes on the active layout) and posted;
    the subclass says where they go."""

    pid: int | None = None          # the one app these events go to (PidPoster)

    def __init__(self):
        import Quartz as Q
        self.Q = Q
        self.down_codes: dict[str, tuple[int, int]] = {}
        self.buttons: set = set()

    def post(self, e: dict):
        if e["kind"] == "sleep":
            time.sleep(max(0, e.get("ms", 0)) / 1000)
            return
        if e["kind"] == "down":
            self.buttons.add(e.get("button") or "left")
        elif e["kind"] == "up":
            self.buttons.discard(e.get("button") or "left")
        ev = self.build(e, self.buttons)
        for one in (ev if isinstance(ev, list) else [ev]):
            self._send(one, e)

    def _pointer(self):
        p = self.Q.CGEventGetLocation(self.Q.CGEventCreate(None))
        return p.x, p.y

    def _types(self, button):
        Q = self.Q
        return {"left": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGEventLeftMouseDragged, Q.kCGMouseButtonLeft),
                "right": (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGEventRightMouseDragged,
                          Q.kCGMouseButtonRight),
                "middle": (Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp, Q.kCGEventOtherMouseDragged,
                           Q.kCGMouseButtonCenter)}[button or "left"]

    def build(self, e: dict, buttons_down: set):
        """The CGEvent for e (not posted), or None for a sleep."""
        Q = self.Q
        k = e["kind"]
        if k == "sleep":
            return None
        if k in ("move", "down", "up", "drag"):
            x, y = (e["x"], e["y"]) if e.get("x") is not None else self._pointer()
            down_t, up_t, drag_t, btn = self._types(e.get("button"))
            if k == "move":
                if buttons_down:
                    down_t, up_t, drag_t, btn = self._types(next(iter(buttons_down)))
                    et = drag_t
                else:
                    et = Q.kCGEventMouseMoved
            else:
                et = {"down": down_t, "up": up_t, "drag": drag_t}[k]
            ev = Q.CGEventCreateMouseEvent(None, et, Q.CGPointMake(x, y), btn)
            mousefields.fill(ev, int(e.get("click_state") or 1), self.pid)
        elif k in ("key_down", "key_up"):
            key = e["key"]
            got = self.down_codes.get(key) if k == "key_up" else None
            if got is None:
                got = kblayout.stroke(key)
                if got is None:
                    raise ValueError(f"unknown key {key!r}")
            code, extra = got
            ev = Q.CGEventCreateKeyboardEvent(None, code, k == "key_down")
            if k == "key_down":
                self.down_codes[key] = got
            else:
                self.down_codes.pop(key, None)
            Q.CGEventSetFlags(ev, int(e.get("flags") or 0) | extra)
            self._tag(ev)
            return ev
        elif k == "unicode":
            out = []
            t = e["text"]
            for down in (True, False):
                ev = Q.CGEventCreateKeyboardEvent(None, 0, down)
                Q.CGEventKeyboardSetUnicodeString(ev, len(t.encode("utf-16-le")) // 2, t)
                Q.CGEventSetFlags(ev, int(e.get("flags") or 0))
                self._tag(ev)
                out.append(ev)
            return out
        elif k == "scroll":
            unit = Q.kCGScrollEventUnitLine if e.get("unit") == "line" else Q.kCGScrollEventUnitPixel
            ev = Q.CGEventCreateScrollWheelEvent(None, unit, 2, -int(e.get("dy") or 0), -int(e.get("dx") or 0))
            if e.get("x") is not None:
                Q.CGEventSetLocation(ev, Q.CGPointMake(e["x"], e["y"]))
        else:
            raise ValueError(f"unknown event kind {k!r}")
        Q.CGEventSetFlags(ev, int(e.get("flags") or 0))
        self._tag(ev)
        return ev

    def _tag(self, ev):
        self.Q.CGEventSetIntegerValueField(ev, self.Q.kCGEventSourceUserData, EVENT_TAG)


class HIDPoster(_QuartzPoster):
    """Drive: the HID stream, like the user's own hardware."""
    name = "hid-events"

    def _send(self, ev, e: dict):
        self.Q.CGEventPost(self.Q.kCGHIDEventTap, ev)
        try:
            computer._note(ev)          # the takeover watch: this event was Nova's own
        except Exception:
            pass


class PidPoster(_QuartzPoster):
    """Background: CGEventPostToPid to one app; the real pointer and the front app stay as they are."""
    name = "pid-events"

    def __init__(self, pid: int):
        super().__init__()
        self.pid = pid

    def _send(self, ev, e: dict):
        Q = self.Q
        if e["kind"] in ("move", "down", "up", "drag") and e.get("x") is not None:
            wid = window_at(self.pid, e["x"], e["y"])
            if wid:   # events posted to a process skip the window server's hit test: name the window
                Q.CGEventSetIntegerValueField(ev, 91, wid)     # kCGMouseEventWindowUnderMousePointer
                Q.CGEventSetIntegerValueField(ev, 92, wid)     # ...ThatCanHandleThisEvent
        Q.CGEventPostToPid(self.pid, ev)


def window_at(pid: int, x: float, y: float) -> int | None:
    """The app's on-screen layer-0 window under the point, else its first one."""
    import Quartz as Q
    try:
        info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                            Q.kCGNullWindowID) or []
    except Exception:
        return None
    fallback = None
    for w in info:
        if w.get("kCGWindowOwnerPID") != pid or w.get("kCGWindowLayer") != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        if b.get("X", 0) <= x < b.get("X", 0) + b.get("Width", 0) and b.get("Y", 0) <= y < b.get("Y", 0) + b.get("Height", 0):
            return int(w["kCGWindowNumber"])
        fallback = fallback or int(w["kCGWindowNumber"])
    return fallback


def post_to_app(pid: int, events: list[dict]) -> bool:
    """Plan events to one app only (Background mode's fallback after Accessibility), without the plan's pauses.
    False, with ax.last_error set, when an event cannot be built (an unknown key)."""
    poster = PidPoster(pid)
    try:
        for e in events:
            if e["kind"] != "sleep":
                poster.post(e)
        return True
    except (KeyError, TypeError, ValueError) as exc:
        return ax.fail(f"bad event: {exc}")


# ------------------------------------------------------------------ the executor
class Input:
    """Posts plans in one mode and keeps held state; lets everything go on any failure.

    check: called before each event; raise (Stopped) to interrupt mid-command (typing, drags,
    holds). Not called for the events that let go of held input."""

    def __init__(self, mode="drive", pid=None, poster=None, check=None):
        self.mode = normalize_mode(mode)
        self.pid = pid
        self.check = check
        if poster is not None:
            self.poster = poster
        elif self.mode in ("dry_run", "guide"):
            self.poster = RecordingPoster()
        elif self.mode == "background":
            self.poster = PidPoster(pid) if pid else RecordingPoster()
        else:
            self.poster = HIDPoster()
        self.held = Held()
        self.last_point: tuple[float, float] | None = None
        self.posted = 0
        self.planned: list[dict] = []

    @property
    def via(self) -> str:
        return getattr(self.poster, "name", "events")

    def run(self, events: list[dict]):
        if self.mode == "guide":
            raise Stopped(GUIDE_REFUSAL)
        self.planned.extend(e for e in events if e["kind"] != "sleep")
        try:
            for e in events:
                if self.check is not None and e["kind"] != "sleep":
                    self.check()
                self.poster.post(e)
                self._track(e)
        except BaseException:
            self.release_all()
            raise

    def _track(self, e: dict):
        k = e["kind"]
        at = (e["x"], e["y"]) if e.get("x") is not None else None
        if k == "sleep":
            return
        self.posted += 1
        if k == "key_down" and e.get("key") and e["key"] not in self.held.keys:
            self.held.keys.append(e["key"])
        elif k == "key_up":
            self.held.keys = [x for x in self.held.keys if x != e.get("key")]
        elif k == "down":
            self.held.button = e.get("button") or "left"
            if at is None and self.last_point is None and hasattr(self.poster, "_pointer"):
                try:
                    at = self.poster._pointer()
                except Exception:
                    at = None
            self.held.pressed_at = at or self.last_point
        elif k == "up":
            self.held.button = None
            self.held.pressed_at = None
        if at:
            self.last_point = at

    def release_all(self) -> list[str]:
        """Let go of everything held. Returns the names released (e.g. ["shift", "mouse_left"])."""
        names = self.held.names
        if not names:
            return []
        evs = plan_release_all(self.held)
        for e in evs:
            try:
                self.poster.post(e)
            except Exception:
                pass
        self.held = Held()
        return names

    # convenience wrappers ------------------------------------------------
    def click(self, x, y, button="left", count=1, mods=()):
        self.run(plan_click(x, y, self.held, button, count, mods))

    def move(self, x, y):
        self.run(plan_move(x, y, self.held))

    def drag(self, x1, y1, x2, y2, mods=(), button="left"):
        self.run(plan_drag(x1, y1, x2, y2, self.held, mods, button))

    def scroll(self, x, y, dx, dy, unit="pixel"):
        self.run(plan_scroll(x, y, dx, dy, self.held, unit))

    def press(self, combo: str, repeat=1, hold_ms=0):
        keys = keynames.parse_combo(combo)
        if keys is None:
            raise ValueError(f"unknown key {combo!r}")
        self.run(plan_press(keys, self.held, repeat, hold_ms))

    def type(self, text: str):
        self.run(plan_type(text, self.held))

    def hold(self, key: str):
        self.run(plan_hold(key, self.held))

    def release(self, key: str):
        if key == "all":
            self.release_all()
            return
        self.run(plan_release(key, self.held))

    def hold_mouse(self, button="left"):
        self.run(plan_hold_mouse(button, self.held))

    def release_mouse(self):
        self.run(plan_release_mouse(self.held))
