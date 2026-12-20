"""Which MCP servers the user's own coding agents have, by NAME only, so Nova can hand an action in one of those
services (Notion, GitHub, Slack, Figma...) to that agent (agent_action, novakit/integrations/delegate_services.py).

Read from:
- Claude Code: the user-level "mcpServers" table in ~/.claude.json (project-level entries under "projects" are
  not read).
  The connectors of the user's account and those of its plugins are in no file: novakit/integrations/services.py finds
  them, over all the user's accounts.
- Codex: the [mcp_servers.<name>] tables in ~/.codex/config.toml (a table with enabled = false is skipped).

Only the server's name and its transport (stdio, http, sse) are kept. Env values, headers, tokens, commands,
arguments and URLs are never kept, logged or returned. Names that do not look like plain names are skipped.
The result is cached for a minute and re-read sooner when either file changes.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

try:
    import tomllib
except Exception:                       # Python before 3.11: no Codex servers
    tomllib = None
from novakit.core import paths

HOME: Path | None = None                # tests point this at a tmp folder; None means the real home
KNOWN: Path | None = None               # tests: the folder of this file is where what was found is kept; None means Nova's data folder
TTL = 60.0
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .:_-]{0,63}$")
TRANSPORTS = ("stdio", "http", "sse", "ws")
_lock = threading.Lock()
_cache: dict = {}


def _home(home: Path | None = None) -> Path:
    return Path(home or HOME or Path.home())


def _transport(v: dict) -> str:
    t = str(v.get("type") or v.get("transport") or "").strip().lower()
    if t in ("streamable-http", "streamable_http", "streamablehttp"):
        t = "http"
    if t in TRANSPORTS:
        return t
    if "command" in v:
        return "stdio"
    if "url" in v:
        return "http"
    return "unknown"


def _rows(table) -> list[dict]:
    out = []
    if not isinstance(table, dict):
        return out
    for name, v in table.items():
        if not isinstance(name, str) or not NAME_RE.match(name) or not isinstance(v, dict):
            continue
        if v.get("enabled") is False or v.get("disabled") is True:
            continue
        out.append({"name": name, "transport": _transport(v)})
    return sorted(out, key=lambda r: r["name"].lower())


def _stamp(p: Path):
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _claude(p: Path) -> list[dict]:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return _rows(data.get("mcpServers") if isinstance(data, dict) else None)


def _codex(p: Path) -> list[dict]:
    if tomllib is None:
        return []
    try:
        with open(p, "rb") as f:
            data = tomllib.load(f)
    except Exception:
        return []
    return _rows(data.get("mcp_servers") if isinstance(data, dict) else None)


def known_path() -> Path:
    return KNOWN or paths.data_dir() / "agents" / "claude-mcp.json"


def list_servers(home: Path | None = None, force: bool = False) -> dict[str, list[dict]]:
    """{"claude": [{"name", "transport"}], "codex": [...]}: names and transports only, sorted by name."""
    h = _home(home)
    files = {"claude": h / ".claude.json", "codex": h / ".codex" / "config.toml"}
    stamps = {k: _stamp(p) for k, p in files.items()}
    now = time.monotonic()
    with _lock:
        c = _cache.get(str(h))
        if c and not force and now - c["at"] < TTL and c["stamps"] == stamps:
            return {k: list(v) for k, v in c["servers"].items()}
    servers = {"claude": _claude(files["claude"]) if stamps["claude"] else [],
               "codex": _codex(files["codex"]) if stamps["codex"] else []}
    with _lock:
        _cache[str(h)] = {"at": now, "stamps": stamps, "servers": servers}
    return {k: list(v) for k, v in servers.items()}


def names(agent: str = "claude", home: Path | None = None) -> list[str]:
    return [r["name"] for r in list_servers(home).get(agent, [])]


def tool_prefix(name: str) -> str:
    """The prefix of a server's tools in Claude Code: mcp__<name>__ with anything but letters, digits, _ and -
    turned into _ (as Claude Code names them)."""
    return "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", name) + "__"


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def summary(home: Path | None = None) -> str:
    """One line for the model: which servers each agent has (names only)."""
    s = list_servers(home)
    parts = []
    if s["claude"]:
        parts.append("Claude Code has: " + ", ".join(r["name"] for r in s["claude"]))
    only_codex = [r["name"] for r in s["codex"] if r["name"] not in {x["name"] for x in s["claude"]}]
    if only_codex:
        parts.append("Codex also has " + ", ".join(only_codex) + " (actions there are not possible: only Claude "
                     "Code can be limited to the named services)")
    return ". ".join(parts) + "." if parts else "No MCP servers are set up in Claude Code or Codex."


def clear_cache() -> None:
    with _lock:
        _cache.clear()
