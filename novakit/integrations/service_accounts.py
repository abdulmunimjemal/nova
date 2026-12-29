"""Where the user's services are connected, and what Nova keeps about them.

A place is one program the user connected services in, in one of its accounts: {"id", "name", "agent", "dir"}. Claude Code and
Codex can be signed in several times, each with its own folder (CLAUDE_CONFIG_DIR, CODEX_HOME): accounts() finds the normal
one, the folders that the user's shell files name (an alias like `alias work='CLAUDE_CONFIG_DIR=~/.claude-work claude'` gives
the account the name they use), and sign-in folders beside the normal one. Any other program whose settings list MCP servers
(mcp_find.py) is a place with the agent "mcp"; "of" then says when it is the settings of a known account.

What the scan found (service_scan.py) is kept in <data>/agents/services.json: names only, never an address, header or key.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from novakit.core.log import log
from novakit.integrations import mcp_find

HOME_ENV = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}        # how each program is told its folder
NORMAL = {"claude": ".claude", "codex": ".codex"}
SIGNED = {"claude": ".claude.json", "codex": "auth.json"}                 # in an account's folder once it was used
PROGRAM = {"claude": "Claude Code", "codex": "Codex"}
DIRECT = ("codex", "mcp", "google")                # the places whose tools Nova calls by itself (service_links.py), with no agent in between
SHELL_FILES = (".zshrc", ".zprofile", ".zshenv", ".bashrc", ".bash_profile", ".profile", ".aliases",
               ".config/fish/config.fish")
ALIAS = re.compile(r"""^\s*alias\s+([\w.+-]+)(?:=|\s+)(.+?)\s*$""")
MISSED = timedelta(hours=3)              # how long a way that failed stays behind the others
_lock = threading.RLock()


# ---- the accounts ----------------------------------------------------------------------------------------------
def _folder(text: str, home: Path) -> Path | None:
    s = text.strip().strip("\"'").replace("${HOME}", str(home)).replace("$HOME", str(home))
    if s.startswith("~"):
        s = str(home) + s[1:]
    return Path(s) if s.startswith("/") and "$" not in s else None


def _in_shell_files(agent: str, home: Path) -> list[tuple[str, Path]]:
    """(alias name or "", folder) for each folder of this program that a shell file names."""
    rx = re.compile(r"\b" + HOME_ENV[agent] + r"""=("[^"\n]*"|'[^'\n]*'|[^\s'";]+)""")
    out = []
    for f in SHELL_FILES:
        try:
            lines = (home / f).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if line.lstrip().startswith("#"):
                continue
            alias = ALIAS.match(line)
            body = line
            if alias:
                try:
                    body = " ".join(shlex.split(alias[2], comments=True)) or alias[2]
                except ValueError:
                    body = alias[2]
            for m in rx.finditer(body):
                d = _folder(m[1], home)
                if d is not None:
                    out.append((alias[1] if alias else "", d))
    return out


def accounts(agent: str = "claude", home: Path | None = None) -> list[dict]:
    """[{"id", "name", "agent", "dir"}]: the normal account first (dir empty: the program's own default), then the
    others under the name of the user's alias, else of their folder. Only folders that were really used."""
    h = Path(home or mcp_find.HOME or Path.home())
    normal = h / NORMAL[agent]
    out = [{"id": agent, "name": agent, "agent": agent, "dir": ""}]
    seen = {str(normal.resolve())}
    beside = [("", d) for d in sorted(h.glob(NORMAL[agent] + "[-_.]*")) if d.is_dir()]
    for name, d in sorted(_in_shell_files(agent, h), key=lambda x: not x[0]) + beside:
        real = str(d.resolve())
        if real in seen or not (d / SIGNED[agent]).is_file():
            continue
        seen.add(real)
        name = name or d.name.lstrip(".")
        out.append({"id": f"{agent}:{name}", "name": name, "agent": agent, "dir": str(d)})
    return out


def find_account(which: str, agent: str = "", home: Path | None = None) -> dict | None:
    """The account the user means: by its name, its address or company as the scan saw it, or a part of one of them. Without an
    agent, any place."""
    key = mcp_find.key(which)
    if not key:
        return None
    kept = load()

    def words(a):
        r = kept.get(a["id"]) or {}
        return [mcp_find.key(x) for x in (a["name"], "" if agent else via(a), r.get("email"), r.get("org")) if x]
    some = accounts(agent, home) if agent else places(home)
    for test in (lambda w: w == key, lambda w: key in w):
        hit = [a for a in some if any(test(w) for w in words(a))]
        if len(hit) == 1:
            return hit[0]
    return None


def env_for(account: dict | None, env: dict) -> dict:
    """The environment of a run in this account."""
    var = HOME_ENV.get(account["agent"]) if account else None
    if not var:
        return env
    out = {k: v for k, v in env.items() if k != var}
    if account["dir"]:
        out[var] = account["dir"]
    return out


def programs(home: Path | None = None) -> list[tuple[dict, list[mcp_find.Entry]]]:
    """[(place, its servers)] for every program whose settings list MCP servers. Those of Codex are left out when it is signed
    in: it reaches them itself."""
    h = Path(home or mcp_find.HOME or Path.home())
    folders = [(a, Path(a["dir"]) if a["dir"] else h / NORMAL[agent]) for agent in NORMAL for a in accounts(agent, h)]
    out: dict[str, tuple[dict, list]] = {}
    for e in mcp_find.find(h):
        f = Path(e.file)
        a = next((a for a, d in folders if d in f.parents or a["agent"] == "claude" and not a["dir"] and f == h / SIGNED["claude"]), None)
        if a and a["agent"] == "codex" and ((Path(a["dir"]) if a["dir"] else h / NORMAL["codex"]) / SIGNED["codex"]).is_file():
            continue
        name = via(a) if a else e.program
        place = {"id": f"mcp:{name}", "name": name, "agent": "mcp", "dir": "", "of": a["id"] if a else ""}
        out.setdefault(place["id"], (place, []))[1].append(e)
    return list(out.values())


def via(place: dict) -> str:
    """The program, and the account when it is not the normal one, for the user: "Codex", "Claude Code (work)"."""
    program = PROGRAM.get(place["agent"])
    return place["name"] if not program else f"{program} ({place['name']})" if place.get("dir") else program


# ---- what the scan found -----------------------------------------------------------------------------------------
def store_path() -> Path:
    return mcp_find.known_path().with_name("services.json")


def load() -> dict:
    """{place id: {"name", "agent", "of", "email", "org", "at", "sig", "form", "services": {name: {"label", "read", "watch", "look_for",
    "holds", "tools", "server", "ok", "state", "why", "sorted"}}}}. state: ok | sign-in | down."""
    try:
        got = json.loads(store_path().read_text(encoding="utf-8"))
        return {k: v for k, v in got.items() if isinstance(v, dict) and isinstance(v.get("services"), dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def save(record: dict) -> None:
    with _lock:
        p = store_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".services-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:        # mkstemp makes it 0600
                json.dump(record, f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def keep(place: dict, record: dict | None) -> None:
    """Put one place's record in the store, or take it out."""
    with _lock:
        kept = load()
        kept.pop(place["id"], None)
        if record is not None:
            kept[place["id"]] = record
        save(kept)


def places(home: Path | None = None) -> list[dict]:
    """The accounts that are there, then the other programs as the last scan found them (no search for files here)."""
    other = [{"id": k, "name": r.get("name") or k, "agent": "google" if k.startswith("google:") else "mcp", "dir": "", "of": r.get("of") or ""}
             for k, r in sorted(load().items()) if k.startswith(("mcp:", "google:"))]
    return accounts("claude", home) + accounts("codex", home) + other


def rows(home: Path | None = None) -> list[dict]:
    """Every service that was found, in every place, whether it answers or not (known() has those that do)."""
    kept, out = load(), []
    for a in places(home):
        r = kept.get(a["id"]) or {}
        who = r.get("email") or (kept.get(a.get("of") or "") or {}).get("email") or a["name"]
        for name, s in sorted(r.get("services", {}).items(), key=lambda kv: str(kv[1].get("label")).lower()):
            out.append({"holds": [], "watch": False, "look_for": "", "read": [], "tools": [], **s, "name": name, "account": a, "who": who})
    return out


def known(home: Path | None = None) -> list[dict]:
    """Every service that answers: [{"account": its place, "who", "name", "label", "read", "watch", "look_for", "holds", "tools"}]."""
    return [s for s in rows(home) if s.get("ok")]


def direct(row: dict) -> bool:
    return row["account"]["agent"] in DIRECT


def summary(some: list[dict]) -> str:
    """The services of each place in one line for the model. account is called by the name before the bracket."""
    by: dict[str, list] = {}
    for s in some:
        a = s["account"]
        more = [x for x in (PROGRAM.get(a["agent"], ""), s["who"]) if x and x != a["name"]]
        by.setdefault(a["name"] + (f" ({', '.join(more)})" if more else ""), []).append(s["label"])
    return ". ".join(f"Account {k}: {', '.join(dict.fromkeys(v))}" for k, v in by.items()) + "."


def found(home: Path | None = None, skip: list[str] = ()) -> list[dict]:
    """For the window: [{"id", "via", "who", "services": [{"name", "state", "why"}]}]. state: ok | sign-in | down | off (the user
    said to leave it alone). A server in the settings file of a program that has it itself is listed once, the one that works."""
    by: dict[str, dict] = {}
    for s in rows(home):
        a = s["account"]
        g = by.setdefault(a.get("of") or a["id"], {"id": a.get("of") or a["id"], "via": a["name"] if a.get("of") else via(a),
                                                   "who": s["who"] if "@" in s["who"] else "", "services": {}})
        state = "off" if left_alone(s, skip) else "ok" if s.get("ok") else s.get("state") or "down"
        k = mcp_find.key(s["name"])
        if k not in g["services"] or state == "ok":
            g["services"][k] = {"name": s["label"], "state": state, "why": s.get("why") or "",
                                "first": 0 if {"mail", "calendar"} & set(s["holds"]) else 1 if s["watch"] else 2}
    order = {"ok": 0, "sign-in": 1, "down": 2, "off": 3}
    return [{**g, "services": sorted(g["services"].values(), key=lambda s: (order[s["state"]], s["first"], s["name"].lower()))}
            for g in by.values() if g["services"]]


def missed(row: dict) -> bool:
    """Did this way fail lately while another one worked? It is then the last to be tried for some hours, or until the next scan."""
    try:
        return datetime.now() - datetime.fromisoformat(row["missed"]) < MISSED
    except (KeyError, TypeError, ValueError):
        return False


def note(some: list[dict], change: Callable[[dict], object]) -> None:
    """change() the kept record of each of these services. The job it is about is over: a note that cannot be kept never makes it fail."""
    try:
        with _lock:
            kept = load()
            for r in some:
                s = kept.get(r["account"]["id"], {}).get("services", {}).get(r["name"])
                if s is not None:
                    change(s)
            save(kept)
    except Exception as e:
        log(f"  (a note about {', '.join(r['name'] for r in some)} could not be kept: {type(e).__name__}: {str(e)[:120]})")


def mark_missed(some: list[dict]) -> None:
    """These ways failed and another one did the same job."""
    note(some, lambda s: s.update(missed=datetime.now().isoformat(timespec="seconds")))


def left_alone(s: dict, skip: list[str]) -> bool:
    """Did the user say to leave this service alone (checks.services_skip)?"""
    return any(k in mcp_find.key(x) for k in map(mcp_find.key, skip) if k for x in (s["label"], s["name"]))


def _by_tools(word: str, some: list[dict]) -> list[dict]:
    """The one service whose tools are about this: people name a product where the connection bears its maker's name."""
    count = [sum(word in mcp_find.key(t) for t in r.get("tools") or []) for r in some]
    most = max(count, default=0)
    return [some[count.index(most)]] if most > 1 and count.count(most) == 1 and len(word) > 2 else []


def pick(services, some: list[dict]) -> tuple[list[dict], list[str]]:
    """(the rows of ONE place that the user's words mean, the words that fit none)."""
    if isinstance(services, str):
        services = re.split(r"\s*[,;]\s*", services)
    key = mcp_find.key
    picked, unknown = [], []
    for s in services or []:
        k = key(s)
        if not k:
            continue
        keys = [(r, (key(r["label"]), key(r["name"]))) for r in some]
        near = ([r for r, ks in keys if k in ks] or [r for r, ks in keys if any(k in x for x in ks)]
                or [r for r, ks in keys if any(x and x in k for x in ks)] or _by_tools(k, some))
        if len(near) == 1:
            picked += [r for r in near if r not in picked]
        else:
            unknown.append(str(s).strip())
    return picked, unknown


def owner(r: dict) -> str:
    """Whose account a service is in: the address, else the account's own place. "" for a server in some program's settings
    file, which does not say."""
    if "@" in r["who"]:
        return r["who"].lower()
    return "" if r["account"]["agent"] == "mcp" else r["account"]["id"]


def ways(some: list[dict], act: bool = False) -> list[list[dict]]:
    """The ways to one service (or to one set of them, by its first row), by whose account it is: [[the best way, the next one
    when that fails...]]. The same address in two programs is one account, and a place Nova reaches by itself goes before
    Claude Code. To look something up, the accounts that only Claude Code has are then asked only when the others fail. To act,
    a way never leads to an account that may be somebody else's. One that failed lately (missed) is only there for when the rest fails."""
    by: dict[str, list] = {}
    for r in sorted(some, key=lambda r: (missed(r), not direct(r))):
        by.setdefault(owner(r), []).append(r)
    unnamed = by.pop("", [])
    chains = list(by.values())
    if not chains:
        return [unnamed] if unnamed else []
    good = [c for c in chains if not missed(c[0])] or chains
    if act:                                                  # every account stays in sight: whose it is matters more than what failed
        return good + [c for c in chains if c not in good]
    first = [c for c in good if direct(c[0])] or ([unnamed] if unnamed and not missed(unnamed[0]) else good)
    rest = [r for r in unnamed if r not in first[0]] + [r for c in chains if c not in first for r in c]
    first[0] = first[0] + sorted(rest, key=missed)
    return first
