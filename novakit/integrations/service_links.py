"""Live connections to the services whose tools Nova calls by itself, one tool at a time, with no agent in between.

Codex: one `codex app-server` per account (JSON-RPC over stdio). It connects to every MCP server of that account, the hosted
connectors included, lists their tools and runs the one that Nova names (mcpServer/tool/call): no model of Codex runs and
nothing of the user's plan is used. The account's sign-in stays inside that program. It is another process than the one the
ChatGPT provider thinks with, which has every MCP server turned off (novakit/brain/providers/chatgpt.py).
Other programs: Nova's own client (mcp_client.py), one connection per server.

A connection is opened when it is needed, closed after IDLE_S without use, and ends with Nova. What a tool is called, says about
itself and returns comes from outside: data, never instructions.
"""
from __future__ import annotations

import json
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from novakit.brain.providers import chatgpt
from novakit.brain.providers import chatgpt_codex as CC
from novakit.brain.providers.http import ProviderError
from novakit.integrations import mcp_client, mcp_find, service_accounts
from novakit.integrations.connectors import google
from novakit.integrations.mcp_client import McpError, SignIn

IDLE_S = 600.0
CALL_S = 90.0
MAX_RESULT = 60_000                      # characters of one tool's answer


def tool_row(t: dict) -> dict:
    """A tool as it is kept while Nova runs. read: what the server says about it, None when it does not say."""
    hints = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
    hint = hints.get("readOnlyHint")
    return {"name": str(t["name"]), "about": " ".join(str(t.get("description") or t.get("title") or "").split())[:2000],
            "schema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object"},
            "read": hint if isinstance(hint, bool) else None}


def answer_text(result: dict) -> tuple[str, bool]:
    """(what a tool returned, whether it says it failed)."""
    said = "\n".join(str(b.get("text") or "") if b.get("type") == "text" else f"({b.get('type') or 'something else'}, not shown)"
                     for b in result.get("content") or [] if isinstance(b, dict)).strip()
    if not said and result.get("structuredContent") is not None:
        said = json.dumps(result["structuredContent"], ensure_ascii=False)
    if len(said) > MAX_RESULT:
        said = said[:MAX_RESULT] + f"\n(cut: {len(said)} characters in all; ask for less at once)"
    return said, bool(result.get("isError"))


def split(server: str, tools: list[dict]) -> dict[str, list[dict]]:
    """A server that carries several products names its tools product.tool: {product: its tools}. Else {server: its tools}."""
    by: dict[str, list] = {}
    for t in tools:
        by.setdefault(t["name"].split(".", 1)[0] if "." in t["name"] else "", []).append(t)
    return by if len(by) > 1 and "" not in by else {server: tools}


class CodexLink:
    """One account of Codex."""

    def __init__(self, account: dict, exe: str, env: dict, client=None):
        self._dir = tempfile.TemporaryDirectory(prefix="nova-codex-")
        self.client = client or chatgpt.CodexClient(CC.ProcessTransport([exe, "app-server"], cwd=self._dir.name, env=env))
        try:
            if hasattr(self.client.t, "start"):
                self.client.t.start()
            self.client.start()
            if self.client.account is None:
                raise SignIn("it is not signed in")
            got = self.client.request("thread/start", {"ephemeral": True, "sandbox": "read-only", "approvalPolicy": "never"})
            self.thread = got["thread"]["id"]
        except (ProviderError, KeyError, TypeError) as e:
            self.close()
            raise McpError(f"Codex did not answer ({type(e).__name__})") from None
        except SignIn:
            self.close()
            raise

    @property
    def alive(self) -> bool:
        return not self.client.closed

    @property
    def who(self) -> str:
        return str((self.client.account or {}).get("email") or "")

    def services(self, skip: list[str] = ()) -> dict[str, dict]:
        out, cursor = {}, None
        for _ in range(20):
            got = self.client.request("mcpServerStatus/list", {"threadId": self.thread, **({"cursor": cursor} if cursor else {})}, timeout=90)
            for s in got.get("data") or []:
                name, tools = str(s.get("name") or ""), [tool_row({"name": n, **t}) for n, t in (s.get("tools") or {}).items() if isinstance(t, dict)]
                if not tools:
                    out[name] = {"server": name, "tools": [], "state": "sign-in" if s.get("authStatus") == "notLoggedIn" else "down"}
                    continue
                for n, ts in split(name, tools).items():
                    out[n] = {"server": name, "tools": ts, "state": "ok"}
            cursor = got.get("nextCursor")
            if not cursor:
                break
        return out

    def call(self, server: str, tool: str, arguments: dict, timeout: float = CALL_S) -> dict:
        try:
            return self.client.request("mcpServer/tool/call", {"server": server, "threadId": self.thread, "tool": tool,
                                                               "arguments": arguments}, timeout=timeout) or {}
        except ProviderError as e:
            raise McpError(str(e)[:300]) from None

    def close(self) -> None:
        self.client.close()
        self._dir.cleanup()


