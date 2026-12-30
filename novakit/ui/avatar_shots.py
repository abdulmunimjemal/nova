"""The looks of the app's avatar and colour sheets (macapp Dev/MascotShots.swift), worked out here, so the app
repeats no colour. Nothing is read from or written to Nova's own data.

    .venv/bin/python -m novakit.ui.avatar_shots /tmp/looks.json
    NOVA_AVATAR_LOOKS=/tmp/looks.json NOVA_MASCOT_SHOTS=/tmp/mascot macapp/build.sh --test
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from novakit.settings import drawing

# The first is the one shown with every feeling; then six different people.
PEOPLE = {
    "sam": {},
    "mina": {"skin": "porcelain", "eyes": "green", "hair": "long", "hair_colour": "auburn", "glasses": "round",
             "earrings": "studs", "outfit": "teal"},
    "kofi": {"skin": "deep", "eyes": "dark", "hair": "afro", "hair_colour": "black", "earrings": "hoops", "outfit": "yellow"},
    "amira": {"skin": "golden", "headwear": "hijab", "headwear_colour": "rose", "glasses": "square", "outfit": "indigo"},
    "arjun": {"skin": "bronze", "eyes": "dark", "brows": "thick", "hair_colour": "black", "beard": "full",
              "headwear": "turban", "headwear_colour": "blue", "outfit": "coral"},
    "walter": {"skin": "light", "eyes": "blue", "brows": "thick", "hair": "buzz", "hair_colour": "white",
               "beard": "moustache", "headwear": "beanie", "headwear_colour": "green", "glasses": "square", "outfit": "grey"},
    "thandi": {"skin": "brown", "eyes": "dark", "brows": "arched", "hair": "braids", "hair_colour": "black", "earrings": "studs"},
}


def looks() -> dict:
    return {name: drawing.mascot_look({"mascot": {"style": "avatar", "avatar": parts}}) for name, parts in PEOPLE.items()}


def colours() -> dict:
    """The mascot by each colour of the look sheet."""
    named = (*drawing.COLOURS.values(), "#e5484d", "#14213d", "#8c8c8c")
    return {c: drawing.mascot_look({"mascot": {"colour": c}}) for c in named}


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps({**looks(), **colours()}), encoding="utf-8")
