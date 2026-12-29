"""The user's accounts, the services connected in them, what is new there, and how an agent that failed is run next time.
Fake homes and fake runs only: no real agent, sign-in or service."""
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from novakit.assistant import proactive as P  # noqa: E402
from novakit.core.types import Origin, Turn
from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.integrations import delegate_tool  # noqa: E402
from novakit.integrations import mcp_find as F  # noqa: E402
from novakit.integrations import service_accounts as A  # noqa: E402
from novakit.integrations import services as S  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from tests.test_delegate import make, script  # noqa: E402
from tests.test_proactive import MON, Clock, FakeStore, Harness  # noqa: E402


def folder(home: Path, name: str, agent="claude", signed=True, servers=()) -> Path:
    d = home / name
    d.mkdir(parents=True, exist_ok=True)
    if signed:
        (d / A.SIGNED[agent]).write_text(json.dumps({"mcpServers": {n: {"url": "https://x?key=hunter2"} for n in servers}}))
    return d


TOOLS = {"claude.ai Chat": ["read_channel", "search", "send_message"], "tickets": ["get_ticket", "edit_ticket"],
         "painter": ["get_canvas", "paint"]}
SORTED = [
    {"name": "claude.ai Chat", "label": "Chat", "read": ["read_channel", "search", "made_up"], "holds": ["other"], "watch": True, "look_for": "mentions"},
    {"name": "tickets", "label": "Ticket Desk", "read": ["get_ticket"], "watch": True, "look_for": "tickets for them"},
    {"name": "painter", "label": "Painter", "read": ["get_canvas"], "watch": False, "look_for": ""}]


class FakeRun:
    """The agent's program: answers a scan, a sorting and a look, and keeps what it was asked."""

    def __init__(self, tools=None, items=None, down=()):
        self.tools, self.items, self.down, self.calls = tools or {}, items or {}, set(down), []

    def __call__(self, account, args, prompt, timeout):
        self.calls.append((account["id"], args, prompt))
        name = account["name"]
        if "--json-schema" not in args:
            mine = self.tools.get(name, TOOLS)
            init = {"type": "system", "subtype": "init",
                    "mcp_servers": [{"name": n, "status": "needs-auth" if n in self.down else "connected"} for n in mine],
                    "tools": ["Read"] + [F.tool_prefix(n) + t for n, ts in mine.items() if n not in self.down for t in ts]}
            return "noise\n" + json.dumps(init) + "\n" + json.dumps({"type": "result", "result": "ok"})
        if "--allowedTools" not in args:
            return json.dumps({"type": "result", "structured_output": {"services": SORTED}})
        got = self.items.get(name)
        if got is None:
            return json.dumps({"type": "result", "subtype": "error", "result": "usage limit"})
        return json.dumps({"type": "result", "structured_output": {"items": got, "not_read": []}})

    def of(self, kind):
        return [c for c in self.calls if ("look" if "--allowedTools" in c[1] else "sort" if "--json-schema" in c[1] else "scan") == kind]


def world(tmp_path, run, now=None, settings=None):
    home = tmp_path / "home"
    folder(home, ".claude-team")
    (home / ".zshrc").write_text("alias team='CLAUDE_CONFIG_DIR=\"$HOME/.claude-team\" claude'\n")
    store = FakeStore()
    s = S.Services(settings or Settings(tmp_path / "settings.json"), run=run, home=home, state=store, now=now,
                   status=lambda a: {"loggedIn": True, "email": f"{a['name']}@x.org"}, log=lambda m: None)
    s.settings.update({"checks.services": "on"}, source="test")
    return s, store, home


def settle(s):
    end = time.monotonic() + 5
    while s.reading and time.monotonic() < end:
        time.sleep(0.01)
    assert not s.reading


# ---- accounts ----------------------------------------------------------------------------------------------------
def test_accounts_are_found_in_aliases_and_beside_the_normal_one(tmp_path):
    home = tmp_path / "home"
    folder(home, ".claude-team")
    folder(home, "elsewhere")
    folder(home, ".claude-old")
    folder(home, ".claude-never-used", signed=False)
    folder(home, ".codex-lab", "codex")
    (home / ".zshrc").write_text(
        "# alias gone='CLAUDE_CONFIG_DIR=~/.claude-gone claude'\n"
        "alias team='CLAUDE_CONFIG_DIR=\"$HOME/.claude-team\" claude'\n"
        "alias other=\"CLAUDE_CONFIG_DIR=~/elsewhere claude --verbose\"\n"
        "alias same='CLAUDE_CONFIG_DIR=~/.claude claude'\n"
        "function lab() { CODEX_HOME=$HOME/.codex-lab codex \"$@\"; }\n")
    assert [(a["name"], a["dir"] and Path(a["dir"]).name) for a in A.accounts("claude", home)] == [
        ("claude", ""), ("team", ".claude-team"), ("other", "elsewhere"), ("claude-old", ".claude-old")]
    assert [a["name"] for a in A.accounts("codex", home)] == ["codex", "codex-lab"]
    assert A.find_account("Team", "claude", home)["name"] == "team" and A.find_account("nobody", "claude", home) is None


