"""MCP server (novakit/integrations/mcp_server.py): verbs over a fake adapter, JSON-RPC, loopback HTTP with token auth, stdio bridge.
No Keychain, no network beyond 127.0.0.1 ephemeral ports, no real input."""
import io
import json
import os
import stat
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["NOVA_NO_KEYCHAIN"] = "1"
os.environ.pop("NOVA_MCP_TOKEN", None)

from novakit.integrations import mcp_server as M  # noqa: E402

TOKEN = "t" * 40


class FakeAdapter:
    def __init__(self, mode="dry-run", consent=False):
        self._mode, self.consent, self.is_busy = mode, consent, False
        self.lines, self.tasks, self.stopped = [], [], False
        self.reply = json.dumps({"answers": [{"name": "open", "type": "predicate", "probability": 0.9}]})

    def mode(self):
        return self._mode

    def set_mode(self, m):
        self._mode = m

    def drive_consent(self):
        return self.consent

    def busy(self):
        return self.is_busy

    def label(self):
        return "listening"

    def screenshot(self):
        return b"\xff\xd8jpeg"

    def view(self):
        return "Front app: Notes"

    def run_line(self, line):
        if "9 9" in line:
            raise M.ToolError("needs a spoken yes")
        self.lines.append(line)
        return f"ran: {line}"

    def point(self, instruction, dry_run):
        return f"pointer {'pressed' if dry_run else 'done'}", [instruction]

    def decide_raw(self, system, user_text, jpeg):
        self.decide_args = (system, json.loads(user_text), jpeg)
        return self.reply

    def start_task(self, task):
        self.tasks.append(task)

    def stop(self):
        self.stopped = True


def core(**kw):
    a = FakeAdapter(**kw)
    return M.McpCore(M.Service(a)), a


def call(c, name, args=None):
    return c.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}})["result"]


def test_initialize_and_tool_list_match_freefall_verbs():
    c, _ = core()
    r = c.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert r["result"]["protocolVersion"] == "2025-03-26" and r["result"]["capabilities"]["tools"]
    assert "Claude" not in json.dumps(r)
    names = {t["name"] for t in c.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
    assert names == {f"nova_{v}" for v in ("observe", "run_task", "task_status", "tasks", "act", "point", "decide",
                                           "stop", "set_mode")}
    assert c.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert c.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})["error"]["code"] == -32601


def test_observe_returns_image_and_state():
    c, _ = core()
    r = call(c, "nova_observe")
    data = json.loads(r["content"][0]["text"])
    assert data["mode"] == "dry-run" and data["label"] == "listening" and data["view"].startswith("Front app")
    assert r["content"][1]["type"] == "image" and r["content"][1]["mimeType"] == "image/jpeg"


def test_act_by_mode():
    c, a = core()
    r = call(c, "nova_act", {"lines": ["click 10 20", "type hello"]})
    assert r["structuredContent"]["result"] == ["dry-run, not run: click 10 20", "dry-run, not run: type hello"]
    assert a.lines == []
    a._mode = "guide"
    assert "guide mode never acts" in call(c, "nova_act", {"lines": ["click 1 1"]})["content"][0]["text"]
    a._mode = "drive"
    r = call(c, "freefall_act", {"lines": ["click 1 1", "click 9 9", "click 2 2"]})   # freefall_ alias accepted
    assert a.lines == ["click 1 1"]                                                   # stops at the refusal
    assert "refused" in r["structuredContent"]["result"][-1]
    assert "unknown command" in call(c, "nova_act", {"lines": ["explode"]})["content"][0]["text"]
    a.is_busy = True
    assert call(c, "nova_act", {"lines": ["click 1 1"]})["isError"]
    assert call(c, "nova_act", {"lines": "click 1 1"})["isError"]
    assert call(c, "nova_act", {"lines": ["wait 1"] * 30})["isError"]


def test_point_and_point_line_in_act():
    c, a = core()
    assert call(c, "nova_point", {"instruction": "Click Apply"})["structuredContent"]["result"][0] == "pointer pressed"
    a._mode = "drive"
    r = call(c, "nova_act", {"lines": ['point "Click Apply"']})
    assert r["structuredContent"]["result"] == ["pointer done", "Click Apply"]
    a._mode = "guide"
    assert call(c, "nova_point", {"instruction": "Click"})["isError"]


def test_modes_and_consent():
    c, a = core()
    assert call(c, "nova_set_mode", {"mode": "drive"})["isError"]          # no consent
    assert "not available" in call(c, "nova_set_mode", {"mode": "background"})["content"][0]["text"]
    assert call(c, "nova_set_mode", {"mode": "guide"})["structuredContent"] == {"mode": "guide"}
    a.consent = True
    assert call(c, "nova_set_mode", {"mode": "drive"})["structuredContent"] == {"mode": "drive"}
    a.is_busy = True
    assert call(c, "nova_set_mode", {"mode": "dry-run"})["isError"]


def test_tasks_lifecycle_and_stop():
    c, a = core()
    r = call(c, "nova_run_task", {"text": "Open Notes"})["structuredContent"]
    assert r == {"task_id": 1, "state": "queued"} and a.tasks[0]["text"] == "Open Notes"
    assert call(c, "nova_run_task", {"text": "x", "provider": "openai:gpt"})["isError"]
    assert call(c, "nova_run_task", {"text": "  "})["isError"]
    st = call(c, "nova_task_status", {"id": 1})["structuredContent"]
    assert st["state"] == "queued" and st["origin"] == "model"
    assert call(c, "nova_task_status", {"id": 99})["isError"]
    assert call(c, "nova_stop")["structuredContent"] == {"stopped": True} and a.stopped
    assert call(c, "nova_tasks")["structuredContent"]["result"][0]["state"] == "stopped"


