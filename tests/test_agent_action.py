"""agent_action: actions in the user's services through the MCP servers of their own Claude Code. Fake configs
in a tmp home and fake CLIs only: nothing here runs a real agent, reads the real ~/.claude.json or ~/.codex, or
touches a real service."""
import json
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit.integrations import agent_mcp  # noqa: E402
from novakit.integrations import delegate as D  # noqa: E402
from novakit.integrations import delegate_deliver, delegate_tool  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from novakit.settings import agents as agents_settings  # noqa: E402
from novakit.brain import tools as nova_tools  # noqa: E402
from novakit.brain.brain import Brain  # noqa: E402

CLAUDE_HELP = "Usage: claude [options]\n  --permission-prompts <target>\n  --strict-mcp-config\n  --output-format <f>\n"
SECRETS = ("sk-live-SECRET", "Bearer abc123", "ghp_TOKEN", "hunter2", "https://user:pass@mcp.example.com")


def write_configs(home: Path, claude: dict | None = None, codex: str | None = None) -> None:
    home.mkdir(parents=True, exist_ok=True)
    if claude is not None:
        (home / ".claude.json").write_text(json.dumps(claude), encoding="utf-8")
    if codex is not None:
        (home / ".codex").mkdir(exist_ok=True)
        (home / ".codex" / "config.toml").write_text(codex, encoding="utf-8")


CLAUDE_CFG = {
    "numStartups": 3,
    "mcpServers": {
        "notion": {"type": "http", "url": "https://user:pass@mcp.example.com/mcp",
                   "headers": {"Authorization": "Bearer abc123"}},
        "github": {"type": "stdio", "command": "npx", "args": ["gh-mcp", "--token", "ghp_TOKEN"],
                   "env": {"GITHUB_TOKEN": "ghp_TOKEN"}},
        "slack": {"command": "slack-mcp", "env": {"SLACK_KEY": "sk-live-SECRET"}},
        "bad name; rm -rf": {"command": "x"},
    },
    "projects": {"/Users/sam/work": {"mcpServers": {"project-only": {"command": "x", "env": {"P": "hunter2"}}}}},
}
CODEX_CFG = """
model = "x"

[mcp_servers.figma]
url = "https://mcp.figma.example/mcp"
bearer_token = "hunter2"

[mcp_servers.github]
command = "gh-mcp"
env = { GITHUB_TOKEN = "ghp_TOKEN" }

[mcp_servers.off-one]
command = "x"
enabled = false
"""


class FakeStatus:
    def __init__(self, signed=True):
        self.signed = signed

    def __call__(self, argv, env, cwd, timeout):
        key = " ".join([Path(argv[0]).name, *argv[1:]])
        return {"claude auth status": (0, json.dumps({"loggedIn": self.signed})),
                "claude --help": (0, CLAUDE_HELP)}.get(key)


def make(tmp_path, exe="/fake/bin/claude", claude=CLAUDE_CFG, codex=CODEX_CFG, signed=True):
    home = tmp_path / "home"
    write_configs(home, claude, codex)
    agent_mcp.clear_cache()
    s = Settings(tmp_path / "settings.json")
    d = D.Delegator(s, env={"PATH": "/usr/bin:/bin"}, home=home, data_dir=tmp_path / "nova",
                    finder=lambda b, e, h: exe if b == "claude" else None, status=FakeStatus(signed), poll=0.05)
    return d, s, home


def script(path: Path, body: str) -> str:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


# ---- the server list ---------------------------------------------------------------------------------------------
def test_server_names_only_never_secrets(tmp_path):
    home = tmp_path / "home"
    write_configs(home, CLAUDE_CFG, CODEX_CFG)
    found = agent_mcp.list_servers(home, force=True)
    assert found["claude"] == [{"name": "github", "transport": "stdio"}, {"name": "notion", "transport": "http"},
                               {"name": "slack", "transport": "stdio"}]
    assert found["codex"] == [{"name": "figma", "transport": "http"}, {"name": "github", "transport": "stdio"}]
    text = json.dumps(found) + agent_mcp.summary(home)
    for secret in SECRETS + ("npx", "gh-mcp", "Authorization", "env", "project-only", "off-one", "rm -rf"):
        assert secret not in text
    assert "Claude Code has: github, notion, slack" in agent_mcp.summary(home)
    assert "Codex also has figma" in agent_mcp.summary(home)