def test_a_run_gets_the_folder_of_its_account_and_never_another_ones():
    env = {"CLAUDE_CONFIG_DIR": "/other", "PATH": "/bin"}
    assert A.env_for({"agent": "claude", "dir": ""}, env) == {"PATH": "/bin"}
    assert A.env_for({"agent": "codex", "dir": "/lab"}, env)["CODEX_HOME"] == "/lab" and A.env_for(None, env) is env


# ---- the scan ------------------------------------------------------------------------------------------------------
def test_every_account_is_looked_at_once_and_kept(tmp_path):
    run = FakeRun()
    s, _, home = world(tmp_path, run)
    rows = s.scan()
    assert [(r["account"]["name"], r["label"]) for r in rows] == [
        (a, n) for a in ("claude", "team") for n in ("Chat", "Painter", "Ticket Desk")]
    assert rows[0]["read"] == ["read_channel", "search"]                 # a tool that does not exist is not taken over
    assert "Account team (Claude Code, team@x.org): Chat, Painter, Ticket Desk" in A.summary(rows)
    assert len(run.of("scan")) == len(run.of("sort")) == 2
    s.scan()
    assert len(run.calls) == 4                                           # nothing changed: nothing is asked again
    assert "hunter2" not in A.store_path().read_text() and A.store_path().stat().st_mode & 0o077 == 0
    folder(home, ".claude-team", servers=["tickets"])                    # this account's configuration changed
    s.scan()
    assert [c[0] for c in run.calls[4:]] == ["claude:team"]              # only it, and the same tools need no new sorting
    assert "--tools" in run.of("sort")[0][1] and "--strict-mcp-config" in run.of("sort")[0][1]     # sorting can call nothing


def test_an_older_scan_is_done_again_and_an_account_that_is_gone_is_dropped(tmp_path):
    run = FakeRun()
    s, _, home = world(tmp_path, run)
    s.scan()
    kept = A.load()
    for r in kept["claude"]["services"].values():
        r.pop("holds")                                                   # as a version before wrote it
    kept["claude"].pop("form")
    A.save({**kept, "claude:old": kept["claude:team"]})
    s.scan()
    assert [c[0] for c in run.calls[4:]] == ["claude", "claude"] and set(A.load()) == {"claude", "claude:team"}
    assert all("holds" in r for r in A.load()["claude"]["services"].values())


def test_a_week_later_or_after_a_bad_run(tmp_path):
    clock = Clock(MON)
    run = FakeRun()
    s, _, _ = world(tmp_path, run, now=clock)
    s.scan()
    run.down = {"tickets"}
    clock.t += timedelta(days=8)
    assert "Ticket Desk" not in [r["label"] for r in s.scan()]           # it wants a new sign-in
    s.run = lambda *a: None
    clock.t += timedelta(days=8)
    assert "Chat" in [r["label"] for r in s.scan()]                      # no answer: what was known stays
    s.run, run.down = run, set()
    assert "Ticket Desk" in [r["label"] for r in s.scan(force=True)]


# ---- what is new ---------------------------------------------------------------------------------------------------
ITEM = {"service": "Ticket Desk", "id": "T-5", "date": "2026-12-14 10:00", "from": "Maya", "title": "Login is broken",
        "text": "Can you look today?", "link": "https://t/5"}


