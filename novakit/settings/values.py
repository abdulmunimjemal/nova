"""Reading the values people and the model give for a setting.

Every reader returns (clean value, None) or (None, what is wrong). The tool sends every value as text, so the
readers turn text into the setting's type: on/off, a number in a range, one of a few choices, a list. Only the
form of a value is read (digits, separators, a "k" for thousands); no words are matched, so the model passes the
setting's own values and gets the valid ones back in the error when it does not.
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable

Reader = Callable[..., tuple[Any, "str | None"]]      # (key, value, current settings) -> (clean, error)


def read(settings) -> dict:
    """The settings as a plain dict, from a Settings object or a dict; {} when they cannot be read."""
    try:
        s = settings.get() if hasattr(settings, "get") and not isinstance(settings, dict) else settings
    except Exception:
        return {}
    return s if isinstance(s, dict) else {}


def on_off(key: str, value: Any, current: dict | None = None) -> tuple[bool | None, str | None]:
    if isinstance(value, bool):
        return value, None
    s = str(value).strip().lower()
    if s in ("true", "yes", "on", "1", "enable", "enabled"):
        return True, None
    if s in ("false", "no", "off", "0", "disable", "disabled"):
        return False, None
    return None, f"{key} must be on or off."


# A number, "k" for thousands, then at most a unit in letters or % ("45 minutes", "500ms", "1.2x", "60k", "60,000").
_NUMBER = re.compile(r"\s*([-+]?(?:\d[\d,]*(?:\.\d*)?|\.\d+))\s*(k(?![a-z]))?\s*[a-z%]*\s*", re.IGNORECASE)


def parse_number(value: Any) -> float | None:
    """The number in a value written as a number with at most a unit after it, else None."""
    if isinstance(value, bool):
        return None
    m = _NUMBER.fullmatch(str(value))
    if not m:
        return None
    try:
        n = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
    except ValueError:
        return None
    return n if math.isfinite(n) else None          # 400 digits read as infinity: not a number a setting takes


def whole_or_float(n: float) -> int | float:
    """10.0 -> 10, 2.5 -> 2.5: a value read back as it was meant."""
    return int(n) if n == int(n) else n


def number(lo: float, hi: float, kind: Callable = float) -> Reader:
    """A number from lo to hi. kind int rounds to a whole number."""
    def check(key: str, value: Any, current: dict | None = None):
        n = parse_number(value)
        if n is None:
            return None, f"{key} must be a number."
        n = int(round(n)) if kind is int else kind(n)
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    return check


def zero_or(lo: float, hi: float) -> Reader:
    """0 (off, or: from the reply) or a whole number from lo to hi."""
    def check(key: str, value: Any, current: dict | None = None):
        n = parse_number(value)
        if n is None:
            return None, f"{key} must be a number."
        n = int(round(n))
        return (n, None) if n == 0 or lo <= n <= hi else (None, f"{key} must be 0 or between {lo} and {hi}.")
    return check


def optional(reader: Reader) -> Reader:
    """Nothing ("", none, null) or what `reader` takes; nothing is None."""
    def check(key: str, value: Any, current: dict | None = None):
        if value is None or str(value).strip().lower() in ("", "none", "null"):
            return None, None
        return reader(key, value, current)
    return check


def fraction(lo: float, hi: float) -> Reader:
    """A share from lo to hi (at most 1); a number above 1 is read as a percent ("85" or "85%" is 0.85)."""
    def check(key: str, value: Any, current: dict | None = None):
        n = parse_number(value)
        if n is None:
            return None, f"{key} must be a number between {lo} and {hi}."
        n = round(n / 100 if n > 1 else n, 3)
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    return check


def _norm(value: Any) -> str:
    return re.sub(r"[\s_-]+", "_", str(value if value is not None else "").strip().lower())


def choice(*options: str) -> Reader:
    """One of the options. Case, spaces, hyphens and underscores do not matter ("dry run" is "dry_run")."""
    def check(key: str, value: Any, current: dict | None = None):
        got = _norm(value)
        for option in options:
            if _norm(option) == got:
                return option, None
        return None, f"{key} must be one of: {', '.join(o or 'empty' for o in options)}."
    return check


def items(value: Any, sep: str = r"\s*[,;]\s*") -> list[str]:
    """A list, or text split at `sep`: each item with its spaces tidied, empty ones and repeats left out (the
    first spelling of a repeat is kept)."""
    raw = value if isinstance(value, list) else re.split(sep, str(value if value is not None else ""))
    out: list[str] = []
    for v in raw:
        s = " ".join(str(v if v is not None else "").split())
        if s and s.lower() not in (o.lower() for o in out):
            out.append(s)
    return out


def path(hint: str, what: str = "folder", empty: bool = True) -> Reader:
    """A full path (/... or ~/...) on one line, to a folder or a file; empty only when `empty`."""
    def check(key: str, value: Any, current: dict | None = None):
        s = str(value if value is not None else "").strip()
        if (not s and not empty) or (s and (not s.startswith(("/", "~")) or len(s) > 500
                                            or any(ord(c) < 32 for c in s))):
            return None, f"{key} must be a {what} like {hint}" + (", or empty." if empty else ".")
        return s, None
    return check


def matching(pattern: str, hint: str, empty: bool = True) -> Reader:
    """Text that matches `pattern` (empty allowed when `empty`)."""
    rx = re.compile(pattern)
    def check(key: str, value: Any, current: dict | None = None):
        s = str(value if value is not None else "").strip()
        if (not s and empty) or (s and rx.fullmatch(s)):
            return s, None
        return None, f"{key} must be {hint}."
    return check


def line(limit: int, what: str = "one line of text", empty: bool = False) -> Reader:
    """One line of text up to `limit` characters, spaces tidied; empty only when `empty`."""
    def check(key: str, value: Any, current: dict | None = None):
        raw = str(value if value is not None else "")
        s = " ".join(raw.split())
        if len(s) > limit or any(ord(c) < 32 and not c.isspace() for c in raw):
            return None, f"{key} must be {what} (up to {limit} characters)."
        return (s, None) if s or empty else (None, f"{key} cannot be empty.")
    return check


# ---- the time of day and the days of the week ---------------------------------------------------------------------
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_CLOCK_IN_TEXT = re.compile(r"(?<![\d.:])\d{1,2}(?:[:.]\d{2})?(?![\d.:])\s*(?:am|pm)?", re.IGNORECASE)


def normalize_time(value: Any) -> str | None:
    """'9' -> '09:00', '9:5' -> None, '21:30' -> '21:30', '9pm' -> '21:00', '8.30am' -> '08:30'."""
    s = str(value).strip().lower().replace(".", ":").replace(" ", "")
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?(am|pm)?$", s)
    if not m:
        return None
    h, mins, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm:
        if not 1 <= h <= 12:
            return None
        h = (h % 12) + (12 if ampm == "pm" else 0)
    t = f"{h:02d}:{mins:02d}"
    return t if CLOCK.match(t) else None


def clock(key: str, value: Any, current: dict | None = None) -> tuple[str | None, str | None]:
    t = normalize_time(value)
    return (t, None) if t else (None, f"{key} must be a time like 08:30.")


def clock_span(key: str, value: Any, current: dict | None = None) -> tuple[list[str] | None, str | None]:
    """A start and an end time, as a list or as text like "22:00 to 07:00"."""
    found = value if isinstance(value, list) else _CLOCK_IN_TEXT.findall(str(value))
    times = [normalize_time(v) for v in found]
    if len(times) != 2 or not all(times):
        return None, f"{key} needs a start and an end, like 22:00 to 07:00."
    return times, None


def weekdays(key: str, value: Any, current: dict | None = None) -> tuple[list[str] | None, str | None]:
    days: list[str] = []
    for v in items(value, r"[,\s]+"):
        d = v[:3].title()
        if d not in DAYS:
            return None, f"Unknown day '{v}'. Use Mon, Tue, Wed, Thu, Fri, Sat or Sun."
        if d not in days:
            days.append(d)
    return (days, None) if days else (None, f"{key} needs at least one day.")
