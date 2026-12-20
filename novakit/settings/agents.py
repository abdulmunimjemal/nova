"""Settings for Nova's bridge to the user's other personal agents (merged into settings.DEFAULTS).

agents.hermes.*     Hermes Agent: on or off, its home folder (empty = found on its own: HERMES_HOME or ~/.hermes), and
                    and how Nova uses what it knows: keep_updated (the default since 16 Dec: import, then re-read
                    new knowledge, read-only; setup asks nothing), once (import once), separate (nothing), or ask
                    (nothing imported until the user answers)
agents.openclaw.*   the same for OpenClaw, plus which of its agents a handed-over job goes to
agents.share        import (Nova only reads them; the default), both (Nova also writes what it learns into their
                    memory files, opt-in) or off
agents.share_kinds  what is shared: user (who they are), people, projects, corrections (name spellings), nova (Nova's
                    own lessons, off by default)
agents.import_notes the other agent's own notes file (Hermes MEMORY.md, OpenClaw MEMORY.md): classify (only lines
                    about the user, their people or projects), all, or off
agents.import_skills own (skills that agent or the user made, not the ones it ships with), all, or off
agents.poll_seconds how often Nova looks for changes in their files (a cheap file-date check)
agents.never_share  words that keep an entry from being shared (screen, typed text, keys)
agents.ask.*        handing a long job to another agent: on or off, the time limit and its step limit
agents.delegate     ask_agent: hand what Nova's own tools cannot do (code, scripts, shell and file jobs, deep
                    questions) to the user's own Claude Code or Codex (novakit/integrations/delegate.py); on
agents.delegate_prefer   auto (Claude Code, then Codex), claude or codex
agents.delegate_timeout_s the time limit of one job in seconds, from when it starts running, review included
                    (3600, an hour; 30 up to 14400, four hours)
agents.delegate_can_edit  off (read-only, the default) or on (the agent may change files in the named project);
                    a safety setting, changed only in the user's own words
agents.build_jobs   on (the default) or off: ask_agent mode build, where the agent makes something (a deck, a
                    document, a script, a small app) in a fresh work folder, may create files and run commands
                    there, and a review pass checks the result; a safety setting, changed only in the user's own
                    words
agents.work_dir     where build jobs get their folders: empty means ~/Documents/Nova Work; never the disk root,
                    the home folder itself or a system folder
agents.max_parallel_jobs  how many agent jobs run at once (4; 1 to 8); more wait in a queue
agents.review_rounds      review and fix rounds after a build job (1; 0 means no review, up to 3)
agents.actions      agent_action: do things in the services the user connected to Claude Code through MCP (Notion,
                    GitHub, Slack...), limited to the servers named for each action; on (needs agents.delegate on)
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any
from novakit.settings.values import on_off

KINDS = ("user", "people", "projects", "corrections", "nova")
NEVER_SHARE = ["password", "passcode", "api key", "token", "secret", "screen", "screenshot", "typed"]

DEFAULTS: dict[str, Any] = {
    "agents": {
        "hermes": {"enabled": True, "home": "", "mode": "keep_updated"},
        "openclaw": {"enabled": True, "home": "", "agent_id": "main", "mode": "keep_updated"},
        "share": "import",
        "share_kinds": ["user", "people", "projects", "corrections"],
        "import_notes": "classify",
        "import_skills": "own",
        "poll_seconds": 60,
        "never_share": list(NEVER_SHARE),
        "ask": {"enabled": True, "max_minutes": 20, "max_turns": 60},
        "delegate": True,
        "delegate_prefer": "auto",
        "delegate_timeout_s": 3600,
        "delegate_can_edit": False,
        "build_jobs": True,
        "work_dir": "",
        "max_parallel_jobs": 4,
        "review_rounds": 1,
        "actions": True,
    },
}

_CHOICES = {
    "agents.share": ("both", "import", "off"),
    "agents.import_notes": ("classify", "all", "off"),
    "agents.import_skills": ("own", "all", "off"),
}
MODES = ("ask", "keep_updated", "once", "separate")
_MODE_ALIASES = {"keep updated": "keep_updated", "keep-updated": "keep_updated", "import and keep updated": "keep_updated",
                 "updated": "keep_updated", "sync": "keep_updated", "auto": "keep_updated", "import once": "once",
                 "one time": "once", "keep separate": "separate", "no": "separate", "never": "separate",
                 "off": "separate", "not asked": "ask", "later": "ask", "reset": "ask"}
DELEGATE_PREFER = ("auto", "claude", "codex")
_PREFER_ALIASES = {"claude code": "claude", "claude-code": "claude", "anthropic": "claude", "openai codex": "codex",
                   "chatgpt": "codex", "openai": "codex", "any": "auto", "either": "auto", "automatic": "auto",
                   "default": "auto", "": "auto"}
_ALIASES = {"two-way": "both", "two way": "both", "both ways": "both", "on": "both", "read": "import",
            "read only": "import", "read-only": "import", "import only": "import", "none": "off", "no": "off"}


def owns(key: str) -> bool:
    return key.split(".", 1)[0] == "agents"


def _int(key, value, lo, hi):
    try:
        n = int(float(str(value).split()[0]))
    except (TypeError, ValueError, IndexError):
        return None, f"{key} must be a whole number."
    return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")


def _words(value) -> list[str]:
    items = value if isinstance(value, list) else re.split(r"\s*[,;]\s*|\s+and\s+", str(value or ""))
    out = []
    for v in items:
        w = " ".join(str(v or "").split()).lower()
        if w and w not in out:
            out.append(w)
    return out


_SYSTEM = ("/System", "/Library", "/usr", "/bin", "/sbin", "/etc", "/private", "/var", "/opt", "/Applications",
           "/Volumes", "/cores", "/dev")


def _work_dir(key, value):
    """Empty (the default folder), or a folder path that is not the disk root, the home folder itself or a system
    folder (inside the home or temp folder is fine). The folder is made when the first build job needs it."""
    s = str(value if value is not None else "").strip()
    if s.lower() in ("", "auto", "default", "none"):
        return "", None
    if not s.startswith(("/", "~")) or len(s) > 500 or any(ord(c) < 32 for c in s):
        return None, f"{key} must be a folder like ~/Documents/Nova Work, or empty for that default."
    p = s.rstrip("/") or "/"
    if p in ("/", "~") or p == str(Path.home()):
        return None, f"{key} cannot be the whole disk or the home folder itself; name a folder inside it."
    full = os.path.realpath(os.path.expanduser(p))
    inside = [os.path.realpath(str(Path.home())), os.path.realpath(tempfile.gettempdir())]
    if any(full == d or full.startswith(d + "/") for d in _SYSTEM) and not any(full.startswith(d + "/")
                                                                               for d in inside):
        return None, f"{key} cannot be a system folder."
    return s, None


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key in ("agents.hermes.enabled", "agents.openclaw.enabled", "agents.ask.enabled", "agents.delegate",
               "agents.delegate_can_edit", "agents.actions", "agents.build_jobs"):
        return on_off(key, value)
    if key in ("agents.hermes.home", "agents.openclaw.home"):
        s = str(value if value is not None else "").strip()
        if s.lower() in ("", "auto", "default", "none"):
            return "", None
        if not s.startswith(("/", "~")) or len(s) > 500 or any(ord(c) < 32 for c in s):
            return None, f"{key} must be a folder like ~/.hermes, or empty to find it automatically."
        return s, None
    if key in ("agents.hermes.mode", "agents.openclaw.mode"):
        s = " ".join(str(value or "").strip().lower().replace("_", " ").split())
        s = _MODE_ALIASES.get(s, s.replace(" ", "_"))
        return (s, None) if s in MODES else (None, f"{key} must be keep_updated, once, separate or ask.")
    if key == "agents.openclaw.agent_id":
        s = str(value or "").strip().lower() or "main"
        return (s, None) if re.match(r"^[a-z0-9][a-z0-9._-]{0,63}$", s) else (None, f"'{s}' is not an agent id.")
    if key in _CHOICES:
        s = " ".join(str(value or "").strip().lower().split())
        s = _ALIASES.get(s, s)
        ok = _CHOICES[key]
        return (s, None) if s in ok else (None, f"{key} must be {', '.join(ok[:-1])} or {ok[-1]}.")
    if key == "agents.share_kinds":
        kinds = _words(value)
        bad = [k for k in kinds if k not in KINDS]
        if bad:
            return None, f"Unknown kind '{bad[0]}'. Use: {', '.join(KINDS)}."
        return kinds, None
    if key == "agents.never_share":
        words = _words(value)
        if any(len(w) > 60 for w in words) or len(words) > 100:
            return None, "agents.never_share takes up to 100 short words."
        return words, None
    if key == "agents.poll_seconds":
        return _int(key, value, 10, 3600)
    if key == "agents.ask.max_minutes":
        return _int(key, value, 1, 240)
    if key == "agents.ask.max_turns":
        return _int(key, value, 5, 500)
    if key == "agents.delegate_prefer":
        s = " ".join(str(value or "").strip().lower().split())
        s = _PREFER_ALIASES.get(s, s)
        return (s, None) if s in DELEGATE_PREFER else (None, f"{key} must be auto, claude or codex.")
    if key == "agents.delegate_timeout_s":
        return _int(key, value, 30, 4 * 3600)
    if key == "agents.max_parallel_jobs":
        return _int(key, value, 1, 8)
    if key == "agents.review_rounds":
        return _int(key, value, 0, 3)
    if key == "agents.work_dir":
        return _work_dir(key, value)
    return None, f"{key} cannot be changed this way."
