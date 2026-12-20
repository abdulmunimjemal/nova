"""Act on one element through Accessibility: press, focus, type, select, scroll. The pointer never moves, and it
works while another app is in front.

Ported from Freefall (MIT; the notice is in ax.py). Functions that take an id look it up first
(axtable.lookup); why one failed is in ax.last_error.
"""
from __future__ import annotations

import time

import ApplicationServices as A

from novakit.hands import ax
from novakit.hands import axtable
from novakit.hands import keynames

last_focused: dict[int, object] = {}  # pid -> the text field Nova focused last in that app


def press_element(el) -> str | None:
    """Executor.axClick: focus a text element, press a button-like one,
    trying up to 4 ancestors. Returns how, or None."""
    n = el
    for _ in range(4):
        if n is None:
            break
        d = ax.attrs(n)
        role = ax.as_text(d.get("AXRole"))
        if ax.is_secure(role, ax.as_text(d.get("AXSubrole"))):
            return "ax-focus" if ax.set_attr(n, "AXFocused", True) else None
        if role in ax.TEXT_ROLES:
            if ax.set_attr(n, "AXFocused", True):
                pid = ax.pid_of(n)
                if pid:
                    last_focused[pid] = n
                return "ax-focus"
            return None
        if (role in ax.PRESS_ROLES or "AXPress" in ax.actions(n)) and role != "AXWindow" and "AXPress" in ax.actions(n):
            return "ax-press" if ax.perform(n, "AXPress") else None
        n = ax.attr(n, "AXParent")
    return None


def press(i: str) -> bool:
    """Press the element (AXPress, or focus a field) without moving the pointer."""
    got = axtable.lookup(i)
    if got is None:
        return False
    return True if press_element(got[0]) else ax.fail("the element has no press action")


def focus(i: str) -> bool:
    """Give the element the keyboard focus."""
    got = axtable.lookup(i)
    if got is None:
        return False
    ok = ax.set_attr(got[0], "AXFocused", True)
    if ok:
        pid = ax.pid_of(got[0])
        if pid:
            last_focused[pid] = got[0]
    return ok or ax.fail("the element refused focus")


def show_menu(i: str) -> bool:
    """Open the element's context menu."""
    got = axtable.lookup(i)
    if got is None:
        return False
    return ax.perform(got[0], "AXShowMenu") or ax.fail("the element has no menu")


def _norm(s: str) -> str:
    return s.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")


def _wait_value(el, accept, timeout: float = 0.3):
    end = time.monotonic() + timeout
    while True:
        v = ax.as_text(ax.attr(el, "AXValue"))
        if accept(v):
            return v
        if time.monotonic() >= end:
            return None
        time.sleep(0.01)


def insert(el, text: str, replace: bool = False) -> str | None:
    """Executor.axType: insert at the caret (AXSelectedText), else set the
    whole value, and verify by reading it back. Never on a password field."""
    d = ax.attrs(el)
    if ax.is_secure(ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))) or ax.secure_input_on():
        ax.fail("refused: password field")
        return None
    if not text and not replace:
        return None
    before = ax.as_text(ax.attr(el, "AXValue"))
    want = _norm(text)
    if replace:
        if ax.settable(el, "AXValue") and ax.set_attr(el, "AXValue", text) and _wait_value(el, lambda v: _norm(v) == want) is not None:
            return "ax-value"
        ax.fail("could not set the value")
        return None

    def inserted(after: str, more: bool) -> bool:
        a, b = _norm(after), _norm(before)
        if a == b or want not in a:
            return False
        return a.count(want) > b.count(want) if more and want in b else True

    if ax.settable(el, "AXSelectedText") and ax.set_attr(el, "AXSelectedText", text):
        if _wait_value(el, lambda v: inserted(v, False)) is not None:
            return "ax-insert"
    nxt = text if before in ("\n", "\r\n") and not text.startswith("\n") else before + text
    if ax.settable(el, "AXValue") and ax.set_attr(el, "AXValue", nxt):
        if _wait_value(el, lambda v: inserted(v, True)) is not None:
            return "ax-value"
    ax.fail("the field did not take the text")
    return None


def set_text(i: str, text: str, replace: bool = False) -> bool:
    """Type into a field by AX: insert at the caret (replace=True: set the
    whole value). Refuses password fields and Secure Event Input."""
    got = axtable.lookup(i)
    if got is None:
        return False
    return insert(got[0], text, replace) is not None


def _scroll_bar(el, horizontal: bool):
    n = el
    for _ in range(8):
        if n is None:
            return None
        if ax.as_text(ax.attr(n, "AXRole")) == "AXScrollArea":
            return ax.attr(n, "AXHorizontalScrollBar" if horizontal else "AXVerticalScrollBar")
        n = ax.attr(n, "AXParent")
    return None


