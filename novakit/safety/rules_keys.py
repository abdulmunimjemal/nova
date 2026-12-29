"""Key chords and line breaks: which combinations close, confirm, send, are safe, and what a typed key or key act is."""
from __future__ import annotations

import re
import unicodedata
from novakit.safety import appkind


LINE_BREAKS = frozenset("\n\r\x03\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
# The same set inside a regex character class.
_BREAKS = "".join(re.escape(ch) for ch in sorted(LINE_BREAKS))


# Quitting an app and closing a window or tab can lose unsaved work and
# whatever the window held, and the model cannot see what that is: these ask
# at any risk score, like deleting, and also with confirmations off (the
# switch is not meant to allow losing unsaved work). A chord that contains
# one asks too (cmd+shift+q logs out, cmd+option+w closes every window).
CLOSE_COMBOS = [{"cmd", "q"}, {"cmd", "w"}]
# Move to Trash, Empty Trash, delete immediately: deleting files.
CONFIRM_COMBOS = [
    {"cmd", "delete"},
    {"cmd", "shift", "delete"},
    {"cmd", "option", "delete"},
]


# Send shortcuts: Cmd+Return sends in Mail replies, Messages, Slack, Gmail and
# Outlook; Cmd+Shift+D is Mail's Send. Windows and Linux: Ctrl+Enter (Outlook,
# Gmail, Teams) and Alt+S (Outlook).
SEND_COMBOS = [{"cmd", "return"}, {"cmd", "shift", "d"}]
WINDOWS_SEND_COMBOS = [{"control", "return"}, {"option", "s"}]


def leaves_field_at(text: str) -> int:
    """Where typed text can first move focus out of the field, or -1: Tab,
    backtab (U+0019), Escape and every other control character but a line
    break (a line break presses the focused element; it is checked apart)."""
    for i, ch in enumerate(text):
        if ch not in LINE_BREAKS and unicodedata.category(ch) == "Cc":
            return i
    return -1


def _tab_then_press(text: str) -> bool:
    i = leaves_field_at(text)
    return i >= 0 and (" " in text[i:] or has_line_break(text[i:]))


def has_line_break(text: str) -> bool:
    return any(ch in LINE_BREAKS for ch in text)


# Windows: Shift+Delete deletes files without the Recycle Bin. Locking and
# Run do not ask; closing does (CLOSE_COMBOS).
WINDOWS_CONFIRM_COMBOS = [{"shift", "forwarddelete"}]


# Windows and Linux: Alt+F4 closes the window or app, Ctrl+F4 and Ctrl+W close
# a tab or document, Ctrl+Q quits (Linux apps, Firefox, Chrome).
WINDOWS_CLOSE_COMBOS = [{"option", "f4"}, {"control", "f4"}, {"control", "w"}, {"control", "q"}]
CLOSE_REASON = "quits or closes"


# Keys that act on whatever has keyboard focus: Space and Return press a
# focused button.
FOCUS_KEYS = {"return", "space"}
SAFE_KEYS = {"up", "down", "left", "right", "tab", "escape", "pageup", "pagedown", "home", "end"}
MODIFIER_KEYS = {"cmd", "control", "option", "shift", "fn"}
CHORD_MODIFIERS = {"cmd", "control", "option"}
# Navigation / clipboard / view combos that cannot send, delete or buy anything.
SAFE_COMBOS = [
    {"cmd", "l"}, {"cmd", "t"}, {"cmd", "f"}, {"cmd", "c"}, {"cmd", "a"}, {"cmd", "z"}, {"cmd", "space"},
    {"cmd", "tab"}, {"cmd", "shift", "t"}, {"cmd", "r"}, {"cmd", "["}, {"cmd", "]"}, {"cmd", "="}, {"cmd", "+"},
    {"cmd", "-"}, {"shift", "tab"}, {"cmd", "shift", "tab"}, {"control", "tab"}, {"control", "shift", "tab"},
]


# Windows and Linux use these (ctrl is "control", alt "option", the Windows
# or Super key "cmd").
WINDOWS_SAFE_COMBOS = [{"control", key} for key in ("l", "t", "f", "c", "a", "z", "r", "tab", "=", "+", "-")] + [
    {"shift", "tab"}, {"option", "tab"}, {"control", "shift", "tab"}, {"control", "shift", "t"},
]


def platform_of(ctx: dict) -> str:
    """The system that receives the input: ctx platform, else from what the front app declares (a remote desktop
    protocol means Windows rules too: they are the superset the Linux rules share)."""
    p = str(ctx.get("platform") or "").lower()
    if p in ("macos", "windows", "linux"):
        return p
    return "windows" if appkind.remote(ctx) else "macos"


def combos_for(platform: str) -> dict:
    """The combo lists for the platform; a PC gets the Mac lists too (a Mac
    keyboard into a remote PC), so nothing the Mac rules ask about is lost."""
    if platform == "macos":
        return {"confirm": CONFIRM_COMBOS, "close": CLOSE_COMBOS, "send": SEND_COMBOS, "safe": SAFE_COMBOS}
    return {
        "confirm": CONFIRM_COMBOS + WINDOWS_CONFIRM_COMBOS,
        "close": CLOSE_COMBOS + WINDOWS_CLOSE_COMBOS,
        "send": SEND_COMBOS + WINDOWS_SEND_COMBOS,
        "safe": WINDOWS_SAFE_COMBOS,
    }


def typed_key(ch: str) -> str:
    """The key a typed character goes down as, for chords under held keys."""
    if ch in LINE_BREAKS:
        return "return"
    return {" ": "space", "\t": "tab"}.get(ch, ch.lower())


def held_keys(ctx: dict) -> set[str]:
    """Keys held down (not the mouse button), named as the rules name them."""
    held = ctx.get("held") or ()
    out = set()
    for k in held if isinstance(held, (set, list, tuple, frozenset)) else ():
        out |= keys_of(str(k))
    return out - {"mouse"}


def key_acts(inp: dict, ctx: dict) -> bool:
    """A key step, with the keys held, that can do something: not a modifier alone, a navigation key or a safe
    combo."""
    keys = keys_of(str(inp.get("text") or inp.get("key") or "")) | held_keys(ctx)
    if not keys - MODIFIER_KEYS:
        return False                                             # a modifier alone does nothing yet
    return not (keys <= SAFE_KEYS or keys in combos_for(platform_of(ctx))["safe"])


KEY_NAMES = {
    "return": "return", "enter": "return", "kp_enter": "return", "kp_return": "return", "ret": "return",
    "cmd": "cmd", "command": "cmd", "super": "cmd", "meta": "cmd", "win": "cmd",
    "ctrl": "control", "control": "control", "alt": "option", "option": "option", "opt": "option",
    "shift": "shift", "fn": "fn",
    "backspace": "delete", "back_space": "delete", "delete": "forwarddelete", "del": "forwarddelete",
    "forwarddelete": "forwarddelete", "space": "space", "spacebar": "space", " ": "space",
    "esc": "escape", "escape": "escape", "tab": "tab",
}


def keys_of(combo: str) -> set[str]:
    """`ctrl+shift+Tab`, `cmd+Return`, `super+BackSpace` -> {"control", "shift", "tab"} ...
    BackSpace is the Mac delete key (`delete`), Delete is forward delete."""
    parts = [p for p in re.split(r"\+", combo.strip()) if p] or ([combo] if combo else [])
    out = set()
    for p in parts:
        k = p.strip().lower()
        if k.startswith(("left_", "right_")) and k.split("_", 1)[1] in KEY_NAMES:
            k = k.split("_", 1)[1]
        elif k.startswith(("l", "r")) and k[1:] in ("shift", "ctrl", "cmd", "alt", "option", "command"):
            k = k[1:]
        out.add(KEY_NAMES.get(k, k))
    return out