class ProgramLink:
    """The servers in the settings of one other program. Each is connected to when it is first needed."""
    who = ""
    alive = True

    def __init__(self, entries: list[mcp_find.Entry], connect=mcp_client.connect):
        self.entries, self._connect = {e.name: e for e in entries}, connect
        self._open: dict[str, object] = {}
        self._lock = threading.Lock()
        self._starting: dict[str, threading.Lock] = {}

    def _server(self, name: str):
        with self._lock:
            starting = self._starting.setdefault(name, threading.Lock())
        with starting:                                   # two calls at once start it once
            s = self._open.get(name)
            if s is None or not s.alive:
                if name not in self.entries:
                    raise McpError("it is not set up any more")
                s = self._open[name] = self._connect(self.entries[name])
            return s

    def services(self, skip: list[str] = ()) -> dict[str, dict]:
        def one(name):
            if service_accounts.left_alone({"label": name, "name": name}, skip):
                return name, {"server": name, "tools": [], "state": "down", "why": "left alone"}
            try:
                return name, {"server": name, "tools": [tool_row(t) for t in self._server(name).tools()], "state": "ok"}
            except SignIn:
                return name, {"server": name, "tools": [], "state": "sign-in"}
            except McpError as e:
                return name, {"server": name, "tools": [], "state": "down", "why": str(e)}
        if not self.entries:
            return {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            return {n: s if s["tools"] or s["state"] != "ok" else {**s, "state": "down", "why": "it has no tools"}
                    for n, s in pool.map(one, self.entries)}

    def call(self, server: str, tool: str, arguments: dict, timeout: float = CALL_S) -> dict:
        return self._server(server).call(tool, arguments, timeout)

    def close(self) -> None:
        for s in list(self._open.values()):
            s.close()
        self._open.clear()


class GoogleLink:
    """One signed-in Google account on this Mac (the gws program, connectors/google.py): the tools that file declares, for reading and
    for writing, run by gws in that account with no agent in between. run(account, tool, arguments) -> (text, failed)."""
    alive = True
    FIXED = {"label": "Google (Gmail, Calendar, Drive, Docs, Sheets)", "holds": [], "watch": False, "look_for": ""}   # mail and calendar are read elsewhere

    def __init__(self, place: dict, run=google.call_tool, email: Callable[[str], str] = lambda name: ""):
        self.name, self._run, self.who = place["id"].split(":", 1)[1], run, email(place["id"].split(":", 1)[1])

    def services(self, skip: list[str] = ()) -> dict[str, dict]:
        tools = [{"name": t["name"], "about": t["about"], "schema": t["schema"], "read": t["read"]} for t in google.TOOLS]
        if service_accounts.left_alone({"label": "google", "name": "google"}, skip):
            return {"google": {"server": "google", "tools": [], "state": "down", "why": "left alone"}}
        return {"google": {"server": "google", "tools": tools, "state": "ok", "fixed": self.FIXED}}

    def call(self, server: str, tool: str, arguments: dict, timeout: float = CALL_S) -> dict:
        text, failed = self._run(self.name, tool, arguments)
        return {"content": [{"type": "text", "text": text}], "isError": failed}

    def close(self) -> None:
        pass


class Links:
    """Every live connection, by place. codex() -> {"exe", "env"} for an account, or None when Codex is not there. google() -> the
    Google accounts (places); google_run runs one tool in one of them."""

    def __init__(self, home: Path | None = None, codex: Callable[[dict], dict | None] = lambda account: None,
                 log: Callable[[str], None] = lambda s: None, clock=time.monotonic, google_places: Callable[[], list[dict]] = lambda: [],
                 google_run=google.call_tool, google_email: Callable[[str], str] = lambda name: ""):
        self.home, self.codex, self.log, self.clock = home, codex, log, clock
        self.google, self._google_run, self._google_email = google_places, google_run, google_email
        self._lock = threading.Lock()
        self._links: dict[str, object] = {}
        self._used: dict[str, float] = {}
        self._starting: dict[str, threading.Lock] = {}
        self._tools: dict[str, dict] = {}                # {place id: what services() said}, kept after a connection is closed
        self._reaper: threading.Thread | None = None

    def open(self, place: dict):
        """The connection to this place, opened when there is none. Raises McpError or SignIn."""
        pid = place["id"]
        with self._lock:
            starting = self._starting.setdefault(pid, threading.Lock())
        with starting:
            with self._lock:                              # in use from here on: what closes the idle ones looks under the same lock
                link, self._used[pid] = self._links.get(pid), self.clock()
            if link is None or not link.alive:
                link = self._new(place)
                with self._lock:
                    self._links[pid], self._used[pid] = link, self.clock()
                    if self._reaper is None or not self._reaper.is_alive():
                        self._reaper = threading.Thread(target=self._reap, name="nova-service-links", daemon=True)
                        self._reaper.start()
            return link

    def _new(self, place: dict):
        if place["agent"] == "google":
            return GoogleLink(place, self._google_run, self._google_email)
        if place["agent"] == "codex":
            how = self.codex(place)
            if how is None:
                raise McpError("Codex is not on this Mac")
            return CodexLink(place, how["exe"], how["env"])
        entries = next((es for p, es in service_accounts.programs(self.home) if p["id"] == place["id"]), None)
        if not entries:
            raise McpError(f"{place['name']} has no such connection any more")
        return ProgramLink(entries)

    def services(self, place: dict, fresh: bool = False, skip: list[str] = ()) -> dict[str, dict]:
        """{service: {"server", "tools", "state"[, "why"]}} of this place. skip: servers of a program that are not to be started."""
        if fresh or place["id"] not in self._tools:
            self._tools[place["id"]] = self.open(place).services(skip)
        return self._tools[place["id"]]

    def call(self, place: dict, server: str, tool: str, arguments: dict, timeout: float = CALL_S) -> tuple[str, bool]:
        """(what the tool returned, whether it failed). Raises McpError when it could not be asked."""
        try:
            return answer_text(self.open(place).call(server, tool, arguments, timeout))
        finally:
            self._used[place["id"]] = self.clock()

    def who(self, place: dict) -> str:
        return getattr(self._links.get(place["id"]), "who", "")

    def _reap(self) -> None:
        while True:
            time.sleep(min(30.0, IDLE_S))
            if not self.close_idle():
                return

    def close_idle(self) -> bool:
        """Close what nobody used for a while. False when nothing is open any more."""
        now, old = self.clock(), []
        with self._lock:
            for pid in [p for p in self._links if now - self._used.get(p, now) >= IDLE_S]:
                old.append(self._links.pop(pid))
            left = bool(self._links)
            if not left:
                self._reaper = None
        for link in old:
            link.close()
        return left

    def close(self) -> None:
        with self._lock:
            old, self._links = list(self._links.values()), {}
        for link in old:
            link.close()


def pretty(name: str) -> str:
    """A service's name in a file, as people say it, until the model has named it."""
    s = re.sub(r"[-_ ]*(mcp|server)[-_ ]*", " ", name, flags=re.I).strip() or name
    return mcp_find.words(s)
