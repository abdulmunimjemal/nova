"""Background mode: act inside one app while the user works in another. Accessibility first, else events posted to
that app only (CGEventPostToPid); the real pointer never moves.

Ported from Freefall (MIT; the notice is in ax.py).

    background_click(pid, x, y) / background_type(pid, text) / background_key(pid, combo) -> {ok, via, error?}
    post_to_app(pid, events) -> bool
"""
from __future__ import annotations

import time

import Quartz as Q

from novakit.hands import ax
from novakit.hands import axact
from novakit.hands import axread
from novakit.hands import kblayout
from novakit.hands import mousefields

EVENT_TAG = 0x4E4F5641  # "NOVA" in eventSourceUserData of every event we post
_source = None


def _src():
    global _source
    if _source is None:
        _source = Q.CGEventSourceCreate(Q.kCGEventSourceStatePrivate)
        Q.CGEventSourceSetUserData(_source, EVENT_TAG)
        Q.CGEventSourceSetLocalEventsSuppressionInterval(_source, 0.0)
    return _source


def parse_combo(combo: str) -> tuple[int, int] | None:
    """`cmd+shift+]`, `Return`, `ctrl+Tab`, `⌘⇧T` -> (key code, flags), the key code taken from
    the active keyboard layout (kblayout; Freefall KeyboardLayout), so cmd+a is cmd+a on AZERTY."""
    try:
        return kblayout.combo(combo)
    except Exception:
        return None


def window_at(pid: int, x: float, y: float) -> int | None:
    """The app's on-screen layer-0 window under the point, else its first one."""
    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                        Q.kCGNullWindowID) or []
    fallback = None
    for w in info:
        if w.get("kCGWindowOwnerPID") != pid or w.get("kCGWindowLayer") != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        if b.get("X", 0) <= x < b.get("X", 0) + b.get("Width", 0) and b.get("Y", 0) <= y < b.get("Y", 0) + b.get("Height", 0):
            return int(w["kCGWindowNumber"])
        fallback = fallback or int(w["kCGWindowNumber"])
    return fallback


def post_mouse(pid: int, kind, x: float, y: float, button=Q.kCGMouseButtonLeft, clicks: int = 1, flags: int = 0):
    ev = Q.CGEventCreateMouseEvent(_src(), kind, (x, y), button)
    if ev is None:
        return False
    mousefields.fill(ev, clicks, pid)
    wid = window_at(pid, x, y)
    if wid:
        # Events posted to a process skip the window server's hit test:
        # without the window number AppKit cannot route the click.
        Q.CGEventSetIntegerValueField(ev, 91, wid)  # kCGMouseEventWindowUnderMousePointer
        Q.CGEventSetIntegerValueField(ev, 92, wid)  # ...ThatCanHandleThisEvent
    Q.CGEventSetFlags(ev, flags)
    Q.CGEventPostToPid(pid, ev)
    return True


