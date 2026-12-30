"""The avatar the user may wear instead of the mascot: its settings, its concrete colours and "surprise me".

The art and every choice there is come from novakit/ui/avatar/parts.json, which the web page and the app read too.
Colour names become colours here and only here, so neither of them does any colour arithmetic.

mascot.avatar.<slot>        one part or colour of the avatar (skin, hair, glasses ...)
mascot.avatar_follows_voice  on until a part is picked: the avatar is the default look that goes with the voice
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from novakit.settings import speech, values
from novakit.settings.schema import S

PARTS_FILE = Path(__file__).resolve().parents[1] / "ui" / "avatar" / "parts.json"
PARTS: dict = json.loads(PARTS_FILE.read_text(encoding="utf-8"))
SLOTS: dict[str, dict] = {slot["id"]: slot for slot in PARTS["slots"]}
PREFIX = "mascot.avatar."
FOLLOWS = "mascot.avatar_follows_voice"


def options(slot: str) -> dict[str, dict]:
    """What can be picked for one slot, by id: parts, or the colours of its palette."""
    s = SLOTS[slot]
    return PARTS["palettes"][s["palette"]] if "palette" in s else s["options"]


SETTINGS = (S(FOLLOWS, True, values.on_off, "The avatar matches the voice, until a part of it is picked."),
            *(S(PREFIX + name, slot["default"], values.choice(*options(name)),
                f"The avatar's {slot['name'].lower()}: {', '.join(options(name))}.")
              for name, slot in SLOTS.items()))


def default_look(voice: str | None = None) -> dict[str, str]:
    """Every slot of the look that goes with a voice (none: the default voice)."""
    return {**{name: slot["default"] for name, slot in SLOTS.items()}, **PARTS["looks"][speech.voice_range(voice)]}


def chosen(mascot: dict, voice: str | None = None) -> dict[str, str]:
    """Every slot as the avatar wears it: the voice's default look until a part is picked, then the picks; what is
    missing or unknown is the slot's default."""
    if mascot.get("avatar_follows_voice"):
        return default_look(voice)
    picked = mascot.get("avatar") or {}
    return {name: picked[name] if picked.get(name) in options(name) else slot["default"] for name, slot in SLOTS.items()}


def pin(settings: dict, patch: dict) -> dict:
    """A dotted settings patch as it is to be applied. The first pick of a part (or turning the following off) keeps
    the whole look they see at that moment, so a later change of voice changes nothing of it."""
    mascot = settings.get("mascot") or {}
    follow = values.on_off(FOLLOWS, patch[FOLLOWS])[0] if FOLLOWS in patch else None
    if not mascot.get("avatar_follows_voice") or follow or (follow is None and not any(k.startswith(PREFIX) for k in patch)):
        return patch
    shown = default_look(patch.get("voice.name", (settings.get("voice") or {}).get("name")))
    return {**{PREFIX + name: pick for name, pick in shown.items()}, FOLLOWS: False, **patch}


def upgrade(saved: dict) -> None:
    """A settings file from before the avatar followed the voice (dotted keys): parts they had picked stay."""
    if FOLLOWS not in saved and any(saved.get(PREFIX + n, s["default"]) != s["default"] for n, s in SLOTS.items()):
        saved[FOLLOWS] = False


def _mix(a: str, b: str, t: float) -> str:
    pairs = zip((int(a[i:i + 2], 16) for i in (1, 3, 5)), (int(b[i:i + 2], 16) for i in (1, 3, 5)))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in pairs)


def roles(slot: str, pick: str) -> dict[str, str]:
    """The colour roles one colour pick gives: the colour itself, its shades and what its palette says besides."""
    role, entry = SLOTS[slot]["role"], options(slot)[pick]
    shades = {name: _mix(entry["hex"], other, amount) for name, (other, amount) in PARTS["shades"].get(role, {}).items()}
    own = {k: v for k, v in entry.items() if k not in ("name", "hex")}
    return {role: entry["hex"], **shades, **own}


def colour_slots() -> list[str]:
    """The colour slots, the one that wins last: the skin (the first) may override the brow the hair gives."""
    return [name for name, slot in reversed(SLOTS.items()) if "palette" in slot]


def look(mascot: dict, voice: str | None = None) -> dict:
    """{"parts": {slot: pick}, "colours": {role: "#rrggbb"}} for the app."""
    parts = chosen(mascot, voice)
    colours: dict[str, str] = {}
    for name in colour_slots():
        colours.update(roles(name, parts[name]))
    return {"parts": parts, "colours": colours}


def catalogue() -> dict:
    """Everything the web page needs to draw any avatar: the parts, and the colours of every colour pick."""
    return {"parts": PARTS, "colour_slots": colour_slots(),
            "colours": {name: {pick: roles(name, pick) for pick in options(name)} for name in colour_slots()}}


def surprise(rng: random.Random | None = None) -> dict[str, str]:
    """A whole avatar at random, as a settings patch. Slots marked "mostly" usually keep that pick."""
    rng = rng or random.Random()
    picks = {name: slot["mostly"] if slot.get("mostly") and rng.random() < 0.6 else rng.choice(list(options(name)))
             for name, slot in SLOTS.items()}
    for name, pick in list(picks.items()):
        for other in options(name)[pick].get("surprise_without", ()):
            picks[other] = SLOTS[other]["default"]
    return {"mascot.style": "avatar", **{PREFIX + name: pick for name, pick in picks.items()}}


def described() -> str:
    """The choices in one line each, for the settings tool."""
    return "; ".join(f"{name} ({', '.join(options(name))})" for name in SLOTS)
