"""Services Nova reaches by itself: Codex's own connections, and the servers in the settings of any program; found, sorted and used."""
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novakit.integrations import delegate as D, mcp_find, service_accounts as A, service_links as L  # noqa: E402
from novakit.integrations.mcp_client import McpError  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from novakit.setup.flow import SetupStore  # noqa: E402
from tests.fake_mcp import PYTHON  # noqa: E402
from tests.test_service_loop import Model, say, use  # noqa: E402

HERE = Path(__file__).parent


def sort(names):
    """The quick model's answer to the scan's one question."""
    return {"services": [{"name": n, "label": n.title(), "read": ["post.labels", "made_up", "post.send"], "holds": ["mail"] if n == "post" else ["other"],
                          "watch": True, "look_for": ""} for n in names]}


def world(tmp_path, claude=None, program=True):
    """A Mac with Codex, and a program nobody heard of that has one server."""
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "auth.json").write_text("{}")
    exe = tmp_path / "codex"
    exe.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_codex.py'}\n")
    exe.chmod(0o755)
    if program:
        server = shutil.copy(HERE / "fake_mcp.py", tmp_path / "server.py")
        (home / ".newthing").mkdir()
        (home / ".newthing" / "conf.json").write_text(json.dumps({"mcpServers": {
            "diary": {"command": PYTHON, "args": [str(server)], "env": {"FAKE_KEY": "hunter2"}},
            "broken": {"command": "/nonexistent/thing"}}}))
    mcp_find.clear_cache()
    s = Settings(tmp_path / "settings.json")
    d = D.Delegator(s, env={"PATH": os.environ["PATH"], "HOME": str(home)}, home=home, data_dir=tmp_path / "nova", log=lambda m: None,
                    finder=lambda b, e, h: str(exe) if b == "codex" else claude, status=lambda *a: None, poll=0.05)
    d.services.ask = lambda **kw: say("Spoken summary: nothing.")
    d.services.advise = lambda system, what, schema: sort([n for n in ("post", "days", "diary") if f'"{n}"' in system])
    return d, home


def seen(home, method):
    return [json.loads(x)[1] for x in (home / "codex-seen").read_text().splitlines() if json.loads(x)[0] == method]


def test_the_scan_finds_the_connections_of_every_program(tmp_path):
    d, home = world(tmp_path)
    rows = {r["name"]: r for r in d.services.scan()}
    assert set(rows) == {"post", "days", "diary"}                        # one server with two products is two services
    assert rows["post"]["read"] == ["post.labels", "post.search"]         # its own word first; what it says changes is never "read"
    assert rows["post"]["holds"] == ["mail"] and rows["post"]["server"] == "codex_apps" and rows["post"]["who"] == "me@x.org"
    assert rows["diary"]["account"]["agent"] == "mcp" and rows["diary"]["read"] == ["list_events"]
    kept = A.store_path().read_text()
    assert "hunter2" not in kept and "nonexistent" not in kept
    shown = {g["via"]: {s["name"]: s["state"] for s in g["services"]} for g in A.found(home)}
    assert shown["Codex"] == {"Post": "ok", "Days": "ok", "Board": "sign-in"}
    program = next(v for k, v in shown.items() if k != "Codex")
    assert program["Diary"] == "ok" and program["Broken"] == "down"
    started = seen(home, "thread/start")[0]
    assert started["sandbox"] == "read-only" and started["approvalPolicy"] == "never" and started["ephemeral"]
    assert not d.services.due_scans()                                      # nothing changed
    d.shutdown()


def test_before_the_yes_of_setup_nothing_is_started_or_sent(tmp_path, monkeypatch):
    d, home = world(tmp_path)
    brain = NS(settings=d.settings, keys=None)
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path / "data"))
    d.services.agreed = D.get(brain).services.agreed
    assert d.services.scan() == [] and d.services.scan(force=True) == [] and not (home / "codex-seen").exists()
    SetupStore(tmp_path / "data" / "onboarding.json").update(consent=True)
    assert d.services.scan()
    d.shutdown()


def test_what_is_left_alone_is_not_started_or_used(tmp_path):
    d, home = world(tmp_path)
    d.settings.update({"checks.services_skip": "diary, post"}, source="test")
    d.services.scan()
    assert [r["label"] for r in d.services.usable()] == ["Days"]
    assert {s["name"]: s["state"] for g in A.found(home, ["diary", "post"]) for s in g["services"]}["Post"] == "off"
    assert not any(k.startswith("diary") for lk in d.services.links._links.values() for k in getattr(lk, "_open", {}))
    d.shutdown()


