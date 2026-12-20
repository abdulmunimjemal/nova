"""The "a new version is out" notice, updates/notice.json in the data folder: written by the daily check, shown in the
window and the menu bar box until the user dismisses it."""
from __future__ import annotations

import json
from pathlib import Path

from novakit.ui import control


def _path(data_dir) -> Path:
    return Path(data_dir) / "updates" / "notice.json"


def write(data_dir, release: dict):
    path = _path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    control.write_private(path, json.dumps({"version": release.get("version"), "notes": release.get("notes", "")}))


def read(data_dir) -> dict | None:
    try:
        n = json.loads(_path(data_dir).read_text())
        return n if isinstance(n, dict) and n.get("version") and not n.get("dismissed") else None
    except (OSError, ValueError):
        return None


def dismiss(data_dir):
    path = _path(data_dir)
    try:
        n = json.loads(path.read_text())
        n["dismissed"] = True
        control.write_private(path, json.dumps(n))
    except (OSError, ValueError):
        pass
