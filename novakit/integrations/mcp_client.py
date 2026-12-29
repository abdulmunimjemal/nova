"""A small MCP client: starts a server over stdio, or connects to one over streamable HTTP, lists its tools and calls them.

Our own, not the official `mcp` package: that one brings 28 packages (28 MB, a web server and a crypto library among them) and
takes half a second or more to import, for three requests that Nova makes (initialize, tools/list, tools/call).

Each server is known by an mcp_find.Entry. Its command, environment and headers are read from the program's own file at the
moment it is started and handed to that server only; nothing of it is kept in words, logged or shown. A server runs with a
trimmed environment plus what its entry sets, in its own process group and an empty folder, and gets nothing else of Nova's.
A server that wants a sign-in in the browser raises SignIn: Nova never touches the sign-ins of other programs.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import re
import signal
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from novakit.integrations import mcp_find
from novakit.setup import doctor

PROTOCOL = "2025-06-18"
HELLO = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "nova", "version": "1"}}
START_S, CALL_S = 45.0, 90.0             # a first start may have to fetch the server's own package
MAX_ANSWER = 8_000_000                   # bytes of one answer
MAX_PAGES = 20
KEEP_ENV = ("USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "SHELL", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTPS_PROXY",
            "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")
FILL = re.compile(r"\$\{(?:env:)?([A-Za-z_]\w*)\}|\{env:([A-Za-z_]\w*)\}")


class McpError(Exception):
    """The server could not be started, reached or asked. The message is plain and holds nothing of its settings."""


class SignIn(McpError):
    """The server wants a sign-in, which only the program it was set up in has."""


def _fill(text: str, env: dict) -> str:
    """The ${NAME} a settings file may have in a value, from the environment."""
    out = FILL.sub(lambda m: env.get(m[1] or m[2]) or m[0], str(text))
    if "${input:" in out or FILL.search(out):
        raise SignIn("something has to be filled in first")
    return out


class _Server:
    """What both kinds share: the first hello, the list of the tools, and a call."""
    _ids = itertools.count(1)                    # request ids; next() on it is atomic

    def ask(self, method: str, params: dict, timeout: float) -> dict:
        raise NotImplementedError

    def tell(self, method: str) -> None:
        raise NotImplementedError

    def hello(self, timeout: float) -> None:
        self.ask("initialize", HELLO, timeout)
        self.tell("notifications/initialized")

    def tools(self, timeout: float = START_S) -> list[dict]:
        out, cursor = [], None
        for _ in range(MAX_PAGES):
            got = self.ask("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            out += [t for t in got.get("tools") or [] if isinstance(t, dict) and isinstance(t.get("name"), str)]
            cursor = got.get("nextCursor")
            if not cursor:
                break
        return out

    def call(self, tool: str, arguments: dict, timeout: float = CALL_S) -> dict:
        return self.ask("tools/call", {"name": tool, "arguments": arguments}, timeout)

    @staticmethod
    def result(msg: dict) -> dict:
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {}
            raise McpError(str(err.get("message") or "it answered with an error")[:300])
        return msg.get("result") if isinstance(msg.get("result"), dict) else {}


class Stdio(_Server):
    def __init__(self, argv: list[str], env: dict, cwd: str = "", popen=subprocess.Popen):
        home, source = Path.home(), dict(os.environ)
        base = {k: source[k] for k in KEEP_ENV if k in source}
        folders = [f for f in (*doctor.candidate_dirs(home), "/usr/bin", "/bin", "/usr/sbin", "/sbin") if os.path.isdir(f)]
        base.update(HOME=str(home), PATH=os.pathsep.join(folders))
        base.update({str(k): _fill(v, source) for k, v in env.items()})
        argv = [_fill(os.path.expanduser(a) if a.startswith("~") else a, source) for a in argv]
        self._own_dir = None if cwd and os.path.isdir(os.path.expanduser(cwd)) else tempfile.TemporaryDirectory(prefix="nova-mcp-")
        try:
            self.p = popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=base,
                           cwd=self._own_dir.name if self._own_dir else os.path.expanduser(cwd), start_new_session=True)
        except (OSError, ValueError, IndexError) as e:
            if self._own_dir is not None:
                self._own_dir.cleanup()
            raise McpError(f"its program could not be started ({type(e).__name__})") from None
        self._lock, self._waiting = threading.Lock(), {}           # the lock keeps two writes apart
        threading.Thread(target=self._listen, name="nova-mcp", daemon=True).start()

    def _send(self, msg: dict) -> None:
        try:
            with self._lock:
                self.p.stdin.write((json.dumps({"jsonrpc": "2.0", **msg}) + "\n").encode())
                self.p.stdin.flush()
        except (OSError, ValueError):
            raise McpError("it stopped") from None

    def _listen(self) -> None:
        try:
            while line := self.p.stdout.readline(MAX_ANSWER):
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "method" in msg:
                    if "id" in msg:            # it asks Nova something: only whether it is there is answered
                        self._send({"id": msg["id"], **({"result": {}} if msg["method"] == "ping" else
                                                        {"error": {"code": -32601, "message": "not supported"}})})
                elif isinstance(n := msg.get("id"), int) and (q := self._waiting.pop(n, None)) is not None:
                    q.put(msg)
        except (OSError, ValueError, McpError):
            pass
        for q in list(self._waiting.values()):
            q.put(None)

    @property
    def alive(self) -> bool:
        return self.p.poll() is None

    def ask(self, method: str, params: dict, timeout: float) -> dict:
        q: queue.Queue = queue.Queue()
        n = next(self._ids)
        self._waiting[n] = q
        try:
            self._send({"id": n, "method": method, "params": params})
        except McpError:
            self._waiting.pop(n, None)
            raise
        if not self.alive:
            q.put(None)
        try:
            msg = q.get(timeout=timeout)
        except queue.Empty:
            self._waiting.pop(n, None)
            raise McpError(f"it did not answer within {timeout:.0f} seconds") from None
        if msg is None:
            raise McpError("it stopped")
        return self.result(msg)

    def tell(self, method: str) -> None:
        self._send({"method": method})

    def close(self) -> None:
        """End it and whatever it started."""
        try:
            self.p.stdin.close()
            self.p.wait(timeout=1.0)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.p.pid, sig)
                self.p.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                continue
        if self._own_dir is not None:
            self._own_dir.cleanup()


class _SameHost(urllib.request.HTTPRedirectHandler):
    """The headers are for one server: they follow no redirect to another."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl)[:2] != urlsplit(req.full_url)[:2]:
            raise McpError("it sent Nova on to another address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Http(_Server):
    alive = True

    def __init__(self, url: str, headers: dict):
        source = dict(os.environ)
        self._url = _fill(url, source)
        self._headers = {str(k): _fill(v, source) for k, v in headers.items()}
        self._opener = urllib.request.build_opener(_SameHost())
        self._session, self._version = "", ""

    def _post(self, msg: dict, timeout: float):
        head = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "Nova", **self._headers}
        if self._session:
            head["Mcp-Session-Id"] = self._session
        if self._version:
            head["MCP-Protocol-Version"] = self._version
        req = urllib.request.Request(self._url, data=json.dumps({"jsonrpc": "2.0", **msg}).encode(), headers=head, method="POST")
        try:
            r = self._opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code in (401, 403):
                raise SignIn("it wants a sign-in") from None
            raise McpError(f"it answered with the error {e.code}") from None
        except (OSError, ValueError) as e:
            raise McpError(f"it could not be reached ({type(getattr(e, 'reason', e)).__name__})") from None
        self._session = r.headers.get("Mcp-Session-Id") or self._session
        return r

    def ask(self, method: str, params: dict, timeout: float) -> dict:
        n = next(self._ids)
        with self._post({"id": n, "method": method, "params": params}, timeout) as r:
            try:
                msg = self._from_events(r, n) if "event-stream" in (r.headers.get("Content-Type") or "") else json.loads(r.read(MAX_ANSWER))
            except (OSError, ValueError):
                raise McpError("its answer could not be read") from None
        got = self.result(msg if isinstance(msg, dict) else {})
        if method == "initialize":
            self._version = str(got.get("protocolVersion") or "")
        return got

    @staticmethod
    def _from_events(r, n: int) -> dict:
        """The answer to request n out of a stream of events."""
        data, size = [], 0
        for raw in r:
            size += len(raw)
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("data:"):
                data.append(line[5:].strip())
            elif not line and data:
                msg = json.loads("\n".join(data))
                data = []
                if isinstance(msg, dict) and msg.get("id") == n and "method" not in msg:
                    return msg
            if size > MAX_ANSWER:
                break
        raise ValueError("no answer in it")

    def tell(self, method: str) -> None:
        self._post({"method": method}, 20).close()

    def close(self) -> None:
        self._headers = {}


def connect(e: mcp_find.Entry, timeout: float = START_S) -> _Server:
    """Start or reach this server, ready to be asked. Raises McpError or SignIn."""
    if e.kind == "sse":
        raise McpError("it only speaks the old way of connecting")
    how = mcp_find.launch(e)
    if e.kind == "stdio":
        if not how["argv"]:
            raise McpError("it is not set up any more")
        s: _Server = Stdio(how["argv"], how["env"], how["cwd"])
    else:
        if not how["url"]:
            raise McpError("it is not set up any more")
        s = Http(how["url"], how["headers"])
    try:
        s.hello(timeout)
    except McpError:
        s.close()
        raise
    return s
