"""Found by a break-it pass: a stop must stop every job Nova handed to the user's other agents."""
import threading
import time
from datetime import datetime

from novakit.integrations import agents_bridge as AB
from novakit.brain.memory.memory import Memory
from novakit.brain.memory.skills import Skills
from novakit.settings import Settings


class _SameSecond(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 24, 10, 0, 0)


def test_stop_ends_two_jobs_started_in_the_same_second(tmp_path, monkeypatch):
    home, nova = tmp_path / "home", tmp_path / "nova"
    (home / ".hermes" / "memories").mkdir(parents=True)
    (home / ".hermes" / "config.yaml").write_text("memory:\n  memory_char_limit: 2200\n", encoding="utf-8")
    cli = tmp_path / "hermes"
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o755)
    stopped, started = [], threading.Semaphore(0)

    def runner(cmd, job, input, timeout, stop, cwd, env):
        started.release()
        end = time.monotonic() + 3
        while time.monotonic() < end and not stop():
            time.sleep(0.01)
        stopped.append(stop())
        return type("P", (), {"stdout": "", "stderr": "", "returncode": 1})()

    monkeypatch.setattr(AB, "datetime", _SameSecond)
    b = AB.Bridge(Memory(nova / "memory"), Skills(nova / "skills"), Settings(nova / "settings.json"),
                  hearing_path=nova / "hearing.json", data_dir=nova, home=home, env={}, runner=runner)
    b.detect(force=True)
    b._agents["hermes"].cli = lambda: str(cli)
    b.ask("hermes", "Research flights to Lisbon")
    b.ask("hermes", "Draft the trip budget")
    assert started.acquire(timeout=3) and started.acquire(timeout=3)
    b.cancel()
    end = time.monotonic() + 5
    while len(stopped) < 2 and time.monotonic() < end:
        time.sleep(0.02)
    assert stopped == [True, True]
