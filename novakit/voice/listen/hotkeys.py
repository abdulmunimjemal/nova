"""Global keyboard shortcuts for Nova: hold to talk, open the command box, an optional stop key, and
Return / Esc to answer a pending "Needs a spoken yes". Ported from Freefall (FreefallCore/Shortcuts.swift,
Keys.swift, Companion.swift, FreefallApp/ShortcutRecorder.swift, main.swift registerShortcuts).

Listen-only by construction. Freefall registers Carbon hot keys, which take the key press away from the
front app. Nova instead polls macOS's own key state (CGEventSourceKeyState and CGEventSourceFlagsState on
the HID system state, the same counters takeover.EscWatch reads): no event tap, no Input Monitoring
permission, it can never post, change or swallow a key, and it only ever reads the state of the few keys
that are bound (Space, Return, Esc and the modifiers), never what is typed.

The talk key: Right Option on its own. A tap (pressed and released within
hotkeys.tap_ms, nothing else pressed meanwhile) switches between listening to everything and listening only
when called; a hold is push to talk while it is held. Right Command, Right Control and fn work the same way.
A modifier on its own is read from its key state (Right Option is key code 61) and from the modifier flags;
"nothing else pressed" comes from macOS's seconds-since-the-last-key-down and click counters (the same
counters novakit/hands/takeover.py reads), so no typed key is ever read. A combination (⌃⇧Space) stays hold to
talk, as before.

Freefall's rules kept as they are:
- defaults: open ⇧⌘Space, stop none (Esc twice always stops); a Mac that saved the old talk default ⌃Space
  (or its ⌃⇧Space fallback) without picking it moves to Right Option once (migrate_talk_key_once);
- the input-source clash: where macOS switches the keyboard input source on ⌃Space (more than one keyboard
  source), the talk shortcut becomes ⌃⇧Space, once, and Nova says so; a user who then picks ⌃Space on
  purpose keeps it, with the note;
- conflict rules: Esc is reserved, each Nova shortcut needs its own keys, a shortcut needs ⌃, ⌥ or ⌘
  (or is a function key) so normal typing never triggers it, and shortcuts macOS uses are refused
  (blocking) or kept with a warning (input-source switching).
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable
from novakit.hands import ax
from novakit.hands import axread

# ----------------------------------------------------------------------------- keys (Keys.swift)
KEY_CODES: dict[str, int] = {
    # letters
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32,
    "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    # digits
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29,
    # punctuation
    "=": 24, "+": 24, "-": 27, "]": 30, "[": 33, "'": 39, ";": 41, "\\": 42, ",": 43, "/": 44,
    ".": 47, "`": 50,
    # named keys
    "return": 36, "tab": 48, "space": 49, "delete": 51, "escape": 53,
    "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126, "help": 114, "capslock": 57,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
    "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
    "volumeup": 72, "volumedown": 73, "mute": 74,
    # modifiers
    "cmd": 55, "shift": 56, "option": 58, "control": 59, "fn": 63,
    "rightcmd": 54, "rightshift": 60, "rightoption": 61, "rightcontrol": 62,
}
ALIASES = {
    "command": "cmd", "meta": "cmd", "super": "cmd", "win": "cmd", "⌘": "cmd",
    "alt": "option", "opt": "option", "⌥": "option",
    "ctrl": "control", "ctl": "control", "⌃": "control",
    "⇧": "shift",
    "enter": "return", "ret": "return", "↩": "return",
    "esc": "escape",
    "backspace": "delete", "bksp": "delete", "del": "forwarddelete",
    "pgup": "pageup", "pgdn": "pagedown", "page_up": "pageup", "page_down": "pagedown",
    "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
    "spacebar": "space", "minus": "-", "equal": "=", "equals": "=", "comma": ",",
    "period": ".", "slash": "/", "backslash": "\\", "semicolon": ";", "quote": "'",
    "backtick": "`", "grave": "`", "plus": "+",
    # one modifier on its own (the talk key): "right option", "Right ⌥", "right alt", "left fn", "globe"
    "rightalt": "rightoption", "rightopt": "rightoption", "right⌥": "rightoption", "altright": "rightoption",
    "rightcommand": "rightcmd", "right⌘": "rightcmd", "rightmeta": "rightcmd", "metaright": "rightcmd",
    "rightctrl": "rightcontrol", "rightctl": "rightcontrol", "right⌃": "rightcontrol", "controlright": "rightcontrol",
    "rightshift⇧": "rightshift", "right⇧": "rightshift",
    "leftfn": "fn", "rightfn": "fn", "function": "fn", "globe": "fn", "🌐": "fn", "fnkey": "fn",
    "leftoption": "option", "leftalt": "option", "left⌥": "option", "leftcommand": "cmd", "leftcmd": "cmd",
    "left⌘": "cmd", "leftcontrol": "control", "leftctrl": "control", "left⌃": "control", "leftshift": "shift",
}
MODIFIER_KEYS = {"cmd", "shift", "option", "control", "fn", "rightcmd", "rightshift", "rightoption", "rightcontrol"}
MOD_ORDER = ("control", "option", "shift", "cmd")
MOD_SYMBOL = {"control": "⌃", "option": "⌥", "shift": "⇧", "cmd": "⌘"}
MOD_WORD = {"control": "Control", "option": "Option", "shift": "Shift", "cmd": "Command"}
# CGEventFlags bits
FLAG_BITS = {"control": 0x0004_0000, "option": 0x0008_0000, "shift": 0x0002_0000, "cmd": 0x0010_0000}
FN_BIT = 0x0080_0000
# A modifier on its own as the talk key: key code -> (setting text, symbol, words, its own flag bit).
SOLO = {
    61: ("rightoption", "Right ⌥", "Right Option", FLAG_BITS["option"]),
    54: ("rightcmd", "Right ⌘", "Right Command", FLAG_BITS["cmd"]),
    62: ("rightcontrol", "Right ⌃", "Right Control", FLAG_BITS["control"]),
    63: ("fn", "fn", "fn", FN_BIT),
    # refused by check(), parsed so the reason can be given in plain words
    58: ("option", "Left ⌥", "Left Option", FLAG_BITS["option"]),
    55: ("cmd", "Left ⌘", "Left Command", FLAG_BITS["cmd"]),
    59: ("control", "Left ⌃", "Left Control", FLAG_BITS["control"]),
    56: ("shift", "Left ⇧", "Left Shift", FLAG_BITS["shift"]),
    60: ("rightshift", "Right ⇧", "Right Shift", FLAG_BITS["shift"]),
}
SOLO_OK = (61, 54, 62, 63)              # the modifiers that may be the talk key on their own
RIGHT_OPTION = 61
TAP_MS = 350                            # hotkeys.tap_ms: a press shorter than this is a tap, longer is a hold
OTHER_MODS = FLAG_BITS["control"] | FLAG_BITS["option"] | FLAG_BITS["shift"] | FLAG_BITS["cmd"] | FN_BIT
ESCAPE, RETURN, SPACE = 53, 36, 49
FUNCTION_KEYS = {122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113, 106, 64, 79, 80, 90}
NAMED = {
    49: "Space", 36: "Return", 48: "Tab", 51: "Delete", 53: "Esc", 117: "Fwd Delete",
    115: "Home", 119: "End", 116: "Page Up", 121: "Page Down",
    123: "←", 124: "→", 125: "↓", 126: "↑",
    122: "F1", 120: "F2", 99: "F3", 118: "F4", 96: "F5", 97: "F6", 98: "F7", 100: "F8",
    101: "F9", 109: "F10", 103: "F11", 111: "F12", 105: "F13", 107: "F14", 113: "F15",
    106: "F16", 64: "F17", 79: "F18", 80: "F19", 90: "F20",
}
# Browser KeyboardEvent.code -> key name, for a recorder in the Nova window (web UI).
JS_CODES = {**{f"Key{c.upper()}": c for c in "abcdefghijklmnopqrstuvwxyz"},
            **{f"Digit{d}": d for d in "0123456789"},
            **{f"F{i}": f"f{i}" for i in range(1, 21)},
            "Space": "space", "Enter": "return", "NumpadEnter": "return", "Tab": "tab", "Backspace": "delete",
            "Delete": "forwarddelete", "Escape": "escape", "Home": "home", "End": "end", "PageUp": "pageup",
            "PageDown": "pagedown", "ArrowLeft": "left", "ArrowRight": "right", "ArrowUp": "up",
            "ArrowDown": "down", "Minus": "-", "Equal": "=", "BracketLeft": "[", "BracketRight": "]",
            "Quote": "'", "Semicolon": ";", "Backslash": "\\", "Comma": ",", "Slash": "/", "Period": ".",
            "Backquote": "`"}
# A modifier pressed and released on its own in the recorder (KeyboardEvent.code). Browsers never see fn.
JS_SOLO = {"AltRight": "rightoption", "MetaRight": "rightcmd", "ControlRight": "rightcontrol",
           "AltLeft": "option", "MetaLeft": "cmd", "ControlLeft": "control", "ShiftLeft": "shift",
           "ShiftRight": "rightshift", "Fn": "fn"}


def normalize_key(name: str) -> str | None:
    k = str(name).strip().lower()
    if not k:
        return None
    if len(k) > 1:
        k = re.sub(r"^the\s+", "", k)
        k = re.sub(r"\s+keys?$", "", k) if k not in ("key",) else k
        k = k.replace(" ", "").replace("-", "") if k not in ("-",) else k
    if len(k) == 1 and k in KEY_CODES:
        return k
    a = ALIASES.get(k, k)
    return a if a in KEY_CODES else None


def parse_combo(combo: str) -> list[str] | None:
    """'cmd+shift+t' -> ['cmd', 'shift', 't']; also '⌃⇧Space'. None if any key is unknown."""
    text = str(combo or "").strip()
    if not text or text == "+":
        return None
    one = normalize_key(text)
    if one is not None and "+" not in text:
        return [one]                                 # "Right Option", "right option key", "fn"
    if "+" not in text and " " in text:              # spoken: "control shift space", "right command and k"
        words = [w for w in re.split(r"\s+", text.lower()) if w not in ("and", "plus", "then", "the", "key", "keys")]
        merged, i = [], 0
        while i < len(words):
            if words[i] in ("right", "left") and i + 1 < len(words):
                merged.append(words[i] + words[i + 1])
                i += 2
            else:
                merged.append(words[i])
                i += 1
        keys = [normalize_key(w) for w in merged]
        if merged and all(keys):
            return keys
    if "+" not in text and any(ch in text for ch in MOD_SYMBOL.values()):
        mods = []
        while text and text[0] in "⌃⌥⇧⌘":
            mods.append(text[0])
            text = text[1:]
        parts = mods + [text]
    else:
        parts = text.replace(" ", "").split("+")
        if len(parts) >= 2 and parts[-1] == "" and text.endswith("++"):
            parts = parts[:-2] + ["+"]
    keys = []
    for p in parts:
        if not p:
            return None
        n = normalize_key(p)
        if n is None:
            return None
        keys.append(n)
    return keys or None


@dataclass(frozen=True)
class Shortcut:
    key_code: int
    mods: frozenset = field(default_factory=frozenset)

    @classmethod
    def parse(cls, combo: str) -> "Shortcut | None":
        keys = parse_combo(combo)
        if not keys:
            return None
        if len(keys) == 1 and keys[0] in MODIFIER_KEYS:
            return cls(KEY_CODES[keys[0]])               # a modifier on its own (the talk key)
        mods, key = set(), None
        for k in keys:
            base = k.replace("right", "") if k.startswith("right") else k
            if k in MODIFIER_KEYS and base in FLAG_BITS:
                mods.add(base)
            elif k in MODIFIER_KEYS:
                return None                          # fn alone is not a shortcut modifier here
            else:
                if key is not None:
                    return None
                key = KEY_CODES[k]
        return cls(key, frozenset(mods)) if key is not None else None

    @staticmethod
    def mods_from_flags(raw: int) -> frozenset:
        return frozenset(m for m, bit in FLAG_BITS.items() if int(raw) & bit)

    @classmethod
    def from_js(cls, code: str, ctrl=False, alt=False, shift=False, meta=False) -> "Shortcut | None":
        """A key event from the Nova window's recorder (KeyboardEvent.code and its modifier flags). A modifier
        code (AltRight) is that modifier on its own: the recorder sends it when it went up with nothing else."""
        if str(code) in JS_SOLO:
            return cls(KEY_CODES[JS_SOLO[str(code)]])
        name = JS_CODES.get(str(code))
        if name is None:
            return None
        mods = {m for m, on in (("control", ctrl), ("option", alt), ("shift", shift), ("cmd", meta)) if on}
        return cls(KEY_CODES[name], frozenset(mods))

    @property
    def ordered_mods(self) -> list[str]:
        return [m for m in MOD_ORDER if m in self.mods]

    @property
    def is_solo(self) -> bool:
        """A modifier on its own (Right Option): tap to switch listening, hold to talk."""
        return self.key_code in SOLO and not self.mods

    @property
    def own_bit(self) -> int:
        return SOLO[self.key_code][3] if self.is_solo else 0

    @property
    def key_name(self) -> str:
        if self.is_solo:
            return SOLO[self.key_code][1]
        if self.key_code in NAMED:
            return NAMED[self.key_code]
        for k, c in KEY_CODES.items():
            if c == self.key_code and len(k) == 1 and k != "+":
                return k.upper()
        return f"Key {self.key_code}"

    @property
    def display(self) -> str:
        """'⌃Space', '⌥⌘K'."""
        return "".join(MOD_SYMBOL[m] for m in self.ordered_mods) + self.key_name

    @property
    def words(self) -> str:
        """'Control and Space', 'Option, Command and K', 'Right Option': for speech."""
        if self.is_solo:
            return SOLO[self.key_code][2]
        parts = [MOD_WORD[m] for m in self.ordered_mods] + [self.key_name]
        return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]

    @property
    def combo(self) -> str:
        """Canonical setting text: 'control+shift+space', 'rightoption'."""
        if self.is_solo:
            return SOLO[self.key_code][0]
        key = next((k for k, c in KEY_CODES.items() if c == self.key_code and k not in MODIFIER_KEYS
                    and k != "+"), str(self.key_code))
        return "+".join(self.ordered_mods + [key])

    @property
    def is_function_key(self) -> bool:
        return self.key_code in FUNCTION_KEYS

    def __str__(self):
        return self.display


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


def default_talk(symbolic=None, sources=None) -> Shortcut:
    """The talk key for a new install: Right Option (macOS never switches input sources on it)."""
    return DEFAULT_TALK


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


MEETING_SLOTS = ("meeting_say", "meeting_catch_up", "meeting_panel")
SLOTS = ("talk", "open", "stop", *MEETING_SLOTS)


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


# ----------------------------------------------------------------------------- the key monitor
def _quartz_key_state(code: int) -> bool:
    import Quartz as Q
    return bool(Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, code))


def _quartz_flags() -> int:
    import Quartz as Q
    return int(Q.CGEventSourceFlagsState(Q.kCGEventSourceStateHIDSystemState))


def _quartz_other_since() -> float:
    """Seconds since the last key press (any key but the modifiers) or mouse click, from macOS's own counters
    (no event tap, and which key it was is never known)."""
    import Quartz as Q
    hid = Q.kCGEventSourceStateHIDSystemState
    return min(float(Q.CGEventSourceSecondsSinceLastEventType(hid, t)) for t in (
        Q.kCGEventKeyDown, Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown))


class TapHold:
    """One modifier on its own (Right Option): tap or hold. Fed one poll at a time, it returns what happened:
    "tap" (down and up within tap_s, nothing else pressed), "hold" (still down at tap_s, nothing else pressed:
    push to talk starts), "release" (a hold ended), "cancel" (another key, click or modifier joined a hold: it
    was a key combination after all) or None. A press that something else joins is never a tap."""

    def __init__(self, tap_s: float = TAP_MS / 1000):
        self.tap_s = float(tap_s)
        self.state = "up"                 # up | pressed | holding | dirty
        self.t0 = 0.0

    def feed(self, now: float, down: bool, clean: bool) -> str | None:
        if self.state == "up":
            if down:
                self.t0 = now
                self.state = "pressed" if clean else "dirty"
            return None
        if self.state == "dirty":
            if not down:
                self.state = "up"
            return None
        if not clean:
            was = self.state
            self.state = "dirty" if down else "up"
            return "cancel" if was == "holding" else None
        if self.state == "pressed":
            if not down:
                self.state = "up"
                return "tap" if now - self.t0 < self.tap_s else None
            if now - self.t0 >= self.tap_s:
                self.state = "holding"
                return "hold"
            return None
        if not down:                      # holding
            self.state = "up"
            return "release"
        return None


@dataclass
class Binding:
    name: str
    shortcut: Shortcut
    down: Callable[[], None]
    up: Callable[[], None] | None = None
    when: Callable[[], bool] | None = None
    pressed: bool = False
    key_was_down: bool = False
    # a modifier on its own: tap and cancel, with down/up as the hold
    tap: Callable[[], None] | None = None
    cancel: Callable[[], None] | None = None
    taphold: TapHold | None = None
    other_at: float = 0.0               # when the last other key or click had happened, as of the press


class KeyMonitor:
    """Polls the state of the bound keys (listen-only; see the module doc). A shortcut fires when its key
    goes down while exactly its modifiers are held (Carbon's rule); `up` fires when that key is released.
    A modifier on its own (bind_solo) is a tap or a hold (TapHold)."""

    POLL_S = 0.03
    OTHER_SLACK_S = 0.05      # a key or click this soon before the press may have come after it: not alone

    def __init__(self, key_state: Callable[[int], bool] | None = None, flags: Callable[[], int] | None = None,
                 other_since: Callable[[], float] | None = None, clock: Callable[[], float] = time.monotonic):
        self.key_state = key_state or _quartz_key_state
        self.flags = flags or _quartz_flags
        self.other_since = other_since or _quartz_other_since
        self.clock = clock
        self.bindings: dict[str, Binding] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.errors = 0

    def bind(self, name, shortcut: Shortcut | None, down, up=None, when=None):
        with self._lock:
            if shortcut is None:
                self.bindings.pop(name, None)
                return
            old = self.bindings.get(name)
            b = Binding(name, shortcut, down, up, when)
            if old is not None and old.shortcut == shortcut:
                b.pressed, b.key_was_down = old.pressed, old.key_was_down
            self.bindings[name] = b

    def bind_solo(self, name, shortcut: Shortcut, tap, hold, release, cancel=None, tap_s: float = TAP_MS / 1000):
        """A modifier on its own: `tap` on a tap, `hold` when held past tap_s, `release` when that hold ends,
        `cancel` when another key or click joins the hold."""
        with self._lock:
            old = self.bindings.get(name)
            b = Binding(name, shortcut, hold, release, tap=tap, cancel=cancel)
            if old is not None and old.shortcut == shortcut and old.taphold is not None:
                b.taphold, b.other_at = old.taphold, old.other_at
                b.taphold.tap_s = float(tap_s)
            else:
                b.taphold = TapHold(tap_s)
            self.bindings[name] = b

    def unbind(self, name):
        self.bind(name, None, None)

    def _solo(self, b: Binding, down: bool, raw_flags: int):
        th = b.taphold
        now = self.clock()
        if th.state == "up" and down:
            since = float(self.other_since())
            b.other_at = now - since
            clean = since > self.POLL_S + self.OTHER_SLACK_S and not (raw_flags & OTHER_MODS & ~b.shortcut.own_bit)
        elif th.state == "up":
            clean = True
        else:
            other_now = now - float(self.other_since())
            clean = other_now <= b.other_at + 0.01 and not (raw_flags & OTHER_MODS & ~b.shortcut.own_bit)
        what = th.feed(now, down, clean)
        fn = {"tap": b.tap, "hold": b.down, "release": b.up, "cancel": b.cancel}.get(what or "")
        if fn:
            self._call(fn)

    def tick(self):
        with self._lock:
            binds = list(self.bindings.values())
        if not binds:
            return
        raw = int(self.flags())
        mods = Shortcut.mods_from_flags(raw)
        states: dict[int, bool] = {}
        for b in binds:
            code = b.shortcut.key_code
            if code not in states:
                states[code] = self.key_state(code)
            down = states[code]
            if b.taphold is not None:
                self._solo(b, down, raw)
                b.key_was_down = down
                continue
            if b.pressed:
                if not down:
                    b.pressed = False
                    if b.up:
                        self._call(b.up)
            elif down and not b.key_was_down and mods == b.shortcut.mods and (b.when is None or b.when()):
                b.pressed = True
                self._call(b.down)
            b.key_was_down = down

    def _call(self, fn):
        try:
            fn()
        except Exception:
            self.errors += 1

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
            self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                self.errors += 1
                time.sleep(1.0)
            self._stop.wait(self.POLL_S)


# ----------------------------------------------------------------------------- keyboard confirm
# Focused elements where Return does something of its own (types a newline, submits, presses a button):
# there the key belongs to the app, and is not taken as the user's yes.
RETURN_OWNED_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXButton", "AXMenuItem",
                      "AXLink", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXSecureTextField"}


def return_is_free() -> bool:
    """True when Return pressed now cannot have done something in the front app (no text field, button
    or link has keyboard focus). Reads the focused element's role only, never its value."""
    try:
        if ax.secure_input_on():
            return False
        f = axread.focused_element()
    except Exception:
        return True
    return str((f or {}).get("role") or "") not in RETURN_OWNED_ROLES and not (f or {}).get("secure")


class ConfirmKeys:
    """Return answers yes and Esc answers no while a "Needs a spoken yes" is pending (Freefall's confirm
    card: Return / Esc). The approval code arms it: CONFIRM.arm("send the email"), or Nova's `pending`
    source (a token that changes with each new approval request). Armed for `ttl` seconds per request,
    and answered once. Esc twice stays the kill switch."""

    def __init__(self, ttl: float = 120.0):
        self.ttl = ttl
        self.on_answer: Callable[[bool], None] | None = None
        self.pending: Callable[[], object] = lambda: None
        self.return_free: Callable[[], bool] = return_is_free
        self.enabled: Callable[[], bool] = lambda: True
        self._lock = threading.Lock()
        self._token = None
        self._armed_at = 0.0
        self._answered = None
        self.last_reason = ""

    # the hook for the approval code
    def arm(self, reason: str = "") -> None:
        with self._lock:
            self._token = ("explicit", reason, time.monotonic())
            self._armed_at = time.monotonic()
            self._answered = None
            self.last_reason = reason

    def disarm(self) -> None:
        with self._lock:
            self._answered = self._token
            self._armed_at = 0.0

    def armed(self) -> bool:
        if not self.enabled():
            return False
        try:
            tok = self.pending()
        except Exception:
            tok = None
        now = time.monotonic()
        with self._lock:
            explicit = (isinstance(self._token, tuple) and self._token[:1] == ("explicit",)
                        and now - self._armed_at < self.ttl)
            if tok is not None and tok != self._token and not explicit:
                self._token, self._armed_at, self.last_reason = tok, now, ""
            elif tok is None and not explicit:
                self._token = None            # answered by voice, or no longer asked: Return is the user's again
            return (self._token is not None and self._token != self._answered
                    and now - self._armed_at < self.ttl)

    def answer(self, yes: bool) -> bool:
        """A key press: True when it was taken as the answer."""
        if not self.armed():
            return False
        if yes and not self.return_free():
            return False
        with self._lock:
            self._answered = self._token
        if self.on_answer:
            self.on_answer(bool(yes))
        return True

    def attach(self, monitor: KeyMonitor) -> None:
        monitor.bind("confirm_yes", Shortcut(RETURN), lambda: self.answer(True), when=self.armed)
        monitor.bind("confirm_no", Shortcut(ESCAPE), lambda: self.answer(False), when=self.armed)


CONFIRM = ConfirmKeys()


class Hotkeys:
    """Nova's shortcuts from settings: talk (hold), open, stop, the meeting keys, plus the keyboard confirm."""

    def __init__(self, settings, on_talk_down, on_talk_up, on_open, on_stop, monitor: KeyMonitor | None = None,
                 confirm: ConfirmKeys = CONFIRM, on_talk_tap=None, on_talk_cancel=None, on_meeting=None):
        self.settings = settings
        self.on_meeting = on_meeting or (lambda slot: None)
        self.on_talk_down, self.on_talk_up, self.on_open, self.on_stop = on_talk_down, on_talk_up, on_open, on_stop
        self.on_talk_tap, self.on_talk_cancel = on_talk_tap, on_talk_cancel
        self.monitor = monitor or KeyMonitor()
        self.confirm = confirm
        self._applied = None
        self.note: str | None = None

    def _hk(self) -> dict:
        try:
            return (self.settings.get() or {}).get("hotkeys") or {}
        except Exception:
            return {}

    def apply(self) -> None:
        """(Re)bind from the current settings; cheap when nothing changed."""
        hk = self._hk()
        key = tuple(sorted((k, str(v)) for k, v in hk.items()))
        if key == self._applied:
            return
        self._applied = key
        on = bool(hk.get("enabled", True))
        talk = Shortcut.parse(str(hk.get("talk") or "")) or DEFAULT_TALK
        open_ = Shortcut.parse(str(hk.get("open") or ""))
        stop = Shortcut.parse(str(hk.get("stop") or ""))
        if open_ is not None and not allowed(open_, [talk, stop]):
            open_ = None
        if stop is not None and not allowed(stop, [talk, open_]):
            stop = None
        if on and talk.is_solo:              # Right Option: tap to switch listening, hold to talk
            self.monitor.bind_solo("talk", talk, self.on_talk_tap or (lambda: None), self.on_talk_down,
                                   self.on_talk_up, self.on_talk_cancel, tap_s=tap_seconds(hk))
        else:
            self.monitor.bind("talk", talk if on else None, self.on_talk_down, self.on_talk_up)
        self.monitor.bind("open", open_ if on else None, self.on_open)
        self.monitor.bind("stop", stop if on else None, self.on_stop)
        taken = [talk, open_, stop]
        for slot in MEETING_SLOTS:
            sc = Shortcut.parse(str(hk.get(slot) or ""))
            sc = sc if sc is not None and allowed(sc, taken) else None
            taken.append(sc)
            self.monitor.bind(slot, sc if on else None, lambda slot=slot: self.on_meeting(slot))
        self.confirm.enabled = lambda: bool(self._hk().get("keyboard_confirm", True))
        self.confirm.attach(self.monitor)
        try:
            self.note = held_note(talk) if on and system_holds(talk) else None
        except Exception:
            self.note = None

    def start(self):
        try:
            self.note = migrate_talk_key_once(self.settings) or migrate_talk_once(self.settings) or None
        except Exception:
            pass
        moved = self.note
        self.apply()
        self.note = moved or self.note
        self.monitor.start()
        threading.Thread(target=self._watch, name="hotkeys-settings", daemon=True).start()
        return self

    def _watch(self):
        n = 0
        while not self.monitor._stop.is_set():
            time.sleep(0.5)
            n += 1
            try:
                self.confirm.armed()      # notice each new approval request now, so its time limit starts now
                if n % 4 == 0:
                    self.apply()
            except Exception:
                pass

    def describe(self) -> str:
        hk = self._hk()
        talk = Shortcut.parse(str(hk.get("talk") or "")) or DEFAULT_TALK
        open_ = Shortcut.parse(str(hk.get("open") or ""))
        stop = Shortcut.parse(str(hk.get("stop") or ""))
        if not hk.get("enabled", True):
            return "Keyboard shortcuts are off."
        parts = ([f"tap {talk.display} to switch between listening to everything and only when called, "
                  f"hold it to talk"] if talk.is_solo else [f"hold {talk.display} to talk"])
        if open_:
            parts.append(f"{open_.display} opens the command box")
        if stop:
            parts.append(f"{stop.display} stops me")
        parts.append("Esc twice stops everything")
        if hk.get("keyboard_confirm", True):
            parts.append("Return or Esc answers when I ask for a yes")
        return "Shortcuts: " + "; ".join(parts) + "."
