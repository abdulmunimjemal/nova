"""Key names -> macOS virtual key codes (ANSI positions) and modifier flags.

Ported from Freefall's act/keys.py (MIT, github.com/walidboulanouar/freefall): the same
codes, the same aliases (symbols like ⌘ ⌥ ⌃ ⇧ ↩, right-side modifiers, capslock, help,
volume keys) and the same "cmd++" rule. Nova keeps a few names of its own on top
(kp_enter, page_up, arrow names) so older steps still parse.

Pure data, no pyobjc import, so the parser and tests can use it anywhere. Character keys
are ANSI positions here; kblayout.py turns them into the codes of the active layout.
"""
from __future__ import annotations

KEY_CODES: dict[str, int] = {
    # letters
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38,
    "k": 40, "n": 45, "m": 46,
    # digits
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29,
    # punctuation
    "=": 24, "+": 24, "-": 27, "]": 30, "[": 33, "'": 39, ";": 41, "\\": 42, ",": 43, "/": 44, ".": 47,
    "`": 50,
    # named keys
    "return": 36, "tab": 48, "space": 49, "delete": 51, "escape": 53, "forwarddelete": 117, "home": 115,
    "end": 119, "pageup": 116, "pagedown": 121, "left": 123, "right": 124, "down": 125, "up": 126,
    "help": 114, "capslock": 57,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
    "f10": 109, "f11": 103, "f12": 111,
    "volumeup": 72, "volumedown": 73, "mute": 74,
    # Nova: the keypad Enter key
    "kp_enter": 76,
    # modifiers
    "cmd": 55, "shift": 56, "option": 58, "control": 59, "fn": 63,
    "rightcmd": 54, "rightshift": 60, "rightoption": 61, "rightcontrol": 62,
}

ALIASES: dict[str, str] = {
    "command": "cmd", "meta": "cmd", "super": "cmd", "win": "cmd", "⌘": "cmd",
    "rightwin": "rightcmd", "rightalt": "rightoption", "rightctrl": "rightcontrol",
    "alt": "option", "opt": "option", "⌥": "option",
    "ctrl": "control", "ctl": "control", "⌃": "control",
    "⇧": "shift",
    "enter": "return", "ret": "return", "↩": "return",
    "esc": "escape",
    "backspace": "delete", "bksp": "delete",
    "del": "forwarddelete",
    "pgup": "pageup", "pgdn": "pagedown", "page_up": "pageup", "page_down": "pagedown",
    "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
    "spacebar": "space",
    "minus": "-", "equal": "=", "equals": "=", "comma": ",", "period": ".", "slash": "/",
    "backslash": "\\", "semicolon": ";", "quote": "'", "backtick": "`", "grave": "`", "plus": "+",
    # Nova's older names, kept so existing steps and recipes still parse.
    "back_space": "delete", "prior": "pageup", "next": "pagedown", "apostrophe": "'",
    "bracketleft": "[", "bracketright": "]", "forward_delete": "forwarddelete",
    "caps_lock": "capslock", "volume_up": "volumeup", "volume_down": "volumedown",
    "leftarrow": "left", "rightarrow": "right", "uparrow": "up", "downarrow": "down",
    "left_arrow": "left", "right_arrow": "right", "up_arrow": "up", "down_arrow": "down",
    "⌫": "delete", "⌦": "forwarddelete", "⎋": "escape", "⇥": "tab", "⇪": "capslock",
    "←": "left", "→": "right", "↑": "up", "↓": "down",
    "right_cmd": "rightcmd", "right_shift": "rightshift", "right_option": "rightoption",
    "right_alt": "rightoption", "right_ctrl": "rightcontrol", "right_control": "rightcontrol",
    "left_cmd": "cmd", "left_shift": "shift", "left_option": "option", "left_alt": "option",
    "left_ctrl": "control", "left_control": "control",
}

# CGEventFlags bits (kCGEventFlagMask*).
MODIFIER_FLAGS: dict[str, int] = {
    "shift": 0x00020000, "control": 0x00040000, "option": 0x00080000, "cmd": 0x00100000, "fn": 0x00800000,
    "rightshift": 0x00020000, "rightcontrol": 0x00040000, "rightoption": 0x00080000, "rightcmd": 0x00100000,
}
MODIFIERS = frozenset(MODIFIER_FLAGS)
SHIFT, CONTROL, OPTION, CMD = 0x00020000, 0x00040000, 0x00080000, 0x00100000


def normalize_key(name: str) -> str | None:
    """The canonical key name, or None if unknown. Case is ignored except that a
    single character keeps its identity (".", "+", "a")."""
    k = str(name or "").strip()
    if not k:
        return None
    if len(k) == 1:
        low = k.lower()
        if low in KEY_CODES:
            return low
        a = ALIASES.get(k)
        return a if a in KEY_CODES else None
    k = k.lower().replace(" ", "").replace("-", "_") if len(k) > 1 else k
    k = ALIASES.get(k, k)
    if k not in KEY_CODES:
        k2 = k.replace("_", "")
        k = ALIASES.get(k2, k2)
    return k if k in KEY_CODES else None


def parse_combo(combo: str) -> list[str] | None:
    """"cmd+shift+t" -> ["cmd", "shift", "t"]; "cmd++" -> ["cmd", "+"]; None if any key is unknown.
    Symbols written together ("⌘⇧T", "⌘S") are split too."""
    text = str(combo or "").strip()
    if text == "+" or not text:
        return None
    text = text.replace(" ", "")
    if "+" not in text and len(text) > 1 and text[0] in "⌘⌥⌃⇧":
        parts = []
        while text and text[0] in "⌘⌥⌃⇧":
            parts.append(text[0])
            text = text[1:]
        parts.append(text)
    else:
        parts = text.split("+")
        # "cmd++" means cmd and "+": an empty trailing part is the plus key.
        if parts and parts[-1] == "" and text.endswith("++"):
            parts = parts[:-2] + ["+"]
    keys: list[str] = []
    for p in parts:
        if not p:
            return None
        n = normalize_key(p)
        if n is None:
            return None
        keys.append(n)
    return keys or None


def flags_for(keys) -> int:
    f = 0
    for k in keys:
        f |= MODIFIER_FLAGS.get(k, 0)
    return f


def split_combo(combo: str) -> tuple[list[str], list[str]] | None:
    """(modifiers, main keys) of a combo, in the order written; None if unknown."""
    keys = parse_combo(combo)
    if keys is None:
        return None
    return [k for k in keys if k in MODIFIERS], [k for k in keys if k not in MODIFIERS]


def is_combo(text: str) -> bool:
    return parse_combo(text) is not None
