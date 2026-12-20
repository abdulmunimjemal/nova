"""ChatGPT sign-in: the brain runs on the user's own ChatGPT plan through their Codex CLI.

Ported from Freefall providers/chatgpt.py (synchronous, threaded). Nova runs the Codex CLI the user
already installed and signed in with (`codex login`) in app-server mode over stdio (JSON-RPC, one
JSON object per line). It never installs Codex, never reads or forwards Codex credentials, and runs
Codex locked down exactly as Freefall does: shell, apps, plugins, browser, computer use, image tools,
sub-agents and web search off; every configured MCP server disabled and verified off; read-only
sandbox; approvals never granted; ephemeral threads; an empty working folder; a trimmed environment.

Nova's own tools are offered to Codex as dynamic tools. When Codex calls one, the call is handed to
the brain as a tool_use block and the Codex turn waits; the brain runs the tool through its usual
safety checks and sends the result in its next request, which this adapter answers back into the
same Codex turn. Any other tool or step Codex starts stops the turn (fail closed).
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import re
import subprocess
import threading
import time
from collections import deque
from glob import glob
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from .http import ProviderError
from .wire import MissingKey, data_url


class SetupNeeded(MissingKey):
    """Codex is missing or signed out: said to the user as is, with the fix."""

    def __init__(self, text: str):
        Exception.__init__(self, text)
        self.vendor, self.env = "chatgpt", ""

TURN_TIMEOUT_S = 90.0     # Freefall turn_timeout_s
TOOL_WAIT_S = 600.0       # how long a Codex turn may wait for Nova to run a tool (approvals included)
PREAMBLE = ("You are running inside Nova, a voice assistant, through the Codex CLI. Use only the tools "
            "Nova gives you, never write tool calls as chat text, and keep spoken replies short.\n\n")

DISABLE_FEATURES = (
    "shell_tool", "unified_exec", "apps", "plugins", "browser_use", "browser_use_external", "computer_use",
    "in_app_browser", "image_generation", "view_image", "multi_agent", "multi_agent_v2", "memories", "hooks",
    "goals", "sleep_tool", "tool_suggest", "web_search_request", "web_search_cached", "standalone_web_search",
    "skill_mcp_dependency_install", "request_permissions_tool",
)
REQUIRED_DISABLED = ("shell_tool",)
ALLOWED_ITEMS = {"userMessage", "agentMessage", "reasoning", "plan", "dynamicToolCall", "contextCompaction"}
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_V1_APPROVALS = {"execCommandApproval", "applyPatchApproval"}
_V2_APPROVALS = {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}

SIGN_IN_HINT = "Run codex login in Terminal and choose Sign in with ChatGPT."
INSTALL_HINT = ("Nova could not find a trusted Codex CLI. Install it yourself (developers.openai.com/codex), "
                "run codex login, or set NOVA_CODEX_BIN to its absolute path.")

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


def login_status(codex: str, run: Callable = _run) -> str:
    """"chatgpt", "api-key", "signed-out" or "unknown"; the output itself is never returned."""
    r = run([codex, "login", "status"])
    if r is None:
        return "unknown"
    text = f"{r.stdout or ''}\n{r.stderr or ''}".lower()
    if r.returncode != 0 or "not logged in" in text:
        return "signed-out"
    if "chatgpt" in text:
        return "chatgpt"
    if "api key" in text:
        return "api-key"
    return "unknown"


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


# ------------------------------------------------------------------------ input
def flatten(req: dict) -> tuple[str, list[dict]]:
    """(instructions, turn input) for a fresh ephemeral thread: the whole conversation as text, the
    last user message's images inline as data URLs (never written to disk)."""
    lines = []
    for m in req["messages"]:
        for b in m["content"]:
            if b["type"] == "text" and b["text"].strip():
                lines.append(f"[{m['role']}]\n{b['text']}")
            elif b["type"] == "tool_use":
                lines.append(f"[assistant called {b['name']}] {json.dumps(b['input'])[:2000]}")
            elif b["type"] == "tool_result":
                txt = "\n".join(p["text"] for p in b["content"] if p["type"] == "text")
                lines.append(f"[tool result]\n{txt[:4000]}")
    images = []
    if req["messages"] and req["messages"][-1]["role"] == "user":
        for b in req["messages"][-1]["content"]:
            if b["type"] == "image":
                images.append(b)
            elif b["type"] == "tool_result":
                images += [p for p in b["content"] if p["type"] == "image"]
    items: list[dict] = [{"type": "image", "url": data_url(p)} for p in images]
    items.append({"type": "text", "text": "\n\n".join(lines) or "(no message)", "text_elements": []})
    return PREAMBLE + req["system"], items


