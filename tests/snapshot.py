"""Snapshot helper: compare a JSON-able value with tests/snapshots/<name>.json.

A refactor that changes a pinned thing fails the test with a short diff. When the change is wanted, regenerate the
files with `UPDATE_SNAPSHOTS=1 .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_snapshots.py` and review
the diff in git.
"""
import difflib
import json
import os
from pathlib import Path

DIR = Path(__file__).resolve().parent / "snapshots"


def dump(value) -> str:
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n"


def check(name: str, value) -> None:
    path, now = DIR / f"{name}.json", dump(value)
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        DIR.mkdir(exist_ok=True)
        path.write_text(now)
        return
    assert path.exists(), f"no snapshot {path.name}: run with UPDATE_SNAPSHOTS=1 to create it"
    if path.read_text() != now:
        diff = "".join(list(difflib.unified_diff(path.read_text().splitlines(True), now.splitlines(True), "snapshot", "now", n=1))[:60])
        raise AssertionError(f"{path.name} changed (UPDATE_SNAPSHOTS=1 to accept):\n{diff}")
