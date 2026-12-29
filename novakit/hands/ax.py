"""The macOS Accessibility API, one element at a time: read its attributes, change them, perform its actions.

Ported from Freefall's Swift client (AX.swift, LiveSupport.swift AXSearch,
ElementContext, ElementTable ElementOrdering, Executor background mode,
EventPoster) and its target resolver (live/resolve.py match_ax), MIT,
github.com/walidboulanouar/freefall (upstream commit e369e3e):

    Copyright (c) 2026 Freefall contributors. Permission is hereby granted,
    free of charge, to any person obtaining a copy of this software and
    associated documentation files (the "Software"), to deal in the Software
    without restriction, including without limitation the rights to use,
    copy, modify, merge, publish, distribute, sublicense, and/or sell copies
    of the Software, and to permit persons to whom the Software is furnished
    to do so, subject to the following conditions: The above copyright
    notice and this permission notice shall be included in all copies or
    substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS",
    WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.

The rest of the port is in the modules beside this one, each with one subject:
    apps.py     which apps run, which one is in front
    axread.py   what an element, or the place under a point, says it is
    axtable.py  an app's controls as a list with ids (what see() shows the model)
    axmatch.py  "the Send button" -> the rows that fit
    axact.py    press, focus, type, select and scroll by id, without the pointer
    axpost.py   Background mode: events to one app only
    axmenu.py   the menu bar

Privacy, as in Freefall: password fields (AXSecureTextField) are never listed and nothing under them is walked;
their value is never read and nothing types into them. Every app gets a 0.25 s messaging timeout, so a hung app
cannot block a call for long. Coordinates are global top-left points. A function that returns False or None says
why in last_error.
"""
from __future__ import annotations

import ctypes

import ApplicationServices as A

APP_TIMEOUT = 0.25  # s per AX message to one app
A.AXUIElementSetMessagingTimeout(A.AXUIElementCreateSystemWide(), 0.5)
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
PRESS_ROLES = {
    "AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton", "AXPopUpButton",
    "AXLink", "AXDisclosureTriangle", "AXMenuBarItem", "AXTab",
}
NAME_LIMIT = 120
_ATTRS = [
    "AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXPosition", "AXSize", "AXEnabled",
    "AXIdentifier", "AXPlaceholderValue", "AXHelp", "AXChildren",
]

last_error = ""  # why the last call that returned False or None did

# Table cells and rows can report AXEnabled false though they take clicks and typing.
ALWAYS_ENABLED = {"AXCell", "AXRow"}


def fail(why: str) -> bool:
    """Note why (last_error) and return False."""
    global last_error
    last_error = why
    return False


def app_element(pid: int):
    """The app itself as an element: its windows, menu bar and focused element hang off it."""
    el = A.AXUIElementCreateApplication(pid)
    A.AXUIElementSetMessagingTimeout(el, APP_TIMEOUT)
    return el


def attr(el, name):
    """One attribute of an element, or None."""
    try:
        err, v = A.AXUIElementCopyAttributeValue(el, name, None)
    except Exception:
        return None
    return v if err == 0 else None


def _ok_value(v):
    """CopyMultipleAttributeValues puts an AXValue of type error where an attribute is missing."""
    try:
        if isinstance(v, A.AXValueRef) and A.AXValueGetType(v) == A.kAXValueAXErrorType:
            return None
    except Exception:
        pass
    return v


def attrs(el) -> dict:
    """The attributes Nova looks at most (_ATTRS), in one call; {} when the element is gone."""
    try:
        err, vals = A.AXUIElementCopyMultipleAttributeValues(el, _ATTRS, 0, None)
    except Exception:
        return {}
    if err != 0 or vals is None:
        return {}
    return {k: _ok_value(v) for k, v in zip(_ATTRS, vals)}


def as_text(v) -> str:
    """An attribute's value as text; "" for None and for anything that is not text or a number."""
    if v is None:
        return ""
    if isinstance(v, str):
        return str(v)
    if isinstance(v, (int, float, bool)):
        return str(v)
    return ""


def _point(v):
    if v is None:
        return None
    ok, p = A.AXValueGetValue(v, A.kAXValueCGPointType, None)
    return (float(p.x), float(p.y)) if ok else None


