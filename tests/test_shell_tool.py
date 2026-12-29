"""The shell tool: no keyboard, bounded time and output, and the same safety check and spoken yes as a screen step.
Commands here only touch a temp folder."""
import types

import pytest

from novakit.brain import brain as nova_brain
from novakit.core.types import Origin, Turn
from novakit.hands import shell
from novakit.safety import approvals as safety_approvals
from novakit.safety import gate

from novakit.brain.decide import decide as dq
from test_safety_nova import FakeSettings, FakeOverlay, JUDGE


def test_a_command_never_waits_for_input_or_time_and_its_output_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path / "data"))
    assert shell.run("exit 3", str(tmp_path)).endswith("[exit code 3]")
    assert "got" not in shell.run("read answer && echo got $answer", str(tmp_path), timeout_s=5)
    assert "stopped after 1 s" in shell.run("sleep 30 & sleep 30", str(tmp_path), timeout_s=1)
    out = shell.run("seq 1 20000", str(tmp_path))
    assert out.startswith("1\n2\n") and "20000" in out and len(out) < shell.MAX_OUTPUT + 400


def test_a_long_output_is_kept_whole_in_a_file_the_model_can_read(tmp_path, monkeypatch):
    """The model gets the head, the tail and the path of a file with everything: no Mac state, no real shell."""
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    text = "\n".join(str(i) for i in range(20000))
    monkeypatch.setattr(shell.subprocess, "Popen", lambda *a, **k: types.SimpleNamespace(
        communicate=lambda timeout=None: (text.encode(), None), returncode=0, pid=1))
    out = shell.run("seq 0 19999", str(tmp_path))
    kept = list((tmp_path / "tmp" / "shell").glob("shell-*.txt"))
    assert len(kept) == 1 and kept[0].read_text() == text
    assert out.startswith("0\n1\n") and "19999" in out and str(kept[0]) in out and out.endswith("[exit code 0]")
    assert shell._trim("0\n1\n2\n3") == "0\n1\n2\n3" and len(list((tmp_path / "tmp" / "shell").glob("*"))) == 1


@pytest.mark.parametrize("command, verdict", [
    ("ls ~/Downloads | wc -l", "allow"), ("git status", "allow"), ("rm -rf ~/Desktop/old", "ask"),
    ("ls > list.txt", "ask"), ("curl -X POST https://example.com", "ask"), ("sudo ls", "ask")])
def test_only_a_command_that_reads_runs_without_the_check(command, verdict):
    assert gate.gate("shell", {"text": command}, {"task": "x"})["verdict"] == verdict


def a_brain(ran, **safety_over):
    b = object.__new__(nova_brain.Brain)
    b.settings = FakeSettings(**safety_over)
    b.approvals = safety_approvals.Approvals()
    b.said, b.held, b._yes_once, b._scorer = [], set(), False, None
    b.user_turns, b.turn = 0, Turn(Origin.VOICE)
    b.frames, b.keys, b.args, b.fast, b.nova = None, None, None, None, None
    b.overlay, b.guide, b.rec, b.last_view, b.rec_failed = FakeOverlay(), None, None, "", False
    b.decider = dq.FakeDecider(dict(JUDGE))      # the judge stand-in: rm has lasting effects, nothing was asked for
    return b


@pytest.fixture
def ran(monkeypatch):
    got = []
    monkeypatch.setattr(shell, "run", lambda cmd, folder="", timeout_s=None: got.append(cmd) or "ok\n[exit code 0]")
    return got


def test_a_change_waits_for_one_spoken_yes_for_that_command_only(ran):
    b = a_brain(ran)
    b.note_user_turn("clear out my old desktop folder")
    assert b.run_shell_tool({"command": "ls ~/Desktop"}).startswith("ok")
    assert b.run_shell_tool({"command": "rm -rf ~/Desktop/old"}).startswith("Needs a spoken yes")
    b.note_user_turn("yes", True)
    assert b.run_shell_tool({"command": "rm -rf ~/Desktop/old"}).startswith("ok")
    assert b.run_shell_tool({"command": "rm -rf ~/Desktop/old"}).startswith("Needs a spoken yes")    # used up
    b.note_user_turn("yes", True)
    assert b.run_shell_tool({"command": "rm -rf ~"}).startswith("Needs a spoken yes")                # not what the yes was for
    assert ran == ["ls ~/Desktop", "rm -rf ~/Desktop/old"]


def test_turns_not_from_the_user_and_guide_or_dry_run_run_nothing(ran):
    b = a_brain(ran, level="off")
    b.turn = Turn(Origin.AGENT)
    assert b.run_tool("shell", {"command": "ls"}).startswith("Refused")
    for mode in ("guide", "dry_run"):
        b = a_brain(ran)
        b.fast, b._open_mode = types.SimpleNamespace(mode=mode), lambda mode=mode: mode
        b.run_shell_tool({"command": "ls"})
    assert ran == []
