"""Settings for Nova's hands (merged into settings.DEFAULTS by novakit/settings).

hands.input_mode            drive (live on screen: the app comes to the front, real keys and clicks, the
                            default so far), background (inside the app without the pointer or focus;
                            Freefall's default), dry_run (plans and reports, sends nothing) or guide (never acts)
hands.pointer_tolerance     how far the user's pointer may drift before Nova stops: sensitive (any travel),
                            standard (a few points), assistive (48 points, for shaky hands); Background
                            always uses standard (Freefall Safety.swift)
hands.coordinate_space      pixels, norm1000 (the 0-1000 grid some models write) or auto (by model name)
hands.restrict_clicks_to_app  Drive: refuse a pixel click that would land on another app's window
hands.resume_after_takeover after the user takes over, wait until they are idle 1.5 s and hand back a fresh
                            view (off: stop and wait, Nova's behaviour so far)
hands.esc_twice_stops       Esc pressed twice within 1 s stops everything and lets go of held input
hands.esc_silences_speech   Esc once stops Nova speaking (Freefall ClientSession)
hands.shell                 the model may run terminal commands (novakit/hands/shell.py), checked like any other
                            action: on (default) or off
"""
from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    "hands": {"input_mode": "drive", "pointer_tolerance": "standard", "coordinate_space": "auto",
              "restrict_clicks_to_app": True, "resume_after_takeover": False, "esc_twice_stops": True,
              "esc_silences_speech": True, "shell": True},
}
_GROUPS = tuple(DEFAULTS)
_CHOICES = {
    "hands.input_mode": {"drive": "drive", "live": "drive", "on screen": "drive", "background": "background",
                         "in the background": "background", "quiet": "background", "dry run": "dry_run",
                         "dry_run": "dry_run", "dry-run": "dry_run", "plan only": "dry_run", "test": "dry_run",
                         "guide": "guide", "teach": "guide", "guide me": "guide"},
    "hands.pointer_tolerance": {"sensitive": "sensitive", "standard": "standard", "normal": "standard",
                                "default": "standard", "assistive": "assistive", "relaxed": "assistive"},
    "hands.coordinate_space": {"auto": "auto", "pixels": "pixels", "pixel": "pixels", "norm1000": "norm1000",
                               "1000": "norm1000", "grid": "norm1000", "0-1000": "norm1000"},
}


def owns(key: str) -> bool:
    return key.split(".", 1)[0] in _GROUPS


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key in _CHOICES:
        s = " ".join(str(value or "").strip().lower().replace("_", " ").split())
        got = _CHOICES[key].get(s) or _CHOICES[key].get(s.replace(" ", "_"))
        if got:
            return got, None
        opts = ", ".join(sorted(set(_CHOICES[key].values())))
        return None, f"{key} must be one of: {opts}."
    if isinstance(value, bool):
        return value, None
    s = str(value).strip().lower()
    if s in ("true", "yes", "on", "1", "enable", "enabled"):
        return True, None
    if s in ("false", "no", "off", "0", "disable", "disabled"):
        return False, None
    return None, f"{key} must be on or off."
