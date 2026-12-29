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
from novakit.settings import schema, values
from novakit.settings.schema import S, section

CONNECTIONS = (1, 16)
SETTINGS = section(
    "Place, setup and updates",
    S("setup.show_on_first_run", True, values.on_off, "Open setup on a new Mac (NOVA_FORCE_SETUP=1 always opens it)."),
    S("setup.key_probe", True, values.on_off, "After the free key check, one 1-token request finds a missing credit or billing."),
    S("setup.speak_problems", True, values.on_off, "Nova says a key problem out loud once, as well as turning red."),
    S("setup.sounds", True, values.on_off, "Gentle sounds in setup."),
    S("downloads.connections", 8, values.number(*CONNECTIONS, int), "Connections at once per model file (1 is one plain stream)."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
