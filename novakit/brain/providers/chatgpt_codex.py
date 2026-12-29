"""The Codex CLI behind the ChatGPT provider: finding a trusted copy, launching it without MCP servers, and talking to it over its JSON lines."""
from __future__ import annotations

import re
import atexit
import json
import os
import queue
import subprocess
import threading
from collections import deque
from glob import glob
from pathlib import Path
from typing import Any, Callable, Sequence
from .http import ProviderError

_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


DISABLE_FEATURES = (
    "shell_tool", "unified_exec", "apps", "plugins", "browser_use", "browser_use_external", "computer_use",
    "in_app_browser", "image_generation", "view_image", "multi_agent", "multi_agent_v2", "memories", "hooks",
    "goals", "sleep_tool", "tool_suggest", "web_search_request", "web_search_cached", "standalone_web_search",
    "skill_mcp_dependency_install", "request_permissions_tool",
)


REQUIRED_DISABLED = ("shell_tool",)
_TRUSTED_GIDS = {0, 80}   # wheel, admin
_SYSTEM_PATH = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


# ------------------------------------------------------------------ finding the CLI
def _candidate_dirs(home: Path) -> list[str]:
    dirs = [str(home / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(home / ".npm-global/bin"),
            str(home / ".bun/bin"), str(home / ".volta/bin"), str(home / ".cargo/bin")]
    dirs += sorted(glob(str(home / ".nvm/versions/node/*/bin")), reverse=True)
    return dirs


def safe_owner(path: Path) -> bool:
    """Owned by root or this user, not writable by others (or by a group other than wheel/admin)."""
    try:
        st = path.stat()
    except OSError:
        return False
    if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o002:
        return False
    return not (st.st_mode & 0o020) or st.st_gid in _TRUSTED_GIDS


def trusted_executable(path: str | Path) -> str | None:
    p = Path(path)
    if not p.is_absolute():
        return None
    try:
        real = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not real.is_file() or not os.access(real, os.X_OK):
        return None
    if all(safe_owner(x) for x in {p.parent, real, real.parent}):
        return str(p)
    return None


def _path_dirs(env: dict) -> list[str]:
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        cwd = None
    return [e for e in env.get("PATH", "").split(os.pathsep)
            if e and os.path.isabs(e) and os.path.realpath(e) != cwd]


def find_codex(env: dict | None = None, home: Path | None = None) -> str | None:
    env = os.environ if env is None else env
    explicit = (env.get("NOVA_CODEX_BIN") or env.get("FREEFALL_CODEX_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    for folder in [*_candidate_dirs(home or Path.home()), *_path_dirs(env)]:
        if folder in seen or not safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = trusted_executable(os.path.join(folder, "codex"))
        if found:
            return found
    return None


_ENV_KEEP = {"HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "LANG", "TERM", "CODEX_HOME", "SSL_CERT_FILE",
             "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "ALL_PROXY", "https_proxy", "http_proxy",
             "no_proxy", "all_proxy", "__CF_USER_TEXT_ENCODING"}


def child_env(codex: str, env: dict | None = None, home: Path | None = None) -> dict:
    """A trimmed environment for Codex: never the brain's API keys."""
    env = os.environ if env is None else env
    out = {k: v for k, v in env.items() if k in _ENV_KEEP or k.startswith("LC_")}
    folders = [os.path.dirname(codex), os.path.dirname(os.path.realpath(codex)),
               *_candidate_dirs(home or Path.home()), *_SYSTEM_PATH]
    path: list[str] = []
    for f in folders:
        if f not in path and os.path.isdir(f) and safe_owner(Path(f)):
            path.append(f)
    out["PATH"] = os.pathsep.join(path)
    return out


def _run(argv: list[str], timeout: float = 15):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              env=child_env(argv[0]), cwd=str(Path.home()))
    except (OSError, subprocess.SubprocessError):
        return None


def available_features(codex: str, run: Callable = _run) -> set[str]:
    r = run([codex, "features", "list"])
    if r is None or r.returncode != 0:
        return set()
    return {line.split()[0] for line in r.stdout.splitlines() if line.strip()}


MCP_LIST_FAILED = "could not list Codex MCP servers, so Nova cannot turn them off"


def mcp_server_names(codex: str, run: Callable = _run, flags: Sequence[str] = ()) -> list[str] | None:
    r = run([codex, *flags, "mcp", "list", "--json"])
    if r is None or r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    names = []
    for s in data:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"]:
            return None
        names.append(s["name"])
    return names


def launch_argv(codex: str, run: Callable = _run) -> list[str]:
    features = available_features(codex, run)
    missing = [f for f in REQUIRED_DISABLED if f not in features]
    if missing:
        raise ProviderError(f"this Codex CLI cannot turn off {', '.join(missing)}, so Nova will not run it. "
                            "Update Codex and try again.")
    flags = [x for f in DISABLE_FEATURES if f in features for x in ("--disable", f)]
    names = mcp_server_names(codex, run, flags)
    if names is None:
        raise ProviderError(MCP_LIST_FAILED)
    argv = [codex, "app-server", *flags, "-c", 'web_search="disabled"']
    for name in names:
        if not _BARE_KEY.match(name):
            raise ProviderError(f"cannot turn off the Codex MCP server {name!r} for Nova; rename or disable it "
                                "in ~/.codex/config.toml")
        argv += ["-c", f"mcp_servers.{name}.enabled=false"]
    return argv


def disabled_mcp_servers(argv: Sequence[str]) -> set[str]:
    return {a[len("mcp_servers."):-len(".enabled=false")] for a in argv
            if a.startswith("mcp_servers.") and a.endswith(".enabled=false")}


# ---------------------------------------------------------------------- transport
_LIVE_PIDS: set[int] = set()


@atexit.register
def _kill_leftovers() -> None:
    for pid in list(_LIVE_PIDS):
        try:
            os.kill(pid, 15)
        except OSError:
            pass


class ProcessTransport:
    def __init__(self, argv: list[str], cwd: str | None = None, env: dict | None = None):
        self.argv, self.cwd = argv, cwd
        self.env = child_env(argv[0]) if env is None else env
        self.proc: subprocess.Popen | None = None
        self._err: deque = deque(maxlen=20)
        self._wlock = threading.Lock()

    def start(self) -> None:
        try:
            self.proc = subprocess.Popen(self.argv, cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as exc:
            raise ProviderError(f"could not start the Codex CLI ({exc.strerror or exc})") from None
        _LIVE_PIDS.add(self.proc.pid)
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        for line in self.proc.stderr:
            self._err.append(line.decode("utf-8", "replace").rstrip())

    def stderr_tail(self) -> str:
        return " | ".join(list(self._err)[-3:])[-400:]

    def send(self, msg: dict) -> None:
        p = self.proc
        if not p or not p.stdin or p.poll() is not None:
            raise ProviderError("the Codex CLI is not running")
        with self._wlock:
            try:
                p.stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode())
                p.stdin.flush()
            except (BrokenPipeError, ConnectionResetError, ValueError):
                raise ProviderError("the Codex CLI closed its input") from None

    def recv(self) -> dict | None:
        while True:
            line = self.proc.stdout.readline()
            if not line:
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                return msg

    def close(self) -> None:
        p = self.proc
        if p is None:
            return
        if p.poll() is None:
            try:
                p.stdin.close()
                p.wait(timeout=2)
            except Exception:
                p.kill()
        _LIVE_PIDS.discard(p.pid)


# ------------------------------------------------------------------ JSON-RPC client
class CodexClient:
    def __init__(self, transport):
        self.t = transport
        self._next = 0
        self._lock = threading.Lock()
        self._pending: dict[Any, tuple[threading.Event, list]] = {}
        self._threads: dict[str, queue.Queue] = {}
        self.closed = False
        self.account: dict | None = None

    def start(self) -> None:
        threading.Thread(target=self._read_loop, daemon=True).start()
        self.request("initialize", {"clientInfo": {"name": "nova", "title": "Nova", "version": "1"},
                                    "capabilities": {"experimentalApi": True}}, timeout=30)
        self.t.send({"method": "initialized"})
        acct = self.request("account/read", {}, timeout=30)
        self.account = acct.get("account") if isinstance(acct, dict) else None

    def _read_loop(self) -> None:
        try:
            while (msg := self.t.recv()) is not None:
                if "method" in msg:
                    params = msg.get("params")
                    tid = params.get("threadId") if isinstance(params, dict) else None
                    q = self._threads.get(tid) if tid else None
                    if q is not None:
                        q.put(msg)
                    elif "id" in msg:
                        self.reply(msg, error={"code": -32601, "message": "not supported by Nova"})
                elif "id" in msg:
                    with self._lock:
                        slot = self._pending.pop(msg["id"], None)
                    if slot:
                        slot[1].append(msg)
                        slot[0].set()
        except ProviderError:
            pass
        finally:
            self.closed = True
            with self._lock:
                for ev, box in self._pending.values():
                    box.append(None)
                    ev.set()
                self._pending.clear()
            for q in list(self._threads.values()):
                q.put(None)

    def request(self, method: str, params: dict, timeout: float = 60) -> Any:
        if self.closed:
            raise ProviderError("the Codex CLI is not running")
        with self._lock:
            self._next += 1
            rid = self._next
            ev, box = threading.Event(), []
            self._pending[rid] = (ev, box)
        self.t.send({"method": method, "id": rid, "params": params})
        if not ev.wait(timeout):
            with self._lock:
                self._pending.pop(rid, None)
            raise ProviderError(f"the Codex CLI did not answer {method} in {timeout:.0f} s")
        msg = box[0]
        if msg is None:
            tail = self.t.stderr_tail() if hasattr(self.t, "stderr_tail") else ""
            raise ProviderError("the Codex CLI stopped" + (f": {tail}" if tail else ""))
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {}
            raise ProviderError(f"Codex {method} failed: {str(err.get('message') or 'error')[:200]}")
        return msg.get("result")

    def reply(self, request: dict, result: Any = None, error: dict | None = None) -> None:
        body: dict = {"id": request["id"]}
        body.update({"error": error} if error is not None else {"result": result})
        try:
            self.t.send(body)
        except ProviderError:
            pass

    def subscribe(self, thread_id: str) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        self._threads[thread_id] = q
        if self.closed:
            q.put(None)
        return q

    def unsubscribe(self, thread_id: str) -> None:
        self._threads.pop(thread_id, None)

    def close(self) -> None:
        self.closed = True
        self.t.close()


def verify_no_mcp(client: CodexClient, disabled: set[str]) -> None:
    cursor = None
    for _ in range(50):
        params: dict = {"detail": "toolsAndAuthOnly"}
        if cursor:
            params["cursor"] = cursor
        try:
            page = client.request("mcpServerStatus/list", params, timeout=30)
        except ProviderError as exc:
            raise ProviderError(f"could not confirm that Codex MCP servers are off ({exc}), so Nova will not "
                                "use this Codex") from None
        data = page.get("data") if isinstance(page, dict) else None
        if not isinstance(data, list):
            raise ProviderError("could not confirm that Codex MCP servers are off (unexpected answer)")
        for server in data:
            name = server.get("name") if isinstance(server, dict) else None
            if name not in disabled or server.get("tools"):
                raise ProviderError(f"the Codex MCP server {name!r} is still on, so Nova will not use this Codex. "
                                    "Disable it in ~/.codex/config.toml")
        cursor = page.get("nextCursor")
        if not cursor:
            return
    raise ProviderError("could not confirm that Codex MCP servers are off (too many pages)")


_CLIENTS: dict[tuple, CodexClient] = {}


_CLIENTS_LOCK = threading.Lock()


def shared_client(argv: list[str], cwd: str | None, transport_factory=None) -> CodexClient:
    key = tuple(argv)
    with _CLIENTS_LOCK:
        c = _CLIENTS.get(key)
        if c is not None and not c.closed:
            return c
        t = transport_factory(argv, cwd) if transport_factory else ProcessTransport(argv, cwd)
        if hasattr(t, "start"):
            t.start()
        c = CodexClient(t)
        try:
            c.start()
            verify_no_mcp(c, disabled_mcp_servers(argv))
        except BaseException:
            c.close()
            raise
        _CLIENTS[key] = c
        return c
