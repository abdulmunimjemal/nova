"""Nova's memory can never run away: above the limit it frees caches, then restarts at a free moment."""
import os
import subprocess
import sys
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


def restarting(tmp_path, readings, wall=lambda: __import__("time").time()):
    """A guard with real report files, as a new process of Nova finds them."""
    it, restarts = iter(readings), []

    def report(folder, mb):
        path = folder / "memory-20260101-000000.txt"
        path.write_text("held")
        return path
    g = memguard.MemGuard(lambda: 8, lambda: False, lambda: restarts.append(1), tmp_path, now_mb=lambda: next(it),
                          peak_mb=lambda: 0, free=lambda: None, report=report, clock=lambda: 0.0, wall=wall)
    return g, restarts


def test_a_restart_that_did_not_help_is_not_repeated_and_is_said_once(tmp_path, monkeypatch):
    lines = []
    monkeypatch.setattr(memguard, "log", lines.append)
    first, restarts = restarting(tmp_path, [9000, 9000])
    assert first.check() == "restart" and len(restarts) == 1
    again, restarts = restarting(tmp_path, [9000] * 4 + [20000] * 2)          # the next process, still above
    lines.clear()
    assert [again.check(), again.check(), again.check()] == ["held", "held", "held"] and restarts == []
    assert len(lines) == 1
    later, restarts = restarting(tmp_path, [9000, 9000], wall=lambda: os.path.getmtime(tmp_path) + 7200)
    assert later.check() == "restart"


def test_a_runaway_after_a_good_start_still_restarts(tmp_path):
    (tmp_path / "memory-20260101-000000.txt").write_text("held")
    g, restarts = restarting(tmp_path, [3000, 20000, 20000])
    assert g.check() == "" and g.check() == "restart" and len(restarts) == 1


def test_only_a_few_reports_are_kept_and_they_list_the_helpers(tmp_path, monkeypatch):
    for n in range(8):
        (tmp_path / f"memory-2020010{n}-000000.txt").write_text("old")
    monkeypatch.setattr(memguard, "child_memory", lambda: [(123, 42, "nova_audio")])
    fake = subprocess.CompletedProcess([], 0, stdout="(footprint)")
    monkeypatch.setattr(memguard.subprocess, "run", lambda *a, **k: fake)
    path = memguard.write_report(tmp_path, 9000)
    assert "123  42  nova_audio" in path.read_text()
    assert len(list(tmp_path.glob("memory-*.txt"))) == memguard.KEEP_REPORTS and path.exists()


def test_the_helpers_are_the_processes_nova_started():
    child = subprocess.Popen([sys.executable, "-I", "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert child.pid in [pid for _, pid, _ in memguard.child_memory()]
    finally:
        child.communicate(b"\n")
