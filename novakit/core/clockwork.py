"""One timer thread for everything Nova does on a schedule.

Each feature registers jobs instead of keeping its own polling thread: `every(name, seconds, fn)` repeats,
`after(seconds, name, fn)` runs once. A job's fn may return a number: the wait before its next run (a feature that
knows when it is next due says so). A job that fails waits longer each time (doubling, at most 15 minutes) and is
logged by name; it never stops the others.

Jobs run on the clock's thread and must be quick. A job that can take long (a network call, a look at another app)
is registered with slow=True: each run gets a short-lived thread of its own, and the job is not run again until that
run has finished. With nothing running, Nova's scheduled features cost one sleeping thread.

`poke()` runs a job now (or right after the run in progress). `run_due()` runs whatever is due on the caller's thread,
so tests drive the jobs with a fake clock and no thread at all.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable
from novakit.core import autorelease, memwatch

MAX_BACKOFF_S = 900


class Job:
    def __init__(self, owner: "Clockwork", name: str, every: float, fn: Callable[[], Any], slow: bool, once: bool):
        self.owner, self.name, self.every, self.fn, self.slow, self.once = owner, name, float(every), fn, slow, once
        self.next_at = 0.0
        self.errors, self.last_error = 0, None
        self.running = self.cancelled = self.poked = False

    def cancel(self) -> None:
        self.owner._cancel(self)

    def poke(self) -> None:
        self.owner._poke(self)


class Clockwork:
    def __init__(self, clock: Callable[[], float] = time.monotonic, log: Callable[[str], Any] | None = None):
        self.clock, self.log = clock, log or (lambda s: None)
        self.jobs: list[Job] = []
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stopped = False

    # ---- registering
    def every(self, name: str, seconds: float, fn: Callable[[], Any], *, slow: bool = False,
              first: float | None = None) -> Job:
        """Run fn every `seconds` (the first time after `first`, default one interval)."""
        return self._add(Job(self, name, seconds, fn, slow, once=False), seconds if first is None else first)

    def after(self, seconds: float, name: str, fn: Callable[[], Any], *, slow: bool = False) -> Job:
        """Run fn once, `seconds` from now."""
        return self._add(Job(self, name, seconds, fn, slow, once=True), seconds)

    def _add(self, job: Job, delay: float) -> Job:
        with self._cond:
            job.next_at = self.clock() + max(0.0, float(delay))
            self.jobs.append(job)
            self._cond.notify()
        return job

    def _cancel(self, job: Job) -> None:
        with self._cond:
            job.cancelled = True
            if job in self.jobs and not job.running:
                self.jobs.remove(job)
            self._cond.notify()

    def _poke(self, job: Job) -> None:
        with self._cond:
            if job.running:
                job.poked = True
            else:
                job.next_at = self.clock()
            self._cond.notify()

    # ---- running
    def run_due(self) -> list[str]:
        """Start every job that is due; returns their names (slow ones run on their own threads)."""
        with self._cond:
            now = self.clock()
            due = [j for j in self.jobs if not j.running and not j.cancelled and j.next_at <= now]
            for j in due:
                j.running = True
        for j in due:
            if j.slow:
                threading.Thread(target=self._call, args=(j,), daemon=True, name=f"clockwork {j.name}").start()
            else:
                self._call(j)
        return [j.name for j in due]

    def _call(self, job: Job) -> None:
        delay = None
        try:
            with autorelease.pool(), memwatch.watch(f"the job {job.name}"):   # frees what macOS calls made; names a jump
                got = job.fn()
            job.errors, job.last_error = 0, None
            if isinstance(got, (int, float)) and not isinstance(got, bool):
                delay = max(0.0, float(got))
        except Exception as e:
            job.errors += 1
            job.last_error = f"{type(e).__name__}: {e}"
            self.log(f"  ({job.name} failed: {type(e).__name__})")
            delay = min(job.every * 2 ** min(job.errors, 10), MAX_BACKOFF_S)
        with self._cond:
            job.running = False
            if job.once or job.cancelled:
                job.cancelled = True
                if job in self.jobs:
                    self.jobs.remove(job)
            else:
                job.next_at = self.clock() + (job.every if delay is None else delay)
                if job.poked:
                    job.poked, job.next_at = False, self.clock()
            self._cond.notify()

    def _wait_s(self) -> float | None:
        """Seconds until the next job is due (0: now; None: nothing waits). Called with the lock held."""
        times = [j.next_at for j in self.jobs if not j.running and not j.cancelled]
        return None if not times else max(0.0, min(times) - self.clock())

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stopped:
                    return
                wait = self._wait_s()
                if wait is None or wait > 0:
                    self._cond.wait(wait)
                    continue
            self.run_due()

    def start(self) -> "Clockwork":
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="clockwork")
            self._thread.start()
        return self

    def stop(self, timeout: float = 1.0) -> None:
        """No job starts after this; a slow run in progress finishes on its own thread."""
        with self._cond:
            self._stopped = True
            self._cond.notify()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout)
