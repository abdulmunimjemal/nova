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
from novakit.settings import schema, values
from novakit.settings.schema import S, section

SETTINGS = section(
    "Screen and hands",
    S("hands.input_mode", "drive", values.choice("drive", "background", "dry_run", "guide"),
      "drive: real keys and clicks, the app comes to the front; background: inside the app; dry_run: plans only; guide: never acts."),
    S("hands.pointer_tolerance", "standard", values.choice("sensitive", "standard", "assistive"),
      "How far your pointer may drift before Nova stops: sensitive (any travel), standard, assistive (48 points)."),
    S("hands.coordinate_space", "auto", values.choice("auto", "pixels", "norm1000"),
      "How the model writes coordinates: pixels, norm1000 or auto (by model name)."),
    S("hands.restrict_clicks_to_app", True, values.on_off, "Drive: refuse a pixel click that would land on another app's window."),
    S("hands.resume_after_takeover", False, values.on_off,
      "After you take over, wait until you are idle 1.5 s and hand back a fresh view; off stops and waits."),
    S("hands.esc_twice_stops", True, values.on_off, "Esc twice within 1 s stops everything and lets go of held input."),
    S("hands.esc_silences_speech", True, values.on_off, "Esc once stops Nova speaking."),
    S("hands.shell", True, values.on_off, "The model may run terminal commands, checked like any other action."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
