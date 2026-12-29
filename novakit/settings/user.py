"""The one setting about the person: what Nova calls them (the name rules live in novakit/core/user.py)."""
from __future__ import annotations

from typing import Any

from novakit.core import user
from novakit.settings import schema
from novakit.settings.schema import S, section

def _name(key: str, value: Any, current: dict | None = None):
    return user.clean_name(value)


SETTINGS = section(
    "Day and schedule",
    S("user.name", "", _name,
      "What Nova calls you (empty: \"the user\")."),
)
DEFAULTS = schema.defaults(SETTINGS)
