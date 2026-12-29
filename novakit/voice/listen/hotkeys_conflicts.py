"""Which shortcuts the system already holds, checking a chosen one for conflicts, recording it, and the one-time moves of the talk key."""
from __future__ import annotations

from dataclasses import dataclass
from novakit.settings import speech as speech_settings
from novakit.voice.listen.hotkeys_shortcut import (
    ESCAPE,
    RIGHT_OPTION,
    SOLO,
    SOLO_OK,
    SPACE,
    Shortcut,
    TAP_MS,
)


DEFAULT_TALK = Shortcut(RIGHT_OPTION)              # tap: listen to everything or only when called; hold: talk
OLD_DEFAULT_TALK = Shortcut(SPACE, frozenset({"control"}))     # the talk default until 17 Dec 2026 (Freefall's)


# Not ⌃⇧Space (the talk shortcut where macOS holds ⌃Space), not ⌃⌥ (the VoiceOver keys), and none of
# macOS's own Space shortcuts.
DEFAULT_OPEN = Shortcut(SPACE, frozenset({"shift", "cmd"}))
FALLBACK_TALK = Shortcut(SPACE, frozenset({"control", "shift"}))


# ----------------------------------------------------------------------------- what macOS holds
def read_symbolic_hotkeys() -> dict | None:
    """AppleSymbolicHotKeys from com.apple.symbolichotkeys (read only)."""
    try:
        from Foundation import NSUserDefaults
        d = NSUserDefaults.alloc().initWithSuiteName_("com.apple.symbolichotkeys")
        v = d.dictionaryForKey_("AppleSymbolicHotKeys") if d is not None else None
        return _plain(v) if v is not None else None
    except Exception:
        return None


def read_enabled_input_sources() -> list | None:
    """AppleEnabledInputSources from com.apple.HIToolbox (read only)."""
    try:
        from Foundation import NSUserDefaults
        d = NSUserDefaults.alloc().initWithSuiteName_("com.apple.HIToolbox")
        v = d.arrayForKey_("AppleEnabledInputSources") if d is not None else None
        return _plain(v) if v is not None else None
    except Exception:
        return None


def _plain(v):
    """Foundation containers to Python ones."""
    try:
        from Foundation import NSArray, NSDictionary, NSNumber, NSString
    except Exception:
        return v
    if isinstance(v, NSDictionary) or isinstance(v, dict):
        return {str(k): _plain(v[k]) for k in v}
    if isinstance(v, NSArray) or isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, NSString):
        return str(v)
    if isinstance(v, NSNumber):
        return int(v) if float(v) == int(v) else float(v)
    return v


def input_source_shortcuts(symbolic: dict | None) -> list[Shortcut]:
    """The enabled input-source shortcuts (60 = previous source, 61 = next source). A Mac that never
    changed them has no entry: the macOS defaults apply."""
    defaults = [("60", Shortcut(SPACE, frozenset({"control"}))), ("61", Shortcut(SPACE, frozenset({"control", "option"})))]
    out = []
    for hid, sc in defaults:
        entry = (symbolic or {}).get(hid)
        if not isinstance(entry, dict):
            out.append(sc)
            continue
        if not bool(entry.get("enabled", False)):
            continue
        params = (entry.get("value") or {}).get("parameters") or []
        try:
            out.append(Shortcut(int(params[1]), Shortcut.mods_from_flags(int(params[2]))))
        except (IndexError, TypeError, ValueError):
            out.append(sc)
    return out


def keyboard_sources(enabled: list | None) -> int:
    """Keyboard layouts and input methods; the emoji palette and press-and-hold do not count."""
    return sum(1 for s in (enabled or []) if isinstance(s, dict)
               and s.get("InputSourceKind") != "Non Keyboard Input Method")


def system_holds(s: Shortcut, symbolic: dict | None = None, sources: int | None = None) -> bool:
    """True when macOS acts on `s` itself: it switches the keyboard input source."""
    if sources is None:
        sources = keyboard_sources(read_enabled_input_sources())
    if symbolic is None:
        symbolic = read_symbolic_hotkeys()
    return sources > 1 and s in input_source_shortcuts(symbolic)


def moved_note(old: Shortcut = OLD_DEFAULT_TALK, new: Shortcut = FALLBACK_TALK) -> str:
    return (f"Your talk shortcut is now {new.display}. macOS uses {old.display} to switch the keyboard input "
            f"source on this Mac. You can change it in Nova's settings.")


def held_note(s: Shortcut) -> str:
    return (f"{s.display} also switches the keyboard input source on this Mac. Pick another shortcut, "
            f"for example {FALLBACK_TALK.display}.")