def post_to_app(pid: int, events: list[dict]) -> bool:
    """Deliver events to one app with CGEventPostToPid: the real pointer and
    the frontmost app stay as they are. Events:
      {"type": "click", "x", "y", "button": "left|right|middle", "count": 1}
      {"type": "move"|"down"|"up"|"drag", "x", "y", "button"}
      {"type": "key", "combo": "cmd+t"}
      {"type": "text", "text": "hello"}          (Unicode, any layout)
      {"type": "scroll", "x", "y", "dy": -3, "dx": 0}   (lines; negative dy = down)
      {"type": "sleep", "ms": 30}"""
    buttons = {
        "left": (Q.kCGMouseButtonLeft, Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGEventLeftMouseDragged),
        "right": (Q.kCGMouseButtonRight, Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGEventRightMouseDragged),
        "middle": (Q.kCGMouseButtonCenter, Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp, Q.kCGEventOtherMouseDragged),
    }
    try:
        for e in events:
            t = e.get("type")
            if t == "sleep":
                time.sleep(max(0, e.get("ms", 0)) / 1000)
                continue
            if t in ("click", "move", "down", "up", "drag"):
                b, down, up, drag = buttons[e.get("button", "left")]
                x, y = float(e["x"]), float(e["y"])
                if t == "move":
                    post_mouse(pid, Q.kCGEventMouseMoved, x, y)
                elif t == "down":
                    post_mouse(pid, down, x, y, b)
                elif t == "up":
                    post_mouse(pid, up, x, y, b)
                elif t == "drag":
                    post_mouse(pid, drag, x, y, b)
                else:
                    for n in range(1, int(e.get("count", 1)) + 1):
                        post_mouse(pid, down, x, y, b, n)
                        post_mouse(pid, up, x, y, b, n)
            elif t == "key":
                parsed = parse_combo(str(e["combo"]))
                if parsed is None:
                    return ax.fail(f"unknown key {e['combo']!r}")
                code, flags = parsed
                for is_down in (True, False):
                    ev = Q.CGEventCreateKeyboardEvent(_src(), code, is_down)
                    Q.CGEventSetFlags(ev, flags)
                    Q.CGEventPostToPid(pid, ev)
            elif t == "text":
                text = str(e["text"])
                for chunk in (text[i:i + 20] for i in range(0, len(text), 20)):
                    for is_down in (True, False):
                        ev = Q.CGEventCreateKeyboardEvent(_src(), 0, is_down)
                        Q.CGEventKeyboardSetUnicodeString(ev, len(chunk.encode("utf-16-le")) // 2, chunk)
                        Q.CGEventPostToPid(pid, ev)
            elif t == "scroll":
                ev = Q.CGEventCreateScrollWheelEvent(_src(), Q.kCGScrollEventUnitLine, 2, int(e.get("dy", 0)), int(e.get("dx", 0)))
                Q.CGEventSetLocation(ev, (float(e["x"]), float(e["y"])))
                Q.CGEventPostToPid(pid, ev)
            else:
                return ax.fail(f"unknown event type {t!r}")
        return True
    except (KeyError, TypeError, ValueError) as exc:
        return ax.fail(f"bad event: {exc}")


# --------------------------------------------------------------- Background mode
def background_click(pid: int, x: float, y: float) -> dict:
    """Freefall Background mode for a left click: AX first (press the button
    or focus the field under the point, up to 4 ancestors up), else a click
    posted to that app only. The pointer never moves."""
    h = axread.hit(x, y, pid)
    if h is not None and ax.pid_of(h) == pid:
        via = axact.press_element(h)
        if via:
            return {"ok": True, "via": via}
    if post_to_app(pid, [{"type": "click", "x": x, "y": y}]):
        return {"ok": True, "via": "pid-events"}
    return {"ok": False, "via": "none", "error": ax.last_error}


def background_type(pid: int, text: str) -> dict:
    """AX insert into the app's focused text field (or the one the last
    background click focused), verified; else Unicode key events to the app.
    Refuses password fields and Secure Event Input."""
    if ax.secure_input_on():
        return {"ok": False, "via": "none", "error": "secure_field"}
    app = ax.app_element(pid)
    cands = [ax.attr(app, "AXFocusedUIElement"), axact.last_focused.get(pid)]
    for f in cands:
        if f is None:
            continue
        d = ax.attrs(f)
        role, subrole = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))
        if ax.is_secure(role, subrole):
            return {"ok": False, "via": "none", "error": "secure_field"}
        if role in ax.TEXT_ROLES and "\n" not in text:
            via = axact.insert(f, text)
            if via:
                return {"ok": True, "via": via}
            break
    if post_to_app(pid, [{"type": "text", "text": text}]):
        return {"ok": True, "via": "pid-events"}
    return {"ok": False, "via": "none", "error": ax.last_error}


def background_key(pid: int, combo: str) -> dict:
    """Return confirms and Escape cancels the focused element by AX when it
    supports it (Executor.axPress); every other key goes to the app as events."""
    via = axact.confirm_or_cancel(pid, combo)
    if via:
        return {"ok": True, "via": via}
    if post_to_app(pid, [{"type": "key", "combo": combo}]):
        return {"ok": True, "via": "pid-events"}
    return {"ok": False, "via": "none", "error": ax.last_error}