def tool_specs(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "name": t["name"], "description": t["description"],
             "inputSchema": t["input_schema"]} for t in tools]


class _Suspended:
    def __init__(self, client, msg, thread_id, turn_id, q, deadline):
        self.client, self.msg, self.thread_id, self.turn_id, self.q = client, msg, thread_id, turn_id, q
        self.deadline = deadline
        self.at = time.monotonic()


class ChatGPT:
    """Adapter: plans on the user's ChatGPT plan through their own Codex CLI."""

    def __init__(self, *, codex_bin: str | None = None, workdir: str | None = None, effort: str = "low",
                 argv: list[str] | None = None, transport_factory=None, turn_timeout_s: float = TURN_TIMEOUT_S):
        self.codex_bin = codex_bin
        self.workdir = workdir
        self.effort = effort
        self._argv = argv
        self._factory = transport_factory
        self.turn_timeout_s = turn_timeout_s
        self._suspended: dict[str, _Suspended] = {}
        self._plan: list[str] | None = None         # the plan's models, asked once

    def _client(self) -> CodexClient:
        if self._argv is None:
            if not self.codex_bin:
                raise SetupNeeded(INSTALL_HINT)
            self._argv = launch_argv(self.codex_bin)
        if self.workdir:
            Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        c = shared_client(self._argv, self.workdir, self._factory)
        if not c.account:
            raise SetupNeeded(f"The Codex CLI is not signed in. {SIGN_IN_HINT}")
        return c

    def models(self) -> list[str]:
        """The models the user's plan has that take pictures, the plan's default first."""
        return self._models(self._client())

    def _models(self, client: CodexClient) -> list[str]:
        if self._plan is None:
            rows = [r for r in (client.request("model/list", {}) or {}).get("data") or []
                    if r.get("model") and not r.get("hidden") and "image" in (r.get("inputModalities") or ["image"])]
            self._plan = [str(r["model"]) for r in sorted(rows, key=lambda r: not r.get("isDefault"))]
        return self._plan

    def default_model(self, client: CodexClient) -> str:
        """The plan's default, not the model in the user's Codex settings: that one may need an API key."""
        have = self._models(client)
        if not have:
            raise ProviderError("the Codex CLI names no model for this ChatGPT plan", 500)
        return have[0]

    def stream(self, model: str, req: dict) -> Iterator[tuple]:
        return self._guard(self._run(model, req))

    @staticmethod
    def _guard(gen):
        """Codex failures are not network failures: give them a server status so the brain says so."""
        try:
            yield from gen
        except ProviderError as e:
            if e.status is None:
                e.status = 500
            raise

    def _results_for_suspended(self, req: dict):
        if not req["messages"] or req["messages"][-1]["role"] != "user":
            return None, None
        for b in req["messages"][-1]["content"]:
            if b["type"] == "tool_result" and b["tool_use_id"] in self._suspended:
                return self._suspended.pop(b["tool_use_id"]), b
        return None, None

    def _drop_suspended(self) -> None:
        for s in list(self._suspended.values()):
            s.client.reply(s.msg, {"success": False, "contentItems": [
                {"type": "inputText", "text": "The user moved on; this call was not run. End your turn."}]})
            self._interrupt(s.client, s.thread_id, s.turn_id)
            s.client.unsubscribe(s.thread_id)
        self._suspended.clear()

    @staticmethod
    def _interrupt(client, thread_id, turn_id):
        if turn_id and not client.closed:
            threading.Thread(target=lambda: _quiet(client.request, "turn/interrupt",
                                                   {"threadId": thread_id, "turnId": turn_id}, 5),
                             daemon=True).start()

    def _run(self, model: str, req: dict) -> Iterator[tuple]:
        names = {t["name"] for t in req["tools"]}
        sus, result = self._results_for_suspended(req)
        if sus is not None:
            client, thread_id, turn_id, q = sus.client, sus.thread_id, sus.turn_id, sus.q
            items = [{"type": "inputText", "text": ("Error: " if result["is_error"] else "") +
                      ("\n".join(p["text"] for p in result["content"] if p["type"] == "text") or "(done)")}]
            items += [{"type": "inputImage", "imageUrl": data_url(p)} for p in result["content"] if p["type"] == "image"]
            client.reply(sus.msg, {"success": not result["is_error"], "contentItems": items})
            self._drop_suspended()
        else:
            self._drop_suspended()
            client = self._client()
            instructions, items = flatten(req)
            params: dict = {"baseInstructions": instructions, "sandbox": "read-only", "approvalPolicy": "never",
                            "ephemeral": True, "dynamicTools": tool_specs(req["tools"]),
                            "config": {"web_search": "disabled"}, "serviceName": "nova"}
            if self.workdir:
                params["cwd"] = self.workdir
            params["model"] = model if model and model != "default" else self.default_model(client)
            started = client.request("thread/start", params)
            thread_id = str(((started or {}).get("thread") or {}).get("id") or "")
            if not thread_id:
                raise ProviderError("Codex thread/start returned no thread id")
            q = client.subscribe(thread_id)
            turn_params: dict = {"threadId": thread_id, "input": items}
            if self.effort:
                turn_params["effort"] = self.effort
            turn = client.request("turn/start", turn_params)
            turn_id = str(((turn or {}).get("turn") or {}).get("id") or "")
        suspended = finished = False
        deadline = time.monotonic() + self.turn_timeout_s
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ProviderError(f"the Codex turn took longer than {self.turn_timeout_s:.0f} s")
                try:
                    msg = q.get(timeout=left)
                except queue.Empty:
                    continue
                if msg is None:
                    raise ProviderError("the Codex CLI stopped mid-turn")
                method = msg.get("method")
                params = msg.get("params") or {}
                if "id" in msg:   # a request from Codex
                    if method == "item/tool/call" and params.get("tool") in names and not params.get("namespace"):
                        call = str(params.get("callId") or "") or f"codex_{int(time.time() * 1000)}"
                        args = params.get("arguments")
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except ValueError:
                                args = {}
                        self._suspended[call] = _Suspended(client, msg, thread_id, turn_id, q,
                                                           time.monotonic() + TOOL_WAIT_S)
                        suspended = True
                        yield ("tool", call, params.get("tool"), args if isinstance(args, dict) else {})
                        yield ("stop", "tool_use")
                        return
                    _deny(client, msg)
                    raise ProviderError(f"Codex asked for {method or 'a tool'}, which Nova does not allow; "
                                        "the reply was stopped")
                if method == "item/started":
                    item = params.get("item") or {}
                    kind, tool = item.get("type"), item.get("tool")
                    if kind not in ALLOWED_ITEMS or (kind == "dynamicToolCall" and tool not in names):
                        raise ProviderError(f"Codex started a {kind} step, which Nova does not allow; "
                                            "the reply was stopped")
                elif method == "item/agentMessage/delta":
                    d = str(params.get("delta") or "")
                    if d:
                        yield ("text", d)
                elif method == "thread/tokenUsage/updated":
                    last = (params.get("tokenUsage") or {}).get("last") or {}
                    yield ("usage", last.get("inputTokens"), last.get("outputTokens"))
                elif method == "error" and not params.get("willRetry"):
                    err = params.get("error") or {}
                    raise ProviderError(f"Codex error: {str(err.get('message') or 'unknown')[:200]}", 500)
                elif method == "turn/completed":
                    finished = True
                    t = params.get("turn") or {}
                    if t.get("status") == "failed":
                        err = t.get("error") or {}
                        raise ProviderError(f"Codex turn failed: {str(err.get('message') or 'unknown')[:200]}", 500)
                    yield ("stop", "end_turn")
                    return
        finally:
            if not suspended:
                client.unsubscribe(thread_id)
                if not finished:
                    self._interrupt(client, thread_id, turn_id)


def _quiet(fn, *a):
    try:
        fn(*a)
    except Exception:
        pass


def _deny(client: CodexClient, msg: dict) -> None:
    method = msg.get("method")
    if method in _V2_APPROVALS:
        client.reply(msg, {"decision": "cancel"})
    elif method in _V1_APPROVALS:
        client.reply(msg, {"decision": "abort"})
    else:
        client.reply(msg, error={"code": -32601, "message": "not supported by Nova"})


def create(data_dir: Path, effort: str = "low") -> ChatGPT:
    return ChatGPT(codex_bin=find_codex(), workdir=str(data_dir / "chatgpt-workdir"), effort=effort or "low")
