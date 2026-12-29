"""The folder a coding agent works in: the project the front app shows, or a fresh work folder for a build job.

A build job gets <parent>/<yyyy-mm-dd short-slug>/, made 0700 for this job alone. The parent may never be the disk root,
the home folder itself or a system folder.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

MAX_FILES = 40                                  # files listed for a build job
SYSTEM_DIRS = ("/System", "/Library", "/usr", "/bin", "/sbin", "/etc", "/private", "/var", "/opt", "/Applications",
               "/Volumes", "/cores", "/dev")


def slug(text: str, words: int = 4) -> str:
    """A short folder name from the request: its first few words of three letters or more, lower case, joined by
    hyphens."""
    ws = re.findall(r"[^\W_]+", (text or "").lower())
    return "-".join(([w for w in ws if len(w) > 2] or ws)[:words])[:40].strip("-") or "job"


def _run_quiet(argv: list[str], timeout: float = 2.0) -> str:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.stdout or ""
    except Exception:
        return ""


def _title_parts(title: str) -> list[str]:
    return [p.strip().strip("\u25cf\u2022* ") for p in re.split(r"\s[-\u2013\u2014]\s|\s\u2022\s", title or "")
            if p.strip()]


def _path_in_title(title: str, home: Path) -> str:
    for m in re.finditer(r"(~(?:/[^\s:\u2014\u2013]+)*|/[^\s:\u2014\u2013]+)", title or ""):
        p = Path(os.path.expanduser(m.group(1).replace("~", str(home), 1) if m.group(1).startswith("~")
                                    else m.group(1))).resolve()
        for c in (p, p.parent):
            if c.is_dir() and c != home and str(c) != "/":
                return str(c)
    return ""


def editor_folders(app: str, home: Path) -> list[str]:
    """Folders open in an app that keeps its windows the way VS Code and its forks do, newest window first, from its own
    storage.json (no secrets in it). [] for any other app."""
    if not app or "/" in app:
        return []
    f = home / "Library" / "Application Support" / app / "User" / "globalStorage" / "storage.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    ws = data.get("windowsState") or {}
    uris = [(ws.get("lastActiveWindow") or {}).get("folder")]
    uris += [w.get("folder") for w in ws.get("openedWindows") or [] if isinstance(w, dict)]
    uris += [w.get("folderUri") for w in (data.get("backupWorkspaces") or {}).get("folders") or []
             if isinstance(w, dict)]
    out = []
    for u in uris:
        if isinstance(u, str) and u.startswith("file://"):
            p = Path(re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), u[7:]))
            if p.is_dir() and str(p) not in out:
                out.append(str(p))
    return out


def terminal_folders(pid: int, run: Callable[[list[str]], str] = _run_quiet) -> list[str]:
    """Working folders of the processes under an app that run in a terminal (they have a tty: a terminal's shells, the
    shell of an editor's terminal), newest first."""
    kids: dict[int, list[tuple[int, bool]]] = {}
    for line in run(["/bin/ps", "-A", "-o", "pid=,ppid=,tty="]).splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            kids.setdefault(int(parts[1]), []).append((int(parts[0]), parts[2] not in ("??", "-")))
    in_tty, todo, seen = [], [int(pid)], set()
    while todo:
        for c, tty in kids.get(todo.pop(), []):
            if c not in seen:
                seen.add(c)
                todo.append(c)
                if tty:
                    in_tty.append(c)
    if not in_tty:
        return []
    out, cur = {}, None
    for line in run(["/usr/sbin/lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(map(str, in_tty))]).splitlines():
        if line.startswith("p") and line[1:].isdigit():
            cur = int(line[1:])
        elif line.startswith("n") and cur is not None:
            out[cur] = line[1:]
    return [out[s] for s in sorted(out, reverse=True) if Path(out[s]).is_dir()]


def front_project(front: dict | None, home: Path | None = None,
                  run: Callable[[list[str]], str] = _run_quiet) -> str:
    """The project folder the front app shows: an editor's open folder matched to the window title (VS Code and its
    forks), the working folder of a terminal under it, or a path written in its window title. "" when unknown."""
    home = home or Path.home()
    front = front or {}
    app, title = str(front.get("app") or "").strip(), str(front.get("title") or "")
    parts = _title_parts(title)
    folders = editor_folders(app, home)
    if folders:
        named = [f for part in parts for f in folders if Path(f).name == part]
        return named[0] if named else ("" if parts else folders[0])
    if front.get("pid"):
        folders = [f for f in terminal_folders(int(front["pid"]), run) if Path(f) not in (home, Path("/"))]
        named = [f for f in folders if Path(f).name in title]
        if folders:
            return (named or folders)[0]
    return _path_in_title(title, home)


def _under(p: str, top: str) -> bool:
    return p == top or p.startswith(top.rstrip("/") + "/")


def _system_folder(p: str, home: Path) -> bool:
    """A folder of the system: under /System, /usr, /Library... and not inside the home or the temp folder."""
    tmp = str(Path(tempfile.gettempdir()).resolve())
    return any(_under(p, d) for d in SYSTEM_DIRS) and not (_under(p, str(home)) or _under(p, tmp))


def folder_problem(folder: str, can_edit: bool, home: Path | None = None) -> str:
    """Why this folder cannot be the working folder, or "" when it can."""
    home = (home or Path.home()).resolve()
    p = Path(folder).resolve()
    if not p.is_dir():
        return f"there is no folder {folder}"
    if str(p) == "/":
        return "the whole disk cannot be the working folder"
    if can_edit and p == home:
        return "the home folder is too wide for an agent that may change files; name the project folder"
    if can_edit and _system_folder(str(p), home):
        return "that is a system folder"
    return ""


def work_parent_problem(parent: str | Path, home: Path | None = None) -> str:
    """Why this folder cannot hold build job folders, or "" when it can: never the disk root, the home folder
    itself or a system folder (a folder inside the home folder or the temp folder is fine)."""
    home = (home or Path.home()).resolve()
    p = Path(os.path.expanduser(str(parent))).resolve()
    if str(p) == "/":
        return "the whole disk cannot hold work folders"
    if p == home:
        return "the home folder itself cannot hold work folders; set agents.work_dir to a folder inside it"
    if _system_folder(str(p), home):
        return "the work folder parent is a system folder"
    if p.exists() and not p.is_dir():
        return f"{p} is a file, not a folder"
    return ""


def make_work_folder(question: str, parent: str | Path, home: Path | None = None,
                     today: str = "") -> tuple[str, str]:
    """(a new, empty folder for one build job, "") or ("", why not). The name is "<yyyy-mm-dd> <short-slug>",
    with " 2", " 3"... when taken. Made 0700; the parent is made 0700 too when it did not exist. os.mkdir is
    atomic, so two jobs started at once never get the same folder."""
    home = home or Path.home()
    bad = work_parent_problem(parent, home)
    if bad:
        return "", bad
    base = Path(os.path.expanduser(str(parent))).resolve()
    try:
        if not base.exists():
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(base, 0o700)
    except OSError as e:
        return "", f"could not make the work folder ({type(e).__name__})"
    name = f"{today or datetime.now().strftime('%Y-%m-%d')} {slug(question)}"
    for n in range(1, 1000):
        p = base / (name if n == 1 else f"{name} {n}")
        try:
            os.mkdir(p, 0o700)
        except FileExistsError:
            continue
        except OSError as e:
            return "", f"could not make the work folder ({type(e).__name__})"
        os.chmod(p, 0o700)
        return str(p), ""
    return "", "too many work folders with that name today"


def list_files(folder: str, limit: int = MAX_FILES) -> list[str]:
    """The files a build job left, relative to its folder, the shallowest first (a folder of downloaded tools cannot
    crowd out what was made at the top), sorted within each depth; hidden files and folders skipped."""
    root, out, level = Path(folder), [], [Path(folder)]
    while level and len(out) < limit:
        deeper = []
        for d in level:
            try:
                items = sorted(d.iterdir())
            except OSError:
                continue
            for p in items:
                if p.name.startswith("."):
                    continue
                if p.is_dir() and not p.is_symlink():
                    deeper.append(p)
                elif p.is_file():
                    out.append(str(p.relative_to(root)))
        level = deeper
    return out[:limit]
