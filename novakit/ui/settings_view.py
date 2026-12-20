"""The settings as the window shows and edits them: where each one lives in the settings dict, the view with its friendly
change history, and the smallest patch for an edit."""
from __future__ import annotations

import copy
import re

from novakit.ui.api_shapes import first, to_ts

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _leaves(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, path + (k,))
    elif isinstance(obj, list) and obj and all(not isinstance(x, (dict, list)) for x in obj):
        yield path, obj
        if len(obj) == 2 and all(isinstance(x, str) and TIME_RE.match(x) for x in obj):
            yield path + (0,), obj[0]
            yield path + (1,), obj[1]
    else:
        yield path, obj


def _get(obj, path):
    for p in path:
        obj = obj[p]
    return obj


def _set(obj, path, value):
    for p in path[:-1]:
        obj = obj[p]
    obj[path[-1]] = value


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def locate_settings(raw: dict) -> dict:
    """Find where each editable setting lives in the settings dict (schema tolerant)."""
    loc: dict[str, tuple] = {}
    brief = raw.get("brief")
    if isinstance(brief, dict):
        if isinstance(brief.get("enabled"), bool):
            loc["brief_enabled"] = ("brief", "enabled")
        for k in ("time", "at", "hour"):
            if isinstance(brief.get(k), str):
                loc["brief_time"] = ("brief", k)
                break
        for k in ("rule", "description", "when"):
            if isinstance(brief.get(k), str):
                loc["brief_rule"] = ("brief", k)
                break
    elif isinstance(raw.get("brief_time"), str):
        loc["brief_time"] = ("brief_time",)
    q = raw.get("quiet_hours")
    if isinstance(q, list) and len(q) == 2:
        loc["quiet_start"], loc["quiet_end"] = ("quiet_hours", 0), ("quiet_hours", 1)
    elif isinstance(q, dict):
        for a, b in (("start", "end"), ("from", "to"), ("begin", "end")):
            if a in q and b in q:
                loc["quiet_start"], loc["quiet_end"] = ("quiet_hours", a), ("quiet_hours", b)
                break
    if isinstance(raw.get("urgent_breaks_quiet_hours"), bool):
        loc["urgent_in_quiet"] = ("urgent_breaks_quiet_hours",)
    checks = raw.get("checks")
    if isinstance(checks, dict):
        if isinstance(checks.get("enabled"), bool):
            loc["checks_enabled"] = ("checks", "enabled")
        for path, val in _leaves(checks, ("checks",)):
            low = [str(p).lower() for p in path]
            last = low[-1]
            busy = any("busy" in p or "work" in p for p in low[1:])
            if _is_num(val) and re.search(r"min|every|interval", last):
                key = "busy_every" if busy else "other_every"
                loc.setdefault(key, path)
            elif busy and "days" in last:
                loc.setdefault("busy_days", path)
            elif busy and isinstance(val, str) and TIME_RE.match(val):
                if re.search(r"start|from|begin|0$", last):
                    loc.setdefault("busy_start", path)
                elif re.search(r"end|to|until|1$", last):
                    loc.setdefault("busy_end", path)
    for k in ("speak_policy", "speak", "speech_policy"):
        if isinstance(raw.get(k), str):
            loc["speak_policy"] = (k,)
            break
    if isinstance(raw.get("rules"), list):
        loc["rules"] = ("rules",)
    accounts = raw.get("accounts")
    if isinstance(accounts, dict):
        for name, val in accounts.items():
            if isinstance(val, dict) and isinstance(val.get("enabled"), bool):
                loc[f"account:{name}"] = ("accounts", name, "enabled")
    return loc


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


def _say_value(v) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        if len(v) == 2 and all(isinstance(x, str) and TIME_RE.match(x) for x in v):
            return f"{v[0]} to {v[1]}"
        return ", ".join(str(x) for x in v) or "nothing"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v} minutes" if v >= 5 else str(v)
    return str(v)


