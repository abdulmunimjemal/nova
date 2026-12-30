"""Nova's settings: every rule and schedule, with safe defaults, validation and a change log.

Stored as JSON at ~/Library/Application Support/Nova/settings.json. The user changes them by voice
("Hey Nova, move my brief to 9") through the update_settings tool, or in the Nova window.
Each change is appended to settings-changes.jsonl with a timestamp and where it came from.
The file is re-read when another process (the UI) changes it.

Readers take snapshot(): one read-only copy shared by all, no copy and no look at the file per read while the file is
watched. subscribe(prefix, fn) calls fn with the new snapshot when a setting under prefix changes, here or in another
process; it starts the one watcher (a look at the file every WATCH_S), which also delivers every call, on its own thread.
"""
from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from novakit.core import filelock, paths
from novakit.core import user as user_profile
from novakit.settings import agents, avatar, catchup, chat, decider, drawing, general, hands, location, meetings, models
from novakit.settings import registry, router, schema, screen, setup, speech, values
from novakit.settings import user as user_settings
from novakit.settings.values import normalize_time  # noqa: F401  (the time the settings read, for callers and tests)
from novakit.settings.frozen import freeze


_log = logging.getLogger("nova.settings")
# Every group declares its settings once (novakit/settings/schema.py); the order here is the order of settings.json.
SETTINGS = (*general.SETTINGS, *speech.SETTINGS, *screen.SETTINGS, *drawing.SETTINGS, *hands.SETTINGS,
            *location.SETTINGS, *chat.SETTINGS, *agents.SETTINGS, *catchup.SETTINGS, *meetings.SETTINGS,
            *decider.SETTINGS, *setup.SETTINGS, *user_settings.SETTINGS, *router.SETTINGS, *models.SETTINGS)
schema.expect_external(SETTINGS)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
READERS = schema.readers(SETTINGS)
FAST_MODEL = screen.FAST_MODEL


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _flatten(d: dict, prefix: str = "") -> dict[str, Any]:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        else:
            out[key] = v
    return out


_FLAT_DEFAULTS = _flatten(DEFAULTS)
VALID_KEYS = tuple(_FLAT_DEFAULTS)
# Settings only the user changes, in the settings window: the model's update_settings tool neither lists them nor
# changes them. Turning off the block on scripts fetched from the network is one: no request, however it is worded,
# may do it.
# Where reports are sent is theirs too: text a model read must not point them elsewhere.
USER_ONLY = frozenset({"safety.block_remote_scripts", "telemetry.posthog_key", "telemetry.host"})
# Defaults that changed: every key is saved, so a saved value equal to an old default was never chosen by anyone
# and takes the new one (screen tasks had a 120 s limit, coding agent jobs 300 s; now no limit and an hour).
_OLD_DEFAULTS = {"screen_tasks.max_seconds": (120,), "agents.delegate_timeout_s": (300,),
                 # one decision model, d1, since 19 Dec 2026; it is surer of a stop than the older ones were
                 "decider.model": decider.OLD_MODELS, "decider.intent_model": decider.OLD_MODELS,
                 "decider.intent_threshold": (0.7,), "meetings.apps": (meetings.OLD_APPS,)}


def _validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """(clean value, error) for one setting: the rule its area registered when it lives with other code, else the
    reader declared with the setting."""
    try:
        spec = registry.find(key)
        if spec is not None:
            return spec.validate(key, value, current)
        if key in READERS:                       # an External reader refuses until its area registered its rule
            return READERS[key](key, value, current)
        return None, f"{key} cannot be changed this way."
    except (ValueError, TypeError, OverflowError):      # a value no reader expected is refused, never a crash
        return None, f"{key} cannot take {str(value)[:40]!r}."


WATCH_S = 1.0          # how often the watcher looks at the file for a change made by another process


def changed_keys(old: dict | None, new: dict) -> set[str]:
    """The dotted keys whose values differ between two settings dicts."""
    a, b = _flatten(old or {}), _flatten(new)
    return {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}


