"""Offline tests for the companion cursor: message validation, flight math,
label placement and the client's fire-and-forget pipe. No windows are opened."""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from novakit.ui.overlay import geometry, messages  # noqa: E402
from novakit.ui.overlay.companion_client import Companion  # noqa: E402


def test_clean_message_accepts_valid_commands():
    assert messages.clean_message({"cmd": "point", "x": 10, "y": 20.5, "label": "  Send \n now "}) == {
        "cmd": "point", "x": 10.0, "y": 20.5, "label": "Send now"}
    assert messages.clean_message({"cmd": "click", "x": 1, "y": 2}) == {"cmd": "click", "x": 1.0, "y": 2.0}
    assert messages.clean_message({"cmd": "hide"}) == {"cmd": "hide"}
    h = messages.clean_message({"cmd": "highlight", "x": 0, "y": 0, "w": 10, "h": 5, "seconds": 999})
    assert h["seconds"] == messages.MAX_SECONDS and h["label"] is None
    assert messages.clean_message({"cmd": "arrow", "x0": 0, "y0": 0, "x1": 50, "y1": 0})["cmd"] == "arrow"


def test_clean_message_rejects_junk():
    for bad in (None, [], {"cmd": "nope"}, {"cmd": "point", "x": "1", "y": 2},
                {"cmd": "point", "x": True, "y": 2}, {"cmd": "point", "x": float("nan"), "y": 1},
                {"cmd": "highlight", "x": 0, "y": 0, "w": 0, "h": 5},
                {"cmd": "circle", "x": 0, "y": 0, "r": -1},
                {"cmd": "arrow", "x0": 0, "y0": 0, "x1": 1, "y1": 1}):
        assert messages.clean_message(bad) is None
    long = messages.clean_message({"cmd": "point", "x": 1, "y": 1, "label": "x" * 500})
    assert len(long["label"]) == messages.LABEL_MAX


def test_flight_is_fast_and_lands_exactly():
    assert geometry.flight_duration(0) == geometry.FLIGHT_MIN
    assert geometry.flight_duration(5000) == geometry.FLIGHT_MAX
    f = geometry.plan_flight(100, 500, 900, 300, t0=10.0)
    assert geometry.FLIGHT_MIN <= f["dur"] <= geometry.FLIGHT_MAX
    x, y, _, _ = geometry.flight_pose(f, 10.0)
    assert (round(x), round(y)) == (100, 500)
    x, y, tilt, scale = geometry.flight_pose(f, 10.0 + f["dur"])
    assert (round(x, 6), round(y, 6)) == (900, 300) and abs(tilt) < 1e-6 and abs(scale - 1) < 1e-9
    assert f["c"][1] < 400  # the arc bows up the screen
    assert geometry.plan_flight(5, 5, 5, 5, 0)["dur"] == 0


def test_label_stays_on_screen():
    screen = (0, 0, 1000, 800)
    assert geometry.place_label(100, 100, 80, 24, screen) == geometry.LABEL_GAP
    ox, oy = geometry.place_label(990, 790, 80, 24, screen)
    assert ox < 0 and oy < 0
    ox, oy = geometry.place_label(500, 400, 80, 24, screen, prefer=(-1, -1))
    assert ox < 0 and oy < 0
    assert geometry.arrow_label_side(0, 0, 10, -10) == (-1, 1)


def test_nearest_screen():
    screens = [(0, 0, 1728, 1117), (1728, 0, 2560, 1440)]
    assert geometry.nearest_screen(100, 100, screens) == 0
    assert geometry.nearest_screen(2000, 1300, screens) == 1
    assert geometry.nearest_screen(-50, 50, screens) == 0


def test_disabled_client_is_a_quiet_noop():
    c = Companion(enabled=False)
    assert not c.alive
    c.point(1, 2, "x"); c.click_pulse(1, 2); c.highlight(0, 0, 1, 1); c.typing(1, 1)
    c.hide(); c.clear(); c.close()


def test_client_writes_json_lines_without_blocking(tmp_path):
    out = tmp_path / "got.jsonl"
    fake = tmp_path / "fake_companion.py"
    fake.write_text(
        "import sys\n"
        f"f = open({str(out)!r}, 'w')\n"
        "for line in sys.stdin:\n"
        "    f.write(line); f.flush()\n"
        "    if '\"quit\"' in line: break\n")
    c = Companion(script=str(fake))
    assert c.alive
    t = time.perf_counter()
    c.point(10, 20, "Send")
    c.click_pulse(10, 20)
    c.typing(30, 40)
    c.highlight(1, 2, 3, 4, "Box", seconds=2)
    assert (time.perf_counter() - t) < 0.02  # fire-and-forget
    c.close()
    lines = [json.loads(x) for x in out.read_text().splitlines()]
    assert [m["cmd"] for m in lines] == ["point", "click", "typing", "highlight", "quit"]
    assert lines[0] == {"cmd": "point", "x": 10.0, "y": 20.0, "label": "Send"}
    assert not c.alive