def test_decide_validates_and_parses():
    c, a = core()
    q = [{"name": "open", "kind": "predicate", "instructions": "Is Notes open?"}]
    r = call(c, "nova_decide", {"questions": q})["structuredContent"]["result"][0]
    assert r["probability"] == 0.9 and r["backend"] == "nova"
    assert a.decide_args[1]["questions"][0]["type"] == "predicate" and a.decide_args[2]
    a.reply = "not json"
    assert call(c, "nova_decide", {"questions": q})["isError"]
    assert call(c, "nova_decide", {"questions": [{"name": "c", "kind": "choice", "instructions": "x",
                                                  "options": ["a"]}]})["isError"]
    a.reply = json.dumps({"answers": [{"name": "s", "type": "score", "score": 7}]})
    assert call(c, "nova_decide", {"questions": [{"name": "s", "kind": "score", "instructions": "x",
                                                  "levels": 5}]})["isError"]


# ------------------------------------------------------------------ token
def test_token_file_is_private_and_stable(tmp_path):
    p = tmp_path / "mcp-token"
    t = M.load_token(p, keychain=False)
    assert M.valid_token(t) and stat.S_IMODE(p.stat().st_mode) == 0o600
    assert M.load_token(p, keychain=False) == t
    with pytest.raises(ValueError):
        M.load_token(tmp_path / "none", create=False, keychain=False)
    assert not M.valid_token("short") and not M.valid_token("a b" * 20)


# ------------------------------------------------------------------ HTTP
def _post(port, body, headers=None):
    h = {"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"}
    h.update(headers or {})
    h = {k: v for k, v in h.items() if v is not None}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=json.dumps(body).encode(), headers=h,
                                 method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_http_server_auth_host_origin():
    c, _ = core()
    with pytest.raises(ValueError):
        M.McpHttpServer(c, TOKEN, host="0.0.0.0")
    with pytest.raises(ValueError):
        M.McpHttpServer(c, "short", port=0)
    srv = M.McpHttpServer(c, TOKEN, port=0).start()
    try:
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        code, body = _post(srv.port, ping)
        assert code == 200 and json.loads(body)["result"] == {}
        assert _post(srv.port, ping, {"Authorization": None})[0] == 401
        assert _post(srv.port, ping, {"Authorization": "Bearer " + "x" * 40})[0] == 401
        assert _post(srv.port, ping, {"Origin": "https://evil.example"})[0] == 403
        assert _post(srv.port, ping, {"Host": "evil.example"})[0] == 403
        assert _post(srv.port, ping, {"Origin": "http://localhost:3000"})[0] == 200
        assert _post(srv.port, {"jsonrpc": "2.0", "method": "notifications/initialized"})[0] == 202
    finally:
        srv.stop()


def test_stdio_bridge_forwards_and_reports_nova_down():
    out = io.StringIO()
    sent = []
    M.stdio_bridge(1, TOKEN, stdin=io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n\nnot json\n'), stdout=out,
                   post=lambda b: (sent.append(b), (200, b'{"jsonrpc":"2.0","id":1,"result":{}}'))[1])
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert lines[0]["result"] == {} and lines[1]["error"]["code"] == -32700 and len(sent) == 1

    def down(b):
        raise OSError("refused")
    out = io.StringIO()
    M.stdio_bridge(1, TOKEN, stdin=io.StringIO('{"jsonrpc":"2.0","id":7,"method":"ping"}\n'), stdout=out, post=down)
    err = json.loads(out.getvalue())["error"]["message"]
    assert "not running" in err and TOKEN not in out.getvalue()


# ------------------------------------------------------------------ wiring and settings
def test_handle_event_runs_a_model_origin_turn():
    class Brain:
        turn_from_user = True
        history = [{"role": "assistant", "content": [{"type": "text", "text": "I opened Notes."}]}]

    class Nova:
        brain = Brain()
        seen = None

        def converse(self, content):
            Nova.seen = (self.brain.turn_from_user, content[0]["text"])

    svc = M.Service(FakeAdapter())
    M.SERVICE = svc
    try:
        tid = svc.run_task("Open Notes")["task_id"]
        assert M.handle_event(Nova(), ("mcp_task", {"id": tid, "text": "Open Notes", "mode": "dry-run"}))
        assert Nova.seen[0] is False and "not from the user" in Nova.seen[1]
        st = svc.task_status(tid)
        assert st["state"] == "done" and st["notes"] == ["I opened Notes."]
        assert not M.handle_event(Nova(), ("say", "x"))
    finally:
        M.SERVICE = None


def test_settings_blocks(tmp_path):
    from novakit.settings import Settings
    s = Settings(tmp_path / "settings.json")
    cfg = s.get()
    assert cfg["mcp"] == {"enabled": False, "port": 8766, "mode": "dry-run", "drive_consent": False}
    assert cfg["pointer"]["grounder"] == "off"
    assert s.update({"mcp.mode": "Dry run"}).startswith("Nothing changed")       # already dry-run
    assert s.update({"mcp.mode": "guide"}).startswith("Changed")
    assert s.update({"mcp.mode": "background"}).startswith("Nothing changed")
    assert s.update({"mcp.port": 80}).startswith("Nothing changed")
    assert s.update({"pointer.grounder": "model", "pointer.model": "openrouter:google/gemini-3.1-flash-lite"}
                    ).startswith("Changed")
    assert s.update({"pointer.url": "ws://u:p@h/ws"}).startswith("Nothing changed")
    assert s.update({"pointer.url": "ws://127.0.0.1:8770/ws", "pointer.guard_box": "0,0,100,100"}).startswith("Changed")
    assert s.update({"pointer.url": ""}).startswith("Changed")
    assert s.update({"pointer.max_presses": 50}).startswith("Nothing changed")