# ----------------------------------------------------------------------------- conflict rules
@dataclass(frozen=True)
class Conflict:
    message: str
    blocking: bool


_KNOWN = [
    ("cmd+space", "Spotlight", True), ("option+cmd+space", "Finder search", True),
    ("control+cmd+space", "Emoji & Symbols", True), ("cmd+tab", "the app switcher", True),
    ("shift+cmd+tab", "the app switcher", True), ("cmd+`", "switching windows", True),
    ("cmd+q", "Quit", True), ("shift+cmd+q", "Log Out", True), ("control+cmd+q", "Lock Screen", True),
    ("option+cmd+escape", "Force Quit", True), ("cmd+w", "Close Window", True), ("cmd+h", "Hide", True),
    ("option+cmd+h", "Hide Others", True), ("cmd+m", "Minimize", True), ("cmd+,", "Settings in every app", True),
    ("control+cmd+f", "Full Screen", True), ("cmd+c", "Copy", True), ("cmd+v", "Paste", True),
    ("cmd+x", "Cut", True), ("cmd+z", "Undo", True), ("shift+cmd+z", "Redo", True), ("cmd+a", "Select All", True),
    ("cmd+s", "Save", True), ("cmd+p", "Print", True), ("cmd+n", "New", True), ("cmd+o", "Open", True),
    ("cmd+f", "Find", True), ("cmd+t", "New Tab", True), ("shift+cmd+3", "Screenshot", True),
    ("shift+cmd+4", "Screenshot", True), ("shift+cmd+5", "Screenshot", True), ("shift+cmd+/", "Help", True),
    ("control+up", "Mission Control", True), ("control+down", "App Exposé", True),
    ("control+left", "switching Spaces", True), ("control+right", "switching Spaces", True),
    ("control+space", "Select the previous input source (only with more than one keyboard input source)", False),
    ("control+option+space", "Select the next input source (only with more than one keyboard input source)", False),
]


KNOWN: dict[Shortcut, tuple[str, bool]] = {Shortcut.parse(c): (n, b) for c, n, b in _KNOWN}


def conflict(s: Shortcut, others: list | tuple = ()) -> Conflict | None:
    """None when `s` is fine. `others`: the other Nova shortcuts (talk, open, stop)."""
    if s.key_code == ESCAPE:
        return Conflict("Esc is kept for stopping: Esc twice always stops everything.", True)
    if s.is_solo:
        return solo_conflict(s)
    if s in [o for o in others if o is not None]:
        return Conflict(f"{s.display} is already a Nova shortcut. Each one needs its own keys.", True)
    strong = s.mods - {"shift"}
    if not strong and not s.is_function_key:
        return Conflict("Add ⌃, ⌥ or ⌘ so normal typing never triggers it.", True)
    if s in KNOWN:
        name, blocking = KNOWN[s]
        return Conflict(f"{s.display} is used by macOS for {name}.", blocking)
    return None


SOLO_CHOICES = "Right Option, Right Command, Right Control or fn"


def solo_conflict(s: Shortcut) -> Conflict | None:
    """A modifier on its own: only the right-hand ones and fn, which normal typing and shortcuts leave alone."""
    words = SOLO[s.key_code][2]
    if s.key_code in (56, 60):
        return Conflict(f"Shift on its own is used for typing capitals. Use {SOLO_CHOICES}.", True)
    if s.key_code not in SOLO_OK:
        return Conflict(f"{words} on its own is part of too many shortcuts. Use {SOLO_CHOICES}.", True)
    if s.key_code == 63:
        return Conflict("macOS may also use fn (the globe key) for the emoji picker, dictation or the input source. "
                        "If it does, set \"Press fn key to\" to \"Do Nothing\" in System Settings, Keyboard.", False)
    return None


def allowed(s: Shortcut, others=()) -> bool:
    c = conflict(s, others)
    return not (c and c.blocking)


MEETING_SLOTS, SLOTS = speech_settings.MEETING_SLOTS, speech_settings.HOTKEY_SLOTS


def check(slot: str, value, current: dict) -> tuple[str, str | None, str | None]:
    """Validate a shortcut for `slot` against the other slots in `current` (setting values).
    Returns (canonical value, error, warning). "" means none (open and stop may be none; talk may not)."""
    text = str(value if value is not None else "").strip()
    if text.lower() in ("", "none", "off", "no", "nothing", "remove", "disabled"):
        if slot == "talk":
            return "", "The talk shortcut cannot be removed. Turn hotkeys off instead.", None
        return "", None, None
    s = Shortcut.parse(text)
    if s is None:
        return "", (f"'{text}' is not a key I know. Say a key on its own like right option, or a combination "
                    f"like control+shift+space."), None
    if s.is_solo and slot != "talk":
        return "", "A key on its own works only for the talk key. Add ⌃, ⌥ or ⌘ for this one.", None
    others = [Shortcut.parse(str(current.get(o) or "")) for o in SLOTS if o != slot]
    c = conflict(s, others)
    if c and c.blocking:
        return "", c.message, None
    warn = c.message if c else None
    if slot == "talk" and not warn:
        try:
            if system_holds(s):
                warn = held_note(s)
        except Exception:
            pass
    return s.combo, None, warn


