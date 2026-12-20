"""Keyboard layout awareness: which key types a character on the user's active layout.

Ported from Freefall (act/quartz.py character_stroke and FreefallClient/KeyboardLayout.swift,
MIT, github.com/walidboulanouar/freefall). Virtual key codes are positions, not letters: on
AZERTY code 0 is "q", so cmd+a sent as code 0 would be cmd+q. On ISO layouts "=", "/", "["
need Shift or Option on main keys. So character keys are resolved on the active layout:

- probe each main key (codes 0-50, 93, 94) on the plain, Shift, Option and Shift+Option
  layers by building a key event and asking AppKit which character it types. Nothing is
  posted; the event is only read.
- the table is rebuilt when a fingerprint of the layout changes (Freefall's Python rule:
  the characters of ten keys), so switching input source is picked up at the next key.
- a character the layout cannot type falls back to the ANSI position, like Freefall's Swift
  client merging the ASCII-capable layout (non-Latin layouts still get cmd+c).

Named keys (return, tab, arrows, F-keys, modifiers) keep their fixed codes.

Threads (Freefall KeyboardLayout.swift): AppKit reads the layout through Carbon's Text Input Source
calls, which assert that they run on the main thread and abort the whole process otherwise (a Python
try/except cannot catch it). So the layout is probed only on the main thread: refresh() builds or
rebuilds the table there (Nova calls it at start and from its main loop about every 2 s, like
Freefall's input-source-changed notification), and every other thread reads the cached table under
a lock. Before the first refresh a background thread gets the ANSI positions.
"""
from __future__ import annotations

import threading

from novakit.hands import keynames

FP_CODES = (0, 6, 10, 12, 24, 29, 30, 33, 43, 50)
MAIN_CODES = tuple(range(51)) + (93, 94)
LAYERS = (0, keynames.SHIFT, keynames.OPTION, keynames.SHIFT | keynames.OPTION)

_lock = threading.Lock()
_state = {"fp": None, "table": {}}
PROBE = None          # tests: callable(code, flags) -> str


def on_main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


def _probe(code: int, flags: int) -> str:
    """The character `code` types with `flags` on the active layout (never posted)."""
    if PROBE is not None:
        return PROBE(code, flags)
    if not on_main_thread():
        return ""                                  # Text Input Source calls abort off the main thread
    try:
        import Quartz as Q
        from AppKit import NSEvent
        ev = Q.CGEventCreateKeyboardEvent(None, code, True)
        Q.CGEventSetFlags(ev, flags)
        ne = NSEvent.eventWithCGEvent_(ev)
        if ne is None or ne.type() != 10:          # NSEventTypeKeyDown
            return ""
        return str(ne.characters() or "").lower()
    except Exception:
        return ""


def build_table(probe=None) -> dict[str, tuple[int, int]]:
    probe = probe or _probe
    table: dict[str, tuple[int, int]] = {}
    for flags in LAYERS:
        for code in MAIN_CODES:
            ch = probe(code, flags)
            if len(ch) == 1 and ord(ch) >= 0x20 and ch not in table:
                table[ch] = (code, flags)
    return table


def fingerprint(probe=None) -> tuple:
    probe = probe or _probe
    return tuple(probe(c, 0) for c in FP_CODES)


def refresh() -> bool:
    """Probe the active layout and rebuild the table when it changed. Only probes on the main thread (or
    with a test PROBE); elsewhere it does nothing. True when the table was rebuilt."""
    if PROBE is None and not on_main_thread():
        return False
    fp = fingerprint()
    if not any(fp):
        return False                               # nothing readable (no window server): keep what we have
    with _lock:
        if fp == _state["fp"] and _state["table"]:
            return False
    table = build_table()
    with _lock:
        _state["table"], _state["fp"] = table, fp
    return True


def _table() -> dict[str, tuple[int, int]]:
    """The cached table. The main thread (or a test PROBE) refreshes it first; other threads only read it."""
    if PROBE is not None or on_main_thread():
        try:
            refresh()
        except Exception:
            pass
    with _lock:
        return _state["table"]


def reset():
    with _lock:
        _state["fp"], _state["table"] = None, {}


def stroke(key: str) -> tuple[int, int] | None:
    """(key code, layer flags) for a canonical key name (keynames.normalize_key).
    Single characters go through the active layout; named keys keep their codes."""
    if key is None:
        return None
    if len(key) == 1:
        try:
            got = _table().get(key.lower())
        except Exception:
            got = None
        if got is not None:
            return got
        code = keynames.KEY_CODES.get(key)
        return (code, 0) if code is not None else None
    code = keynames.KEY_CODES.get(key)
    return (code, 0) if code is not None else None


def combo(text: str) -> tuple[int, int] | None:
    """`cmd+shift+]` -> (code of the main key, all flags) on the active layout; None if unknown.
    A bare modifier ("shift") gives its own code."""
    keys = keynames.parse_combo(text)
    if not keys:
        return None
    mods = [k for k in keys if k in keynames.MODIFIERS]
    mains = [k for k in keys if k not in keynames.MODIFIERS]
    flags = keynames.flags_for(mods)
    if not mains:
        return keynames.KEY_CODES[mods[-1]], flags
    s = stroke(mains[-1])
    if s is None:
        return None
    return s[0], flags | s[1]


def layout_id() -> str:
    """A short fingerprint of the active layout (for logs)."""
    return "".join(fingerprint())