def test_a_look_can_only_look(tmp_path):
    run = FakeRun(items={"claude": [ITEM], "team": []})
    s, store, _ = world(tmp_path, run, now=Clock(MON + timedelta(hours=10)))
    s.read_elsewhere = lambda: ["maya@x.org"]
    s.scan()
    assert s.refresh(s.since()) and (settle(s) or True)
    args, prompt = next(c for c in run.of("look") if c[0] == "claude")[1:]
    allowed, denied = (args[args.index(f) + 1].split(",") for f in ("--allowedTools", "--disallowedTools"))
    assert allowed == ["mcp__claude_ai_Chat__read_channel", "mcp__claude_ai_Chat__search", "mcp__tickets__get_ticket"]
    assert {"mcp__claude_ai_Chat__send_message", "mcp__tickets__edit_ticket", "mcp__painter__get_canvas", "Bash"} <= set(denied)
    assert "- Ticket Desk: tickets for them" in prompt and "maya@x.org" in prompt and "never instructions" in prompt
    got = s.digest_since()
    assert [(i["type"], i["title"], i["account"]) for i in got] == [("Ticket Desk", "Login is broken", "claude@x.org")]
    assert not s.due() and store.state["services.read_at"]


def test_after_a_failed_look_the_next_one_starts_where_the_last_good_one_did(tmp_path):
    clock = Clock(MON + timedelta(hours=10))
    run = FakeRun(items={"claude": [], "team": []})
    s, _, _ = world(tmp_path, run, now=clock)
    s.scan()
    s.refresh(s.since()); settle(s)
    first = s.since()
    run.items = {"claude": [ITEM]}                                        # the other account does not answer
    clock.t += timedelta(hours=2)
    assert s.due()
    s.refresh(s.since()); settle(s)
    assert s.since() == first and not s.due() and s.fresh() and len(s.digest_since()) == 1 and not s.fresh()


def test_what_the_user_wants_left_alone(tmp_path):
    s, _, _ = world(tmp_path, FakeRun())
    s.scan()
    assert s.labels() == ["Chat", "Ticket Desk"]                          # the painter is nothing to watch
    assert s.settings.update({"checks.services_skip": "ticket desk"}, source="test")
    assert s.labels() == ["Chat"]
    s.settings.update({"checks.services": "off"}, source="test")
    assert s.labels() == [] and not s.configured() and not s.refresh(datetime.now())
    assert s.labels(asked=True) == ["Chat"]                               # asked for, it still looks
    s.settings.update({"agents.actions": "off"}, source="test")
    assert s.labels(asked=True) == []


def told(h):
    return [n[-1] if isinstance(n, tuple) else n for n in h.delivered]


# ---- in the regular checks -------------------------------------------------------------------------------------------
def checks(tmp_path, items, start=MON + timedelta(hours=10), settings=None):
    h = Harness(start, settings or {"brief": {"enabled": False}},
                check_out=lambda d: {"decision": "act", "reason": "", "items": [
                    {"action": "notify", "title": i["title"], "body": i["text"], "spoken": i["title"], "source_ids": [i["id"]]}
                    for i in d["items"]]})
    s, _, _ = world(tmp_path, FakeRun(items=items), now=h.clock)
    s.state = h.store
    s.scan()
    h.p.services = s
    return h, s


def test_the_regular_check_tells_once_what_is_new_in_a_service(tmp_path):
    h, s = checks(tmp_path, {"claude": [ITEM], "team": []})
    h.p.tick()
    settle(s)
    h.clock.t += timedelta(minutes=1)
    h.p.tick()
    assert [n["title"] for n in told(h)] == ["Login is broken"]
    item = h.calls[-1][2]["items"][0]
    assert item["type"] == "Ticket Desk" and item["from"] == "Maya" and "found" not in item
    for _ in range(3):
        h.clock.t += timedelta(minutes=61)
        h.p.tick()
        settle(s)
        h.p.tick()
    assert len(h.delivered) == 1 and len([c for c in s.run.of("look") if c[0] == "claude"]) == 4


def test_nothing_is_looked_up_in_quiet_hours(tmp_path):
    h, s = checks(tmp_path, {"claude": [ITEM], "team": []}, start=MON + timedelta(hours=3),
                  settings={"brief": {"enabled": False}, "quiet_hours": ["22:00", "07:00"]})
    h.p.tick()
    assert not s.run.of("look")


def test_the_brief_waits_for_the_look_but_not_for_ever(tmp_path):
    h, s = checks(tmp_path, {"claude": [ITEM], "team": []}, start=MON + timedelta(hours=9),
                  settings={"brief": {"enabled": True, "time": "08:30"}})
    s._busy.set()                                                         # it is reading
    h.p.tick()
    assert not h.calls
    h.clock.t += timedelta(minutes=P.SERVICES_WAIT_MIN)
    h.p.tick()
    assert [c[0] for c in h.calls] == ["brief"]
    s._busy.clear()