def test_a_look_up_goes_straight_to_the_service_and_comes_back_at_once(tmp_path):
    d, home = world(tmp_path)
    d.services.scan()
    d.services.ask = Model(say(use("call", tool="post.search", inputs='{"q":"Maya"}')), say("Maya says hi.\nSpoken summary: Maya says hi."))
    told, quick = [], []
    out = d.do("What did Maya write?", ["post"], on_done=told.append, changes=False, patience=10, on_quick=quick.append)
    assert "Done already" in out and "Maya says hi." in out and not told and quick[0].status == "done"
    assert seen(home, "mcpServer/tool/call") == [{"server": "codex_apps", "threadId": "t1", "tool": "post.search", "arguments": {"q": "Maya"}}]
    assert "Maya says hi." in Path(d.last.path).read_text()
    d.shutdown()
    assert not d.services.links._links


def test_a_slow_one_goes_on_by_itself(tmp_path):
    d, _ = world(tmp_path)
    d.services.scan()
    d.services.ask = lambda **kw: time.sleep(0.8) or say("Spoken summary: late.")
    told = []
    assert d.do("x", ["days"], on_done=told.append, changes=False, patience=0.2).startswith("Started: You are doing it")
    end = time.monotonic() + 5
    while not told and time.monotonic() < end:
        time.sleep(0.02)
    assert told[0].spoken == "late."
    d.shutdown()


def test_when_one_way_fails_the_next_is_taken_unless_something_was_changed(tmp_path):
    claude = tmp_path / "claude"
    claude.write_text("#!/bin/sh\ncat > /dev/null\necho '{\"result\":\"Spoken summary: from the other one.\"}'\n")
    claude.chmod(0o755)
    d, home = world(tmp_path, claude=str(claude))
    d.status = lambda argv, *a: (0, json.dumps({"loggedIn": True})) if "auth" in argv else (0, "--allowedTools --disallowedTools --permission-prompts")
    d.services.scan()
    row = {"label": "Post", "read": ["find"], "tools": ["find"], "ok": True, "state": "ok", "watch": False, "look_for": "", "holds": ["mail"]}
    (home / ".claude.json").write_text("{}")
    A.keep(A.accounts("claude", home)[0], {"name": "claude", "agent": "claude", "email": "me@x.org", "at": "", "sig": "", "services": {"post": row}})

    def broken(**kw):
        raise RuntimeError("no model")
    d.services.ask = broken
    assert d.do("What is new?", ["post"], changes=False, wait=True) == "from the other one."
    d.services.ask = Model(say("The sign-in is over.\nNot reached: it wants a new sign-in."))      # it says so itself: no answer either
    A.save({k: {**v, "services": {n: {x: y for x, y in s.items() if x != "missed"} for n, s in v["services"].items()}} for k, v in A.load().items()})
    assert d.do("What is new?", ["post"], changes=False, wait=True) == "from the other one."
    d.services.ask = broken                                                           # what worked is remembered: it is first now
    assert d.do("What is new?", ["post"], changes=False, wait=True) == "from the other one." and not d.last.tried
    A.save({k: {**v, "services": {n: {x: y for x, y in s.items() if x != "missed"} for n, s in v["services"].items()}} for k, v in A.load().items()})
    d.services.ask = Model(say(use("call", tool="post.send", inputs="{}")))            # it sends, then the model is gone
    out = d.do("Send it", ["post"], changes=True, wait=True)
    assert "part of it may be done already" in out and "from the other one" not in out
    claude.write_text("#!/bin/sh\ncat > /dev/null\necho broken >&2\nexit 1\n")             # an agent that broke off may have sent it too
    A.mark_missed([r for r in d.services.usable() if r["name"] == "post" and A.direct(r)])
    d.services.ask = Model(say("Spoken summary: sent a second time."))
    out = d.do("Send it", ["post"], changes=True, wait=True)
    assert "may be done already" in out and not d.last.tried and len(d.services.ask.turns) == 1
    d.shutdown()


def test_connected_but_not_in_one_place_is_not_called_missing(tmp_path):
    d, _ = world(tmp_path)
    rows = [{"name": n, "label": n, "who": a, "account": {"id": a, "name": a, "agent": "claude"}} for n, a in (("post", "a"), ("days", "b"))]
    assert "not in one place" in d._not_connected(["post", "days"], rows, None) and "nothing they connected has board" in d._not_connected(["board"], rows, None)
    d.shutdown()


def test_what_a_service_says_it_does_not_hold_is_kept(tmp_path):
    d, _ = world(tmp_path)
    d.services.scan()
    post = d.services.holding("mail")[0]
    d.services.holds_none(post, "mail")
    assert not d.services.holding("mail")
    d.shutdown()


