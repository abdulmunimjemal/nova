"""A mascot app that crashes is started again and told where Nova stands. The app here is a small script that writes
down what it is told; the first one dies after its first line."""
import json
import sys
import textwrap
import time

import pytest

from novakit.ui import native
from novakit.ui.overlay import client


def until(check, seconds=10.0):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.02)
    return check()


@pytest.mark.skipif(sys.platform != "darwin", reason="the mascot is only started on macOS")
def test_a_crashed_mascot_is_started_again_and_told_everything(tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    seen.mkdir()
    app = tmp_path / "fake_app"
    app.write_text(f"#!{sys.executable}\n" + textwrap.dedent(f"""
        import os, sys, time
        runs = len(os.listdir({str(seen)!r}))
        with open(os.path.join({str(seen)!r}, str(runs)), "w") as f:
            for line in sys.stdin:
                f.write(line)
                f.flush()
                if '"quit"' in line or (runs == 0 and '"alarm"' in line):
                    break
    """))
    app.chmod(0o755)
    monkeypatch.setattr(native, "binary", lambda: app)
    monkeypatch.setattr(client.Overlay, "BACKOFF", (0.05, 0.2))

    def told(run):
        path = seen / str(run)
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    o = client.Overlay()
    try:
        o.look({"colour": "green"})
        o.state("thinking")
        o.mode("active")
        o.caption("gone with the old one")
        o.alarm("My microphone stopped working")
        assert until(lambda: len(told(1)) >= 4)
        assert told(1)[:4] == [{"look": {"colour": "green"}}, {"state": "thinking"}, {"mode": "active"},
                               {"alarm": "My microphone stopped working"}]
        o.state("sleeping")
        assert until(lambda: {"state": "sleeping"} in told(1))
    finally:
        o.close()
    assert not o.alive
    time.sleep(0.5)
    assert len(list(seen.iterdir())) == 2               # asked to quit: it is not started again


def test_an_overflowing_queue_still_ends_with_the_latest_state():
    o = client.Overlay(enabled=False)
    o._alive = True                                     # no process: nothing takes from the queue
    o.alarm("broken")
    o.state("sleeping")
    for n in range(o.QUEUE + 5):
        o.caption(str(n))
    taken = o._take()
    assert {"alarm": "broken"} in taken and {"state": "sleeping"} in taken
