"""Only one Nova runs at a time.

Seen on 17 Dec 2026: after the microphone was allowed, macOS quit and reopened Nova.app. The old launcher
was gone, but its nova.py kept running as an orphan, so two Novas listened and spoke at once.

- take_lock(): a lock file in Nova's data folder. A Nova that finds the lock held asks the older one to stop
  (SIGTERM, then SIGKILL after a wait) and takes over: the newest start wins, because it is the one the
  Nova.app that macOS knows about started.
- watch_parent(): a nova.py started by Nova.app stops when Nova.app is gone, instead of staying orphaned.
"""
from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from novakit.core import paths
from novakit.core.log import log

LAUNCHER_MARK = "Nova.app/Contents/MacOS/Nova"


def _command(pid: int) -> str:
    try:
        return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=3).stdout.strip()
    except Exception:
        return ""


def _try_lock(f) -> bool:
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def take_lock(path: Path | None = None, wait_s: float = 8.0, kill: Callable = os.kill,
              command: Callable[[int], str] = _command, sleep: Callable = time.sleep,
              clock: Callable = time.monotonic):
    """Hold Nova's single-instance lock (keep the returned file open for the life of the process)."""
    path = Path(path or paths.DATA / "nova.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    if not _try_lock(f):
        f.seek(0)
        try:
            old = int((f.read() or "0").strip() or 0)
        except ValueError:
            old = 0
        if old and old != os.getpid() and "nova.py" in command(old):
            log(f"(another Nova was running, pid {old}; stopping it so only one runs)")
            for sig, wait in ((signal.SIGTERM, wait_s), (signal.SIGKILL, 3.0)):
                try:
                    kill(old, sig)
                except ProcessLookupError:
                    pass
                deadline = clock() + wait
                while clock() < deadline and not _try_lock(f):
                    sleep(0.2)
                if _try_lock(f):
                    break
        if not _try_lock(f):
            fcntl.flock(f, fcntl.LOCK_EX)        # the holder is not a Nova we can stop: wait for it
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f


def watch_parent(interval: float = 2.0, getppid: Callable[[], int] = os.getppid,
                 command: Callable[[int], str] = _command, on_orphan: Callable[[], None] | None = None,
                 sleep: Callable = time.sleep) -> threading.Thread | None:
    """When Nova.app started this nova.py, stop when Nova.app is gone. Started from a terminal: nothing."""
    parent = getppid()
    if parent <= 1 or LAUNCHER_MARK not in command(parent):
        return None
    stop = on_orphan or (lambda: os.kill(os.getpid(), signal.SIGTERM))

    def loop():
        while True:
            sleep(interval)
            if getppid() != parent:
                log("(Nova.app stopped, so this Nova stops too)")
                stop()
                return

    t = threading.Thread(target=loop, name="parent-watch", daemon=True)
    t.start()
    return t
