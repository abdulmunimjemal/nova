"""Offline tests for the overlay processes' plumbing: what each process accepts from Nova, the companion's flight and
label math, and the clients' fire-and-forget pipes (run against small fake processes, never the real windows)."""

import io
import json
import os
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from novakit.ui.overlay import companion_io, geometry, messages, nova_overlay  # noqa: E402
from novakit.ui.overlay.client import Overlay  # noqa: E402
from novakit.ui.overlay.companion_client import Companion  # noqa: E402


# ---- what the companion accepts --------------------------------------------------------------------------------
def test_clean_message_accepts_valid_commands():
    assert messages.clean_message({"cmd": "point", "x": 10, "y": 20.5, "label": "  Send \n now "}) == {
        "cmd": "point", "x": 10.0, "y": 20.5, "label": "Send now"}
    assert messages.clean_message({"cmd": "click", "x": 1, "y": 2}) == {"cmd": "click", "x": 1.0, "y": 2.0}
    assert messages.clean_message({"cmd": "hide"}) == {"cmd": "hide"}
    h = messages.clean_message({"cmd": "highlight", "x": 0, "y": 0, "w": 10, "h": 5, "seconds": 999})
    assert h["seconds"] == messages.MAX_SECONDS and h["label"] is None
    assert messages.clean_message({"cmd": "arrow", "x0": 0, "y0": 0, "x1": 50, "y1": 0})["cmd"] == "arrow"
    assert messages.clean_message({"cmd": "settings", "speed": "fast", "confirm_seconds": 99, "follow": "yes"}) == {
        "cmd": "settings", "speed": "fast", "confirm_seconds": 10.0}       # capped; a non-bool flag is dropped


def test_clean_message_rejects_junk():
    for bad in (None, [], {"cmd": "nope"}, {"cmd": "point", "x": "1", "y": 2},
                {"cmd": "point", "x": True, "y": 2}, {"cmd": "point", "x": float("nan"), "y": 1},
                {"cmd": "highlight", "x": 0, "y": 0, "w": 0, "h": 5},
                {"cmd": "circle", "x": 0, "y": 0, "r": -1},
                {"cmd": "arrow", "x0": 0, "y0": 0, "x1": 1, "y1": 1},
                {"cmd": "bubble", "style": "shout", "text": "hi"}, {"cmd": "confirm", "id": "c1"}):
        assert messages.clean_message(bad) is None
    long = messages.clean_message({"cmd": "point", "x": 1, "y": 1, "label": "x" * 500})
    assert len(long["label"]) == messages.LABEL_MAX


def test_drawing_specs_are_checked_again_in_the_companion():
    ok = messages.clean_spec({"id": "d1", "shape": "label", "nums": [10, 20],
                              "text": "See [the docs](https://example.com) or <https://example.com/x>"})
    assert ok["text"] == "See the docs or https://example.com/x"            # nothing on the overlay is a link
    assert messages.clean_spec({"id": "d1", "shape": "box", "nums": [0, 0, 10, 10], "color": "#ff000001"})
    for bad in ({"id": "d1", "shape": "sparkle", "nums": [0, 0]},              # no such shape
                {"id": "d1", "shape": "box", "nums": [0, 0, 10]},              # wrong count for a box
                {"id": "d1", "shape": "pen", "nums": [0, 0, 1]},               # odd number of coordinates
                {"id": "d1", "shape": "label", "nums": [0, 0]},                # a label needs words
                {"id": "d1", "shape": "box", "nums": [0, 0, 10, 10], "color": "chartreuse-ish"},
                {"id": "d1", "shape": "box", "nums": [0, 0, 10, 10], "name": "has space"}):
        assert messages.clean_spec(bad) is None


def test_the_mascot_accepts_only_known_fields():
    assert nova_overlay.clean_message({"state": "listening", "level": 7, "caption": None, "extra": 1}) == {
        "state": "listening", "level": 1.0, "caption": ""}
    assert nova_overlay.clean_message({"alarm": "x" * 500})["alarm"] == "x" * 120
    for bad in ({"level": float("nan")}, {"level": True}, {"mode": "everything"}, {"quit": "yes"}, [], "quit"):
        assert nova_overlay.clean_message(bad) is None


def test_both_processes_read_stdin_until_it_closes(monkeypatch):
    lines = b'{"cmd": "hide"}\n\nnot json\n{"cmd": "nope"}\n{"cmd": "click", "x": 1, "y": 2}\n'
    monkeypatch.setattr(sys, "stdin", type("Stdin", (), {"buffer": io.BytesIO(lines)})())
    got = []
    companion_io.read_commands(messages.clean_message, got.append, {"cmd": "quit"})
    assert got == [{"cmd": "hide"}, {"cmd": "click", "x": 1.0, "y": 2.0}, {"cmd": "quit"}]


# ---- the companion's flight and labels --------------------------------------------------------------------------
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


# ---- the clients' pipes -------------------------------------------------------------------------------------------
def fake_process(tmp_path, reply=""):
    """An executable that records its stdin to got.jsonl (until a quit line) and prints `reply` first."""
    out = tmp_path / "got.jsonl"
    fake = tmp_path / "fake_process.py"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"sys.stdout.write({reply!r}); sys.stdout.flush()\n"
        f"f = open({str(out)!r}, 'w')\n"
        "for line in sys.stdin:\n"
        "    f.write(line); f.flush()\n"
        "    if '\"quit\"' in line: break\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return fake, out


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_disabled_clients_are_quiet_noops():
    c = Companion(enabled=False)
    assert not c.alive
    c.point(1, 2, "x"); c.click_pulse(1, 2); c.highlight(0, 0, 1, 1); c.typing(1, 1)
    c.hide(); c.clear(); c.close()
    ov = Overlay(enabled=False)
    assert not ov.alive
    ov.state("listening"); ov.level(0.5); ov.caption("hi"); ov.close()


def test_companion_client_writes_json_lines_without_blocking(tmp_path):
    fake, out = fake_process(tmp_path)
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


def test_mascot_client_coalesces_levels_and_hands_back_events(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_NATIVE_UI", "0")                     # the Python mascot, here a fake
    fake, out = fake_process(tmp_path, reply='{"event": "open_window"}\nnot json\n{"no": "event"}\n')
    events = []
    ov = Overlay(python=str(fake), on_event=events.append)
    assert ov.alive
    ov.state("listening")
    for k in range(200):                                           # far more than 30 a second
        ov.level(k / 200)
    ov.caption("  Opening   the   settings window for the display  and the sound, then the network panel ")
    assert wait_for(lambda: events)
    time.sleep(0.1)
    ov.level(0.999)
    time.sleep(0.1)
    ov.level(0.999)                                                # unchanged: not sent again
    time.sleep(0.1)
    ov.close()
    lines = [json.loads(x) for x in out.read_text().splitlines()]
    levels = [m["level"] for m in lines if "level" in m]
    assert lines[0] == {"state": "listening"} and lines[-1] == {"quit": True}
    assert len(levels) <= 4 and levels[-1] == 0.999 and levels.count(0.999) == 1
    caption = next(m["caption"] for m in lines if "caption" in m)
    assert len(caption) <= 60 and caption.endswith("…") and "  " not in caption
    assert events == [{"event": "open_window"}]
    assert not ov.alive
