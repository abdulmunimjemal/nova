"""Settings for the model's drawings and the on-screen companion (merged into settings.DEFAULTS by novakit/settings).

drawing.*    the model draws on screen (novakit/hands/draw.py, novakit/ui/overlay/companion.py)
companion.*  the companion cursor: idle follow, flight speed, confirmation pill, transcript and reply bubble

Freefall's defaults, except two that Nova sets differently (see the port report):
- companion.follow_cursor is off: Nova already shows its mascot, and a buddy trailing the pointer on the
  user's live screen is a change they should turn on themselves ("Nova, let the companion follow my cursor").
- companion.confirm_seconds is 10, Freefall's upper limit: Nova asks for approval out loud, and the pill
  is a second way to answer, so it waits as long as the spoken question does.
"""
from __future__ import annotations

from typing import Any
from novakit.settings.values import on_off

DEFAULTS: dict[str, Any] = {
    # enabled: the model may draw (off = the draw tool refuses and the companion clears). visible_to_model:
    # drawings show in Nova's own screenshots so the model sees what it drew (Freefall drawingsVisible).
    "drawing": {"enabled": True, "visible_to_model": True},
    # speed: slow, normal or fast flights and ink (Freefall cursorSpeed). confirm_pill: the countdown pill with
    # Cancel and Now while Nova waits for a yes; confirm_seconds: 1 to 10 s on it. bubbles: the transcript and
    # reply bubble beside the companion.
    "companion": {"follow_cursor": False, "speed": "normal", "confirm_pill": True, "confirm_seconds": 10,
                  "bubbles": True},
}

_GROUPS = tuple(DEFAULTS)
SPEEDS = ("slow", "normal", "fast")


def owns(key: str) -> bool:
    return key.split(".", 1)[0] in _GROUPS


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key in ("drawing.enabled", "drawing.visible_to_model", "companion.follow_cursor", "companion.bubbles",
               "companion.confirm_pill"):
        return on_off(key, value)
    if key == "companion.speed":
        s = str(value or "").strip().lower()
        s = {"slower": "slow", "quick": "fast", "faster": "fast", "default": "normal", "medium": "normal"}.get(s, s)
        return (s, None) if s in SPEEDS else (None, "companion.speed must be slow, normal or fast.")
    if key == "companion.confirm_seconds":
        try:
            n = int(round(float(str(value).strip().rstrip("s").strip())))
        except (TypeError, ValueError):
            return None, "companion.confirm_seconds must be a number of seconds."
        return (n, None) if 1 <= n <= 10 else (None, "companion.confirm_seconds must be between 1 and 10.")
    return None, f"{key} cannot be changed this way."


def companion_message(settings: dict) -> dict:
    """The companion's {"cmd": "settings"} message from Nova's settings."""
    d, c = settings.get("drawing") or {}, settings.get("companion") or {}
    return {"cmd": "settings", "drawing": bool(d.get("enabled", True)),
            "visible": bool(d.get("visible_to_model", True)), "follow": bool(c.get("follow_cursor", False)),
            "speed": c.get("speed", "normal") if c.get("speed") in SPEEDS else "normal",
            "confirm_seconds": float(c.get("confirm_seconds", 10)), "bubbles": bool(c.get("bubbles", True))}
