"""Settings for the "while you were away" catch-up (merged into settings.DEFAULTS).

catch_up.enabled    after the Mac slept or Nova was not running, what came due meanwhile (reminders, timers,
                    what they scheduled, meetings that started, the morning brief) is said once, grouped, instead of each one
                    firing on its own; off: each fires late on its own, as before
catch_up.grace_min  how late something may be and still simply fire as normal (minutes); a gap shorter than this
                    is not a gap
"""
from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    "catch_up": {"enabled": True, "grace_min": 2},
}


def owns(key: str) -> bool:
    return key.split(".", 1)[0] == "catch_up"


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key == "catch_up.enabled":
        if isinstance(value, bool):
            return value, None
        s = str(value).strip().lower()
        if s in ("true", "yes", "on", "1", "enable", "enabled"):
            return True, None
        if s in ("false", "no", "off", "0", "disable", "disabled"):
            return False, None
        return None, f"{key} must be on or off."
    if key == "catch_up.grace_min":
        try:
            n = float(str(value).split()[0])
        except (TypeError, ValueError, IndexError):
            return None, f"{key} must be a number of minutes."
        return (n, None) if 1 <= n <= 30 else (None, f"{key} must be between 1 and 30 minutes.")
    return None, f"{key} cannot be changed this way."


def config(settings) -> dict:
    """{"enabled": bool, "grace_s": float} from a Settings object or a plain dict; safe defaults on any error."""
    try:
        s = settings.get() if hasattr(settings, "get") and not isinstance(settings, dict) else (settings or {})
        c = s.get("catch_up") or {}
    except Exception:
        c = {}
    try:
        grace = max(1.0, min(30.0, float(c.get("grace_min", DEFAULTS["catch_up"]["grace_min"]))))
    except (TypeError, ValueError):
        grace = float(DEFAULTS["catch_up"]["grace_min"])
    return {"enabled": bool(c.get("enabled", True)), "grace_s": grace * 60}
