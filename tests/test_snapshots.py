"""Pins what a refactor must not change by accident: the tool definitions the model sees, the settings defaults and
how each setting reads values, and the main system prompt. Files are in tests/snapshots/ (see tests/snapshot.py)."""
import snapshot
from novakit import settings
from novakit.brain import prompts, tools

# Values every setting reader is asked about: the result (clean value or error text) is pinned per key.
PROBES = ["on", "off", "0", "5", "-1", "99999999", "1.5", "08:30", "low", "high", "nonsense", ""]


def test_tool_definitions_are_pinned():
    snapshot.check("tools", sorted(tools.TOOLS, key=lambda t: t.get("name", "")))


def test_settings_defaults_are_pinned():
    snapshot.check("settings_defaults", {"defaults": settings.DEFAULTS, "keys": list(settings.VALID_KEYS),
                                         "user_only": sorted(settings.USER_ONLY)})


def test_settings_validators_are_pinned():
    out = {}
    for key in settings.VALID_KEYS:
        out[key] = {p: list(settings._validate(key, p, dict(settings._FLAT_DEFAULTS))) for p in PROBES}
    snapshot.check("settings_validators", out)


def test_system_prompt_is_pinned():
    snapshot.check("system_prompt", {"system": prompts.SYSTEM})
