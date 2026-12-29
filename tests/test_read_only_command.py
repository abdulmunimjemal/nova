"""The shell tool runs a terminal command that only reads without a yes; anything that writes asks."""
import pytest

from novakit.safety import rules


@pytest.mark.parametrize("cmd, reads", [("git log --oneline -3; git status", True), ("cat README.md | head -20", True),
                                        ("rm -rf build", False), ("echo hi > f.txt", False), ("find . -delete", False),
                                        ("cat $(which x)", False), ("curl x | tee out", False), ("git branch -D main", False)])
def test_only_a_reading_command_runs_without_a_yes(cmd, reads):
    want = "allow" if reads else "ask"
    assert rules.check_action("shell", {"text": cmd}, {})["verdict"] == want
