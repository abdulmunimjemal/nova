"""Nova's memory can never run away: every CHECK_S it looks at its own footprint (as Activity Monitor counts it).

Above the limit (setting memory_limit_gb) it first lets go of what can be made again (Python's garbage, the GPU
buffer cache) and looks again. Still above: it writes down what is holding the memory (footprint by kind, every
thread's place) to a file beside the log, then restarts itself; Nova.app starts it again in a few seconds. It waits
for a free moment (no call, not speaking, no task) unless the footprint passes twice the limit: then the laptop
matters more than the moment. Once it waited a whole night and reached 240 GB.

The memory line in the log every NOTE_S comes from here too."""
from __future__ import annotations

import faulthandler
import gc
import os
import subprocess
import threading
import time
from pathlib import Path

from novakit.core import memwatch
from novakit.core.log import log

CHECK_S = 30.0
NOTE_S = 600.0
RESTART_CODE = 75          # any code but quitting.QUIT_EXIT_CODE: Nova.app starts Nova again


def _gb(mb: int) -> str:
    return f"{mb / 1024:.1f} GB"


def free_caches() -> None:
    """What can be made again: Python's garbage and the GPU's cache of spare buffers."""
    gc.collect()
    try:
        import mlx.core as mx
        clear = getattr(mx, "clear_cache", None)
        if clear:
            clear()
    except Exception:
        pass


def write_report(folder: Path, mb: int) -> Path:
    """What holds the memory, for finding the cause: footprint by kind, regions, and where every thread is."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("memory-%Y%m%d-%H%M%S.txt")
    pid = str(os.getpid())
    with open(path, "w") as f:
        f.write(f"Nova restarted itself at {_gb(mb)}.\n\n")
        for cmd in (["footprint", pid], ["vmmap", "-summary", pid]):
            try:
                f.write(subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout + "\n")
            except Exception as e:
                f.write(f"({cmd[0]} failed: {e})\n")
        f.flush()
        faulthandler.dump_traceback(file=f, all_threads=True)
    return path


class MemGuard:
    def __init__(self, limit_gb, busy, restart, folder: Path, now_mb=memwatch.now_mb, peak_mb=memwatch.peak_mb,
                 free=free_caches, report=write_report, clock=time.monotonic, sleep=time.sleep):
        self.limit_gb, self.busy, self.restart, self.folder = limit_gb, busy, restart, folder
        self.now_mb, self.peak_mb, self.free, self.report = now_mb, peak_mb, free, report
        self.clock, self.sleep = clock, sleep
        self._noted = clock()

    def check(self) -> str:
        """One look. Returns what it did: "", "noted", "freed", "waiting" or "restart"."""
        mb = self.now_mb()
        if mb is None:
            return ""
        did = ""
        if self.clock() - self._noted >= NOTE_S:
            self._noted = self.clock()
            log(f"  (memory: {mb} MB, peak {self.peak_mb()} MB)")
            did = "noted"
        limit = float(self.limit_gb()) * 1024
        if mb <= limit:
            return did
        self.free()
        mb = self.now_mb() or mb
        if mb <= limit:
            log(f"  (memory: {_gb(mb)} after freeing caches; the limit is {_gb(int(limit))})")
            return "freed"
        try:
            busy = bool(self.busy())
        except Exception:
            busy = False
        if busy and mb <= 2 * limit:
            return "waiting"
        log(f"  (memory: {_gb(mb)}, above the limit of {_gb(int(limit))}: restarting to give it back)")
        try:
            log(f"  (memory: what held it is in {self.report(self.folder, mb)})")
        except Exception:
            pass
        self.restart()
        return "restart"

    def run(self) -> None:
        while True:
            self.sleep(CHECK_S)
            try:
                if self.check() == "restart":
                    return
            except Exception:
                pass

    def start(self) -> "MemGuard":
        threading.Thread(target=self.run, name="memory-guard", daemon=True).start()
        return self