def describe_change(c: dict) -> str:
    """One friendly line for a settings history record."""
    if c.get("change") or c.get("text"):
        return str(c.get("change") or c.get("text"))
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
        return f"Changed {label} from {_say_value(c['old'])} to {_say_value(c.get('new'))}"
    return f"Changed {label} to {_say_value(c.get('new'))}"


def view(raw: dict, describe: str = "", history: list | None = None) -> dict:
    loc = locate_settings(raw)
    out = {}
    for key, path in loc.items():
        try:
            out[key] = _get(raw, path)
        except (KeyError, IndexError, TypeError):
            pass
    accounts = raw.get("accounts")
    out["accounts"] = []
    if isinstance(accounts, dict):
        for name, val in accounts.items():
            label, what = _account_label(name)
            enabled = val.get("enabled") if isinstance(val, dict) else None
            out["accounts"].append({"key": f"account:{name}", "name": name, "label": label, "what": what,
                                     "enabled": enabled if isinstance(enabled, bool) else None})
    log = history if history is not None else first(raw, "changes", "change_log", "history", default=[]) or []
    changes = []
    for c in log[:12] if isinstance(log, list) else []:
        if isinstance(c, dict):
            by = str(c.get("by") or c.get("source") or "")
            changes.append({"ts": to_ts(first(c, "ts", "at", "time")), "text": describe_change(c),
                            "by": SOURCE_LABELS.get(by, by.capitalize())})
        else:
            changes.append({"ts": None, "text": str(c), "by": ""})
    out["changes"] = changes
    out["describe"] = describe or ""
    out["editable"] = sorted(loc.keys())
    return out


def validate_setting(key: str, value):
    if key in ("brief_time", "quiet_start", "quiet_end", "busy_start", "busy_end"):
        if not isinstance(value, str) or not TIME_RE.match(value):
            raise ValueError("Times look like 08:30 (24-hour clock).")
        return value
    if key in ("busy_every", "other_every"):
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise ValueError("Check intervals are whole minutes.") from None
        if not 5 <= n <= 1440:
            raise ValueError("Check intervals must be between 5 minutes and 24 hours.")
        return n
    if key == "rules":
        if not isinstance(value, list):
            raise ValueError("Rules must be a list.")
        rules = [str(r).strip() for r in value if str(r).strip()]
        if len(rules) > 60 or any(len(r) > 600 for r in rules):
            raise ValueError("That is too many rules, or one rule is very long.")
        return rules
    if key in ("brief_rule", "speak_policy"):
        if not isinstance(value, str) or not value.strip() or len(value) > 1000:
            raise ValueError("Please write a short sentence or two.")
        return value.strip()
    if key == "busy_days":
        if isinstance(value, list):
            if not value:
                raise ValueError("Pick at least one busy day.")
            return [str(v) for v in value][:7]
        return str(value)
    if key in ("brief_enabled", "checks_enabled", "urgent_in_quiet") or key.startswith("account:"):
        if not isinstance(value, bool):
            raise ValueError("Switches are on or off.")
        return value
    raise ValueError(f"{key} cannot be changed here.")


def build_patch(raw: dict, changes: dict) -> dict:
    """A minimal nested patch: only the changed leaves (a list is sent whole)."""
    loc = locate_settings(raw)
    work = copy.deepcopy(raw)
    prefixes = []
    for key, value in changes.items():
        if key not in loc:
            raise ValueError(f"{key} cannot be changed here.")
        path = loc[key]
        _set(work, path, validate_setting(key, value))
        cut = next((i for i, p in enumerate(path) if isinstance(p, int)), len(path))
        prefix = path[:cut]
        if prefix not in prefixes:
            prefixes.append(prefix)
    patch: dict = {}
    for prefix in prefixes:
        node = patch
        for p in prefix[:-1]:
            node = node.setdefault(p, {})
        node[prefix[-1]] = copy.deepcopy(_get(work, prefix))
    return patch