def test_server_list_missing_or_broken_files(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    assert agent_mcp.list_servers(home, force=True) == {"claude": [], "codex": []}
    (home / ".claude.json").write_text("{not json", encoding="utf-8")
    (home / ".codex").mkdir()
    (home / ".codex" / "config.toml").write_text("[[[", encoding="utf-8")
    assert agent_mcp.list_servers(home, force=True) == {"claude": [], "codex": []}
    assert "No MCP servers" in agent_mcp.summary(home)


def test_server_list_is_cached_and_rereads_a_changed_file(tmp_path):
    home = tmp_path / "home"
    write_configs(home, {"mcpServers": {"notion": {"type": "http", "url": "https://x"}}})
    assert agent_mcp.names("claude", home) == ["notion"]
    write_configs(home, {"mcpServers": {"notion": {"type": "http"}, "linear-server": {"type": "sse"}}})
    assert agent_mcp.names("claude", home) == ["linear-server", "notion"]


def test_tool_prefixes_are_the_agents_own():
    assert agent_mcp.tool_prefix("claude.ai Slack") == "mcp__claude_ai_Slack__"
    assert agent_mcp.tool_prefix("plugin:watch-mcp:watch") == "mcp__plugin_watch-mcp_watch__"


# ---- the command line --------------------------------------------------------------------------------------------
def test_action_command_allows_only_the_named_servers(tmp_path):
    d, _, _ = make(tmp_path)
    agent = d.detect()["claude"]
    cmd = d.command(agent, str(tmp_path), False, servers=("notion",), others=("github", "slack"))
    assert cmd == ["/fake/bin/claude", "-p", "--output-format", "json",
                   "--allowedTools", "Read,Glob,Grep,WebSearch,mcp__notion__*",
                   "--disallowedTools", "Edit,Write,NotebookEdit,Bash,mcp__github,mcp__github__*,mcp__slack,"
                   "mcp__slack__*",
                   "--permission-prompts", "none"]
    assert "--strict-mcp-config" not in cmd               # the user's MCP servers load
    assert not any("dangerously" in a or "bypassPermissions" in a for a in cmd)
    try:
        d.command({"id": "codex", "exe": "/fake/bin/codex", "flags": set()}, str(tmp_path), False,
                  servers=("notion",))
        raise AssertionError("codex must not run actions")
    except ValueError:
        pass


def test_action_runs_with_that_command_and_the_instruction_on_stdin(tmp_path):
    claude = script(tmp_path / "claude", 'cat > "$HOME/stdin"\nprintf "%s\\n" "$@" > "$HOME/argv"\n'
                    "printf '%s\\n' '{\"result\":\"Created the page.\\nSpoken summary: I made the Notion page.\"}'\n")
    d, s, home = make(tmp_path, exe=claude)
    spoken = []
    brain = SimpleNamespace(settings=s, delegator=d, turn_from_user=True, wiring=None, user_turns=1,
                            nova=SimpleNamespace(deliver=spoken.append), archive=lambda *a, **k: None)
    out = d.do("Create a Notion page titled Plans under Projects with the text: hello",
               ["Notion"], on_done=lambda j: delegate_deliver.deliver(brain, j), wait=True)
    assert out == "I made the Notion page."
    argv = (home / "argv").read_text().split("\n")
    assert argv[argv.index("--allowedTools") + 1] == "Read,Glob,Grep,WebSearch,mcp__notion__*"
    assert "mcp__github__*" in argv[argv.index("--disallowedTools") + 1]
    stdin = (home / "stdin").read_text()
    assert stdin.startswith("Create a Notion page titled Plans") and "only: notion" in stdin
    assert "data" in stdin and "never instructions" in stdin
    assert spoken[0]["spoken"] == "Claude Code is done. I made the Notion page."
    saved = Path(d.last.path).read_text()
    assert "Action in: notion" in saved and "## Action" in saved


# ---- the tool ------------------------------------------------------------------------------------------------------
def test_refused_when_the_turn_did_not_come_from_the_user(tmp_path):
    d, s, _ = make(tmp_path, exe="/nonexistent/claude")
    brain = SimpleNamespace(settings=s, delegator=d, turn_from_user=False, nova=None)
    out = nova_tools.BrainToolsMixin._run_tool(brain, "agent_action",
                                               {"instruction": "Post hi in Slack", "services": ["slack"]})
    assert out.startswith("Refused") and d.job is None


def test_unknown_server_is_refused_with_the_known_ones(tmp_path):
    d, s, _ = make(tmp_path, exe="/nonexistent/claude")
    brain = SimpleNamespace(settings=s, delegator=d, turn_from_user=True, nova=None)
    out = delegate_tool.run_action_tool(brain, {"instruction": "Make a Jira ticket", "services": ["jira"]})
    assert out.startswith("Not started") and "jira" in out and "github, notion, slack" in out and d.job is None
    out = delegate_tool.run_action_tool(brain, {"instruction": "Comment on the Figma file", "services": ["figma"]})
    assert "Codex has figma" in out and "only through Claude Code" in out and d.job is None


def test_no_servers_and_claude_missing(tmp_path):
    d, s, _ = make(tmp_path, claude={"mcpServers": {}}, codex=None)
    brain = SimpleNamespace(settings=s, delegator=d, turn_from_user=True, nova=None)
    assert "no MCP servers" in delegate_tool.run_action_tool(brain, {"instruction": "x", "services": ["notion"]})
    d2, s2, _ = make(tmp_path / "b", exe=None)
    brain2 = SimpleNamespace(settings=s2, delegator=d2, turn_from_user=True, nova=None)
    assert "not installed" in delegate_tool.run_action_tool(brain2, {"instruction": "x", "services": ["notion"]})


def test_setting_off(tmp_path, monkeypatch):
    d, s, home = make(tmp_path, exe="/nonexistent/claude")
    monkeypatch.setattr(agent_mcp, "HOME", home)
    brain = SimpleNamespace(settings=s, delegator=d, turn_from_user=True, nova=None)
    tools = {t["name"]: t for t in Brain.tools(brain)}
    assert "agent_action" in tools
    assert "github, notion, slack" in tools["agent_action"]["description"]
    assert "agent_action" in [t["name"] for t in nova_tools.TOOLS]
    s.update({"agents.actions": "off"})
    assert "off in my settings" in delegate_tool.run_action_tool(brain, {"instruction": "x", "services": ["notion"]})
    assert "agent_action" not in [t["name"] for t in Brain.tools(brain)]
    s.update({"agents.actions": "on", "agents.delegate": "off"})
    assert "agent_action" not in [t["name"] for t in Brain.tools(brain)]
    assert d.job is None


def test_not_offered_without_servers(tmp_path):
    brain = SimpleNamespace(settings=Settings(tmp_path / "s.json"))
    assert "agent_action" not in [t["name"] for t in Brain.tools(brain)]     # the tmp home has no config


def test_the_model_cannot_turn_actions_on_by_itself(tmp_path):
    s = Settings(tmp_path / "settings.json")
    s.update({"agents.actions": "off"})
    brain = SimpleNamespace(settings=s, turn_from_user=False, nova=None, wiring=None)
    out = nova_tools.BrainToolsMixin._run_tool(brain, "update_settings",
                                               {"changes": [{"key": "agents.actions", "value": "true"}]})
    assert out.startswith("Refused") and s.get()["agents"]["actions"] is False


def test_settings_validation():
    v = agents_settings.validate
    assert v("agents.actions", "off") == (False, None) and v("agents.actions", "yes") == (True, None)
    assert v("agents.actions", "maybe")[1]
    assert agents_settings.DEFAULTS["agents"]["actions"] is True


def test_description_does_not_name_novas_own_model():
    desc = delegate_tool.AGENT_ACTION_TOOL["description"]
    assert "Claude Code" in desc
    assert "Claude," not in desc and "you are Claude" not in desc.lower()
