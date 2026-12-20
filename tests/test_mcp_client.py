"""Nova's own MCP client against a fake server: over stdio and over HTTP."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit.integrations import mcp_client as C  # noqa: E402
from novakit.integrations import mcp_find as F  # noqa: E402
from tests.fake_mcp import PYTHON, HttpServer  # noqa: E402

HERE = Path(__file__).with_name("fake_mcp.py")


def entry(tmp_path, **how):
    p = tmp_path / ".some" / "mcp.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"mcpServers": {"it": how}}))
    return F.find(tmp_path, force=True)[0]


def text(r):
    return r["content"][0]["text"]


def test_a_program_is_started_asked_and_ended(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "nova-own")
    monkeypatch.setenv("OTHER", "filled")
    fake = tmp_path / "server.py"                                # outside Nova's folder: what is in it counts as Nova itself
    fake.write_text(HERE.read_text())
    s = C.connect(entry(tmp_path, command=PYTHON, args=[str(fake)], env={"FAKE_KEY": "${env:OTHER}-hunter2"}))
    try:
        assert [t["name"] for t in s.tools()] == ["list_events", "delete_event"]        # both pages
        assert text(s.call("list_events", {"day": "now"})) == "list_events {'day': 'now'}"
        seen = json.loads(text(s.call("env", {})))
        assert seen["secret"] == "filled-hunter2" and "ANTHROPIC_API_KEY" not in seen["env"] and "OTHER" not in seen["env"]
        assert text(s.call("asks", {})) == "-32601"                                     # what it asks of Nova is refused
        with pytest.raises(C.McpError, match="stopped"):
            s.call("die", {})
        with pytest.raises(C.McpError):
            s.call("list_events", {})
    finally:
        s.close()
    assert not s.alive


def test_what_cannot_be_started_is_said_without_its_settings(tmp_path):
    for how in ({"command": "/nowhere/hunter2", "args": []}, {"command": PYTHON, "args": ["-c", "pass  # hunter2"]}):
        with pytest.raises(C.McpError) as e:
            C.connect(entry(tmp_path, **how), timeout=10)
        assert "hunter2" not in str(e.value)
    with pytest.raises(C.SignIn):
        C.connect(entry(tmp_path, command=PYTHON, args=["${input:key}"]))


@pytest.mark.parametrize("stream", (False, True))
def test_over_http(tmp_path, stream):
    server = HttpServer(wants="Bearer hunter2", stream=stream)
    try:
        s = C.connect(entry(tmp_path, url=server.url, headers={"Authorization": "Bearer hunter2"}))
        assert len(s.tools()) == 2 and text(s.call("list_events", {})) == "list_events {}"
        assert server.seen[-1][1]["Mcp-Session-Id"] == "s1" and server.seen[-1][1]["Mcp-Protocol-Version"] == C.PROTOCOL
        with pytest.raises(C.SignIn) as e:
            C.connect(entry(tmp_path, url=server.url))
        assert "hunter2" not in str(e.value)
    finally:
        server.close()


def test_headers_follow_to_no_other_address(tmp_path):
    other = HttpServer()
    server = HttpServer(redirect=other.url)
    try:
        with pytest.raises(C.McpError, match="another address"):
            C.connect(entry(tmp_path, url=server.url, headers={"Authorization": "Bearer hunter2"}))
        assert other.seen == []
    finally:
        server.close()
        other.close()


def test_a_message_that_makes_no_sense_ends_nothing(tmp_path):
    fake = tmp_path / "server.py"
    fake.write_text("print('{\"id\": [1], \"result\": {}}', flush=True)\n" + HERE.read_text())
    s = C.connect(entry(tmp_path, command=PYTHON, args=[str(fake)], env={"FAKE_KEY": "x"}))
    try:
        assert len(s.tools()) == 2
    finally:
        s.close()
