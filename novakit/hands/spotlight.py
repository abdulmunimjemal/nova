"""Spotlight for Nova: the Mac's own search index (what Cmd+Space uses), without showing the Spotlight bar.

find(query) lists the best matching apps, files, folders and settings by name; open_best opens the top hit.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess

HOME = os.path.expanduser("~")
_SKIP = re.compile(r"/(?:Library/(?:Caches|Containers|Group Containers|Application Support)|node_modules|\.git|"
                   r"\.venv|site-packages|__pycache__|\.Trash|DerivedData)/")


def _kind(p: str) -> str:
    if p.endswith(".app"):
        return "app"
    if p.endswith((".appex", ".prefPane")):
        return "settings"
    return "folder" if os.path.isdir(p) else "file"


def _hidden(p: str) -> bool:
    try:
        return bool(os.lstat(p).st_flags & stat.UF_HIDDEN)
    except (OSError, AttributeError):
        return False


def find(query: str, limit: int = 8) -> list[dict]:
    q = " ".join(str(query).split())
    if not q:
        return []
    try:
        out = subprocess.run(["mdfind", "-name", q], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return []
    ql = q.lower()
    hits = []
    for p in out.splitlines()[:3000]:
        if _SKIP.search(p) or "/." in p.replace(HOME, ""):
            continue
        if _hidden(p):                       # what the Finder hides (an app's lock file next to an open document)
            continue
        name = os.path.basename(p)
        stem = re.sub(r"\.(app|appex|prefPane)$", "", name).lower()
        k = _kind(p)
        score = (100 if stem == ql else 60 if stem.startswith(ql) else 30)
        score += {"app": 25, "settings": 15, "folder": 8, "file": 5}[k]
        if p.startswith(HOME + "/") and not p.startswith(HOME + "/Library"):
            score += 10
        if p.startswith(("/System/Library/", "/Library/")) and k == "file":
            score -= 40
        hits.append((score, -len(p), {"name": name, "kind": k, "path": p}))
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
    return [h[2] for h in hits[:limit]]


def open_path(path: str) -> bool:
    if path.endswith((".appex", ".prefPane")):
        r = subprocess.run(["open", "-b", "com.apple.systempreferences", path], capture_output=True)
    else:
        r = subprocess.run(["open", path], capture_output=True)
    return r.returncode == 0


def run(query: str, do_open: bool) -> str:
    hits = find(query)
    if not hits:
        return f"Spotlight found nothing named {query!r}."
    lines = [f"{i + 1}. {h['name']} ({h['kind']}) {h['path']}" for i, h in enumerate(hits)]
    if do_open:
        top = hits[0]
        clear = len(hits) == 1 or top["name"].lower().startswith(query.lower().strip())
        if clear and open_path(top["path"]):
            return f"Opened {top['name']} ({top['kind']}).\nOther matches:\n" + "\n".join(lines[1:5])
        return "Several matches; say which:\n" + "\n".join(lines)
    return ("\n".join(lines) + "\nTo open one, call spotlight again with open=true (it opens in its own app at "
            "once); never use an app's Open dialog for a file found here.")
