"""The repository is public: no personal names, home paths or real secrets in any tracked file.
The words are the maintainer's own list, outside the tree (scripts/public_check.py)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import public_check  # noqa: E402


def test_the_tree_is_clean():
    assert public_check.word_findings(ROOT) == []
    assert public_check.secret_findings(ROOT) == []


def test_the_checks_catch_what_they_should(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_PRIVATE_WORDS", "quixotella\n")
    (tmp_path / "a.py").write_text("# by Quixotella\n")
    (tmp_path / "LICENSE").write_text("Copyright quixotella\n")                 # not scanned for words
    (tmp_path / "e.py").write_text("HOME = '/Users/" + "somebody.real/work'\n")
    assert sorted(f.split(":")[0] for f in public_check.word_findings(tmp_path)) == ["a.py", "e.py"]
    real = "sk-ant-api03-" + "Zq8vR2mXw7LpT4nYc9KbH3sJdF6gUe1A"
    (tmp_path / "k.py").write_text(f'KEY = "{real}"\nFAKE = "sk-ant-api03-aaaaaaaaaaaaaaaa"\n')
    assert [f.split(":")[:2] for f in public_check.secret_findings(tmp_path)] == [["k.py", "1"]]
