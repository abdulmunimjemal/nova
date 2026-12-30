"""Finds the MCP servers the user set up in any program on this Mac, so Nova can use them as they are.

There is no list of programs. A settings file counts by its SHAPE: JSON (comments allowed), TOML or YAML with a table of
servers in it, where each entry has a command to start or an address to connect to, and where the file, the table or the
entries themselves say that this is about MCP. Looked through are the places where programs keep their settings: the dot
folders of the home folder, ~/.config and ~/Library/Application Support. Bounded in depth, size, number and time; caches,
backups, catalogues and projects are left out, and so are the folders macOS guards.

What is kept and returned is the program, the server's name, how it is reached and where it stands in which file. Commands,
addresses, environment and headers are read again by launch() at the moment a server is started or connected to
(mcp_client.py), and are never kept, logged or returned anywhere else.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
import time
import tomllib
from collections import deque
from pathlib import Path
from typing import NamedTuple

import yaml

from novakit.core import paths

HOME: Path | None = None                # tests point this at a tmp folder; None means the real home
KNOWN: Path | None = None               # tests: the folder of this file is where what was found is kept; None means Nova's data folder
TTL = 60.0
ROOTS = (".config", "Library/Application Support")      # and the dot folders of the home folder
KINDS = (".json", ".jsonc", ".json5", ".toml", ".yaml", ".yml")
DEPTH, MAX_LOOKED, MAX_S = 4, 1500, 6.0                 # folders below a program's own; files and folders per program; seconds in all
MAX_BYTES, MAX_HOME_BYTES = 1_000_000, 20_000_000       # a file straight in the home folder may also hold a history
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .:_/@-]{0,63}$")
NOT_SETTINGS = re.compile(r"cache|backup|\.bak|market|catalog|plugin|node_modules|^logs?$|session|histor|project|workspace|worktree|"
                          r"te?mp$|trash|archive|snapshot|crash|blob|^index|database|example|template|^venv$|site-packages", re.I)
GUARDED = re.compile(r"^(com\.apple\.|AddressBook|CallHistory|MobileSync|Knowledge|CloudDocs|FileProvider|Accounts|TCC|iCloud|DiskImages|"
                     r"Dock$|Safari|Group Containers)", re.I)      # macOS asks the user before anybody may look in there
ABOUT = re.compile(r"mcp|context.?server", re.I)
TABLE = re.compile(r"(^|[._-])((mcp|context)[._-]?servers?|mcp)$", re.I)       # what such a table is called
TRANSPORTS = {"stdio": "stdio", "local": "stdio", "http": "http", "remote": "http", "streamablehttp": "http", "sse": "sse"}
COMMAND, URL = ("command", "cmd"), ("url", "uri", "httpUrl", "serverUrl", "endpoint")
ENV, HEADERS = ("env", "environment", "envs"), ("headers", "http_headers", "httpHeaders")
_lock = threading.Lock()
_kept: dict = {}


class Entry(NamedTuple):
    program: str                         # in words: "Cursor"
    name: str
    kind: str                            # stdio | http | sse
    file: str
    path: tuple                          # the keys that lead to it in the file
    same: str                            # equal for the same server in two programs


def key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def tool_prefix(name: str) -> str:
    """The prefix of a server's tools in Claude Code: mcp__<name>__ with anything but letters, digits, _ and - turned into _."""
    return "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", name) + "__"


def known_path() -> Path:
    return KNOWN or paths.data_dir() / "agents" / "claude-mcp.json"


# ---- one file ------------------------------------------------------------------------------------------------------
def _plain_json(text: str) -> str:
    """JSON without its comments and trailing commas. Strings are left as they are."""
    out = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m[1] or "", text, flags=re.S)
    return re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m[1] or "", out, flags=re.S)


def read(file: str | Path):
    """What a settings file holds, or None."""
    p = Path(file)
    try:
        text = p.read_text(encoding="utf-8-sig")
        if p.suffix == ".toml":
            return tomllib.loads(text)
        if p.suffix in (".yaml", ".yml"):
            return yaml.safe_load(text)
        try:
            return json.loads(text)
        except ValueError:
            return json.loads(_plain_json(text))
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        return None


def _first(d: dict, names):
    return next((d[n] for n in names if d.get(n)), None)


def _kind(v) -> str:
    """How this entry is reached, "" when it is no server."""
    if not isinstance(v, dict) or v.get("enabled") is False or v.get("disabled") is True:
        return ""
    given = v.get("type") or v.get("transport") or ""
    said = TRANSPORTS.get(key(given), "")
    if given and not said:
        return ""
    url = _first(v, URL)
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return "sse" if said == "sse" else "http"
    return "stdio" if isinstance(_first(v, COMMAND), (str, list, dict)) else ""


def servers(data, about: str = "") -> list[tuple[tuple, str]]:
    """[(the keys that lead to it, how it is reached)] for every server in a settings file. about: the file's name. A table
    counts when its own key says it is about MCP, or it is called servers in something that does, or every entry names an
    MCP transport. Keys that are paths hold the settings of one project and are left out."""
    out = []

    def is_about(way):
        return TABLE.search(way[-1]) or re.search("servers?$", way[-1], re.I) and ABOUT.search(" ".join((about, *way[-2:-1])))

    def walk(d, way):
        if not isinstance(d, dict) or len(way) > 3:
            return
        rows = [(k, _kind(v)) for k, v in d.items() if isinstance(k, str)]
        rows = [(k, kind) for k, kind in rows if kind]
        if rows and way and (is_about(way) or all(
                key(d[k].get("type") or d[k].get("transport")) in TRANSPORTS for k, _ in rows)):
            out.extend(((*way, k), kind) for k, kind in rows if NAME_RE.match(k))
            return
        for k, v in d.items():
            if isinstance(k, str) and not k.startswith(("/", "~")) and "projects" not in k.lower():
                walk(v, (*way, k))
    walk(data, ())
    return out


