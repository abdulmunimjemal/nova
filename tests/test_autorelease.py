"""macOS objects made on Python's own threads are freed when the work runs in a pool, and Nova's job
scheduler runs every job in one. Measured on this process's own memory; no screen or app is read."""
import threading

import pytest

from novakit.core import autorelease, memwatch
from novakit.core.clockwork import Clockwork

Foundation = pytest.importorskip("Foundation")
MB = 1024 * 1024


_BYTES = b"x" * MB


def _one():
    Foundation.NSData.dataWithBytes_length_(_BYTES, MB)      # autoreleased, like a window list or image data


def _make_objects():
    for _ in range(150):
        _one()


def _grown_mb(work) -> int:
    before = memwatch.now_mb()
    t = threading.Thread(target=work)
    t.start()
    t.join()
    return memwatch.now_mb() - before


def test_footprint_is_read():
    assert memwatch.now_mb() > 0


def test_a_thread_without_a_pool_keeps_them_and_a_pool_frees_them():
    kept = _grown_mb(_make_objects)            # the control: shows the measure sees the leak

    def pooled():
        for _ in range(150):
            with autorelease.pool():
                _one()
    freed = _grown_mb(pooled)
    assert kept > 100 and freed < 20, (kept, freed)


def test_a_scheduled_job_frees_what_it_made():
    clock = Clockwork()
    job = clock.every("make objects", 0.0, _one, first=0)

    def run_many():
        for _ in range(150):
            job.next_at = 0.0
            clock.run_due()
    assert _grown_mb(run_many) < 20


def test_once_every_thread_is_pooled_a_short_job_frees_what_it_made(monkeypatch):
    monkeypatch.setattr(threading.Thread, "run", threading.Thread.run)   # undone after the test
    autorelease.every_thread()
    assert _grown_mb(_make_objects) < 20


def test_a_memory_jump_is_named_and_a_small_one_is_not():
    said = []
    with memwatch.watch("growing work", say=said.append):
        block = bytearray(400 * MB)
        block[::4096] = b"x" * len(block[::4096])          # written, so it counts
    with memwatch.watch("small work", say=said.append):
        bytearray(10 * MB)
    assert len(said) == 1 and "growing work" in said[0], said
    del block