class Settings:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.DATA / "settings.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path = self.path.with_name(self.path.stem + "-changes.jsonl")
        self.yeses = None              # the steps they said yes to once (safety/remembered.py), set by the brain
        self._lock = threading.RLock()
        self._data: dict = {}
        self._base: dict = {}          # the file as last read or written: what a save compares its changes with
        self._stamp: tuple | None = None
        self._frozen: dict = {}
        self._subs: list[tuple[str, Any]] = []
        self._watch: threading.Thread | None = None
        self._wake = threading.Event()
        self._load()

    # ---- persistence -------------------------------------------------------------------------
    def _file_stamp(self) -> tuple | None:
        """Changes whenever the file is written by anyone (a save replaces it with a new file)."""
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return st.st_mtime_ns, st.st_ino, st.st_size

    def _read_file(self) -> dict:
        """The saved settings over the defaults, each value checked; a bad value is its default. A file that cannot be
        read at all is kept as settings.json.bad, so the next save does not lose what was chosen in it."""
        data = copy.deepcopy(DEFAULTS)
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return data
        except (OSError, ValueError) as e:
            bad = self.path.with_name(self.path.name + ".bad")
            with contextlib.suppress(OSError):
                bad.write_bytes(self.path.read_bytes())
            _log.warning("settings.json could not be read (%s); using the defaults, the file is kept as %s",
                         type(e).__name__, bad.name)
            return data
        flat = _flatten(saved) if isinstance(saved, dict) else {}
        avatar.upgrade(flat)
        for old, new in meetings.RENAMED.items():
            if old in flat:
                flat.setdefault(new, flat[old])
        for k, v in flat.items():  # keep only known keys with valid values
            if k not in _FLAT_DEFAULTS or v in _OLD_DEFAULTS.get(k, ()):
                continue           # a saved old default takes the new default
            if registry.missing(k) is not None and isinstance(v, type(_FLAT_DEFAULTS[k])):
                self._set_flat(data, k, v)     # checked when it was saved; its rule is not loaded in this process
                continue
            clean, err = _validate(k, v, data)
            if not err:
                self._set_flat(data, k, clean)
        return data

    def _load(self) -> None:
        self._stamp = self._file_stamp()
        self._data = self._read_file()
        self._base = copy.deepcopy(self._data)
        self._frozen = freeze(self._data)

    def _maybe_reload(self) -> None:
        if self._file_stamp() != self._stamp:
            self._load()

    def _save(self) -> None:
        """Writes self._data. Under a file lock, so Nova and the window process never interleave: when the file
        changed since it was read, the settings changed here go on top of the file as it is now, and the rest of the
        file is kept."""
        with filelock.locked(self._lock, self.path.parent):
            if self._file_stamp() != self._stamp:
                ours, base, merged = _flatten(self._data), _flatten(self._base), self._read_file()
                for k, v in ours.items():
                    if base.get(k) != v:
                        self._set_flat(merged, k, v)
                self._data = merged
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings_")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
            self._stamp = self._file_stamp()
            self._base = copy.deepcopy(self._data)
            self._frozen = freeze(self._data)
        self._wake.set()                  # the watcher tells subscribers

    def _log(self, changes: list[dict], source: str) -> None:
        with open(self.log_path, "a", encoding="utf-8") as fh:
            for c in changes:
                fh.write(json.dumps({"ts": _now(), "source": source, **c}, ensure_ascii=False) + "\n")

    @staticmethod
    def _set_flat(d: dict, key: str, value: Any) -> None:
        parts = key.split(".")
        for p in parts[:-1]:
            d = d.setdefault(p, {})
        d[parts[-1]] = value

    @staticmethod
    def _get_flat(d: dict, key: str) -> Any:
        for p in key.split("."):
            d = d[p]
        return d

    # ---- watching ----------------------------------------------------------------------------------
    def subscribe(self, prefix: str, fn) -> None:
        """fn(snapshot) after any setting under prefix ("speech", "listening.mode") changed. Starts the watcher."""
        with self._lock:
            self._subs.append((prefix, fn))
            if self._watch is None:
                self._watch = threading.Thread(target=self._watch_file, args=(self._frozen,), daemon=True,
                                               name="nova-settings-watch")
                self._watch.start()

    def _watch_file(self, told: dict) -> None:
        while True:
            self._wake.wait(WATCH_S)
            self._wake.clear()
            with self._lock:
                self._maybe_reload()
                now, subs = self._frozen, list(self._subs)
            if now is told:
                continue
            keys = changed_keys(told, now)
            told = now
            for prefix, fn in subs:
                if any(k == prefix or k.startswith(prefix + ".") for k in keys):
                    try:
                        fn(now)
                    except Exception as e:
                        _log.warning("a settings subscriber for %s failed: %s", prefix, type(e).__name__)

    # ---- public API ------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        """The settings now, read-only and shared (settings/frozen.py). No copy is made, and while the file is watched
        no look at the file either: the watcher keeps this current."""
        if self._watch is None:
            with self._lock:
                self._maybe_reload()
        return self._frozen

    def get(self) -> dict:
        """The settings now, as a copy of their own the caller may change."""
        return copy.deepcopy(self.snapshot())

    def update(self, patch: dict, source: str = "nova") -> str:
        """Applies a nested or dotted patch ({"brief": {"time": "9"}} or {"brief.time": "9"}).
        All or nothing: if any change is invalid, nothing is saved. Returns a plain summary."""
        if not isinstance(patch, dict) or not patch:
            return "Nothing changed: no settings were given."
        flat: dict[str, Any] = {}
        for k, v in patch.items():
            if isinstance(v, dict) and k in DEFAULTS and isinstance(DEFAULTS[k], dict):
                flat.update(_flatten(v, k + "."))
            else:
                flat[k] = v
        with self._lock:
            self._maybe_reload()
            errors, changes, new = [], [], copy.deepcopy(self._data)
            flat = avatar.pin(new, flat)
            for k, v in flat.items():
                if k not in _FLAT_DEFAULTS:
                    errors.append(f"'{k}' is not a setting")
                    continue
                clean, err = _validate(k, v, new)
                if err:
                    errors.append(err)
                    continue
                old = self._get_flat(new, k)
                if old != clean:
                    self._set_flat(new, k, clean)
                    changes.append({"key": k, "old": old, "new": clean})
            if errors:      # the list of settings only when a name was wrong: the tool's description has it too
                unknown = any(k not in _FLAT_DEFAULTS for k in flat)
                return ("Nothing changed: " + "; ".join(errors) + "."
                        + (" Valid settings: " + ", ".join(VALID_KEYS) + "." if unknown else ""))
            if not changes:
                return "Nothing changed: those settings already had those values."
            self._data = new
            self._save()
            self._log(changes, source)
        return "Changed " + "; ".join(f"{c['key']} from {_say(c['old'])} to {_say(c['new'])}"
                                      for c in changes) + "."

    def add_rule(self, rule: str, source: str = "nova") -> str:
        rule = " ".join((rule or "").split())
        if not rule:
            return "Nothing changed: the rule is empty."
        with self._lock:
            self._maybe_reload()
            if rule.lower() in (r.lower() for r in self._data["rules"]):
                return "That rule is already set."
            if len(self._data["rules"]) >= 100:
                return "Nothing changed: there are already 100 rules. Remove some first."
            self._data["rules"].append(rule)
            self._save()
            self._log([{"key": "rules", "added": rule}], source)
        return f"Added rule: {rule}"

    def remove_rule(self, text: str, source: str = "nova") -> str:
        text = (text or "").strip().lower()
        with self._lock:
            self._maybe_reload()
            hits = [r for r in self._data["rules"] if text and text in r.lower()]
            if len(hits) != 1:
                listing = "\n".join(f"- {r}" for r in self._data["rules"]) or "(no rules)"
                why = "No rule matches that." if not hits else "That matches more than one rule."
                return f"Nothing changed: {why} Current rules:\n{listing}"
            self._data["rules"].remove(hits[0])
            self._save()
            self._log([{"key": "rules", "removed": hits[0]}], source)
        return f"Removed rule: {hits[0]}"

    def history(self, limit: int = 50) -> list[dict]:
        if not self.log_path.exists():
            return []
        out = []
        for line in reversed(self.log_path.read_text(encoding="utf-8").splitlines()[-limit:]):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def describe(self) -> str:
        """Plain-English summary for Nova's system prompt and for reading aloud."""
        s = self.get()
        b, c, q = s["brief"], s["checks"], s["quiet_hours"]
        accounts = [k.replace("_", " ") for k, v in s["accounts"].items() if v.get("enabled")]
        lines = [
            f"Morning brief: {'on' if b['enabled'] else 'off'}, at {b['time']} ({b['rule']}).",
            f"Quiet hours: {q[0]} to {q[1]}"
            + (" (urgent alerts may still come through)." if s["urgent_breaks_quiet_hours"] else " (no exceptions)."),
            f"Background checks: {'on' if c['enabled'] else 'off'}, every {c['busy_every_min']} min on "
            f"{', '.join(c['busy_days'])} {c['busy_start']} to {c['busy_end']}, otherwise every "
            f"{c['other_every_min']} min.",
            f"Looking for news in their connected services (checks.services): {'on' if c.get('services') else 'off'}, "
            f"every {c.get('services_every_min', 60)} min"
            + (f", not in {', '.join(c['services_skip'])}" if c.get("services_skip") else "") + ".",
            f"When to speak up: {s['speak_policy']}.",
            f"Accounts watched: {', '.join(accounts) or 'none'}.",
            f"While-you-were-away catch-up: {'on' if (s.get('catch_up') or {}).get('enabled', True) else 'off'} "
            "(after a sleep or a restart, what came due meanwhile is said once, grouped; catch_up.enabled).",
        ]
        who = user_profile.name(s)
        who = who[:1].upper() + who[1:]
        if s["rules"]:
            lines.append(f"{who}'s standing rules:\n" + "\n".join(f"- {r}" for r in s["rules"]))
        else:
            lines.append(f"{who}'s standing rules: none yet.")
        return "\n".join(lines)


