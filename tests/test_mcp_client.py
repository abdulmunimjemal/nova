"""Nova's own MCP client against a fake server: over stdio and over HTTP."""
import json
from pathlib import Path

import pytest

from novakit.integrations import mcp_client as C
from novakit.integrations import mcp_find as F
from tests.fake_mcp import PYTHON, HttpServer

HERE = Path(__file__).with_name("fake_mcp.py")


def entry(tmp_path, **how):
    p = tmp_path / ".some" / "mcp.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"mcpServers": {"it": how}}))
    return F.find(tmp_path, force=True)[0]


def text(r):
    return r["content"][0]["text"]


def test_a_program_gets_only_its_own_secrets_and_a_crash_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "nova-own")
    monkeypatch.setenv("OTHER", "filled")
    fake = tmp_path / "server.py"
    fake.write_text(HERE.read_text())
    s = C.connect(entry(tmp_path, command=PYTHON, args=[str(fake)], env={"FAKE_KEY": "${env:OTHER}-hunter2"}))
    try:
        assert [t["name"] for t in s.tools()] == ["list_events", "delete_event"]
        seen = json.loads(text(s.call("env", {})))
        assert seen["secret"] == "filled-hunter2" and "ANTHROPIC_API_KEY" not in seen["env"]
        assert text(s.call("asks", {})) == "-32601"                          # what it asks of Nova is refused
        with pytest.raises(C.McpError):
            s.call("die", {})
    finally:
        s.close()
    assert not s.alive


def test_errors_never_carry_the_settings_and_leave_nothing_behind(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(C.tempfile, "tempdir", str(scratch))
    for how in ({"command": "/nowhere/hunter2", "args": []}, {"command": PYTHON, "args": ["-c", "pass  # hunter2"]}):
        with pytest.raises(C.McpError) as e:
            C.connect(entry(tmp_path, **how), timeout=10)
        assert "hunter2" not in str(e.value)
    assert list(scratch.iterdir()) == []                  # the empty folder each server runs in is gone again


@pytest.mark.parametrize("stream", (False, True))
def test_over_http_and_a_missing_sign_in(tmp_path, stream):
    server = HttpServer(wants="Bearer hunter2", stream=stream)
    try:
        s = C.connect(entry(tmp_path, url=server.url, headers={"Authorization": "Bearer hunter2"}))
        assert text(s.call("list_events", {})) == "list_events {}"
        with pytest.raises(C.SignIn) as e:
            C.connect(entry(tmp_path, url=server.url))
        assert "hunter2" not in str(e.value)
    finally:
        server.close()


def test_headers_follow_to_no_other_address(tmp_path):
    other = HttpServer()
    server = HttpServer(redirect=other.url)
    try:
        with pytest.raises(C.McpError):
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
