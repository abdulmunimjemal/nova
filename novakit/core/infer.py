"""Local model runs on this Mac: one priority gate, and the memory helpers for loading late and letting go.

One run of a local model at a time, whoever asks: live speech decoding first (SPEECH), then the quick decision the
decider answers (DECISION), then background work (BACKGROUND). A waiting higher priority always goes before a lower
one, so background jobs never delay hearing beyond the run already under way. The decider's worker thread is the one
worker for the models that are not speech; the ears run on the caller's own thread. Both pass through this gate.
"""
from __future__ import annotations

import contextlib
import gc
import heapq
import itertools
import sys
import threading
import time
from typing import Callable

from novakit.core import memwatch

SPEECH, DECISION, BACKGROUND = 0, 1, 2
_NAMES = {SPEECH: "speech", DECISION: "decision", BACKGROUND: "background"}


class Gate:
    """A lock that is handed to the waiting run of the highest priority (first come first within one priority).
    The thread that holds it may enter again."""

    def __init__(self):
        self._cv = threading.Condition()
        self._waiting: list[tuple[int, int]] = []
        self._count = itertools.count()
        self._owner: int | None = None
        self._depth = 0

    @contextlib.contextmanager
    def run(self, priority: int):
        me = threading.get_ident()
        with self._cv:
            if self._owner == me:
                self._depth += 1
            else:
                ticket = (priority, next(self._count))
                heapq.heappush(self._waiting, ticket)
                self._cv.wait_for(lambda: self._owner is None and self._waiting[0] == ticket)
                heapq.heappop(self._waiting)
                self._owner, self._depth = me, 1
        try:
            with memwatch.watch(f"a local model run ({_NAMES.get(priority, priority)})"):
                yield
        finally:
            with self._cv:
                self._depth -= 1
                if self._depth == 0:
                    self._owner = None
                    self._cv.notify_all()

    def waiting(self) -> int:
        with self._cv:
            return len(self._waiting)


GATE = Gate()


def run(priority: int):
    """`with infer.run(infer.SPEECH): ...` around one run of a local model."""
    return GATE.run(priority)


CACHE_BYTES = 64 * 1024**2      # spare buffers MLX may keep between runs: without a cap the cache grows with every new
                                # audio or sentence length (speech recognition 1.2 to 17.5 GB over 200 clips, 31 Dec 2026);
                                # at 64 MB all three models together sit about 190 MB lower than at 256, at no cost in speed


def limit_cache(limit: int = CACHE_BYTES) -> None:
    """Cap MLX's cache for the whole process, once at start, before any model runs (each model's own buffers stay)."""
    import mlx.core as mx
    mx.set_cache_limit(limit)


def footprint() -> int:
    """Bytes MLX holds now (models and cache); 0 when MLX is not in use. Never imports it."""
    mx = sys.modules.get("mlx.core")
    if mx is None:
        return 0
    try:
        get = getattr(mx, "get_active_memory", None)
        cache = getattr(mx, "get_cache_memory", None)
        return int((get() if get else 0) + (cache() if cache else 0))
    except Exception:
        return 0


def release_memory() -> None:
    """After a model's references are dropped: collect them and give MLX's cached buffers back."""
    gc.collect()
    mx = sys.modules.get("mlx.core")
    if mx is not None:
        clear = getattr(mx, "clear_cache", None)
        if clear is not None:
            with contextlib.suppress(Exception):
                clear()


def describe(freed: int) -> str:
    return f"{freed / 1024 ** 3:.2f} GB" if freed >= 1024 ** 3 else f"{freed / 1024 ** 2:.0f} MB"


def idle_long_enough(last_used: float, now: float, idle_s: float) -> bool:
    """idle_s of 0 never unloads."""
    return idle_s > 0 and now - last_used >= idle_s


def unload(name: str, drop: Callable[[], None], measure: Callable[[], int] = footprint,
           say: Callable[[str], None] = lambda s: None, clock: Callable[[], float] = None, why: str = "idle") -> int:
    """Run drop() (which releases the model's references), free the memory and say one line: what, why, how long it
    took and how much MLX let go. Returns the bytes freed."""
    clock = clock or time.perf_counter
    before, t0 = measure(), clock()
    drop()
    release_memory()
    freed = max(0, before - measure())
    say(f"  ({name} unloaded, {why}: freed {describe(freed)} in {(clock() - t0) * 1000:.0f} ms)")
    return freed
