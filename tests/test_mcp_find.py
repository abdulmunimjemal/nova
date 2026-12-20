"""The MCP servers the user set up in any program, recognised by the shape of the file. Fake homes only."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit.core import paths  # noqa: E402
from novakit.integrations import mcp_find as F  # noqa: E402

SECRETS = ("sk-live-SECRET", "Bearer abc123", "hunter2", "user:pass")


def put(home: Path, name: str, what) -> Path:
    p = home / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(what if isinstance(what, str) else json.dumps(what), encoding="utf-8")
    return p


def names(home):
    return [(e.program, e.name, e.kind) for e in F.find(home, force=True)]


URL = {"url": "https://user:pass@mcp.example.com/mcp", "headers": {"Authorization": "Bearer abc123"}}


def test_every_shape_in_any_program(tmp_path):
    put(tmp_path, ".claude.json", {"mcpServers": {"notes": {"type": "http", **URL}, "bad name; rm": {"command": "x"}},
                                   "projects": {"/work/a": {"mcpServers": {"only-there": {"command": "x"}}}}})
    put(tmp_path, ".never-heard-of/deep/er/settings.json", {"mcpServers": {"tickets": {"command": "npx", "args": ["t"], "env": {"K": "hunter2"}}}})
    put(tmp_path, ".config/coder/coder.jsonc", '{ // mine\n "mcp": {"chat": {"type": "local", "command": ["chat", "--x"],\n'
        ' "environment": {"K": "hunter2"}}, "far": {"type": "remote", "url": "https://far.example/a//b"}, /* no */\n "off": {"command": "x", "enabled": false},}}')
    put(tmp_path, ".config/bird/config.yaml", "extensions:\n  files:\n    type: stdio\n    cmd: files-mcp\n    envs: {K: hunter2}\n"
        "  inside:\n    type: builtin\n")
    put(tmp_path, ".lab/config.toml", '[mcp_servers.paint]\nurl = "https://paint.example/mcp"\n[mcp_servers.gone]\ncommand = "x"\nenabled = false\n')
    put(tmp_path, "Library/Application Support/Editor/User/mcp.json", {"servers": {"repo": {"type": "http", "url": "https://repo.example"}}})
    put(tmp_path, "Library/Application Support/Zed/settings.json", {"context_servers": {"pg": {"command": {"path": "pg", "args": ["a"]}}}})
    assert names(tmp_path) == [
        ("Bird", "files", "stdio"), ("Claude", "notes", "http"), ("Coder", "chat", "stdio"), ("Coder", "far", "http"),
        ("Editor", "repo", "http"), ("Lab", "paint", "http"), ("Never Heard Of", "tickets", "stdio"), ("Zed", "pg", "stdio")]
    by = {e.name: F.launch(e) for e in F.find(tmp_path)}
    assert by["chat"]["argv"] == ["chat", "--x"] and by["chat"]["env"] == {"K": "hunter2"} and by["pg"]["argv"] == ["pg", "a"]
    assert by["notes"]["headers"] == URL["headers"] and by["far"]["url"] == "https://far.example/a//b"
    assert not any(x in repr(F.find(tmp_path)) for x in SECRETS)            # what is found holds no secret


def test_what_only_looks_like_one_is_left_out(tmp_path):
    put(tmp_path, ".editor/lsp.json", {"languageServers": {"py": {"command": "pyls", "args": []}}})
    put(tmp_path, ".editor/package.json", {"mcp-thing": {"author": {"url": "https://x"}, "repository": {"type": "git", "url": "https://x"}}})
    put(tmp_path, ".editor/cache/mcp.json", {"mcpServers": {"a": {"command": "x"}}})
    put(tmp_path, ".editor/plugins/b/mcp.json", {"mcpServers": {"b": {"command": "x"}}})
    put(tmp_path, ".editor/mine/mcp.json", {"mcpServers": {"c": {"command": "x"}}})
    (tmp_path / ".editor/mine/.git").mkdir()
    put(tmp_path, "Documents/mcp.json", {"mcpServers": {"d": {"command": "x"}}})
    put(tmp_path, ".other/mcp.json", {"mcpServers": {"nova": {"command": "python", "args": [str(paths.ROOT / "x.py")]}}})
    put(tmp_path, ".broken/mcp.json", "{not json")
    put(tmp_path, ".broken/mcp.toml", "[[[")
    put(tmp_path, ".broken/mcp.yaml", "mcp: [")
    assert names(tmp_path) == []


def test_one_server_in_two_programs_is_the_same(tmp_path):
    for program in (".a", ".b"):
        put(tmp_path, f"{program}/mcp.json", {"mcpServers": {"x": {"command": f"/opt/{program}/draw", "args": ["--y"]}, "z": URL}})
    a, b, c, d = F.find(tmp_path, force=True)
    assert (a.same, b.same) == (c.same, d.same) and a.same != b.same


def test_it_stays_within_its_bounds(tmp_path, monkeypatch):
    put(tmp_path, ".deep/1/2/3/4/mcp.json", {"mcpServers": {"near": {"command": "x"}}})
    put(tmp_path, ".deep/1/2/3/4/5/mcp.json", {"mcpServers": {"far": {"command": "x"}}})
    put(tmp_path, ".big/mcp.json", {"mcpServers": {"big": {"command": "x" * F.MAX_BYTES}}})
    os.symlink(tmp_path, tmp_path / ".deep" / "round")
    assert names(tmp_path) == [("Deep", "near", "stdio")]
    assert F.find(tmp_path) is not F.find(tmp_path) and F.find(tmp_path) == F.find(tmp_path)
    monkeypatch.setattr(F, "MAX_S", 0.0)
    assert len(F.find(tmp_path, force=True)) <= 1


def test_tool_prefixes_are_the_agents_own():
    assert F.tool_prefix("claude.ai Slack") == "mcp__claude_ai_Slack__"
    assert F.tool_prefix("plugin:watch-mcp:watch") == "mcp__plugin_watch-mcp_watch__"
