"""Who Nova works for: the name it calls the user by, and the opt-ins a new user starts without.

user.name       what Nova calls the user. Asked in setup ("What should I call you?") and changed by voice ("call me
                Sam", "my name is Sam"). Empty: prompts say "the user". Every prompt, memory title, log line and
                regex reads the name here, through name(), so nothing else hard-codes it.

The brief and the checks keep their own switches (brief.enabled, checks.enabled, on by default). With no account
connected and nothing to say they are skipped silently (novakit/assistant/proactive.py), so a new user hears no daily "Google is not
connected" line.

Text with the user in it is written once, with {user} (or {User} at the start of a sentence) where the name goes,
and filled in with fill() when it is used, so a new name reaches the next prompt without a restart.
"""
from __future__ import annotations

import re
from typing import Any

FALLBACK = "the user"
DEFAULTS: dict[str, Any] = {
    "user": {"name": ""},
}
MAX_NAME = 40
_NAME_RE = re.compile(r"^[^\W\d_](?:[\w .'\-]*[^\W_])?$")

_settings = None          # the running Nova's Settings (attach); None: name() says FALLBACK


# ------------------------------------------------------------------------------------------------ the name
def attach(settings) -> None:
    """Nova's Settings, read on every name() so a change by voice or in the window applies at once."""
    global _settings
    _settings = settings


def _read(settings) -> dict:
    s = settings if settings is not None else _settings
    if s is None:
        return {}
    try:
        return s.get() if hasattr(s, "get") and not isinstance(s, dict) else dict(s)
    except Exception:
        return {}


def saved_name(settings=None) -> str:
    """The name exactly as set, or "" when none is."""
    return str((_read(settings).get("user") or {}).get("name") or "").strip()


def name(settings=None) -> str:
    """What Nova calls the user: the user.name setting, else "the user"."""
    return saved_name(settings) or FALLBACK


def fill(text: str, who: str | None = None) -> str:
    """Puts the name into text written with {user} and {User} (the sentence-start form). Plain replace, so other
    braces in the text (JSON examples) are left alone."""
    who = who if who is not None else name()
    cap = who[:1].upper() + who[1:] if who == FALLBACK else who
    return str(text).replace("{User}", cap).replace("{user}", who)


def clean_name(value: Any) -> tuple[str | None, str | None]:
    """(name, error). Spaces collapsed, a name said in lower case gets capitals ("sam lee" -> "Sam Lee").
    Empty is allowed: Nova then says "the user"."""
    raw = str(value if value is not None else "")
    if any(ch in raw for ch in "\n\r\t\x0b\x0c") or any(ord(ch) < 32 for ch in raw):
        return None, "user.name must be a name on one line, like Sam or Mary Jane."
    s = " ".join(raw.split()).strip(" .,!?\"")
    if not s:
        return "", None
    if len(s) > MAX_NAME:
        return None, f"user.name is too long (keep it under {MAX_NAME} characters)."
    if not _NAME_RE.match(s) or len(s.split(" ")) > 4:
        return None, "user.name must be a name, like Sam or Mary Jane."
    if s == s.lower():
        s = " ".join(w[:1].upper() + w[1:] for w in s.split(" "))
    return s, None


# ------------------------------------------------------------------------------------------------ settings
def owns(key: str) -> bool:
    return key.split(".", 1)[0] in DEFAULTS


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key == "user.name":
        return clean_name(value)
    return None, f"{key} cannot be changed this way."