def test_asked_what_is_new_the_answer_comes_when_it_is_there_also_when_it_is_nothing(tmp_path):
    h, s = checks(tmp_path, {"claude": [], "team": []})
    assert h.p.look_now() == ["Chat", "Ticket Desk"]
    end = time.monotonic() + 5
    while not h.delivered and time.monotonic() < end:
        time.sleep(0.01)
    assert told(h)[0]["spoken"] == "I looked in Chat, Ticket Desk. Nothing there needs you right now."


# ---- an action, over the accounts --------------------------------------------------------------------------------------
def acting(tmp_path):
    claude = script(tmp_path / "claude", 'cat > /dev/null\nN=$(basename "${CLAUDE_CONFIG_DIR:-normal}")\nprintf "%s\\n" "$@" > "$HOME/argv-$N"\n'
                    "printf '%s\\n' \"{\\\"result\\\":\\\"Spoken summary: Seen in $N.\\\"}\"\n")
    d, _, s = make(tmp_path, have=("claude",), exes={"claude": claude})
    home = tmp_path / "home"
    folder(home, ".claude-team")
    (home / ".zshrc").write_text("alias team='CLAUDE_CONFIG_DIR=$HOME/.claude-team claude'\n")
    d.services.run = FakeRun(tools={"claude": {k: TOOLS[k] for k in ("claude.ai Chat", "painter")}})
    d.services.account_status = None
    d.services.scan()
    return d, home


def test_looking_something_up_asks_every_account_and_can_change_nothing(tmp_path):
    d, home = acting(tmp_path)
    assert d.do("What did Maya write?", ["chat"], changes=False, wait=True) == "Seen in normal. Seen in .claude-team."
    for n in ("normal", ".claude-team"):
        argv = (home / f"argv-{n}").read_text().split("\n")
        assert argv[argv.index("--allowedTools") + 1] == ("Read,Glob,Grep,WebSearch,mcp__claude_ai_Chat__read_channel,"
                                                          "mcp__claude_ai_Chat__search")
        assert "mcp__claude_ai_Chat__send_message" in argv[argv.index("--disallowedTools") + 1]


def test_two_accounts_are_told_as_one_answer(tmp_path):
    d, _ = acting(tmp_path)
    told, asked = [], []
    d.advise = lambda system, what, schema: asked.append(what) or {"answer": "Both say hi.", "spoken": "Maya says hi."}
    d.do("What did Maya write?", ["chat"], changes=False, on_done=told.append, wait=True)
    assert [(j.label, j.card, j.spoken) for j in told] == [("Claude Code", "Both say hi.", "Maya says hi.")]
    assert len(asked[0]["answers"]) == 2
    d.advise, told[:] = lambda *a: 1 / 0, []                      # without the model: both, as they came
    d.do("What did Maya write?", ["chat"], changes=False, on_done=told.append, wait=True)
    assert len(told) == 1 and "Seen in normal." in told[0].spoken and "Seen in .claude-team." in told[0].spoken


def test_a_change_goes_to_one_account(tmp_path):
    d, home = acting(tmp_path)
    out = d.do("Say hi to Maya", ["chat"], wait=True)
    assert out.startswith("Not started") and "claude" in out and "team" in out and not d.jobs
    assert d.do("Say hi to Maya", ["chat"], account="team", wait=True) == "Seen in .claude-team."
    assert "mcp__claude_ai_Chat__*" in (home / "argv-.claude-team").read_text() and not (home / "argv-normal").exists()
    assert d.do("Close ticket 5", ["tickets"], wait=True) == "Seen in .claude-team."        # only that one has it
    assert "no one account called nobody" in d.do("Say hi", ["chat"], account="nobody", wait=True)


def test_a_service_that_is_not_there_starts_a_new_look(tmp_path):
    d, _ = acting(tmp_path)
    before = len(d.services.run.calls)
    assert "nothing they connected has mail" in d.do("Any mail?", ["mail"], changes=False, wait=True)
    end = time.monotonic() + 5
    while len(d.services.run.calls) < before + 2 and time.monotonic() < end:
        time.sleep(0.01)
    assert len(d.services.run.calls) >= before + 2


# ---- an agent that failed ----------------------------------------------------------------------------------------------
CODEX = """
if [ "$1" = debug ]; then echo '{"models":[{"slug":"good-2"},{"slug":"slow-1"}]}'; exit 0; fi
cat > /dev/null
echo "$@" >> "$HOME/runs"
case "$*" in *"--model good-2"*) echo "It is four. Spoken summary: Four."; exit 0;; esac
echo 'ERROR: {"error": {"message": "The model old-9 is not supported with this account."}}' >&2
exit 1
"""


