"""The one place a setting is declared: its key, default, validator and a line saying what it does.

    S("hands.shell", True, values.on_off, "The model may run terminal commands, checked like any other action.")

An area (novakit/settings/hands.py, ...) lists its settings once, in a tuple under section titles. Everything else is
derived from those tuples, never written again: the defaults (nested, as settings.json holds them), the validators,
the key list the settings tool shows the model, the rules an area registers later (External), and the table in
docs/configuration.md (novakit/settings/catalog.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from novakit.settings import registry, values


@dataclass(frozen=True)
class External:
    """A rule that lives with the code it protects (a speech engine, the talk key): that module registers it with
    novakit/settings/registry.py when it is imported, and until then a change to the key is refused."""
    owner: str

    def __call__(self, key: str, value: Any, current: dict | None = None):
        return None, f"{key} can only be changed in Nova itself ({self.owner} checks it)."


@dataclass(frozen=True)
class Setting:
    key: str                     # dotted, like "hands.shell"; a setting is one leaf of settings.json
    default: Any
    read: values.Reader          # (key, value, all settings) -> (clean value, error)
    doc: str                     # one plain line: what it does
    section: str = ""            # the heading its docs table sits under


S = Setting


def section(title: str, *settings: Setting) -> tuple[Setting, ...]:
    return tuple(Setting(s.key, s.default, s.read, s.doc, title) for s in settings)


def defaults(settings: tuple[Setting, ...]) -> dict[str, Any]:
    """The nested defaults dict of settings.json, in declaration order."""
    out: dict[str, Any] = {}
    for s in settings:
        d, *path, leaf = (out, *s.key.split("."))
        for p in path:
            d = d.setdefault(p, {})
        d[leaf] = s.default
    return out


def readers(settings: tuple[Setting, ...]) -> dict[str, values.Reader]:
    return {s.key: s.read for s in settings}


def expect_external(settings: tuple[Setting, ...]) -> None:
    for s in settings:
        if isinstance(s.read, External):
            registry.expect(s.read.owner, s.key)


def validator(settings: tuple[Setting, ...]) -> Callable[..., tuple[Any, str | None]]:
    """validate(key, value, current) -> (clean, error) for the keys declared here."""
    table = readers(settings)

    def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
        if key not in table:
            return None, f"{key} cannot be changed this way."
        return table[key](key, value, current)
    return validate
