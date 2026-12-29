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
from novakit.settings import schema, values
from novakit.settings.schema import S, section

KINDS = ("user", "people", "projects", "corrections", "nova")
NEVER_SHARE = ["password", "passcode", "api key", "token", "secret", "screen", "screenshot", "typed"]

MODES = ("ask", "keep_updated", "once", "separate")
DELEGATE_PREFER = ("auto", "claude", "codex")
_SYSTEM = ("/System", "/Library", "/usr", "/bin", "/sbin", "/etc", "/private", "/var", "/opt", "/Applications",
           "/Volumes", "/cores", "/dev")


def _work_dir(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """Empty (the default folder), or a folder path that is not the disk root, the home folder itself or a system
    folder (inside the home or temp folder is fine). The folder is made when the first build job needs it."""
    s, err = values.path("~/Documents/Nova Work")(key, value)
    if err or not s:
        return s, err
    p = s.rstrip("/") or "/"
    if p in ("/", "~") or p == str(Path.home()):
        return None, f"{key} cannot be the whole disk or the home folder itself; name a folder inside it."
    full = os.path.realpath(os.path.expanduser(p))
    inside = [os.path.realpath(str(Path.home())), os.path.realpath(tempfile.gettempdir())]
    if any(full == d or full.startswith(d + "/") for d in _SYSTEM) and not any(full.startswith(d + "/")
                                                                               for d in inside):
        return None, f"{key} cannot be a system folder."
    return s, None


def _kinds(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    kinds = [k.lower() for k in values.items(value)]
    bad = [k for k in kinds if k not in KINDS]
    return (None, f"Unknown kind '{bad[0]}'. Use: {', '.join(KINDS)}.") if bad else (kinds, None)


def _never_share(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    words = [w.lower() for w in values.items(value)]
    if any(len(w) > 60 for w in words) or len(words) > 100:
        return None, "agents.never_share takes up to 100 short words."
    return words, None


def _agent_id(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = str(value or "").strip().lower() or "main"
    return (s, None) if re.match(r"^[a-z0-9][a-z0-9._-]{0,63}$", s) else (None, f"'{s}' is not an agent id.")


SETTINGS = section(
    "Accounts, agents and calls",
    S("agents.hermes.enabled", True, values.on_off, "Bridge to Hermes Agent."),
    S("agents.hermes.home", "", values.path("~/.hermes"), "Hermes's home folder; empty is found on its own (HERMES_HOME or ~/.hermes)."),
    S("agents.hermes.mode", "keep_updated", values.choice(*MODES),
      "How Nova uses what Hermes knows: keep_updated (import, then re-read new knowledge, read-only), once, separate (nothing) or ask."),
    S("agents.openclaw.enabled", True, values.on_off, "Bridge to OpenClaw."),
    S("agents.openclaw.home", "", values.path("~/.openclaw"), "OpenClaw's home folder; empty is found on its own."),
    S("agents.openclaw.agent_id", "main", _agent_id, "Which OpenClaw agent a handed-over job goes to."),
    S("agents.openclaw.mode", "keep_updated", values.choice(*MODES), "The same choices as for Hermes."),
    S("agents.share", "import", values.choice("both", "import", "off"),
      "import: Nova only reads them; both: Nova also writes what it learns into their memory files; off."),
    S("agents.share_kinds", ["user", "people", "projects", "corrections"], _kinds,
      "What is shared: user, people, projects, corrections (name spellings), nova (Nova's own lessons)."),
    S("agents.import_notes", "classify", values.choice("classify", "all", "off"),
      "The other agent's own notes file: classify (only lines about you, your people or projects), all, or off."),
    S("agents.import_skills", "own", values.choice("own", "all", "off"),
      "Skills to import: own (that agent's or yours, not the ones it ships with), all, or off."),
    S("agents.poll_seconds", 60, values.number(10, 3600, int), "How often Nova looks for changes in their files (a cheap file-date check)."),
    S("agents.never_share", list(NEVER_SHARE), _never_share, "Words that keep an entry from being shared."),
    S("agents.ask.enabled", True, values.on_off, "Hand a long job to another agent."),
    S("agents.ask.max_minutes", 20, values.number(1, 240, int), "Time limit of such a job, in minutes."),
    S("agents.ask.max_turns", 60, values.number(5, 500, int), "Step limit of such a job."),
    S("agents.delegate", True, values.on_off,
      "ask_agent: hand what Nova's own tools cannot do (code, scripts, shell and file jobs) to your Claude Code or Codex."),
    S("agents.delegate_prefer", "auto", values.choice(*DELEGATE_PREFER), "auto (Claude Code, then Codex), claude or codex."),
    S("agents.delegate_timeout_s", 3600, values.number(30, 4 * 3600, int), "Time limit of one job in seconds, review included (an hour by default)."),
    S("agents.delegate_can_edit", False, values.on_off, "A handed-over job may edit files."),
    S("agents.build_jobs", True, values.on_off,
      "Build jobs: the agent makes something (a deck, a document, a script, a small app) in a fresh work folder, then a review checks it."),
    S("agents.work_dir", "", _work_dir, "Where build jobs get their folders; empty is ~/Documents/Nova Work."),
    S("agents.max_parallel_jobs", 4, values.number(1, 8, int), "How many agent jobs run at once; more wait in a queue."),
    S("agents.review_rounds", 1, values.number(0, 3, int), "Review and fix rounds after a build job; 0 is no review."),
    S("agents.actions", True, values.on_off,
      "agent_action: do things in the services you connected to Claude Code through MCP (needs agents.delegate)."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
