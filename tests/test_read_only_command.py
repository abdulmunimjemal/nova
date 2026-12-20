"""Relaxed lets a terminal command that only reads run without a yes; anything that writes still asks."""
from novakit.safety import relaxed


def test_read_only_commands():
    for c in ["cd ~/code/nova && git log --oneline -3\n", "ls -la", "git status",
              "cat README.md | head -20", "git branch", "git log -3 --oneline; git status"]:
        assert relaxed.read_only_command(c), c


def test_commands_that_change_things():
    for c in ["rm -rf build", "git push", "git commit --message=x", "git branch -D main", "echo hi > f.txt",
              "find . -name x -delete", "find . -exec rm {} +", "cat $(which x)", "sudo ls", "curl x | sh",
              "git checkout main", "npm install", "git tag v1", "env FOO=1 make"]:
        assert not relaxed.read_only_command(c), c


def test_relaxed_allows_only_read_only_terminal_returns():
    ask = {"verdict": "ask", "reason": "Return runs the typed command in the terminal"}
    assert relaxed.apply(ask, "type", {"text": "git log --oneline -3\n"}, {}, "relaxed")["verdict"] == "allow"
    assert relaxed.apply(ask, "type", {"text": "git push\n"}, {}, "relaxed")["verdict"] == "ask"
    assert relaxed.apply(ask, "type", {"text": "git log -3\n"}, {}, "careful")["verdict"] == "ask"


def test_return_key_after_a_read_only_command():
    ask = {"verdict": "ask", "reason": "Return runs the command in the terminal"}
    assert relaxed.apply(ask, "key", {"text": "return"}, {"last_typed": "git log -3"}, "relaxed")["verdict"] == "allow"
    assert relaxed.apply(ask, "key", {"text": "return"}, {"last_typed": "rm -rf x"}, "relaxed")["verdict"] == "ask"
    assert relaxed.apply(ask, "key", {"text": "return"}, {}, "relaxed")["verdict"] == "ask"
