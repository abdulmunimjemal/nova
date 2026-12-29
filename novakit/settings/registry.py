"""Setting rules that belong to an area above settings (a speech engine, the talk key, the pointer server, the
provider's address): the area registers a SettingSpec when it is imported, so novakit/settings imports core only.

A key whose rule comes from an area is declared here first (expect). Until its area registered the rule, a change
to that key is refused, never let through unchecked; a value already saved stays as it is. The app imports every
area that registers (novakit/app/setting_specs.py), so in Nova every rule is there.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable

Validator = Callable[[str, Any, "dict | None"], "tuple[Any, str | None]"]


@dataclass(frozen=True)
class SettingSpec:
    key: str                       # a dotted key, like "pointer.url"
    validate: Validator            # (key, value, all settings) -> (clean value, error)
    owner: str = ""                # the module that holds the rule, for the refusal and for tests
    guarded: bool = False          # only a change from a trusted origin may set it
    describe: str = ""             # one plain line about it


_lock = threading.Lock()
_specs: dict[str, SettingSpec] = {}
_expected: dict[str, str] = {}     # key -> the module expected to register its rule


def expect(owner: str, *keys: str) -> None:
    """Settings declares that these keys get their rule from `owner` (a module path, never imported here)."""
    with _lock:
        for k in keys:
            _expected[k] = owner


def register(*specs: SettingSpec) -> None:
    with _lock:
        for s in specs:
            _specs[s.key] = s


def find(key: str) -> SettingSpec | None:
    return _specs.get(key)


def missing(key: str) -> str | None:
    """The module whose rule this key waits for, or None when it has one or needs none."""
    with _lock:
        return _expected[key] if key in _expected and key not in _specs else None


def expected() -> dict[str, str]:
    with _lock:
        return dict(_expected)


def from_raising(check: Callable[[str], Any], error=ValueError, clean: Callable[[str], Any] = lambda s: s,
                 empty: Any = "") -> Validator:
    """A rule from an area's own checker that raises on a bad value (empty allowed and kept as `empty`)."""
    def validate(key: str, value: Any, current: dict | None = None):
        s = str(value if value is not None else "").strip()
        if not s:
            return empty, None
        try:
            got = check(s)
        except error as e:
            return None, getattr(e, "message", None) or str(e)
        return clean(got if got is not None else s), None
    return validate