def _size(v):
    if v is None:
        return None
    ok, s = A.AXValueGetValue(v, A.kAXValueCGSizeType, None)
    return (float(s.width), float(s.height)) if ok else None


def frame_of(d: dict) -> dict | None:
    """{x, y, w, h} from what attrs() read."""
    p, s = _point(d.get("AXPosition")), _size(d.get("AXSize"))
    if p is None or s is None:
        return None
    return {"x": p[0], "y": p[1], "w": s[0], "h": s[1]}


def selected_range(el) -> tuple[int, int] | None:
    """(start, length) of a text element's selection in UTF-16 units, or None when it does not say."""
    raw = attr(el, "AXSelectedTextRange")
    if raw is None:
        return None
    try:
        ok, r = A.AXValueGetValue(raw, A.kAXValueCFRangeType, None)
        return (int(r[0]), int(r[1])) if ok else None
    except Exception:
        return None


def pid_of(el) -> int | None:
    try:
        err, pid = A.AXUIElementGetPid(el, None)
        return int(pid) if err == 0 else None
    except Exception:
        return None


def is_secure(role: str, subrole: str) -> bool:
    return role == "AXSecureTextField" or subrole == "AXSecureTextField"


def best_name(title: str, label: str, placeholder: str = "", help_: str = "") -> str:
    """ElementContext.name: title, description, placeholder, then help."""
    for n in (title, label, placeholder, help_):
        if n and n.strip():
            return n.strip()[:NAME_LIMIT]
    return ""


def layer_of(role: str, subrole: str) -> str | None:
    """ElementContext.layer: what opens on top for a moment (listed first)."""
    return {"AXMenu": "menu", "AXPopover": "popover", "AXSheet": "sheet", "AXDialog": "dialog"}.get(role) or (
        "dialog" if subrole in ("AXDialog", "AXSystemDialog", "AXApplicationDialog", "AXApplicationAlertDialog") else None
    )


def is_dialog(role: str, subrole: str) -> bool:
    """A sheet or dialog: a layer that asks something (a menu or popover does not)."""
    return layer_of(role, subrole) in ("sheet", "dialog")


def children(el, d: dict | None = None) -> list:
    kids = (d or {}).get("AXChildren") if d else attr(el, "AXChildren")
    return list(kids) if kids else []


_carbon = None


def secure_input_on() -> bool:
    """Carbon IsSecureEventInputEnabled: a password field has keyboard focus somewhere."""
    global _carbon
    try:
        if _carbon is None:
            _carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
            _carbon.IsSecureEventInputEnabled.restype = ctypes.c_bool
        return bool(_carbon.IsSecureEventInputEnabled())
    except (OSError, AttributeError):
        return False


def trusted() -> bool:
    return bool(A.AXIsProcessTrusted())


_web_on: set[int] = set()


def enable_web_ax(pid: int) -> bool:
    """Chromium and Electron apps (Chrome, Slack, VS Code ...) build their web
    content's accessibility tree only when asked: AXManualAccessibility on
    the app (not in Freefall; added for Nova). Done once per process."""
    if pid in _web_on:
        return True
    ok = set_attr(app_element(pid), "AXManualAccessibility", True)
    _web_on.add(pid)
    return ok


def actions(el) -> list[str]:
    try:
        err, names = A.AXUIElementCopyActionNames(el, None)
        return list(names or []) if err == 0 else []
    except Exception:
        return []


CANNOT_COMPLETE = -25204


def perform(el, action: str) -> bool:
    """A press that opens a menu gets no answer until the menu closes again, so the call times out although it
    worked. That counts as done: a second press or a real click would close the menu."""
    try:
        err = A.AXUIElementPerformAction(el, action)
        return err == 0 or (err == CANNOT_COMPLETE and action in ("AXPress", "AXShowMenu"))
    except Exception:
        return False


def set_attr(el, name: str, value) -> bool:
    try:
        return A.AXUIElementSetAttributeValue(el, name, value) == 0
    except Exception:
        return False


def settable(el, name: str) -> bool:
    try:
        err, ok = A.AXUIElementIsAttributeSettable(el, name, None)
        return err == 0 and bool(ok)
    except Exception:
        return False
