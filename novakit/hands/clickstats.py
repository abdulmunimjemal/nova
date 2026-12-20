"""How often each model's clicks miss: clicks, clicks that changed nothing on screen, and click steps that failed,
counted per model id in DATA/clicks.json. Counts only: never what was clicked, where, or in which app."""
from __future__ import annotations

import json
import os
import threading

from novakit.core import paths

FIELDS = ("clicks", "changed_nothing", "failed")
_lock = threading.Lock()


def _path():
    return paths.data_dir() / "clicks.json"


def read() -> dict:
    """{model id: {clicks, changed_nothing, failed}}; a missing or damaged file counts as empty."""
    try:
        data = json.loads(_path().read_text())
        return {str(m): {f: int(row.get(f) or 0) for f in FIELDS} for m, row in data.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def note(model: str, clicks: int, changed_nothing: int = 0, failed: int = 0) -> None:
    """Add one act call's clicks. Never raises: a count is not worth a failed task."""
    if not clicks:
        return
    try:
        with _lock:
            data = read()
            row = data.setdefault(model or "unknown model", dict.fromkeys(FIELDS, 0))
            for f, n in zip(FIELDS, (clicks, changed_nothing, failed)):
                row[f] += int(n)
            path = _path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1))
            os.replace(tmp, path)
    except Exception:
        pass


def summary() -> list[str]:
    """One plain line per model, the one that clicked most first."""
    return [f"{m}: {r['clicks']} click{'s' if r['clicks'] != 1 else ''}, {r['changed_nothing']} changed nothing, "
            f"{r['failed']} failed" for m, r in sorted(read().items(), key=lambda kv: -kv[1]["clicks"])]
