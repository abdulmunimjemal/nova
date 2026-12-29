"""Background mode: act inside one app while the user works in another. Accessibility first, else events posted to
that app only (CGEventPostToPid); the real pointer never moves.

Ported from Freefall (MIT; the notice is in ax.py).

    background_click(pid, x, y) / background_type(pid, text) / background_key(pid, combo) -> {ok, via, error?}

The events are the same plans Drive mode posts (inputs.plan_*), sent with inputs.post_to_app.
"""
from __future__ import annotations

from novakit.hands import ax
from novakit.hands import axact
from novakit.hands import axread
from novakit.hands import inputs
from novakit.hands import keynames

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
    if inputs.post_to_app(pid, inputs.plan_click(x, y, inputs.Held())):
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
    if inputs.post_to_app(pid, inputs.plan_type(text, inputs.Held())):
        return {"ok": True, "via": "pid-events"}
    return {"ok": False, "via": "none", "error": ax.last_error}


def background_key(pid: int, combo: str) -> dict:
    """Return confirms and Escape cancels the focused element by AX when it
    supports it (Executor.axPress); every other key goes to the app as events."""
    via = axact.confirm_or_cancel(pid, combo)
    if via:
        return {"ok": True, "via": via}
    keys = keynames.parse_combo(combo)
    if not keys:
        return {"ok": False, "via": "none", "error": f"unknown key {combo!r}"}
    if inputs.post_to_app(pid, inputs.plan_press(keys, inputs.Held())):
        return {"ok": True, "via": "pid-events"}
    return {"ok": False, "via": "none", "error": ax.last_error}
