"""What real hardware writes into a mouse event, added to every mouse event Nova builds: how far the pointer moved
since the event before (drawing apps, games and 3D views read that, not the position), full pressure while a button
is down, and a click state. One helper for computer.py, inputs.py, fasthands.py and axpost.py; it posts nothing."""
from __future__ import annotations

import time

import Quartz as Q

FRESH_S = 0.5       # after this long without an event of Nova's, the pointer may be anywhere: it is asked
_DOWN = {Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown}
_UP = {Q.kCGEventLeftMouseUp, Q.kCGEventRightMouseUp, Q.kCGEventOtherMouseUp}
_DRAG = {Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged}
_last: dict = {}    # app posted to (None: the real pointer) -> (x, y, when, button down)


def fill(ev, clicks: int = 1, pid: int | None = None) -> None:
    """Fill in `ev`, which is about to be posted (`pid`: to that app only, where the real pointer stays put)."""
    kind, p, now = Q.CGEventGetType(ev), Q.CGEventGetLocation(ev), time.monotonic()
    x, y, at, held = _last.get(pid) or (0.0, 0.0, -FRESH_S, False)
    if kind == Q.kCGEventMouseMoved or kind in _DRAG:
        if not held and now - at >= FRESH_S:
            here = Q.CGEventGetLocation(Q.CGEventCreate(None))
            x, y = here.x, here.y
        # Whole points between rounded places, not rounded steps: however small the steps, they add up to the way.
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaX, round(p.x) - round(x))
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaY, round(p.y) - round(y))
    if kind in _DOWN or kind in _DRAG or kind in _UP:
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, max(1, int(clicks or 1)))
        Q.CGEventSetDoubleValueField(ev, Q.kCGMouseEventPressure, 0.0 if kind in _UP else 1.0)
    _last[pid] = (p.x, p.y, now, kind in _DOWN or kind in _DRAG)
