"""Frees what macOS calls make on Python's own threads.

Cocoa, Quartz and Accessibility calls hand back autoreleased objects (window lists, image data, element
values). A thread Python started has no autorelease pool, so those objects are never freed: a long-running
loop that captures the screen or reads an app kept growing by gigabytes. Each cycle of such a loop runs
inside pool(), which frees them when the cycle ends. Where pyobjc is missing it does nothing.

    with autorelease.pool():
        one_cycle()

every_thread() makes each thread started afterwards run inside one pool, freed when the thread ends, so a
short job on its own thread frees what it made too. Nova calls it once at start.
"""
from __future__ import annotations

import contextlib
import threading

try:
    import objc
    pool = objc.autorelease_pool
except ImportError:                       # not macOS, or pyobjc not installed
    pool = contextlib.nullcontext

_original_run = threading.Thread.run


def _pooled_run(self):
    with pool():
        _original_run(self)


def every_thread() -> None:
    """Every thread started from now on runs inside its own pool (subclasses that override run() keep theirs)."""
    threading.Thread.run = _pooled_run
