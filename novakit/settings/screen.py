"""Settings for screen tasks, quick checks, capture and privacy (merged into settings.DEFAULTS by novakit/settings).

screen_tasks.*  limits and checks of a spoken request that works on the screen (novakit/hands/verify.py)
fast_model.*    the small fast model for quick yes/no judgments (novakit/brain/decide/decide.py)
capture.*       change-gated capture, the display Nova looks at, private mode, hidden apps, own windows
privacy.*       run logs (off by default) and per-app notes
"""
from __future__ import annotations

import re
from typing import Any
from novakit.settings.values import on_off

DEFAULTS: dict[str, Any] = {
    # Freefall's numbers: done check below 0.5 continues, early done at 0.8, replan at 0.6, two retries after a refusal.
    # max_seconds and max_rounds 0: no limit (every task should finish, however long it takes). A task that does not
    # move is given other ways to try (novakit/hands/verify.py). settle_s: how long an action may take to show.
    # picture_after_act: the screen goes back with each action's result in tasks done by the picture.
    "screen_tasks": {"max_seconds": 0, "max_rounds": 0, "picture_after_act": True, "narrate": False, "verify_done": True, "done_threshold": 0.5,
                     "early_done_threshold": 0.8, "replan_check": True, "replan_threshold": 0.6,
                     "settle_s": 0.8, "max_refusals": 2, "stream_steps": True},
    # Quick judgments (done, plan stale, which one, meant for Nova). addressed_check: speech heard without
    # Nova's name is checked first and ignored when it is clearly for someone else.
    "fast_model": {"model": "claude-haiku-5-5", "addressed_check": True, "timeout_s": 5},
    # Freefall Capture.swift: up to 4 fps, 1 s heartbeat, long edge 1280, JPEG 70, luma change threshold 6.
    # display: front (the front window's, Nova's behaviour so far), pointer (the one under the pointer, as in
    # Freefall), main, or a number.
    "capture": {"fps": 4, "heartbeat_s": 1.0, "max_edge": 1280, "jpeg_quality": 70, "change_threshold": 6,
                "display": "front", "own_windows": False, "private_app": "", "hidden_apps": []},
    "privacy": {"run_logs": False, "app_notes": True},
}

_GROUPS = tuple(DEFAULTS)
_RANGES = {
    "screen_tasks.max_seconds": (0, 86400, float), "screen_tasks.max_rounds": (0, 100000, int),
    "screen_tasks.done_threshold": (0.0, 1.0, float), "screen_tasks.early_done_threshold": (0.0, 1.0, float),
    "screen_tasks.replan_threshold": (0.0, 1.0, float), "screen_tasks.settle_s": (0.0, 10.0, float),
    "screen_tasks.max_refusals": (0, 10, int), "fast_model.timeout_s": (1, 30, float),
    "capture.fps": (0.5, 10, float), "capture.heartbeat_s": (0.2, 10, float), "capture.max_edge": (320, 4096, int),
    "capture.jpeg_quality": (10, 100, int), "capture.change_threshold": (1, 128, int),
}
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{1,120}$")
_APP_RE = re.compile(r"^[^\x00-\x1f<>]{1,80}$")


def owns(key: str) -> bool:
    return key.split(".", 1)[0] in _GROUPS


def _app(value) -> str:
    s = " ".join(str(value or "").split()).strip(" ,.")
    return s.removesuffix(".app") if s.lower().endswith(".app") else s


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key in _RANGES:
        lo, hi, kind = _RANGES[key]
        try:
            n = kind(float(str(value).strip().rstrip("s%")))
        except (TypeError, ValueError):
            return None, f"{key} must be a number."
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    if key == "fast_model.model":
        s = str(value or "").strip()
        return (s, None) if _MODEL_RE.match(s) else (None, f"'{s}' does not look like a model id.")
    if key == "capture.display":
        s = str(value or "").strip().lower()
        s = {"laptop": "main", "built-in": "main", "mouse": "pointer", "cursor": "pointer", "active": "front",
             "front window": "front"}.get(s, s)
        if s in ("pointer", "front", "main") or (s.isdigit() and 1 <= int(s) <= 16):
            return s, None
        return None, "capture.display must be pointer, front, main or a monitor number."
    if key == "capture.private_app":
        s = _app(value)
        if s.lower() in ("", "off", "none", "no", "false"):
            return "", None
        return (s, None) if _APP_RE.match(s) else (None, "capture.private_app must be an app name, or off.")
    if key == "capture.hidden_apps":
        items = value if isinstance(value, list) else re.split(r"\s*(?:,|;|\band\b)\s*", str(value or ""))
        apps = []
        for v in items:
            a = _app(v)
            if a.lower() in ("", "none", "off"):
                continue
            if not _APP_RE.match(a):
                return None, f"'{a}' is not an app name."
            if a.lower() not in (x.lower() for x in apps):
                apps.append(a)
        return (apps[:30], None)
    if key in ("screen_tasks.verify_done", "screen_tasks.replan_check", "screen_tasks.stream_steps",
               "fast_model.addressed_check", "capture.own_windows", "privacy.run_logs", "privacy.app_notes"):
        return on_off(key, value)
    return None, f"{key} cannot be changed this way."
