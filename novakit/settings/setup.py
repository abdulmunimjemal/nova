"""Settings for the first-run setup (merged into settings.DEFAULTS).

setup.show_on_first_run  open setup on a new Mac (default on; NOVA_FORCE_SETUP=1 always opens it)
setup.key_probe          after the free key check, one 1-token request finds "no credit" or "no billing" at OpenAI,
                         Anthropic and Gemini, whose free checks cannot see it (about a thousandth of a cent; on by
                         default: on 16 Dec this Mac's Gemini key passed the free check but has no billing)
setup.speak_problems     Nova says a key problem out loud once, as well as turning red (default on)
setup.sounds             gentle sounds in setup (default on; the speaker button mutes them)
downloads.connections    connections at once per model file (default 8, 1 to 16; novakit/voice/listen/downloads.py).
                         One connection to Hugging Face gives about 4 MB/s; 1 means one plain stream.
"""
from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    "setup": {"show_on_first_run": True, "key_probe": True, "speak_problems": True, "sounds": True},
    "downloads": {"connections": 8},
}
CONNECTIONS = (1, 16)


def owns(key: str) -> bool:
    return key.split(".", 1)[0] in ("setup", "downloads")


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key == "downloads.connections":
        lo, hi = CONNECTIONS
        try:
            n = int(float(str(value).split()[0]))
        except (TypeError, ValueError, IndexError):
            return None, f"{key} must be a whole number from {lo} to {hi}."
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    if key.split(".", 1)[0] != "setup":
        return None, f"{key} cannot be changed this way."
    leaf = key.split(".", 1)[1] if "." in key else ""
    if leaf not in DEFAULTS["setup"]:
        return None, f"{key} cannot be changed this way."
    if isinstance(value, bool):
        return value, None
    s = str(value).strip().lower()
    if s in ("true", "yes", "on", "1", "enable", "enabled"):
        return True, None
    if s in ("false", "no", "off", "0", "disable", "disabled"):
        return False, None
    return None, f"{key} must be on or off."