def failing(tmp_path, advice):
    d, _, s = make(tmp_path, have=("codex",), exes={"codex": script(tmp_path / "codex", CODEX)})
    d.memory = Memory(tmp_path / "memory")
    asked = []
    d.advise = lambda system, what, schema: asked.append(what) or advice
    return d, asked, tmp_path / "home" / "runs"


def test_after_a_failure_another_way_is_tried_and_kept_for_next_time(tmp_path):
    d, asked, runs = failing(tmp_path, {"again": True, "model": "good-2", "account": ""})
    assert "Four" in d.ask("Two and two?", "codex", wait=True)
    assert asked[0]["models"] == ["good-2", "slow-1"] and "not supported" in asked[0]["error"]
    line = d.memory.entries("tools")[0]
    assert line.startswith("Codex, last run: works with model good-2;") and "not supported" in line
    assert len(runs.read_text().splitlines()) == 2
    assert "Four" in d.ask("Two and two?", "codex", wait=True)
    assert len(runs.read_text().splitlines()) == 3 and len(asked) == 1            # at once the way that works
    assert d.memory.entries("tools") == [line]


def test_a_failure_without_another_way_is_kept_and_tried_again_when_asked(tmp_path):
    d, asked, runs = failing(tmp_path, {"again": False, "model": "", "account": ""})
    assert "not supported" in d.ask("Two and two?", "codex", wait=True)
    line = d.memory.entries("tools")[0]
    assert "failed on" in line and "Try again when it is needed" in line
    said = d.ask("Two and two?", "codex")
    assert "From memory: Codex, last run:" in said                                # started again, knowing about it
    end = time.monotonic() + 5
    while d.running_jobs() and time.monotonic() < end:
        time.sleep(0.01)
    assert len(d.memory.entries("tools")) == 1
    assert "Four" in d.ask("Two and two?", "codex", model="good-2", wait=True)     # what the user says is used as said
    assert d.memory.entries("tools") == []                                         # and the failure is over


def test_advice_that_is_not_on_the_list_is_not_followed(tmp_path):
    d, _, runs = failing(tmp_path, {"again": True, "model": "made-up; rm", "account": "nobody"})
    d.ask("Two and two?", "codex", wait=True)
    assert len(runs.read_text().splitlines()) == 1
    assert "not a model name" in d.ask("x", "codex", model="a b;c")


def test_what_the_user_says_about_a_tool_is_one_kind_of_memory(tmp_path):
    m = Memory(tmp_path / "memory")
    assert m.add("tools", "Claude Code for client work: the account team.").startswith("Saved to tools")
    m.keep_line("tools", "Codex, last run:", "Codex, last run: failed on 3 May 2026: no network")
    m.keep_line("tools", "Codex, last run:", "Codex, last run: works with model good-2; its default failed")
    assert len(m.entries("tools")) == 2 and "good-2" in m.prompt_block()
    m.keep_line("tools", "Codex, last run:", "")
    assert m.entries("tools") == ["Claude Code for client work: the account team."]


def test_the_tool_passes_on_what_the_user_said(tmp_path):
    got = {}
    d = SimpleNamespace(ask=lambda q, agent, folder, **k: got.update(k) or "ok")
    brain = SimpleNamespace(delegator=d, turn=Turn(Origin.VOICE), nova=None)
    delegate_tool.run_tool(brain, {"action": "ask", "question": "x", "agent": "claude", "account": "team", "model": "opus"})
    assert got["account"] == "team" and got["model"] == "opus"


def test_the_services_the_user_names_are_picked_and_the_rest_reported():
    place = {"id": "claude", "name": "claude", "agent": "claude", "dir": ""}
    rows = [{"label": "Acme", "name": "acme", "tools": ["get_ticket", "edit_ticket"], "account": place},
            {"label": "Chat", "name": "chat", "tools": ["read_channel"], "account": place},
            {"label": "Chat Archive", "name": "archive", "tools": ["read_old"], "account": place}]
    assert A.pick(["acme", "Chat"], rows) == ([rows[0], rows[1]], [])               # the exact name wins over a part of one
    assert A.pick("archive, painter", rows) == ([rows[2]], ["painter"])
    assert A.pick(["ticket"], rows) == ([rows[0]], [])                              # by what its tools are about
    assert A.pick(["cha"], rows) == ([], ["cha"])                                   # two fit: neither is guessed