def test_a_look_that_ran_out_of_time_forgets_nothing(tmp_path, monkeypatch):
    d, home = world(tmp_path)
    d.services.scan()
    assert any(r["name"] == "diary" for r in A.known(home))
    monkeypatch.setattr(mcp_find, "MAX_S", -1.0)
    monkeypatch.setattr(mcp_find, "_programs", lambda h: [("Early", h / "nothing", 1), ("Late", h / "nothing", 1)])
    mcp_find.clear_cache()
    d.services.scan()
    assert not mcp_find.saw_all(home) and any(r["name"] == "diary" for r in A.known(home))
    d.shutdown()


def test_services_of_two_programs_in_one_job(tmp_path):
    d, _ = world(tmp_path)
    d.services.scan()
    m = d.services.ask = Model(say(use("call", "a", tool="days.list", inputs="{}"), use("call", "b", tool="list_events", inputs="{}")),
                               say("Spoken summary: both."))
    assert d.do("Compare", ["days", "diary"], changes=False, wait=True) == "both."
    assert "days.list says" in m.told()[0] and "list_events" in m.told()[1]
    d.shutdown()


def test_an_idle_connection_is_closed_and_comes_back(tmp_path):
    d, home = world(tmp_path)
    now = [0.0]
    links = L.Links(home, d.codex_run, clock=lambda: now[0])
    place = A.accounts("codex", home)[0]
    assert links.call(place, "codex_apps", "post.search", {})[0] == "post.search says {}"
    with pytest.raises(McpError):
        links.call(place, "codex_apps", "post.labels", {})
    now[0] = L.IDLE_S + 1
    assert not links.close_idle() and not links._links
    assert links.call(place, "codex_apps", "post.search", {})[0]
    links.close()


def test_text_of_an_answer():
    assert L.answer_text({"content": [], "structuredContent": {"a": 1}}) == ('{"a": 1}', False)
    assert "not shown" in L.answer_text({"content": [{"type": "image", "data": "xx"}]})[0]
    assert "cut:" in L.answer_text({"content": [{"type": "text", "text": "x" * (L.MAX_RESULT + 5)}]})[0]
    one = [{"name": "get.a"}, {"name": "get.b"}]
    assert list(L.split("s", one)) == ["s"] and list(L.split("s", one + [{"name": "put.a"}])) == ["get", "put"]


def test_a_service_is_known_by_its_tools_too():
    def r(label, *tools):
        return {"label": label, "name": label, "tools": list(tools)}
    maker, notes = r("Maker", "getTicketsIssue", "searchTicketsIssues", "getPage"), r("Notes", "get_page", "tickets_link")
    assert A.pick(["tickets"], [notes, maker]) == ([maker], []) and A.pick("maker", [notes, maker]) == ([maker], [])
    assert A.pick(["tickets"], [notes]) == ([], ["tickets"])                # one tool that happens to name it is not enough
    assert A.pick(["tickets"], [maker, {**maker, "name": "other", "label": "Other"}]) == ([], ["tickets"])      # two that fit alike: not a guess


def test_a_note_that_cannot_be_kept_never_makes_a_done_job_look_failed(monkeypatch):
    def full(_):
        raise OSError("disk full")
    monkeypatch.setattr(A, "save", full)
    A.mark_missed([{"account": {"id": "x"}, "name": "y"}])


def test_ways():
    def r(agent, who, aid=""):
        return {"account": {"agent": agent, "id": aid or agent, "name": aid or agent}, "who": who, "name": "x", "label": "x"}
    cx, cc, team, some = r("codex", "a@x"), r("claude", "a@x"), r("claude", "b@x", "team"), r("mcp", "program")
    assert A.ways([cc, cx]) == [[cx, cc]]
    assert A.ways([cc, team]) == [[cc], [team]] and A.ways([cc, team], act=True) == [[cc], [team]]
    assert A.ways([cc, cx, team, some]) == [[cx, cc, some, team]]           # looking: the slow ones only when the quick ones fail
    assert A.ways([some, cc], act=True) == [[cc]] and A.ways([some], act=True) == [[some]]
    old = {**cx, "missed": datetime.now().isoformat()}                      # failed lately while another one worked: only when the rest fails
    other = {**old, "who": "c@x"}
    assert A.ways([cc, old]) == [[cc, old]] and A.ways([cc, team, other]) == [[cc, other], [team]]
    assert A.ways([cc, other], act=True) == [[cc], [other]] and A.ways([old]) == [[old]]       # to act, no account is ever left out
    assert A.ways([cc, {**old, "missed": (datetime.now() - timedelta(days=2)).isoformat()}])[0][0]["account"]["agent"] == "codex"
