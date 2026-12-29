"""Hermes Agent and OpenClaw on this Mac: where their files are, and reading and writing them in their own format.

Their secrets are never opened: auth.json, .env, credentials, tokens, gateway and channel files, OpenClaw's
openclaw.json and its sqlite stores are refused by read_text. From Hermes's config.yaml only the memory
section (limits) is kept.

Their formats (read from their source, December 2026):
- Hermes (~/.hermes, or HERMES_HOME, or ~/.hermes/profiles/<active_profile>): memories/MEMORY.md (its own
  notes, 2200 chars) and memories/USER.md (who the user is, 1375 chars); limits from config.yaml
  memory.memory_char_limit / user_char_limit. Entries are joined by "\\n§\\n". Every write takes an exclusive
  fcntl.flock on "<file>.lock" (MEMORY.md.lock), re-reads the file, refuses when it cannot read it or when one
  entry is longer than the whole limit (free text), then writes a temp file and renames it. Skills:
  skills/<category>/<name>/SKILL.md; the ones it ships with are listed in skills/.bundled_manifest.
- OpenClaw (~/.openclaw/workspace, or OPENCLAW_WORKSPACE_DIR, OPENCLAW_STATE_DIR/workspace,
  ~/.openclaw-<OPENCLAW_PROFILE>/workspace, legacy ~/.clawdbot/workspace): free Markdown USER.md (capped at
  4000 chars in its prompt) and MEMORY.md (20000), daily notes memory/YYYY-MM-DD.md (append only). It has no
  memory-write tool or lock for outside writers; its index re-reads changed files by itself. When writing is
  on, Nova writes only inside its own "## From Nova" section, atomically, re-checking the file did not change.

What may be written and when is decided in novakit/integrations/agents_sync.py; here is only how.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from novakit.integrations.agents_base import (
    Agent,
)
from novakit.integrations.agents_hermes import Hermes
from novakit.integrations.agents_openclaw import OpenClaw



# ---- finding them --------------------------------------------------------------------------------------------
def find_all(home: Path, env: dict, cfg: dict) -> dict[str, Agent]:
    """{name: Agent} for Hermes and OpenClaw on this Mac, each unless turned off (agents.<name>.enabled), from the folder
    set in agents.<name>.home or its usual places. cfg is the agents section of Nova's settings."""
    found = {}
    for name, find in (("hermes", find_hermes), ("openclaw", find_openclaw)):
        c = cfg.get(name) or {}
        a = find(home, env, str(c.get("home") or "")) if c.get("enabled", True) else None
        if a:
            found[name] = a
    return found


def find_hermes(home: Path, env: dict, configured: str = "") -> Hermes | None:
    cands = []
    if configured:
        cands.append(Path(os.path.expanduser(configured)))
    if (env.get("HERMES_HOME") or "").strip():
        cands.append(Path(os.path.expanduser(env["HERMES_HOME"].strip())))
    base = home / ".hermes"
    try:
        prof = (base / "active_profile").read_text(encoding="utf-8").strip()
    except OSError:
        prof = ""
    if prof and prof != "default" and re.match(r"^[A-Za-z0-9._-]+$", prof):
        cands.append(base / "profiles" / prof)
    cands.append(base)
    for c in cands:
        if c.is_dir() and ((c / "memories").is_dir() or (c / "config.yaml").exists() or (c / "SOUL.md").exists()):
            return Hermes(c, home=home, env=env)
    return None


def find_openclaw(home: Path, env: dict, configured: str = "") -> OpenClaw | None:
    """Workspace order from OpenClaw's src/agents/workspace-default-path.ts, then the legacy names.
    openclaw.json is never read (it can hold keys): a custom agents.defaults.workspace goes in agents.openclaw.home."""
    cands: list[tuple[Path, Path]] = []
    if configured:
        p = Path(os.path.expanduser(configured))
        cands += [(p.parent if p.name == "workspace" else p, p), (p, p / "workspace")]
    if (env.get("OPENCLAW_WORKSPACE_DIR") or "").strip():
        w = Path(os.path.expanduser(env["OPENCLAW_WORKSPACE_DIR"].strip()))
        cands.append((w.parent, w))
    if (env.get("OPENCLAW_STATE_DIR") or "").strip():
        s = Path(os.path.expanduser(env["OPENCLAW_STATE_DIR"].strip()))
        cands.append((s, s / "workspace"))
    prof = (env.get("OPENCLAW_PROFILE") or "").strip()
    if prof and prof != "default" and re.match(r"^[A-Za-z0-9._-]+$", prof):
        cands.append((home / f".openclaw-{prof}", home / f".openclaw-{prof}" / "workspace"))
    cands += [(home / ".openclaw", home / ".openclaw" / "workspace"),
              (home / ".clawdbot", home / ".clawdbot" / "workspace"),
              (home / ".moltbot", home / ".moltbot" / "workspace"),
              (home / ".openclaw", home / "openclaw"), (home / ".clawdbot", home / "clawd")]
    marks = ("AGENTS.md", "SOUL.md", "USER.md", "MEMORY.md", "IDENTITY.md")
    for root, ws in cands:
        if ws.is_dir() and (any((ws / m).exists() for m in marks) or (ws / "memory").is_dir()):
            return OpenClaw(root, ws, home=home, env=env)
    return None
