"""Nova's memory can never run away: above the limit it frees caches, then restarts at a free moment."""
from pathlib import Path

from novakit.core import memguard


def guard(readings, busy=False, limit_gb=8):
    """A guard whose footprint readings come from the list, one per look."""
    seen = {"freed": 0, "restarts": 0, "reports": 0}
    it = iter(readings)

    def free():
        seen["freed"] += 1

    def restart():
        seen["restarts"] += 1

    def report(folder, mb):
        seen["reports"] += 1
        return folder / "memory.txt"
    g = memguard.MemGuard(lambda: limit_gb, lambda: busy, restart, Path("/nowhere"), now_mb=lambda: next(it),
                          peak_mb=lambda: 0, free=free, report=report, clock=lambda: 0.0)
    return g, seen


def test_normal_memory_does_nothing():
    g, seen = guard([2500])
    assert g.check() == "" and seen == {"freed": 0, "restarts": 0, "reports": 0}


def test_above_the_limit_caches_are_freed_first_and_that_can_be_enough():
    g, seen = guard([9000, 7000])
    assert g.check() == "freed" and seen["freed"] == 1 and seen["restarts"] == 0


def test_still_above_after_freeing_writes_what_held_it_and_restarts():
    g, seen = guard([9000, 9000])
    assert g.check() == "restart" and seen == {"freed": 1, "restarts": 1, "reports": 1}


def test_a_call_or_speech_makes_it_wait():
    g, seen = guard([9000, 9000], busy=True)
    assert g.check() == "waiting" and seen["restarts"] == 0


def test_twice_the_limit_restarts_even_when_busy():
    g, seen = guard([17000, 17000], busy=True)
    assert g.check() == "restart" and seen["restarts"] == 1


def test_the_limit_is_read_each_time():
    limit = {"gb": 8}
    it = iter([9000, 9000, 9000, 9000])
    g = memguard.MemGuard(lambda: limit["gb"], lambda: False, lambda: None, Path("/nowhere"), now_mb=lambda: next(it),
                          peak_mb=lambda: 0, free=lambda: None, report=lambda f, mb: f, clock=lambda: 0.0)
    limit["gb"] = 10
    assert g.check() == ""
