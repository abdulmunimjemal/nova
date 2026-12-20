"""Print the notes of the version in VERSION, from CHANGELOG.md. Exit code 1 when there are none.

    python3 scripts/release_notes.py"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def notes(changelog: str, version: str) -> str:
    found = re.search(rf"^## {re.escape(version)}(?: [^\n]*)?\n(.*?)(?=^## |\Z)", changelog, re.M | re.S)
    return found.group(1).strip() if found else ""


if __name__ == "__main__":
    version = (ROOT / "VERSION").read_text().strip()
    text = notes((ROOT / "CHANGELOG.md").read_text(), version)
    print(text or f"CHANGELOG.md has no notes for {version}.", file=sys.stdout if text else sys.stderr)
    sys.exit(not text)
