"""What a shortcut is: key codes and names, modifiers, the solo keys, and parsing a combination into a Shortcut."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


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
