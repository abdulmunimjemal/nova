"""Reading values people and models give for a setting."""
from __future__ import annotations


def on_off(key, value):
    """(True | False, None), or (None, what is wrong)."""
    if isinstance(value, bool):
        return value, None
    s = str(value).strip().lower()
    if s in ("true", "yes", "on", "1", "enable", "enabled"):
        return True, None
    if s in ("false", "no", "off", "0", "disable", "disabled"):
        return False, None
    return None, f"{key} must be on or off."
