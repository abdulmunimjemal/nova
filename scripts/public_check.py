"""Checks a copy of Nova before it is published: no personal names or paths, and no real secrets.

    .venv/bin/python scripts/public_check.py [FOLDER]     # default: this repository

FOLDER is a git checkout (only tracked files are read) or a plain folder (every file, except .venv and caches).
Exit code 0 when clean, 1 with one line per finding. tests/test_public_tree.py runs the same checks on every
test run, and scripts/export_public.sh runs them on the exported copy.

The forbidden words are stored base64-encoded, so this file does not contain them in plain text. LICENSE and
THIRD_PARTY_NOTICES.md are not scanned for words (they name other projects' authors), and the repository's own
GitHub address (ALLOWED) is not counted.

Secret-shaped strings: novakit/safety/secret_scan.py.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from novakit.core import paths  # noqa: E402
from novakit.safety.secret_scan import secrets_in  # noqa: E402
from novakit.setup.update import tracked  # noqa: E402

# Words that must not be in the tree (people, companies, projects) are the maintainer's own list, and so not in the tree
# either: the variable NOVA_PRIVATE_WORDS (in CI a secret), or this file. One a line: "word" is a whole word in any case,
# "~part" is found inside words too, "=Word" counts in exactly this case.
WORDS_FILE = paths.CONFIG_DIR / "private-words.txt"
# The repository's own addresses, which have its owner's handle in them.
ALLOWED = ("github.com/abdulmunimjemal/nova", "abdulmunimjemal.github.io/nova")
# Somebody's home folder. The names after it are the invented ones used in examples.
HOME_PATH = re.compile(r"/Users/(?!(?:you|me|sam|alex|maya|jordan|priya|name|user|someone|shared|x|test|runner)\b)[a-z][\w.-]+", re.I)

NO_WORD_SCAN = {"LICENSE", "THIRD_PARTY_NOTICES.md"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules", ".scratch",
             ".claude", "private-notes"}


def private_words() -> list[str]:
    said = os.environ.get("NOVA_PRIVATE_WORDS")
    if said is None:
        try:
            said = WORDS_FILE.read_text(encoding="utf-8")
        except OSError:
            said = ""
    return [w.strip() for w in said.splitlines() if w.strip()]


def _patterns() -> list[re.Pattern]:
    out = [HOME_PATH]
    for w in private_words():
        if w[0] == "~":
            out.append(re.compile(re.escape(w[1:]), re.I))
        elif w[0] == "=":
            out.append(re.compile(rf"\b{re.escape(w[1:])}\b"))
        else:
            out.append(re.compile(rf"\b{re.escape(w)}\b", re.I))
    return out


def files(root: Path) -> list[Path]:
    """Tracked files of a git checkout, else every file under root (minus SKIP_DIRS)."""
    known = tracked(root)
    if known is not None:
        return [root / p for p in sorted(known) if (root / p).is_file()]
    found = []
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        found += [Path(dp) / f for f in sorted(fn)]
    return found


def _text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None                    # binary (icons): nothing to read as text
    return data.decode("utf-8", errors="replace")


def word_findings(root: Path) -> list[str]:
    pats, out = _patterns(), []
    for path in files(root):
        rel = path.relative_to(root).as_posix()
        if rel in NO_WORD_SCAN:
            continue
        if any(p.search(rel) for p in pats):
            out.append(f"{rel}: forbidden word in the path")
        text = _text(path)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for ok in ALLOWED:
                line = line.replace(ok, "")
            if any(p.search(line) for p in pats):
                out.append(f"{rel}:{n}: forbidden word")
    return out


def secret_findings(root: Path) -> list[str]:
    out = []
    for path in files(root):
        text = _text(path)
        if text is None:
            continue
        rel = path.relative_to(root).as_posix()
        for n, line in enumerate(text.splitlines(), 1):
            out += [f"{rel}:{n}: looks like a secret ({found[:8]}...)" for found in secrets_in(line)]
    return out


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else ROOT
    found = word_findings(root) + secret_findings(root)
    if not private_words():
        print("no list of private words here: only home folders and secrets are looked for")
    for f in found:
        print(f)
    print(f"{len(found)} finding(s) in {root}" if found else f"clean: {root}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
