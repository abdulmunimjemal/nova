"""The repository is public: no personal names, companies, home paths or real secrets in any tracked file.

The words themselves are the maintainer's own list, outside the tree (scripts/public_check.py). LICENSE and
THIRD_PARTY_NOTICES.md are not scanned for words. scripts/export_public.sh runs this file on the exported copy too
(there it reads every file, since the copy has no git history yet)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import public_check  # noqa: E402


def test_no_personal_words_anywhere_in_the_tree():
    found = public_check.word_findings(ROOT)
    assert found == [], "replace these with neutral names (Sam, Alex, Priya, Jordan, Maya; Northwind, Contoso):\n" \
        + "\n".join(found)


def test_no_real_secrets_anywhere_in_the_tree():
    found = public_check.secret_findings(ROOT)
    assert found == [], "\n".join(found)


def test_the_checks_catch_what_they_should(tmp_path, monkeypatch):
    word, short = "quixotella", "bram"
    monkeypatch.setenv("NOVA_PRIVATE_WORDS", f"~{word}\n{short}\n=Quorum\n")
    (tmp_path / "a.py").write_text(f"# by {word.capitalize()}\n")
    (tmp_path / "b.md").write_text(f"Ask {short.capitalize()} first.\n")
    (tmp_path / "LICENSE").write_text(f"Copyright {word}\n")                    # not scanned for words
    (tmp_path / "c.txt").write_text("the quorum of a vote\n")               # the code term, lower case
    (tmp_path / "e.py").write_text("HOME = '/Users/" + "somebody.real/work'\nFINE = '/Users/sam/work'\n")
    (tmp_path / "f.md").write_text("The Quorum project, and umbramatic\n")     # this exact case; inside a word is fine
    (tmp_path / "d.md").write_text(f"git clone https://{public_check.ALLOWED[0]} nova\n")           # the repository's own address
    assert sorted(f.split(":")[0] for f in public_check.word_findings(tmp_path)) == ["a.py", "b.md", "e.py", "f.md"]
    real = "sk-ant-api03-" + "Zq8vR2mXw7LpT4nYc9KbH3sJdF6gUe1A"
    (tmp_path / "k.py").write_text(f'KEY = "{real}"\nFAKE = "sk-ant-api03-aaaaaaaaaaaaaaaa"\n'
                                   f'DEMO = "sk-ant-demo-works-here"\n')
    assert [f.split(":")[:2] for f in public_check.secret_findings(tmp_path)] == [["k.py", "1"]]