def scroll_element(i: str, direction: str, amount: int = 3) -> bool:
    """Scroll the scroll area holding the element: moves its scroll bar's
    value (0..1) by amount x 10% where the app allows, else AXIncrement /
    AXDecrement on the bar. False when AX cannot."""
    got = axtable.lookup(i)
    if got is None:
        return False
    horizontal = direction in ("left", "right")
    forward = direction in ("down", "right")
    bar = _scroll_bar(got[0], horizontal)
    if bar is None:
        return ax.fail("no scroll area with a scroll bar")
    v = ax.attr(bar, "AXValue")
    if isinstance(v, (int, float)) and ax.settable(bar, "AXValue"):
        nv = min(1.0, max(0.0, float(v) + (0.1 if forward else -0.1) * max(1, amount)))
        if ax.set_attr(bar, "AXValue", nv):
            return True
    action = "AXIncrement" if forward else "AXDecrement"
    if action in ax.actions(bar):
        return all(ax.perform(bar, action) for _ in range(max(1, amount))) or ax.fail("scroll action failed")
    return ax.fail("the scroll bar cannot be moved by AX")


# --------------------------------------------------------------- verified select-all (Executor.selectAll)
def selected_range(el) -> tuple[int, int] | None:
    """(start, length) of the selection in UTF-16 units, or None when the field does not say."""
    raw = ax.attr(el, "AXSelectedTextRange")
    if raw is None:
        return None
    try:
        ok, r = A.AXValueGetValue(raw, A.kAXValueCFRangeType, None)
        return (int(r[0]), int(r[1])) if ok else None
    except Exception:
        return None


def select_all(el) -> dict | None:
    """Select a text field's whole value through AX and verify the selection really covers it
    (a background app can ignore a posted cmd+a). Returns the selection record for
    replace_selection, or None ("selection_unverified"). Never on a password field."""
    d = ax.attrs(el)
    if ax.is_secure(ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))) or ax.secure_input_on():
        ax.fail("refused: password field")
        return None
    value = ax.as_text(ax.attr(el, "AXValue"))
    n = len(value.encode("utf-16-le")) // 2
    if not ax.settable(el, "AXSelectedTextRange"):
        ax.fail("selection_unverified: the field does not let its selection be set")
        return None
    try:
        rng = A.AXValueCreate(A.kAXValueCFRangeType, A.CFRangeMake(0, n))
    except Exception:
        ax.fail("selection_unverified")
        return None
    if not ax.set_attr(el, "AXSelectedTextRange", rng) or selected_range(el) != (0, n):
        ax.fail("selection_unverified: the old text was not selected")
        return None
    return {"el": el, "range": (0, n), "hash": hash(value)}


def selection_holds(sel: dict) -> bool:
    """The verified select-all still covers the same unchanged text."""
    if not sel:
        return False
    value = ax.as_text(ax.attr(sel["el"], "AXValue"))
    return hash(value) == sel["hash"] and selected_range(sel["el"]) == sel["range"]


def replace_selection(sel: dict, text: str) -> str | None:
    """Executor.replaceSelection: replace the verified selection in place and check the whole
    result. An ambiguous write is never retried as an append (None = "replacement_unverified")."""
    if not selection_holds(sel):
        ax.fail("stale_target: the selection changed")
        return None
    el, want = sel["el"], _norm(text)
    for attr in ("AXSelectedText", "AXValue"):
        if ax.settable(el, attr):
            if ax.set_attr(el, attr, text) and _wait_value(el, lambda v: _norm(v) == want, 0.2) is not None:
                return "ax-insert" if attr == "AXSelectedText" else "ax-value"
            break
    ax.fail("replacement_unverified")
    return None


def is_select_all(combo: str) -> bool:
    """cmd+a with nothing else (Executor.isSelectAll)."""
    try:
        keys = keynames.parse_combo(combo) or []
    except Exception:
        return False
    return len(keys) == 2 and "a" in keys and ("cmd" in keys or "rightcmd" in keys)


def confirm_or_cancel(pid: int, combo: str) -> str | None:
    """Return confirms and Escape cancels the focused element by its own AX action when it has one
    (Executor.axPress): "ax-confirm" / "ax-cancel", else None (send the key)."""
    k = combo.strip().lower()
    action = {"return": "AXConfirm", "enter": "AXConfirm", "escape": "AXCancel", "esc": "AXCancel"}.get(k)
    if not action or not pid:
        return None
    f = ax.attr(ax.app_element(pid), "AXFocusedUIElement")
    if f is not None and action in ax.actions(f) and ax.perform(f, action):
        return "ax-confirm" if action == "AXConfirm" else "ax-cancel"
    return None