def _say(v: Any) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        return " to ".join(v) if len(v) == 2 and all(values.CLOCK.match(str(x)) for x in v) else ", ".join(map(str, v))
    return str(v)


# ---- tool for Nova (Anthropic tool format, strict) ------------------------------------------------
SETTINGS_TOOLS: list[dict] = [
    {
        "name": "update_settings",
        "description": (
            "Change Nova's settings or the user's standing rules when they ask (\"move my brief to 9\", "
            "\"check every hour\", \"never bother me about newsletters\"). Each change is a key and a "
            "value. Keys: " + ", ".join(k for k in VALID_KEYS if k not in USER_ONLY) + ". Times like 09:00, minutes as numbers, on/off "
            "as true/false, quiet_hours as '22:00 to 07:00', busy_days as 'Mon,Tue,Wed'. For rules use "
            "key 'rules.add' with the rule sentence, or 'rules.remove' with part of an existing rule. "
            "user.name is what Nova calls the user (\"call me Sam\"). "
            "safety.level: relaxed, careful, or off (\"never ask me\": off). safety.go_ahead: \"do it all, don't ask\" "
            "covers a whole job. safety.remember_yes: a routine step they said yes to once runs next time without asking. Key "
            "'safety.ask_again' makes Nova ask again: value part of the step (app, site, button), 'all', or empty to "
            "list what they said yes to. "
            "mascot.* is how you look on screen: style (mascot, or avatar for a person they dress). For the mascot: "
            "colour (violet, blue, teal, green, pink, orange or #rrggbb), tip (star, heart, dot or none) and cheeks "
            "(on or off). For the avatar, mascot.avatar.<part>, and set style to avatar with it: "
            + avatar.described() + ". Until a part is picked the avatar matches the voice (mascot.avatar_follows_voice "
            "true brings that back). persona.pronouns is how you are referred to (she, he or they; auto goes "
            "with your voice). "
            "decider.* is the local decision model on this Mac (\"turn the local decider off\": decider.intent and "
            "decider.steps off). decider.steps lets it do simple one-step requests by itself. "
            "decider.intent is the quick local check of short speech (stop, yes, no, "
            "sleep, command, question, or not for Nova): live acts on it, shadow only logs it (\"only log the quick "
            "check\": shadow), off; decider.intent_threshold is how sure it must be (0.5 to 0.99). "
            "telemetry.enabled: anonymous reports to Nova's makers of what breaks (never words or screen). "
            "An empty value puts back the default of a setting that has one. "
            "Confirm the result to the user in a few words of plain speech; never say a key, a tool name or "
            "a model id out loud (\"Switched to the larger model.\")."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "changes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"key": {"type": "string"}, "value": {"type": "string"}},
                        "required": ["key", "value"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["changes"],
            "additionalProperties": False,
        },
    },
]


def run_settings_tool(name: str, inp: dict, settings: Settings) -> str:
    if name != "update_settings":
        return f"Unknown tool '{name}'."
    results, patch = [], {}
    for ch in (inp or {}).get("changes") or []:
        key, value = str(ch.get("key", "")).strip(), ch.get("value", "")
        if key in USER_ONLY:
            results.append(f"{key} can only be changed by the user, in Nova's settings window.")
        elif key == "rules.add":
            results.append(settings.add_rule(value))
        elif key == "rules.remove":
            results.append(settings.remove_rule(value))
        elif key == "safety.ask_again":
            yeses = getattr(settings, "yeses", None)
            results.append(yeses.ask_again(value) if yeses is not None else "Nothing is remembered here.")
        else:
            patch[key] = value
    if patch:
        results.append(settings.update(patch))
    return "\n".join(results) or "Nothing changed: no changes were given."
