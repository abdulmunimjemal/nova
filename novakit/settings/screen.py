"""Settings for screen tasks, quick checks, capture and privacy (merged into settings.DEFAULTS by novakit/settings).

screen_tasks.*  limits and checks of a spoken request that works on the screen (novakit/hands/verify.py)
fast_model.*    the small fast model for quick yes/no judgments (novakit/brain/decide/decide.py)
capture.*       change-gated capture, the display Nova looks at, private mode, hidden apps, own windows
privacy.*       run logs (off by default) and per-app notes
notifications.* whether Nova may see the Mac's notifications
"""
from __future__ import annotations

import re
from typing import Any
from novakit.settings import schema, values
from novakit.settings.schema import S, section

FAST_MODEL = "claude-haiku-5-5"      # Anthropic's fast model
_APP_RE = re.compile(r"^[^\x00-\x1f<>]{1,80}$")


def _app(value) -> str:
    s = " ".join(str(value or "").split()).strip(" ,.")
    return s[:-4] if s.lower().endswith(".app") else s


def _display(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = str(value or "").strip().lower()
    if s in ("pointer", "front", "main") or (s.isdigit() and 1 <= int(s) <= 16):
        return s, None
    return None, "capture.display must be pointer, front, main or a monitor number."


def _private_app(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = _app(value)
    return (s, None) if not s or _APP_RE.match(s) else (None, "capture.private_app must be an app name, or empty.")


def _hidden_apps(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    apps = [a for a in values.items([_app(v) for v in values.items(value)]) if a]
    bad = next((a for a in apps if not _APP_RE.match(a)), None)
    return (None, f"'{bad}' is not an app name.") if bad else (apps[:30], None)


SETTINGS = section(
    "Screen and hands",
    # Freefall's numbers: done check below 0.5 continues, early done at 0.8, replan at 0.6, two retries after a refusal.
    # max_seconds and max_rounds 0: no limit (every task should finish, however long it takes). A task that does not
    # move is given other ways to try (novakit/hands/verify.py).
    S("screen_tasks.max_seconds", 0, values.number(0, 86400), "Seconds a screen task may take; 0 is no limit."),
    S("screen_tasks.max_rounds", 0, values.number(0, 100000, int), "Rounds a screen task may take; 0 is no limit."),
    S("screen_tasks.picture_after_act", True, values.on_off, "The screen goes back with each action's result in tasks done by the picture."),
    S("screen_tasks.narrate", False, values.on_off, "Say what a screen task is doing as it goes."),
    S("screen_tasks.verify_done", True, values.on_off, "Check that a task is really done before saying so."),
    S("screen_tasks.done_threshold", 0.5, values.number(0.0, 1.0), "Below this score a task continues."),
    S("screen_tasks.early_done_threshold", 0.8, values.number(0.0, 1.0), "From this score a task is done early."),
    S("screen_tasks.replan_check", True, values.on_off, "Check whether the plan went stale."),
    S("screen_tasks.replan_threshold", 0.6, values.number(0.0, 1.0), "From this score the plan is made again."),
    S("screen_tasks.settle_s", 0.8, values.number(0.0, 10.0), "Seconds an action may take to show on the screen."),
    S("screen_tasks.max_refusals", 2, values.number(0, 10, int), "Retries after a refusal."),
    S("screen_tasks.stream_steps", True, values.on_off, "Start each step while the plan is still arriving."),
    # Quick judgments (done, plan stale, which one, meant for Nova). addressed_check: speech heard without
    # Nova's name is checked first and ignored when it is clearly for someone else.
    S("fast_model.model", FAST_MODEL, values.matching(r"[A-Za-z0-9][A-Za-z0-9._:/\-]{1,120}", "a model id", empty=False),
      "The small fast model for quick yes/no judgments."),
    S("fast_model.addressed_check", True, values.on_off, "Speech heard without Nova's name is checked first and ignored when it is for someone else."),
    S("fast_model.timeout_s", 5, values.number(1, 30), "Seconds a quick judgment may take."),
    # Freefall Capture.swift: up to 4 fps, 1 s heartbeat, long edge 1280, JPEG 70, luma change threshold 6.
    S("capture.fps", 4, values.number(0.5, 10), "Most pictures of the screen a second."),
    S("capture.heartbeat_s", 1.0, values.number(0.2, 10), "A picture at least this often, in seconds, even when nothing changed."),
    S("capture.max_edge", 1280, values.number(320, 4096, int), "Longest edge of a picture, in pixels."),
    S("capture.jpeg_quality", 70, values.number(10, 100, int), "Picture quality."),
    S("capture.change_threshold", 6, values.number(1, 128, int), "How much a picture must change to count as new."),
    S("capture.display", "pointer", _display,
      "Which display Nova looks at: pointer (the one the mouse is on), front (the front window's), main, or a number."),
    S("capture.own_windows", False, values.on_off, "Nova's own windows are in the pictures."),
    S("capture.private_app", "", _private_app, "Only this app is read; empty is every app."),
    S("capture.hidden_apps", [], _hidden_apps, "Apps Nova never reads."),
    S("privacy.run_logs", False, values.on_off, "Keep a log of every run."),
    S("privacy.app_notes", True, values.on_off, "Keep short notes per app."),
    # notifications.read: Nova may see the banners the Mac shows (a one-time code that came by message) while it works.
    # Kept in memory for a few minutes, never written anywhere (novakit/hands/notices.py).
    S("notifications.read", True, values.on_off, "Nova may see the banners the Mac shows while it works (kept in memory only)."),
    S("notifications.context", True, values.on_off, "The recent notifications (codes masked) go into each turn."),
    S("notifications.surface", True, values.on_off, "An important one is told in a few words and shown in full."),
    S("notifications.context_items", 30, values.number(1, 30, int), "Most notifications kept."),
    S("notifications.context_minutes", 60, values.number(1, 60, int), "Minutes a notification is kept."),
    S("notifications.gather_per_hour", 12, values.number(0, 60, int), "Lookups an hour for more of a message (the services, the sending app's window)."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