def record(key_code: int | None = None, flags: int = 0, js: dict | None = None, slot: str = "talk",
           current: dict | None = None) -> dict:
    """The recorder (ShortcutRecorder.swift) without the UI: a key press becomes a shortcut, or the reason
    it is refused. Esc alone cancels. Give a macOS key code and CGEventFlags, or a browser key event
    as js={"code": "Space", "ctrlKey": true, ...}. Returns {ok, value, display, message, cancelled}."""
    if js is not None:
        s = Shortcut.from_js(js.get("code"), js.get("ctrlKey"), js.get("altKey"), js.get("shiftKey"), js.get("metaKey"))
    else:
        if key_code is not None and int(key_code) in SOLO:
            s = Shortcut(int(key_code))               # a modifier pressed and released on its own
        else:
            s = Shortcut(int(key_code), Shortcut.mods_from_flags(flags)) if key_code is not None else None
    if s is None:
        return {"ok": False, "message": "That key cannot be used for a shortcut."}
    if s.key_code == ESCAPE and not s.mods:
        return {"ok": False, "cancelled": True, "message": "Cancelled."}
    value, err, warn = check(slot, s.combo, current or {})
    if err:
        return {"ok": False, "display": s.display, "message": err}
    return {"ok": True, "value": value, "display": s.display, "message": warn}


def migrate_talk_once(settings, symbolic=None, sources=None) -> str | None:
    """Freefall's CompanionSettings.load: where macOS switches the input source on ⌃Space, a talk shortcut
    of ⌃Space (the default, or one saved before the clash was known) becomes ⌃⇧Space, once. Returns the
    note to tell the user, or None. Afterwards a ⌃Space they pick on purpose is kept."""
    hk = (settings.get() or {}).get("hotkeys") or {}
    if hk.get("talk_moved"):
        return None
    talk = Shortcut.parse(str(hk.get("talk") or "")) or DEFAULT_TALK
    if talk != OLD_DEFAULT_TALK or not system_holds(talk, symbolic, sources):
        return None
    patch = {"hotkeys.talk": FALLBACK_TALK.combo, "hotkeys.talk_moved": True}
    if Shortcut.parse(str(hk.get("stop") or "")) == FALLBACK_TALK:
        patch["hotkeys.stop"] = ""
    settings.update(patch, source="hotkeys")
    return moved_note()


def tap_seconds(hk: dict) -> float:
    try:
        ms = int(float((hk or {}).get("tap_ms") or TAP_MS))
    except (TypeError, ValueError):
        ms = TAP_MS
    return max(150, min(1000, ms)) / 1000


def talk_was_picked(settings) -> bool:
    """True when hotkeys.talk was ever set by the user (by voice, in the window or in setup), not by Nova's own
    migration (source "hotkeys"). Read from the settings change log."""
    try:
        rows = settings.history(limit=1_000_000)
    except Exception:
        return True                       # unknown: never take a key away
    return any(r.get("key") == "hotkeys.talk" and r.get("source") != "hotkeys" for r in rows or [])


def key_moved_note(new: Shortcut = DEFAULT_TALK) -> str:
    return (f"Your talk key is now {new.words}: tap it to have me listen to everything, tap again for only when "
            f"you call me, or hold it to talk. You can change it in Settings or by voice.")


def migrate_talk_key_once(settings) -> str | None:
    """Right Option as the talk key, once. A Mac still on the old default ⌃Space, or on the
    ⌃⇧Space it moved to, that the user never picked, moves to Right Option. A key they picked is kept. Returns
    the note to tell the user, or None."""
    hk = (settings.get() or {}).get("hotkeys") or {}
    if hk.get("talk_key_updated"):
        return None
    talk = Shortcut.parse(str(hk.get("talk") or ""))
    patch: dict = {"hotkeys.talk_key_updated": True}
    note = None
    if talk in (OLD_DEFAULT_TALK, FALLBACK_TALK) and not talk_was_picked(settings):
        patch["hotkeys.talk"] = DEFAULT_TALK.combo
        note = key_moved_note()
    settings.update(patch, source="hotkeys")
    return note
