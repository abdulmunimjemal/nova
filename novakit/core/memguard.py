"""Nova's memory can never run away: every CHECK_S it looks at its own footprint (as Activity Monitor counts it).

Above the limit (setting memory_limit_gb) it first lets go of what can be made again (Python's garbage, the GPU
buffer cache) and looks again. Still above: it writes down what is holding the memory (footprint by kind, every
thread's place) to a file beside the log, then restarts itself; Nova.app starts it again in a few seconds. It waits
for a free moment (no call, not speaking, no task) unless the footprint passes twice the limit: then the laptop
matters more than the moment. Once it waited a whole night and reached 240 GB.

A restart that did not help is not repeated: for RESTART_GAP_S after one (its report's time says when) Nova only
logs, once, unless memory came down and then ran past twice the limit. The newest KEEP_REPORTS reports are kept.

The memory line in the log every NOTE_S comes from here too."""
from __future__ import annotations

import contextlib
import faulthandler
import gc
import os
import subprocess
import threading
import time
from pathlib import Path

from novakit.core import memwatch, telemetry
from novakit.core.log import log

CHECK_S = 30.0
NOTE_S = 600.0
RESTART_CODE = 75          # any code but quitting.QUIT_EXIT_CODE: Nova.app starts Nova again
RESTART_GAP_S = 3600.0
KEEP_REPORTS = 5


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


def child_memory() -> list[tuple[int, int, str]]:
    """Every process Nova started, and theirs: (MB resident, pid, program), the largest first."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss=,comm="], capture_output=True, text=True, timeout=10)
    rows = [line.split(None, 3) for line in out.stdout.splitlines()]
    family, found = {os.getpid()}, []
    while True:
        new = [r for r in rows if len(r) == 4 and int(r[1]) in family and int(r[0]) not in family]
        if not new:
            return sorted(found, reverse=True)
        for pid, _, kb, program in new:
            family.add(int(pid))
            if Path(program).name != "ps":
                found.append((int(kb) // 1024, int(pid), Path(program).name))


def write_report(folder: Path, mb: int) -> Path:
    """What holds the memory, for finding the cause: footprint by kind, regions, and where every thread is."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("memory-%Y%m%d-%H%M%S.txt")
    pid = str(os.getpid())
    with open(path, "w") as f:
        f.write(f"Nova restarted itself at {_gb(mb)}.\n\n")
        try:
            f.write("Processes Nova started (MB resident):\n" + "".join(
                f"{size:8d}  {pid}  {name}\n" for size, pid, name in child_memory()) + "\n")
        except Exception as e:
            f.write(f"(the list of processes failed: {e})\n")
        for cmd in (["footprint", pid], ["vmmap", "-summary", pid]):
            try:
                f.write(subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout + "\n")
            except Exception as e:
                f.write(f"({cmd[0]} failed: {e})\n")
        f.flush()
        faulthandler.dump_traceback(file=f, all_threads=True)
    for old in sorted(folder.glob("memory-*.txt"))[:-KEEP_REPORTS]:
        old.unlink(missing_ok=True)
    return path


class MemGuard:
    def __init__(self, limit_gb, busy, restart, folder: Path, now_mb=memwatch.now_mb, peak_mb=memwatch.peak_mb,
                 free=free_caches, report=write_report, clock=time.monotonic, sleep=time.sleep,
                 children=child_memory, wall=time.time):
        self.limit_gb, self.busy, self.restart, self.folder = limit_gb, busy, restart, folder
        self.now_mb, self.peak_mb, self.free, self.report = now_mb, peak_mb, free, report
        self.clock, self.sleep = clock, sleep
        self._noted = clock()
        self.children, self.wall = children, wall
        self._was_under = self._held = False

    def check(self) -> str:
        """One look. Returns what it did: "", "noted", "freed", "waiting", "held" or "restart"."""
        mb = self.now_mb()
        if mb is None:
            return ""
        did = ""
        if self.clock() - self._noted >= NOTE_S:
            self._noted = self.clock()
            helpers = ""
            with contextlib.suppress(Exception):
                found = self.children()
                helpers = f", {len(found)} helper processes {sum(c[0] for c in found)} MB"
            log(f"  (memory: {mb} MB, peak {self.peak_mb()} MB{helpers})")
            did = "noted"
        limit = float(self.limit_gb()) * 1024
        if mb <= limit:
            self._was_under, self._held = True, False
            return did
        self.free()
        mb = self.now_mb() or mb
        if mb <= limit:
            log(f"  (memory: {_gb(mb)} after freeing caches; the limit is {_gb(int(limit))})")
            telemetry.emit("nova_memory_guard", action="freed", memory_mb=mb, limit_mb=limit)
            return "freed"
        try:
            busy = bool(self.busy())
        except Exception:
            busy = False
        if busy and mb <= 2 * limit:
            return "waiting"
        if self._restarted_lately() and not (self._was_under and mb > 2 * limit):
            if not self._held:
                self._held = True
                log(f"  (memory: {_gb(mb)}, above the limit of {_gb(int(limit))} again soon after a restart: "
                    "not restarting again for now. A higher memory_limit_gb may be needed)")
                telemetry.emit("nova_memory_guard", action="held", memory_mb=mb, limit_mb=limit)
            return "held"
        log(f"  (memory: {_gb(mb)}, above the limit of {_gb(int(limit))}: restarting to give it back)")
        with contextlib.suppress(Exception):
            log(f"  (memory: what held it is in {self.report(self.folder, mb)})")
        telemetry.emit("nova_memory_guard", action="restart", memory_mb=mb, limit_mb=limit)
        self.restart()
        return "restart"

    def _restarted_lately(self) -> bool:
        with contextlib.suppress(OSError):
            return any(self.wall() - p.stat().st_mtime < RESTART_GAP_S for p in self.folder.glob("memory-*.txt"))
        return False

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
