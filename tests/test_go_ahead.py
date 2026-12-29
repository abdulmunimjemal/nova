"""One yes for a whole job: after go_ahead nothing in the job waits for a spoken yes, credentials apart; a stop
or the idle time ends it; only the user's own turn can give it."""
import pytest

from novakit.brain import go_ahead
from novakit.core.types import Origin, Turn
from novakit.hands import shell

from test_shell_tool import a_brain


@pytest.fixture
def ran(monkeypatch):
    got = []
    monkeypatch.setattr(shell, "run", lambda cmd, folder="", timeout_s=None: got.append(cmd) or "ok\n[exit code 0]")
    return got


def test_after_go_ahead_every_change_runs_until_a_stop_but_a_delete_needs_its_own_yes(ran):
    b = a_brain(ran)
    b.note_user_turn("send all the drafts, I won't be around")
    assert b.run_shell_tool({"command": "rm a.txt"}).startswith("Needs a spoken yes")
    assert b._run_tool("go_ahead", {"job": "send all the drafts"}).startswith("Go ahead given")
    assert b.run_shell_tool({"command": "rm a.txt"}).startswith("Needs a spoken yes")   # deleting.py: never by go-ahead
    send = {"verdict": "ask", "reason": "a send shortcut"}
    assert b._go_ahead(send, "key", {}, {})["verdict"] == "allow"
    b.drop_approval("a stop")
    assert b._go_ahead(send, "key", {}, {})["verdict"] == "ask" and ran == []


def test_it_ends_after_the_idle_time():
    b = a_brain([])
    b.give_go_ahead("job", now=1000.0)
    ask = {"verdict": "ask", "reason": "a send shortcut"}
    assert b._go_ahead(ask, "key", {}, {}, now=1000.0 + go_ahead.IDLE_S - 1)["verdict"] == "allow"
    assert b._go_ahead(ask, "key", {}, {}, now=1000.0 + 4 * go_ahead.IDLE_S)["verdict"] == "ask"


def test_credentials_still_ask_and_a_block_stays_a_block():
    b = a_brain([])
    b.give_go_ahead("job", now=0.0)
    # A credential is told by structure: the judge's mark, a secure field under the step, or macOS secure input.
    assert b._go_ahead({"verdict": "ask", "credential": True}, "type", {}, {}, now=1.0)["verdict"] == "ask"
    secure = {"role": "AXSecureTextField", "name": "Code"}
    assert b._go_ahead({"verdict": "ask"}, "type", {}, {"focused": secure}, now=1.0)["verdict"] == "ask"
    assert b._go_ahead({"verdict": "ask"}, "type", {}, {"secure_input": True}, now=1.0)["verdict"] == "ask"
    # Words alone mark nothing: an ordinary field whose reason mentions a password runs under the go-ahead.
    assert b._go_ahead({"verdict": "ask", "reason": "typing a password"}, "type", {}, {}, now=1.0)["verdict"] == "allow"
    assert b._go_ahead({"verdict": "block", "reason": "stale"}, "left_click", {}, {}, now=1.0)["verdict"] == "block"


def test_only_the_users_own_turn_can_give_it(ran):
    b = a_brain(ran)
    b.turn = Turn(Origin.AGENT)
    assert b._run_tool("go_ahead", {"job": "send everything"}).startswith("Refused") and b.go_ahead_until == 0.0
