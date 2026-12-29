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

import json
import queue
import threading
import time
from pathlib import Path
from typing import Iterator

from .http import ProviderError
from .wire import MissingKey, data_url
from novakit.brain.providers.chatgpt_codex import CodexClient, find_codex, launch_argv, shared_client


class SetupNeeded(MissingKey):
    """Codex is missing or signed out: said to the user as is, with the fix."""

    def __init__(self, text: str):
        Exception.__init__(self, text)
        self.vendor, self.env = "chatgpt", ""

TURN_TIMEOUT_S = 90.0     # Freefall turn_timeout_s
TOOL_WAIT_S = 600.0       # how long a Codex turn may wait for Nova to run a tool (approvals included)
PREAMBLE = ("You are running inside Nova, a voice assistant, through the Codex CLI. Use only the tools "
            "Nova gives you, never write tool calls as chat text, and keep spoken replies short.\n\n")

ALLOWED_ITEMS = {"userMessage", "agentMessage", "reasoning", "plan", "dynamicToolCall", "contextCompaction"}
_V1_APPROVALS = {"execCommandApproval", "applyPatchApproval"}
_V2_APPROVALS = {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}

SIGN_IN_HINT = "Run codex login in Terminal and choose Sign in with ChatGPT."
INSTALL_HINT = ("Nova could not find a trusted Codex CLI. Install it yourself (developers.openai.com/codex), "
                "run codex login, or set NOVA_CODEX_BIN to its absolute path.")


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

    def _open_turn(self, model: str, req: dict):
        """The client, thread, turn and event queue for this request: the suspended turn the tool result goes
        back to, or a new thread and turn."""
        sus, result = self._results_for_suspended(req)
        if sus is not None:
            client, thread_id, turn_id, q = sus.client, sus.thread_id, sus.turn_id, sus.q
            items = [{"type": "inputText", "text": ("Error: " if result["is_error"] else "") +
                      ("\n".join(p["text"] for p in result["content"] if p["type"] == "text") or "(done)")}]
            items += [{"type": "inputImage", "imageUrl": data_url(p)} for p in result["content"] if p["type"] == "image"]
            client.reply(sus.msg, {"success": not result["is_error"], "contentItems": items})
            self._drop_suspended()
            return client, thread_id, turn_id, q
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
        return client, thread_id, turn_id, q

    def _answer_request(self, msg: dict, names: set, client, thread_id, turn_id, q) -> list[tuple]:
        """A request from Codex: a tool call of ours is held until its result comes back (and reported as events);
        anything else is refused."""
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "item/tool/call" and params.get("tool") in names and not params.get("namespace"):
            call = str(params.get("callId") or "") or f"codex_{int(time.time() * 1000)}"
            args = params.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            self._suspended[call] = _Suspended(client, msg, thread_id, turn_id, q, time.monotonic() + TOOL_WAIT_S)
            return [("tool", call, params.get("tool"), args if isinstance(args, dict) else {}), ("stop", "tool_use")]
        _deny(client, msg)
        raise ProviderError(f"Codex asked for {method or 'a tool'}, which Nova does not allow; "
                            "the reply was stopped")

    @staticmethod
    def _notification(method, params: dict, names: set) -> list[tuple]:
        """The events one Codex notification gives (none for most); raises for a step Nova does not allow or a
        failed turn."""
        if method == "item/started":
            item = params.get("item") or {}
            kind, tool = item.get("type"), item.get("tool")
            if kind not in ALLOWED_ITEMS or (kind == "dynamicToolCall" and tool not in names):
                raise ProviderError(f"Codex started a {kind} step, which Nova does not allow; "
                                    "the reply was stopped")
        elif method == "item/agentMessage/delta":
            d = str(params.get("delta") or "")
            return [("text", d)] if d else []
        elif method == "thread/tokenUsage/updated":
            last = (params.get("tokenUsage") or {}).get("last") or {}
            return [("usage", last.get("inputTokens"), last.get("outputTokens"))]
        elif method == "error" and not params.get("willRetry"):
            err = params.get("error") or {}
            raise ProviderError(f"Codex error: {str(err.get('message') or 'unknown')[:200]}", 500)
        elif method == "turn/completed":
            t = params.get("turn") or {}
            if t.get("status") == "failed":
                err = t.get("error") or {}
                raise ProviderError(f"Codex turn failed: {str(err.get('message') or 'unknown')[:200]}", 500)
            return [("stop", "end_turn")]
        return []

    def _run(self, model: str, req: dict) -> Iterator[tuple]:
        names = {t["name"] for t in req["tools"]}
        client, thread_id, turn_id, q = self._open_turn(model, req)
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
                if "id" in msg:   # a request from Codex
                    events = self._answer_request(msg, names, client, thread_id, turn_id, q)
                    suspended = True
                    yield from events
                    return
                method = msg.get("method")
                finished = method == "turn/completed"     # a failed turn is over too: nothing to interrupt
                yield from self._notification(method, msg.get("params") or {}, names)
                if finished:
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
