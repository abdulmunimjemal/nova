"""Nova's settings: every rule and schedule, with safe defaults, validation and a change log.

Stored as JSON at ~/Library/Application Support/Nova/settings.json. The user changes them by voice
("Hey Nova, move my brief to 9") through the update_settings tool, or in the Nova window.
Each change is appended to settings-changes.jsonl with a timestamp and where it came from.
The file is re-read when another process (the UI) changes it.
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from novakit.core import paths
from novakit.brain import providers
from novakit.brain.providers import http
from novakit.hands import pointer
from novakit.safety import remembered


DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

DEFAULTS: dict[str, Any] = {
    "brief": {
        "enabled": True,
        "time": "08:30",
        "rule": ("at brief time if the laptop is open and in use, otherwise the first time the laptop "
                 "is used after that time; at most once a day"),
    },
    "quiet_hours": ["22:00", "07:00"],
    "stay_awake_min": 3,
    "compact_at_tokens": 60000,
    "urgent_breaks_quiet_hours": True,
    "checks": {
        "enabled": True,
        "busy_days": ["Mon", "Tue", "Wed", "Thu", "Fri"],
        "busy_start": "09:00",
        "busy_end": "19:00",
        "busy_every_min": 30,
        "other_every_min": 120,
        "style": "balanced",       # how much the checks tell: quiet | balanced | eager
        # what is new in the services the user connected to their own agent (novakit/integrations/services.py), read-only.
        # Off until the user wants it: it runs their coding agent, on their plan
        "services": False,
        "services_every_min": 60,
        "services_skip": [],       # services to leave alone
    },
    "speak_policy": ("speak only if urgent; never during a call or meeting; otherwise notification "
                     "plus mascot"),
    "accounts": {
        "google": {"enabled": True, "config_dir": "~/.config/gws"},     # more accounts: ~/.config/gws-NAME
        "slack": {"enabled": False, "token_file": "~/.config/voice-assistant/keys/slack"},
        "notion": {"enabled": False, "token_file": "~/.config/voice-assistant/keys/notion"},
    },
    "rules": [],
    "model": "claude-opus-5-5",
    # The model for briefs, checks, reflection and compaction. Empty = the provider's fast model (background_model()
    # below). A Mac that saved a model here keeps it.
    "background_model": "",
    "learning": {
        "reflect_after_sessions": True,
        "min_user_messages": 1,     # one line ("my test is on Friday") is worth remembering
        "reflect_wait_ms": 150,     # the most a conversation's first reply waits for a reflection still running
        "update_check": True,       # a second small call when a new memory may replace an older one (memory design 4.2a)
    },
    # What Nova knows about the person (novakit/brain/memory/memory.py, docs/design/memory.md).
    "memory": {
        "active_tokens": 1500,      # what is always in the prompt about the person; the rest comes back when it bears
    },
    # The safety gate (novakit/safety). confirmations off: whatever would ask runs, except quitting and closing
    # (and signing), which always ask. risk_check "model": a fast model scores each action that can change
    # something (risk_model, empty = the fast model), with the offline word check as floor and fallback;
    # "offline": the word check only. Thresholds are Freefall's.
    "safety": {
        "level": "relaxed",           # relaxed (what the user asked for runs), careful (every risky step asks), off
        "confirmations": True,
        "remember_yes": True,         # a step they said yes to once runs next time (novakit/safety/remembered.py)
        "go_ahead": True,             # "do it all, don't ask" covers the whole job (novakit/brain/go_ahead.py)
        "risk_check": "model",
        "risk_model": "",
        "risk_threshold": 0.6,
        "risk_timeout_s": 2.5,
        "raw_coordinates_strict": True,
        "stale_frame_check": True,
    },
    # Task history (novakit/brain/memory/history.py): the six clocks per action and the History view. Typed text is kept only
    # as its length unless keep_typed_text is on.
    "history": {"enabled": True, "keep_tasks": 200, "keep_typed_text": False},
    # MCP server (novakit/integrations/mcp_server.py): other agents use Nova's screen through the same verbs as Freefall's.
    # 127.0.0.1 only, bearer token (Keychain NOVA_MCP_TOKEN). mode: dry-run (nothing runs), guide (never
    # acts), drive (real input through the safety gate; needs drive_consent, which only the user can set).
    "mcp": {"enabled": False, "port": 8766, "mode": "dry-run", "drive_consent": False},
    # Pointer lane (novakit/hands/pointer.py): a grounding model does the mouse work for one short instruction.
    # grounder: off, dexter (a dexter-server at url) or model (a vision model, model = vendor:model).
    "pointer": {"grounder": "off", "url": "", "model": "", "max_seconds": 20, "max_presses": 2,
                "guard_box": "", "allow_cleartext": False},
    # Which company runs Nova's brain (novakit/brain/providers/). "anthropic" keeps the original path. Others:
    # openai, gemini, openrouter, chatgpt, openai-compatible (any other server: base_url, and a key if it needs one).
    # model empty = that provider's default; background_model empty = model; base_url empty = the
    # company's own API; effort and think only for providers that take them.
    # OpenRouter only: sort picks the serving company (latency, throughput, price, default = OpenRouter's own, or
    # auto = latency except Claude models, which keep OpenRouter's sticky routing so their prompt cache is hit);
    # reasoning overrides the learned reasoning mode (off, minimal, low, medium, high, omit), for every model
    # ("minimal") or per model ("anthropic/claude-opus-5.5=minimal, x/y=off"); empty = learned automatically.
    "provider": {"name": "anthropic", "model": "", "background_model": "", "base_url": "", "effort": "",
                 "think": False, "sort": "auto", "reasoning": ""},
    # API keys live in the macOS Keychain (service "Nova"); key files stay as the fallback.
    # services: the Keychain entries keys are read from, in order, comma separated ("Nova, Nova-backup"). Nova reads
    # an Anthropic key saved under another entry where it is, so a key never has to be copied.
    "keys": {"keychain": True, "services": "Nova"},
    # Live mode (novakit/voice/live/): one always-on speech-to-speech session that hears and sees and runs Nova's tools.
    # provider: off, gemini (Gemini Live), openai (OpenAI Realtime), xai (Grok Voice), azure (Azure Voice Live,
    # base_url = the resource) or compatible (any OpenAI Realtime server: base_url and model). model empty =
    # the provider's default (gemini-4-live, gpt-realtime-2.1, grok-voice-3.0). voice empty = the provider's
    # default voice. silence_ms ends a turn (Freefall 300).
    # check_provider/check_model: the yes/no verifier; empty = the brain's own client and background model.
    "live": {"provider": "off", "model": "", "voice": "", "speak": True, "silence_ms": 300, "base_url": "",
             "check_provider": "", "check_model": ""},
    # Signed updates (novakit/setup/update.py). check_daily is opt-in, as in Freefall. source: a folder on this Mac, a
    # file:// or an https:// address holding nova-update.json; empty = DATA/updates/feed.
    "updates": {"check_daily": False, "source": ""},
}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{2,80}$")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_time(value: Any) -> str | None:
    """'9' -> '09:00', '9:5' -> None, '21:30' -> '21:30', '9pm' -> '21:00', '8.30am' -> '08:30'."""
    s = str(value).strip().lower().replace(".", ":").replace(" ", "")
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?(am|pm)?$", s)
    if not m:
        return None
    h, mins, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm:
        if not 1 <= h <= 12:
            return None
        h = (h % 12) + (12 if ampm == "pm" else 0)
    t = f"{h:02d}:{mins:02d}"
    return t if _TIME_RE.match(t) else None


FAST_MODEL = "claude-haiku-5-5"      # Anthropic's fast model (fast_model.model's default)


def background_model(cfg: dict | None) -> str:
    """The model for briefs, checks, reflection and compaction: the background_model setting when one is saved,
    else the provider's fast model (fast_model.model on Anthropic, the provider's default model elsewhere, whose
    clients use provider.background_model anyway)."""
    cfg = cfg or {}
    explicit = str(cfg.get("background_model") or "").strip()
    if explicit:
        return explicit
    vendor = str((cfg.get("provider") or {}).get("name") or "anthropic").strip().lower()
    if vendor == "anthropic":
        return str((cfg.get("fast_model") or {}).get("model") or "").strip() or FAST_MODEL
    try:
        return providers.DEFAULT_MODELS.get(vendor) or FAST_MODEL
    except Exception:
        return FAST_MODEL


def _flatten(d: dict, prefix: str = "") -> dict[str, Any]:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        else:
            out[key] = v
    return out


# Hearing (speech.*), speaking (voice.*) and keyboard shortcuts (hotkeys.*): novakit/settings/speech.py.
from novakit.settings import speech as _speech_settings  # noqa: E402
DEFAULTS.update(_speech_settings.DEFAULTS)
# Screen tasks, quick checks, capture and privacy (screen_tasks.*, fast_model.*, capture.*, privacy.*).
from novakit.settings import screen as _screen_settings  # noqa: E402
DEFAULTS.update(_screen_settings.DEFAULTS)
# The model's drawings and the on-screen companion (drawing.*, companion.*).
from novakit.settings import drawing as _drawing_settings  # noqa: E402
DEFAULTS.update(_drawing_settings.DEFAULTS)
# Nova's hands: input mode, pointer tolerance, coordinate grid, Esc (hands.*).
from novakit.settings import hands as _hands_settings  # noqa: E402
DEFAULTS.update(_hands_settings.DEFAULTS)
# Where the user is: this Mac's location, a manual city, or the time zone (location.*).
from novakit.assistant import location as _location_settings  # noqa: E402
DEFAULTS.update(_location_settings.DEFAULTS)
# Everyday conversation style and the model's built-in web search (chat.*, web_search.*).
from novakit.settings import chat as _chat_settings  # noqa: E402
DEFAULTS.update(_chat_settings.DEFAULTS)
# The bridge to the user's other agents, Hermes and OpenClaw (agents.*): novakit/settings/agents.py.
from novakit.settings import agents as _agents_settings  # noqa: E402
DEFAULTS.update(_agents_settings.DEFAULTS)
# The "while you were away" catch-up after a sleep or a restart (catch_up.*): novakit/settings/catchup.py.
from novakit.settings import catchup as _catchup_settings  # noqa: E402
DEFAULTS.update(_catchup_settings.DEFAULTS)
from novakit.settings import meetings as _meetings_settings  # noqa: E402
DEFAULTS.update(_meetings_settings.DEFAULTS)
# The smart model for hard questions (think_hard): novakit/brain/think.py.
from novakit.brain import think as _think  # noqa: E402
DEFAULTS["smart_model"] = {"model": _think.SMART_MODEL}
# The router (novakit/brain/decide/road.py): a decision model picks the road of each request, the quick one, the
# fast model or the smart model. router.mode: live, compare (only logged) or off.
from novakit.brain.decide import road as _road  # noqa: E402
DEFAULTS["router"] = dict(_road.DEFAULTS)
# The local decision model beside the router (decider.*): novakit/settings/decider.py, novakit/brain/decide/local.py.
from novakit.settings import decider as _decider_settings  # noqa: E402
DEFAULTS.update(_decider_settings.DEFAULTS)

# The first-run setup (setup.*): novakit/settings/setup.py.
from novakit.settings import setup as _setup_settings  # noqa: E402
DEFAULTS.update(_setup_settings.DEFAULTS)
# Who the user is and what Nova calls them (user.*): novakit/core/user.py.
from novakit.core import user as _user_profile  # noqa: E402
DEFAULTS.update(_user_profile.DEFAULTS)

VALID_KEYS = tuple(_flatten(DEFAULTS))
# Defaults that changed: every key is saved, so a value equal to the old default was never chosen by anyone
# and takes the new one (screen tasks had a 120 s limit, coding agent jobs 300 s; now no limit and an hour).
_OLD_DEFAULTS = {"screen_tasks.max_seconds": 120, "agents.delegate_timeout_s": 300,
                 # one decision model, d1, since 19 Dec 2026; it is surer of a stop than the older ones were
                 "decider.model": _decider_settings.OLD_MODELS, "decider.intent_model": _decider_settings.OLD_MODELS,
                 "decider.intent_threshold": 0.7,
                 # the default for one day, until work could begin while the user still talks
                 "speech.act_early": "instant", "meetings.apps": _meetings_settings.OLD_APPS}


def _validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """(clean value, error). Coerces strings from voice ('true', '45', '9am') to the right type."""
    default = _flatten(DEFAULTS)[key]
    leaf = key.rsplit(".", 1)[-1]
    if key == "smart_model.model":
        return _think.validate(key, value)
    if key.startswith("router."):
        return _road.validate(key, value)
    if key == "checks.style":
        s = {"less": "quiet", "minimal": "quiet", "silent": "quiet", "normal": "balanced", "default": "balanced",
             "more": "eager", "everything": "eager", "all": "eager"}.get(str(value).strip().lower(),
                                                                   str(value).strip().lower())
        return (s, None) if s in ("quiet", "balanced", "eager") else (None, "checks.style must be quiet, balanced or eager.")
    if key == "keys.services":
        names = [n.strip() for n in str(value or "").split(",") if n.strip()]
        if not names or any(not re.fullmatch(r"[A-Za-z0-9 ._-]{1,40}", n) for n in names):
            return None, "keys.services must be Keychain entry names separated by commas, like: Nova, Nova-backup."
        return ", ".join(dict.fromkeys(names)), None
    if _speech_settings.owns(key):
        return _speech_settings.validate(key, value, current)
    if _screen_settings.owns(key):
        return _screen_settings.validate(key, value, current)
    if _drawing_settings.owns(key):
        return _drawing_settings.validate(key, value, current)
    if _hands_settings.owns(key):
        return _hands_settings.validate(key, value, current)
    if _location_settings.owns(key):
        return _location_settings.validate(key, value, current)
    if _chat_settings.owns(key):
        return _chat_settings.validate(key, value, current)
    if _agents_settings.owns(key):
        return _agents_settings.validate(key, value, current)
    if _catchup_settings.owns(key):
        return _catchup_settings.validate(key, value, current)
    if _meetings_settings.owns(key):
        return _meetings_settings.validate(key, value, current)
    if _setup_settings.owns(key):
        return _setup_settings.validate(key, value, current)
    if _decider_settings.owns(key):
        return _decider_settings.validate(key, value, current)
    if _user_profile.owns(key):
        return _user_profile.validate(key, value, current)
    if key.startswith("live."):
        return _validate_live(leaf, value)
    if leaf in ("time", "busy_start", "busy_end"):
        t = normalize_time(value)
        return (t, None) if t else (None, f"{key} must be a time like 08:30.")
    if key == "quiet_hours":
        if isinstance(value, str):
            value = [p for p in re.split(r"\s*(?:-|to|,|until)\s*", value.strip()) if p]
        if not isinstance(value, list) or len(value) != 2:
            return None, "quiet_hours needs a start and an end, like 22:00 to 07:00."
        ts = [normalize_time(v) for v in value]
        return (ts, None) if all(ts) else (None, "quiet_hours needs two times, like 22:00 to 07:00.")
    if key == "checks.busy_days":
        if isinstance(value, str):
            value = [v for v in re.split(r"[,\s]+", value) if v]
        days = []
        for v in value if isinstance(value, list) else []:
            d = str(v).strip()[:3].title()
            if d not in DAYS:
                return None, f"Unknown day '{v}'. Use Mon, Tue, Wed, Thu, Fri, Sat or Sun."
            if d not in days:
                days.append(d)
        return (days, None) if days else (None, "busy_days needs at least one day.")
    if key == "checks.services_skip":
        names = [str(v).strip() for v in (value if isinstance(value, list) else re.split(r"\s*[,;]\s*", str(value or "")))]
        names = list(dict.fromkeys(n for n in names if n and n.lower() != "none"))
        ok = len(names) <= 50 and all(len(n) <= 60 for n in names)
        return (names, None) if ok else (None, "checks.services_skip takes up to 50 names of services.")
    if key in ("checks.busy_every_min", "checks.other_every_min", "checks.services_every_min"):
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            return None, f"{key} must be a number of minutes."
        return (n, None) if 5 <= n <= 1440 else (None, f"{key} must be between 5 and 1440 minutes.")
    if key == "stay_awake_min":
        try:
            n = float(str(value).split()[0])
        except (TypeError, ValueError, IndexError):
            return None, "stay_awake_min must be a number of minutes."
        return (n, None) if 0.25 <= n <= 240 else (None, "stay_awake_min must be between 0.25 and 240 minutes.")
    if key == "compact_at_tokens":
        try:
            n = int(float(str(value).replace(",", "").replace("k", "000")))
        except (TypeError, ValueError):
            return None, "compact_at_tokens must be a number of tokens."
        return (n, None) if 10_000 <= n <= 400_000 else (None, "compact_at_tokens must be between 10000 and 400000.")
    if key == "history.keep_tasks":
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            return None, f"{key} must be a whole number."
        return (n, None) if 10 <= n <= 2000 else (None, f"{key} must be between 10 and 2000.")
    if key == "learning.min_user_messages":
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            return None, f"{key} must be a whole number."
        return (n, None) if 0 <= n <= 50 else (None, f"{key} must be between 0 and 50.")
    if key == "memory.active_tokens":
        try:
            n = int(float(str(value).replace(",", "").replace("k", "000")))
        except (TypeError, ValueError):
            return None, f"{key} must be a number of tokens."
        return (n, None) if 300 <= n <= 8000 else (None, f"{key} must be between 300 and 8000.")
    if key == "learning.reflect_wait_ms":
        try:
            n = int(float(str(value).lower().replace("ms", "").strip()))
        except (TypeError, ValueError):
            return None, f"{key} must be a number of milliseconds."
        return (n, None) if 0 <= n <= 1000 else (None, f"{key} must be between 0 and 1000 milliseconds.")
    if key == "safety.level":
        s = " ".join(str(value).strip().lower().split())
        s = {"relax": "relaxed", "normal": "relaxed", "default": "relaxed", "loose": "relaxed", "strict": "careful",
             "safe": "careful", "cautious": "careful", "none": "off", "no": "off", "never": "off",
             "disabled": "off"}.get(s, s)
        return (s, None) if s in ("relaxed", "careful", "off") else \
            (None, "safety.level must be relaxed, careful or off.")
    if key == "safety.risk_check":
        s = str(value).strip().lower()
        return (s, None) if s in ("model", "offline") else (None, "safety.risk_check must be model or offline.")
    if key == "safety.risk_model":
        s = str(value).strip()
        if s.lower() in ("", "default", "fast", "none"):
            return "", None
        return (s, None) if _MODEL_RE.match(s) else (None, f"'{s}' does not look like a model id.")
    if key in ("safety.risk_threshold", "safety.risk_timeout_s"):
        try:
            n = float(str(value).strip().rstrip("s"))
        except (TypeError, ValueError):
            return None, f"{key} must be a number."
        lo, hi = (0.05, 1.0) if key == "safety.risk_threshold" else (0.5, 10.0)
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    if key in ("model", "background_model"):
        s = str(value).strip()
        if key == "background_model" and s.lower() in ("", "default", "fast", "the fast model", "auto"):
            return "", None                    # the provider's fast model
        return (s, None) if _MODEL_RE.match(s) else (None, f"'{s}' does not look like a model id.")
    if key == "mcp.port":
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            return None, "mcp.port must be a port number."
        return (n, None) if 1024 <= n <= 65535 else (None, "mcp.port must be between 1024 and 65535.")
    if key == "mcp.mode":
        s = str(value).strip().lower().replace("_", "-").replace(" ", "-")
        s = {"dryrun": "dry-run"}.get(s, s)
        return (s, None) if s in ("dry-run", "guide", "drive") else (None, "mcp.mode must be dry-run, guide or drive.")
    if key == "pointer.grounder":
        s = str(value).strip().lower()
        return (s, None) if s in ("off", "dexter", "model") else (None, "pointer.grounder must be off, dexter or model.")
    if key == "pointer.url":
        s = str(value).strip()
        if s:
            try:
                pointer.check_url(s)
            except ValueError as e:
                return None, f"pointer.url: {e}"
        return s, None
    if key == "pointer.model":
        s = str(value).strip()
        if s and not re.match(r"^[a-z][a-z0-9\-]{1,30}:[A-Za-z0-9._:/\-]{1,120}$", s):
            return None, "pointer.model must be vendor:model, like openrouter:google/gemini-3.1-flash-lite."
        return s, None
    if key in ("pointer.max_seconds", "pointer.max_presses"):
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            return None, f"{key} must be a whole number."
        lo, hi = (1, 120) if key == "pointer.max_seconds" else (1, 10)
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    if key == "pointer.guard_box":
        s = str(value).replace(" ", "")
        if s and not re.match(r"^-?\d+,-?\d+,-?\d+,-?\d+$", s):
            return None, "pointer.guard_box must be x0,y0,x1,y1 or empty."
        return s, None
    if key.startswith("provider.") and leaf != "think":
        return _validate_provider(leaf, value)
    if key == "updates.source":
        s = str(value if value is not None else "").strip()
        if s and not (s.lower().startswith(("https://", "file://")) or s.startswith(("/", "~"))):
            return None, "updates.source must be a folder like ~/Nova-updates, a file:// or https:// address, or empty."
        return (s, None) if len(s) <= 1000 else (None, "updates.source is too long (keep it under 1000 characters).")
    if key == "rules":
        if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
            return None, "rules must be a list of sentences."
        return [r.strip() for r in value if r.strip()], None
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value, None
        s = str(value).strip().lower()
        if s in ("true", "yes", "on", "1", "enable", "enabled"):
            return True, None
        if s in ("false", "no", "off", "0", "disable", "disabled"):
            return False, None
        return None, f"{key} must be on or off."
    if isinstance(default, str):
        s = str(value).strip()
        if not s:
            return None, f"{key} cannot be empty."
        if len(s) > 1000:
            return None, f"{key} is too long (keep it under 1000 characters)."
        return s, None
    return None, f"{key} cannot be changed this way."


_PROVIDERS = ("anthropic", "openai", "gemini", "openrouter", "chatgpt", "openai-compatible", "demo")   # demo: novakit/brain/providers/demo.py
_PROVIDER_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}$")


def _validate_provider(leaf: str, value: Any) -> tuple[Any, str | None]:
    s = str(value if value is not None else "").strip()
    if leaf == "name":
        n = providers.canonical(s)
        return (n, None) if n in _PROVIDERS else (None, f"provider.name must be one of: {', '.join(_PROVIDERS)}.")
    if leaf in ("model", "background_model"):
        return (s, None) if not s or _PROVIDER_MODEL_RE.match(s) else (None, f"'{s}' does not look like a model id.")
    if leaf == "base_url":
        if not s:
            return "", None
        try:
            http.check_base_url("provider", s)
        except ValueError as e:
            return None, str(e)
        except ImportError:
            pass
        return s.rstrip("/"), None
    if leaf == "effort":
        s = s.lower()
        ok = ("", "none", "minimal", "low", "medium", "high", "xhigh")
        return (s, None) if s in ok else (None, "provider.effort must be empty, none, minimal, low, medium, high or xhigh.")
    if leaf == "sort":
        s = s.lower() or "default"
        s = {"fastest": "latency", "speed": "latency", "cheapest": "price", "none": "default", "off": "default"}.get(s, s)
        ok = ("auto", "latency", "throughput", "price", "default")
        return (s, None) if s in ok else (None, "provider.sort must be auto, latency, throughput, price or default.")
    if leaf == "reasoning":
        return _validate_reasoning(s)
    return None, f"provider.{leaf} cannot be changed this way."


_REASONING_MODES = ("off", "minimal", "low", "medium", "high", "omit")


def _validate_reasoning(s: str) -> tuple[Any, str | None]:
    """provider.reasoning: empty (learned), one mode for every model, or "model=mode" pairs with commas."""
    s = s.lower()
    if s in ("", "auto", "default"):
        return "", None
    bad = "provider.reasoning must be empty, a mode (off, minimal, low, medium, high, omit) or model=mode pairs."
    out = []
    for part in (x.strip() for x in s.split(",")):
        if not part:
            continue
        model, eq, mode = part.rpartition("=")
        model, mode = model.strip(), mode.strip()
        if mode not in _REASONING_MODES or (eq and not _PROVIDER_MODEL_RE.match(model)):
            return None, bad
        out.append(f"{model}={mode}" if eq else mode)
    if len(out) > 40 or sum(1 for x in out if "=" not in x) > 1:
        return None, bad
    return ", ".join(out), None


_LIVE_PROVIDERS = {"off": "off", "none": "off", "gemini": "gemini", "gemini-live": "gemini", "google": "gemini",
                   "openai": "openai", "openai-realtime": "openai", "realtime": "openai", "xai": "xai",
                   "grok": "xai", "azure": "azure", "azure-voice-live": "azure", "compatible": "compatible",
                   "openai-compatible": "compatible"}
_LIVE_TEXT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,80}$")


def _validate_live(leaf: str, value: Any) -> tuple[Any, str | None]:
    """Live mode settings (novakit/voice/live/)."""
    if leaf == "speak":
        s = str(value).strip().lower()
        if isinstance(value, bool):
            return value, None
        if s in ("true", "yes", "on", "1"):
            return True, None
        if s in ("false", "no", "off", "0"):
            return False, None
        return None, "live.speak must be on or off."
    if leaf == "silence_ms":
        try:
            n = int(float(str(value).split()[0]))
        except (TypeError, ValueError, IndexError):
            return None, "live.silence_ms must be a number of milliseconds."
        return (n, None) if 100 <= n <= 3000 else (None, "live.silence_ms must be between 100 and 3000.")
    s = str(value if value is not None else "").strip()
    if leaf == "provider":
        p = _LIVE_PROVIDERS.get(s.lower())
        return (p, None) if p else (None, "live.provider must be off, gemini, openai, xai, azure or compatible.")
    if leaf == "base_url":
        if not s:
            return "", None
        if not re.match(r"^https://[^\s@/]+(/[^\s@]*)?$", s):
            return None, "live.base_url must be an https:// address without credentials."
        return s.rstrip("/"), None
    if leaf in ("model", "voice", "check_provider", "check_model"):
        return (s, None) if not s or _LIVE_TEXT_RE.match(s) else (None, f"'{s}' is not a valid live.{leaf}.")
    return None, f"live.{leaf} cannot be changed this way."


class Settings:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.DATA / "settings.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path = self.path.with_name(self.path.stem + "-changes.jsonl")
        self.yeses = remembered.Yeses(self.path.with_name(self.path.stem + "-yeses.json"))
        self._lock = threading.RLock()
        self._data: dict = {}
        self._mtime: float | None = None
        self._load()

    # ---- persistence -------------------------------------------------------------------------
    def _load(self) -> None:
        data = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
            flat = _flatten(saved) if isinstance(saved, dict) else {}
            for old, new in _meetings_settings.RENAMED.items():
                if old in flat:
                    flat.setdefault(new, flat[old])
            for k, v in flat.items():  # keep only known keys with valid values
                old = _OLD_DEFAULTS.get(k)
                if old is not None and (v in old if isinstance(old, tuple) else v == old):
                    continue           # a saved old default takes the new default
                if k in VALID_KEYS:
                    clean, err = _validate(k, v, data)
                    if not err:
                        self._set_flat(data, k, clean)
            if isinstance(saved, dict) and isinstance(saved.get("rules"), list):
                data["rules"] = [r for r in saved["rules"] if isinstance(r, str) and r.strip()]
        self._data = data
        self._mtime = self.path.stat().st_mtime if self.path.exists() else None

    def _maybe_reload(self) -> None:
        m = self.path.stat().st_mtime if self.path.exists() else None
        if m != self._mtime:
            self._load()

    def _save(self) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings_")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self._data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)
        self._mtime = self.path.stat().st_mtime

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

    # ---- public API ------------------------------------------------------------------------------
    def get(self) -> dict:
        with self._lock:
            self._maybe_reload()
            return copy.deepcopy(self._data)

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
            for k, v in flat.items():
                if k not in VALID_KEYS:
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
            if errors:
                return ("Nothing changed: " + "; ".join(errors) + ". Valid settings: "
                        + ", ".join(VALID_KEYS) + ".")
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
            f"Chat style (when they are just talking): {(s.get('chat') or {}).get('style') or ''}",
        ]
        who = _user_profile.name(s)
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
        return " to ".join(v) if len(v) == 2 and all(_TIME_RE.match(str(x)) for x in v) else ", ".join(map(str, v))
    return str(v)


# ---- tool for Nova (Anthropic tool format, strict) ------------------------------------------------
SETTINGS_TOOLS: list[dict] = [
    {
        "name": "update_settings",
        "description": (
            "Change Nova's settings or the user's standing rules when they ask (\"move my brief to 9\", "
            "\"check every hour\", \"never bother me about newsletters\"). Each change is a key and a "
            "value. Keys: " + ", ".join(VALID_KEYS) + ". Times like 09:00, minutes as numbers, on/off "
            "as true/false, quiet_hours as '22:00 to 07:00', busy_days as 'Mon,Tue,Wed'. For rules use "
            "key 'rules.add' with the rule sentence, or 'rules.remove' with part of an existing rule. "
            "user.name is what Nova calls the user (\"call me Sam\"). "
            "safety.level: relaxed, careful, or off (\"never ask me\": off). safety.go_ahead: \"do it all, don't ask\" "
            "covers a whole job. safety.remember_yes: a routine step they said yes to once runs next time without asking. Key "
            "'safety.ask_again' makes Nova ask again: value part of the step (app, site, button), 'all', or empty to "
            "list what they said yes to. "
            "decider.* is the local decision model on this Mac (\"turn the local decider off\": decider.mode, "
            "decider.intent and decider.steps off). decider.steps lets it do simple one-step requests by itself. "
            "decider.intent is the quick local check of short speech (stop, yes, no, "
            "sleep, command, question, or not for Nova): live acts on it, shadow only logs it (\"only log the quick "
            "check\": shadow), off; decider.intent_threshold is how sure it must be (0.5 to 0.99). "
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
        if key == "rules.add":
            results.append(settings.add_rule(value))
        elif key == "rules.remove":
            results.append(settings.remove_rule(value))
        elif key == "safety.ask_again":
            results.append(settings.yeses.ask_again(value))
        else:
            patch[key] = value
    if patch:
        results.append(settings.update(patch))
    return "\n".join(results) or "Nothing changed: no changes were given."
