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

import colorsys
import re
from typing import Any
from novakit.settings import avatar, schema, values
from novakit.settings.schema import S, section

SPEEDS = ("slow", "normal", "fast")
# The mascot's colours by name: each is the main colour of the body, and every other part of the mascot follows it
# (shades below). violet is the look it was drawn in.
COLOURS = {"violet": "#9d8cfb", "blue": "#6aaefc", "teal": "#48d3c7", "green": "#72d288", "pink": "#f786d8",
           "orange": "#ffa45e"}
TIPS = ("star", "heart", "dot", "none")
STYLES = ("mascot", "avatar")
# Every violet the mascot is drawn in: the floating one (macapp Panel/MascotPage.swift), the window's small one
# (Look/Mascot.swift) and the setup page's. Cheeks, tongue, the antenna's tip and its light keep their own colours.
VIOLETS = ("#1b1540", "#2a1f66", "#2b2163", "#3a2c86", "#4a3ab4", "#5a46d6", "#6250de", "#6a57e6", "#7d6af0",
           "#8a77f2", "#8b74f0", "#8f7df5", "#9d8cfb", "#9f86ff", "#c9bbff", "#d4c8ff", "#d9d0ff", "#f3efff",
           "#fbf8ff", "#ffffff")


def mascot_colour(key: str, value: Any, current: dict | None = None) -> tuple[str | None, str | None]:
    """One of the colour names, or any colour written as #rrggbb."""
    name, err = values.choice(*COLOURS)(key, value)
    if not err:
        return name, None
    s = str(value).strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s, None
    return None, f"{key} takes {', '.join(COLOURS)} or a colour like #33aa88."


def _hls(colour: str) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)))


def shades(colour: str) -> dict[str, str]:
    """{violet: what it becomes} in a colour (a name or #rrggbb); nothing changes in violet itself. The hue turns from
    violet's to the chosen one's, saturation follows, and lightness moves so violet lands on the chosen colour while
    black stays black and white stays white. The app and the setup page only look these up."""
    colour = COLOURS.get(colour, colour)
    if colour == COLOURS["violet"]:
        return {}
    (from_h, from_l, from_s), (to_h, to_l, to_s) = _hls(COLOURS["violet"]), _hls(colour)
    aim = min(max(to_l, 0.55), 0.8)                      # the dark face stays readable on any body
    out = {}
    for violet in VIOLETS:
        h, lum, s = _hls(violet)
        lum = lum * aim / from_l if lum <= from_l else aim + (lum - from_l) * (1 - aim) / (1 - from_l)
        rgb = colorsys.hls_to_rgb((h + to_h - from_h) % 1, lum, min(1.0, s * to_s / from_s))
        out[violet] = "#" + "".join(f"{round(v * 255):02x}" for v in rgb)
    return out


def mascot_look(settings: dict) -> dict:
    """The mascot app's {"look": ...} from Nova's settings, with every colour name turned into its colour."""
    m = settings.get("mascot") or {}
    colour = m.get("colour") or "violet"
    out = {"colour": COLOURS.get(colour, colour), "tip": m.get("tip") or "star", "cheeks": bool(m.get("cheeks", True)),
           "style": m.get("style") or "mascot"}
    if themed := shades(out["colour"]):
        out["shades"] = themed
    if out["style"] == "avatar":
        out["avatar"] = avatar.look(m, (settings.get("voice") or {}).get("name"))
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