def _at(data, way):
    for k in way:
        data = data.get(k) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def _parts(v: dict) -> dict:
    cmd, args = _first(v, COMMAND), v.get("args") or []
    if isinstance(cmd, dict):                                  # {"command": {"path": ..., "args": [...]}}
        v, cmd, args = {**cmd, **v}, cmd.get("path") or cmd.get("command"), cmd.get("args") or args
    argv = [*(cmd if isinstance(cmd, list) else [cmd] if cmd else []), *(args if isinstance(args, list) else [])]
    return {"argv": [str(x) for x in argv], "url": str(_first(v, URL) or ""), "env": _first(v, ENV) or {},
            "headers": _first(v, HEADERS) or {}, "cwd": str(v.get("cwd") or "")}


def launch(e: Entry) -> dict:
    """{"argv", "url", "env", "headers", "cwd"} of this server, read now. Only for the client that starts it."""
    return _parts(_at(read(e.file), e.path))


def _own(v: dict) -> bool:
    """Nova itself, set up in another program."""
    argv = " ".join(_parts(v)["argv"])
    return "novakit" in argv or str(paths.ROOT) in argv


# ---- the places ------------------------------------------------------------------------------------------------------
def words(folder: str) -> str:
    """A program's folder as people say it."""
    s = folder.lstrip(".")
    return " ".join(w[:1].upper() + w[1:] for w in re.split(r"[-_ ]+", s) if w) if s == s.lower() else s


def _programs(home: Path) -> list[tuple[str, Path, int]]:
    """[(program, its folder or file, the largest file to read)]"""
    out = []
    try:
        for d in sorted(home.iterdir()):
            if d.name.startswith(".") and d.name != ".config" and not NOT_SETTINGS.search(d.name):
                out.append((words(Path(d.name[1:]).stem), d, MAX_BYTES if d.is_dir() else MAX_HOME_BYTES))
    except OSError:
        pass
    for root in ROOTS:
        with contextlib.suppress(OSError):
            out += [(words(Path(d.name).stem if d.is_file() else d.name), d, MAX_BYTES) for d in sorted((home / root).iterdir())
                    if not NOT_SETTINGS.search(d.name) and not GUARDED.search(d.name)]
    return out


def _files(top: Path, largest: int, until: float) -> list[Path]:
    """The settings files below one program's folder, the nearest first."""
    if top.is_symlink() and not top.is_dir():
        return []
    if top.is_file():
        try:
            return [top] if top.suffix in KINDS and top.stat().st_size <= largest else []
        except OSError:                                      # gone since it was listed
            return []
    out, looked, todo = [], 0, deque([(top, 0)])
    while todo and looked < MAX_LOOKED and time.monotonic() < until:
        d, deep = todo.popleft()
        try:
            rows = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            continue
        if deep and any(e.name == ".git" for e in rows):      # somebody's project
            continue
        for e in rows:
            looked += 1
            try:
                if e.is_dir(follow_symlinks=False):
                    if deep < DEPTH and not NOT_SETTINGS.search(e.name) and not GUARDED.search(e.name):
                        todo.append((Path(e.path), deep + 1))
                elif Path(e.name).suffix in KINDS and not NOT_SETTINGS.search(e.name) and e.stat().st_size <= largest:
                    out.append(Path(e.path))
            except OSError:
                continue
    return out


def _entries(program: str, file: Path) -> list[Entry]:
    try:
        raw = file.read_bytes()
    except OSError:
        return []
    if not ABOUT.search(file.name) and not re.search(rb"mcp|context.?server|stdio|streamable", raw, re.I):    # most files end here
        return []
    data, out = read(file), []
    for way, kind in servers(data, file.name):
        v = _at(data, way)
        if _own(v):
            continue
        p = _parts(v)
        same = p["url"].rstrip("/") if kind != "stdio" else "\0".join([os.path.basename((p["argv"] or [""])[0]), *p["argv"][1:]])
        out.append(Entry(program, way[-1], kind, str(file), way, hashlib.sha256(same.encode()).hexdigest()[:16]))
    return out


def in_file(file: str | Path, program: str = "") -> list[Entry]:
    """The servers of one file."""
    p = Path(file)
    return _entries(program or words(p.stem), p) if p.is_file() else []


def find(home: Path | None = None, force: bool = False) -> list[Entry]:
    """Every server of every program, in order of program and name. Kept for a minute."""
    h = Path(home or HOME or Path.home())
    with _lock:
        kept = _kept.get(str(h))
        if kept and not force and time.monotonic() - kept[0] < TTL:
            return list(kept[1])
    until, out, whole = time.monotonic() + MAX_S, [], True
    for program, top, largest in _programs(h):
        seen = set()
        for f in _files(top, largest, until):
            for e in _entries(program, f):
                if e.name not in seen:
                    seen.add(e.name)
                    out.append(e)
        if time.monotonic() > until:
            whole = False
            break
    out.sort(key=lambda e: (e.program.lower(), e.name.lower()))
    with _lock:
        _kept[str(h)] = (time.monotonic(), out, whole)
    return list(out)


def saw_all(home: Path | None = None) -> bool:
    """Did the last look get to every program? When its time ran out, what it did not find may still be there."""
    with _lock:
        kept = _kept.get(str(Path(home or HOME or Path.home())))
    return kept is None or kept[2]


def clear_cache() -> None:
    with _lock:
        _kept.clear()
