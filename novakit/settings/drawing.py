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
from novakit.settings import schema, values
from novakit.settings.schema import S, section

SPEEDS = ("slow", "normal", "fast")
SETTINGS = section(
    "Screen and hands",
    # enabled: the model may draw (off = the draw tool refuses and the companion clears). visible_to_model:
    # drawings show in Nova's own screenshots so the model sees what it drew (Freefall drawingsVisible).
    S("drawing.enabled", True, values.on_off, "The model may draw on screen."),
    S("drawing.visible_to_model", True, values.on_off, "Drawings show in Nova's own screenshots, so the model sees what it drew."),
    # speed: slow, normal or fast flights and ink (Freefall cursorSpeed). confirm_pill: the countdown pill with
    # Cancel and Now while Nova waits for a yes; confirm_seconds: 1 to 10 s on it.
    S("companion.follow_cursor", False, values.on_off, "The companion trails the pointer when idle."),
    S("companion.speed", "normal", values.choice(*SPEEDS), "Speed of the companion's flights and ink: slow, normal or fast."),
    S("companion.confirm_pill", True, values.on_off, "A countdown pill with Cancel and Now while Nova waits for a yes."),
    S("companion.confirm_seconds", 10, values.number(1, 10, int), "Seconds the pill waits."),
    S("companion.bubbles", True, values.on_off, "The transcript and reply bubble beside the companion."),
    S("mascot.feelings", True, values.on_off, "The mascot's face shows a feeling that fits what Nova says (the model on this Mac picks it)."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)


def companion_message(settings: dict) -> dict:
    """The companion's {"cmd": "settings"} message from Nova's settings."""
    d, c = settings.get("drawing") or {}, settings.get("companion") or {}
    return {"cmd": "settings", "drawing": bool(d.get("enabled", True)),
            "visible": bool(d.get("visible_to_model", True)), "follow": bool(c.get("follow_cursor", False)),
            "speed": c.get("speed", "normal") if c.get("speed") in SPEEDS else "normal",
            "confirm_seconds": float(c.get("confirm_seconds", 10)), "bubbles": bool(c.get("bubbles", True))}
