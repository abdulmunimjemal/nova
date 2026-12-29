"""Settings for the model's drawings and the on-screen companion (merged into settings.DEFAULTS by novakit/settings).

mascot.*     how Nova looks: the mascot or an avatar (novakit/settings/avatar.py), and the mascot's face and look
             (the colour, the antenna tip, the cheeks)
drawing.*    the model draws on screen (novakit/hands/draw.py, novakit/ui/overlay/companion.py)
companion.*  the companion cursor: idle follow, flight speed, confirmation pill, transcript and reply bubble

Freefall's defaults, except two that Nova sets differently (see the port report):
- companion.follow_cursor is off: Nova already shows its mascot, and a buddy trailing the pointer on the
  user's live screen is a change they should turn on themselves ("Nova, let the companion follow my cursor").
- companion.confirm_seconds is 10, Freefall's upper limit: Nova asks for approval out loud, and the pill
  is a second way to answer, so it waits as long as the spoken question does.
"""
from __future__ import annotations

import re
from typing import Any
from novakit.settings import avatar, schema, values
from novakit.settings.schema import S, section

SPEEDS = ("slow", "normal", "fast")
# The mascot's colours by name: each is the main colour of the body, and every other part of the mascot follows it
# (macapp/Sources/NovaApp/Panel/MascotLook.swift). violet is the look it was drawn in.
COLOURS = {"violet": "#9d8cfb", "blue": "#6aaefc", "teal": "#48d3c7", "green": "#72d288", "pink": "#f786d8",
           "orange": "#ffa45e"}
TIPS = ("star", "heart", "dot", "none")
STYLES = ("mascot", "avatar")


def mascot_colour(key: str, value: Any, current: dict | None = None) -> tuple[str | None, str | None]:
    """One of the colour names, or any colour written as #rrggbb."""
    name, err = values.choice(*COLOURS)(key, value)
    if not err:
        return name, None
    s = str(value).strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s, None
    return None, f"{key} takes {', '.join(COLOURS)} or a colour like #33aa88."


def mascot_look(settings: dict) -> dict:
    """The mascot app's {"look": ...} from Nova's settings, with every colour name turned into its colour."""
    m = settings.get("mascot") or {}
    colour = m.get("colour") or "violet"
    out = {"colour": COLOURS.get(colour, colour), "tip": m.get("tip") or "star", "cheeks": bool(m.get("cheeks", True)),
           "style": m.get("style") or "mascot"}
    if out["style"] == "avatar":
        out["avatar"] = avatar.look(m)
    return out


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
    S("mascot.style", "mascot", values.choice(*STYLES), "What is on the screen: the mascot, or an avatar of a person."),
    S("mascot.feelings", True, values.on_off, "The mascot's face shows a feeling that fits what Nova says (the model on this Mac picks it)."),
    S("mascot.colour", "violet", mascot_colour, f"The mascot's colour: {', '.join(COLOURS)}, or any colour as #rrggbb."),
    S("mascot.tip", "star", values.choice(*TIPS), "What is on the tip of the mascot's antenna: star, heart, dot or none."),
    S("mascot.cheeks", True, values.on_off, "The mascot has pink cheeks."),
    *avatar.SETTINGS,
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
