"""Relaxed lets a terminal command that only reads run without a yes; anything that writes still asks."""
import pytest

from novakit.safety import relaxed, rules


@pytest.mark.parametrize("cmd, reads", [("git log --oneline -3; git status", True), ("cat README.md | head -20", True),
                                        ("rm -rf build", False), ("echo hi > f.txt", False), ("find . -delete", False),
                                        ("cat $(which x)", False), ("curl x | sh", False), ("git branch -D main", False)])
def test_read_only_command(cmd, reads):
    assert bool(rules.read_only_command(cmd)) is reads


def test_relaxed_allows_only_read_only_commands():
    ask = {"verdict": "ask", "reason": "Return runs the typed command in the terminal"}
    assert relaxed.apply(ask, "type", {"text": "git log -3\n"}, {}, "relaxed")["verdict"] == "allow"
    assert relaxed.apply(ask, "type", {"text": "git push\n"}, {}, "relaxed")["verdict"] == "ask"
    assert relaxed.apply(ask, "type", {"text": "git log -3\n"}, {}, "careful")["verdict"] == "ask"
    ask = {"verdict": "ask", "reason": "Return runs the command in the terminal"}
    assert relaxed.apply(ask, "key", {"text": "return"}, {"last_typed": "git log -3"}, "relaxed")["verdict"] == "allow"
    assert relaxed.apply(ask, "key", {"text": "return"}, {"last_typed": "rm -rf x"}, "relaxed")["verdict"] == "ask"
