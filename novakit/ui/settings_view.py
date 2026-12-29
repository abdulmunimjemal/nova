"""The settings as the window's Rules page shows and edits them: the page's names for the settings, the view with its
friendly change history, and the smallest patch for an edit. Values are checked by novakit/settings when they are saved."""
from __future__ import annotations

import copy
import re

from novakit.ui.api_shapes import to_ts

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
FIELDS = {   # the page's name: where the setting lives in the settings dict
    "brief_enabled": ("brief", "enabled"), "brief_time": ("brief", "time"), "brief_rule": ("brief", "rule"),
    "quiet_start": ("quiet_hours", 0), "quiet_end": ("quiet_hours", 1), "urgent_in_quiet": ("urgent_breaks_quiet_hours",),
    "checks_enabled": ("checks", "enabled"), "busy_days": ("checks", "busy_days"), "busy_start": ("checks", "busy_start"),
    "busy_end": ("checks", "busy_end"), "busy_every": ("checks", "busy_every_min"),
    "other_every": ("checks", "other_every_min"), "speak_policy": ("speak_policy",), "rules": ("rules",),
}


def _get(obj, path):
    for p in path:
        obj = obj[p]
    return obj


def locate_settings(raw: dict) -> dict:
    """Where each setting the page edits lives: FIELDS, and one switch per account."""
    accounts = {f"account:{name}": ("accounts", name, "enabled") for name, val in (raw.get("accounts") or {}).items()
                if isinstance(val, dict) and isinstance(val.get("enabled"), bool)}
    return {**FIELDS, **accounts}


ACCOUNT_LABELS = {
    "google": ("Google", "Gmail and Calendar"),
    "slack": ("Slack", "Mentions and direct messages"),
    "notion": ("Notion", "Tasks assigned to you and recent changes"),
}
SETTING_LABELS = {
    "brief.time": "the morning brief time", "brief.enabled": "the morning brief", "brief.rule": "the brief rule",
    "quiet_hours": "quiet hours", "urgent_breaks_quiet_hours": "urgent alerts during quiet hours",
    "checks.enabled": "account checks", "checks.busy_every_min": "the busy-hours check interval",
    "checks.services": "looking in your services", "checks.services_every_min": "how often it looks in your services",
    "checks.services_skip": "the services to leave alone",
    "checks.other_every_min": "the check interval outside busy hours", "checks.busy_days": "busy days",
    "checks.busy_start": "the start of busy hours", "checks.busy_end": "the end of busy hours",
    "speak_policy": "when Nova speaks up", "rules": "your rules", "model": "the model",
    "background_model": "the background model",
}
SOURCE_LABELS = {"window": "In this window", "ui": "In this window", "nova": "By voice", "voice": "By voice",
                 "user": "By voice", "reflect": "By Nova", "learning": "By Nova", "proactive": "By Nova"}


def _account_label(name: str) -> tuple[str, str]:
    """(label, what) for an accounts.* setting; google_NAME is one more Google account."""
    if name in ACCOUNT_LABELS:
        return ACCOUNT_LABELS[name]
    if name.startswith("google_"):
        return f"Google, {name[len('google_'):].replace('_', ' ')}", "Gmail and Calendar"
    return name.replace("_", " ").capitalize(), ""


def _say_value(v, key: str) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        if len(v) == 2 and all(isinstance(x, str) and TIME_RE.match(x) for x in v):
            return f"{v[0]} to {v[1]}"
        return ", ".join(str(x) for x in v) or "nothing"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v} minutes" if key.endswith("_min") else str(v)
    return str(v)


def describe_change(c: dict) -> str:
    """One friendly line for a record of the settings' change log."""
    if c.get("added"):
        return f"Added a rule: {c['added']}"
    if c.get("removed"):
        return f"Removed a rule: {c['removed']}"
    key = str(c.get("key", ""))
    if key.startswith("accounts.") and key.endswith(".enabled"):
        name = key.split(".")[1]
        label = _account_label(name)[0]
        return f"Turned {'on' if c.get('new') else 'off'} checks for {label}"
    label = SETTING_LABELS.get(key, key.replace("_", " ").replace(".", " "))
    if isinstance(c.get("new"), bool):
        return f"Turned {label} {'on' if c['new'] else 'off'}"
    if key == "rules":
        return "Changed your rules"
    if "old" in c and c.get("old") is not None:
        return f"Changed {label} from {_say_value(c['old'], key)} to {_say_value(c.get('new'), key)}"
    return f"Changed {label} to {_say_value(c.get('new'), key)}"


def view(raw: dict, describe: str, history: list) -> dict:
    loc = locate_settings(raw)
    out = {key: _get(raw, path) for key, path in loc.items()}
    out["accounts"] = []
    for name, val in raw["accounts"].items():
        label, what = _account_label(name)
        out["accounts"].append({"key": f"account:{name}", "name": name, "label": label, "what": what,
                                "enabled": val.get("enabled") if isinstance(val.get("enabled"), bool) else None})
    out["changes"] = [{"ts": to_ts(c.get("ts")), "text": describe_change(c),
                       "by": SOURCE_LABELS.get(str(c.get("source") or ""), str(c.get("source") or "").capitalize())}
                      for c in history[:12]]
    out["describe"] = describe
    out["editable"] = sorted(loc)
    return out


def build_patch(raw: dict, changes: dict) -> dict:
    """The smallest nested patch for edits by the page's names: only the changed settings (a pair or list is sent whole)."""
    loc = locate_settings(raw)
    work = copy.deepcopy(raw)
    patch: dict = {}
    for key, value in changes.items():
        if key not in loc:
            raise ValueError(f"{key} cannot be changed here.")
        path = loc[key]
        _get(work, path[:-1])[path[-1]] = value
        whole = path[:-1] if isinstance(path[-1], int) else path
        node = patch
        for p in whole[:-1]:
            node = node.setdefault(p, {})
        node[whole[-1]] = copy.deepcopy(_get(work, whole))
    return patch
