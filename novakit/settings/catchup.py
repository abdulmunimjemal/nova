"""Settings for the "while you were away" catch-up (merged into settings.DEFAULTS).

catch_up.enabled    after the Mac slept or Nova was not running, what came due meanwhile (reminders, timers,
                    what they scheduled, meetings that started, the morning brief) is said once, grouped, instead of each one
                    firing on its own; off: each fires late on its own, as before
catch_up.grace_min  how late something may be and still simply fire as normal (minutes); a gap shorter than this
                    is not a gap
"""
from __future__ import annotations

from typing import Any
from novakit.settings import schema, values
from novakit.settings.schema import S, section

SETTINGS = section(
    "Day and schedule",
    S("catch_up.enabled", True, values.on_off, 'The "while you were away" summary, said once, grouped; off: each fires late on its own.'),
    S("catch_up.grace_min", 2, values.number(1, 30), "Minutes late something may be and still simply fire as normal."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)


def config(settings) -> dict:
    """{"enabled": bool, "grace_s": float} from a Settings object or a plain dict; a bad value is the default."""
    c = values.read(settings).get("catch_up") or {}
    enabled, err = validate("catch_up.enabled", c.get("enabled", True))
    grace, gerr = validate("catch_up.grace_min", c.get("grace_min", DEFAULTS["catch_up"]["grace_min"]))
    return {"enabled": True if err else enabled,
            "grace_s": float(DEFAULTS["catch_up"]["grace_min"] if gerr else grace) * 60}
