"""Pointer lane (novakit/hands/pointer.py): wire codec, gestures, lines, Dexter session with a fake server, model
grounder. No network, no real input: the computer and the server are fakes."""
import os
import queue
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("NOVA_NO_KEYCHAIN", "1")

from novakit.hands import pointer as P  # noqa: E402
from novakit.hands import pointer_dexter as D  # noqa: E402
from novakit.hands import pointer_frames as F  # noqa: E402
from novakit.hands import pointer_lane as L  # noqa: E402
from novakit.hands import pointer_wire as W  # noqa: E402
from novakit.brain.tools import BrainToolsMixin
from novakit.core.types import Origin, Turn


# ------------------------------------------------------------------ msgpack and wire
def test_wire_round_trips_without_the_msgpack_library(monkeypatch):
    monkeypatch.setattr(W, "_msgpack", None)          # the venv has none: the built-in codec carries the wire
    value = {"a": [0, 127, 128, -1, -33, 70000, -(2 ** 40), 2 ** 63, 1.5, None, True, False],
             "s": "x" * 40, "b": b"\x00" * 300, "l": list(range(20)), "m": {str(i): i for i in range(20)}}
    assert W.unpackb(W.packb(value)) == value
    kind, acts = W.decode(W.pack("actions", session_id="s1", rows=[[0.5, 0.5, 1, 0, 0]], first_frame_id=2,
                                 read_frame_id=1, inference_ms=3.0, step_status="none"))
    assert kind == "actions" and acts.rows == ((0.5, 0.5, 1.0, 0.0, 0.0),)
    with pytest.raises(W.WireError):
        W.unpackb(W.packb([1]) + b"\x01")             # trailing bytes


def test_decode_rejects_bad_messages():
    with pytest.raises(W.WireError):
        W.decode("text")
    with pytest.raises(W.WireError):
        W.decode(b"\xc1")
    with pytest.raises(W.WireError):
        W.decode(W.pack("server_config", protocol_version=105))
    with pytest.raises(W.WireError):
        W.decode(W.pack("actions", session_id="s1", rows=[[0, 0, 0, 0]], first_frame_id=2, read_frame_id=1,
                        inference_ms=1.0))
    with pytest.raises(W.WireError):
        W.decode(W.pack("actions", session_id="s1", rows=[[0, 0, 0, 0, 0]], first_frame_id=1, read_frame_id=1,
                        inference_ms=1.0))
    with pytest.raises(W.WireError):
        W.decode(W.pack("mystery"))


def _server_config(**over):
    m = dict(protocol_version=106, control_hz=50,
             image_schedule={"request_stride": 1, "images_per_request": 1, "image_stride": 1,
                             "image_on_every_capture": True},
             play={"button_threshold": 0.5, "cursor_deadzone": 0.0, "scroll_threshold": 0.5, "scroll_gain": 1.0},
             combine={"name": "play_steps"}, model="fake-dexter")
    m.update(over)
    return W.pack("server_config", **m)


# ------------------------------------------------------------------ gestures and lines
def _lines(steps, capture=W.Rect(0, 0, 100, 80)):
    """The command lines a sequence of Dexter steps (lists of rows) turns into."""
    lane = L.Lane(capture, cursor=(50, 40))
    out = []
    for rows in steps:
        out += lane.lines(L.classify(rows, lane.held))
    return out


def test_a_hold_becomes_one_drag_or_a_click_never_a_raw_press():
    held = [[0.1, 0.1, 1, 0, 0]] * 2
    assert _lines([held, [[0.6, 0.5, 0, 0, 0]]]) == ["drag 10 8 60 40"]
    assert _lines([held, [[0.11, 0.1, 0, 0, 0]]]) == ["click 10 8"]          # let go where it was held
    assert _lines([held]) == []                                              # stopped mid-hold: nothing pressed


def test_clicks_double_clicks_scrolls_and_small_moves():
    assert _lines([[[0.2, 0.25, 1, 0, 0], [0.2, 0.25, 0, 0, 0]]]) == ["click 20 20"]
    assert _lines([[[0.2, 0.25, 1, 0, 0], [0.2, 0.25, 0, 0, 0], [0.2, 0.25, 1, 0, 0]]]) == ["double 20 20"]
    assert _lines([[[0.2, 0.25, 0, 1, 0]]]) == ["click 20 20 right"]
    assert _lines([[[0.2, 0.25, 0, 0, -2]]]) == ["scroll 20 20 0 80"]
    assert _lines([[[0.51, 0.5, 0, 0, 0]], [[0.9, 0.5, 0, 0, 0]]]) == ["move 90 40"]   # 1 px is not worth a move


def test_lines_become_computer_actions():
    assert L.line_to_action("click 10 20") == ("left_click", {"coordinate": [10, 20]})
    assert L.line_to_action("double 10 20") == ("double_click", {"coordinate": [10, 20]})
    assert L.line_to_action("click 10 20 right") == ("right_click", {"coordinate": [10, 20]})
    assert L.line_to_action("hover 3 4") == ("mouse_move", {"coordinate": [3, 4]})
    assert L.line_to_action("drag 1 2 30 40") == ("left_click_drag", {"start_coordinate": [1, 2], "coordinate": [30, 40]})
    assert L.line_to_action("scroll 5 5 0 80") == ("scroll", {"coordinate": [5, 5], "scroll_direction": "down",
                                                              "scroll_amount": 2})
    assert L.line_to_action("press cmd+c") == ("key", {"text": "cmd+c"})
    assert L.line_to_action("type hello there") == ("type", {"text": "hello there"})
    assert L.line_to_action("wait 300") == ("wait", {"duration": 0.3})
    assert L.line_to_action('say "on it"') is None and L.line_to_action('point "Click Apply"') is None
    assert L.parse_line('point "Click Apply"') == ("point", {"instruction": "Click Apply"})
    for line in ("click e12", "open Mail", "hold mouse", "explode", "click 1"):
        with pytest.raises(ValueError):
            L.line_to_action(line)


# ------------------------------------------------------------------ URLs
def test_urls_and_cleartext():
    assert D.check_url("ws://127.0.0.1:8770/ws")
    for bad in ("http://x/ws", "ws://user:pw@host/ws", "ws://host:1/other", "ws://host/ws?k=1"):
        with pytest.raises(W.PointerError) as e:
            D.check_url(bad)
        assert "pw" not in str(e.value)
    assert D.cleartext_remote("ws://10.0.0.5:8770/ws")
    assert not D.cleartext_remote("ws://localhost:8770/ws")
    assert not D.cleartext_remote("wss://gpu.example/ws")
    with pytest.raises(W.PointerError):
        D.pointer_url("ws://10.0.0.5:8770/ws")
    assert D.pointer_url("ws://10.0.0.5:8770/ws", allow_cleartext=True)
    assert F.parse_box("0,0,10,10") == (0, 0, 10, 10)
    with pytest.raises(W.PointerError):
        F.parse_box("1,2,3")


# ------------------------------------------------------------------ Dexter session against a fake server
class FakeImages:
    def decode(self, jpeg):
        return ("img", jpeg)

    def size(self, img):
        return 100, 80

    def lit_bbox(self, img):
        return None

    def encode(self, img, capture, cursor, quality=0.5):
        return b"jpeg"

    def lit_outside(self, img, box):
        return 0.0


class FakeFrames:
    def newest(self):
        return F.Frame(b"jpeg", 1, 100, 80)


class ResizingFrames:
    """The display changes size after the first frame."""

    def __init__(self):
        self.n = 0

    def newest(self):
        self.n += 1
        return F.Frame(b"jpeg", self.n, 100, 80) if self.n == 1 else F.Frame(b"jpeg2", self.n, 200, 160)


class FakeDexter:
    """Answers the client like a dexter-server: one click, then complete (or endless clicks)."""

    def __init__(self, script):
        self.script = list(script)    # actions maps to send per request
        self.q: queue.Queue = queue.Queue()
        self.sent = []
        self.closed = False

    def send(self, data):
        msg = W.unpackb(data)
        self.sent.append(msg["type"])
        t = msg["type"]
        if t == "config":
            self.q.put(_server_config())
        elif t == "view":
            self.q.put(W.pack("view_set", capture={"x": 0, "y": 0, "w": 100, "h": 80}))
        elif t == "warmup":
            self.q.put(W.pack("warmup_done"))
        elif t == "session_begin":
            self.sid = msg["session_id"]
            self.q.put(W.pack("session_ready", session_id=self.sid))
        elif t == "obs" and msg["request"]:
            rows, status = self.script.pop(0) if self.script else ([[0.5, 0.5, 0, 0, 0]], "none")
            self.q.put(W.pack("actions", session_id=self.sid, rows=rows, first_frame_id=msg["frame_id"] + 1,
                              read_frame_id=msg["frame_id"], inference_ms=5.0, step_status=status))
        elif t == "session_end":
            self.q.put(W.pack("session_ended", session_id=msg["session_id"]))

    def recv(self, timeout=None):
        try:
            return self.q.get(timeout=timeout if timeout is not None else 5)
        except queue.Empty:
            raise TimeoutError from None

    def close(self):
        self.closed = True


def _pointer(server, **kw):
    return D.DexterPointer("ws://127.0.0.1:8770/ws", connect=lambda url: server, images=FakeImages(), **kw)


def test_dexter_click_then_done():
    click = ([[0.5, 0.5, 1, 0, 0], [0.5, 0.5, 0, 0, 0]], "none")
    done = ([[0.5, 0.5, 0, 0, 0]], "complete")
    server = FakeDexter([click, done])
    ran = []
    res = _pointer(server).point("Click Apply", frames=FakeFrames(), dispatch=lambda line: ran.append(line) or True)
    assert res.status == "done", res.summary()
    assert ran == ["click 50 40"]
    assert server.closed and "session_end" in server.sent


def test_dexter_press_limit_and_refusal():
    click = ([[0.5, 0.5, 1, 0, 0], [0.5, 0.5, 0, 0, 0]], "none")
    server = FakeDexter([click] * 10)
    ran = []
    res = _pointer(server, max_presses=2).point("Click it", frames=FakeFrames(),
                                                 dispatch=lambda line: ran.append(line) or True)
    assert res.status == "stopped" and "press limit" in res.detail
    assert len(ran) <= 2
    # the gate refuses the first click: the lane stops and runs nothing more
    server = FakeDexter([click] * 5)
    res = _pointer(server).point("Click it", frames=FakeFrames(), dispatch=lambda line: False)
    assert res.status == "stopped" and "command not run" in res.detail


def test_dexter_dry_run_stops_after_first_press_and_guard_refuses():
    click = ([[0.5, 0.5, 1, 0, 0], [0.5, 0.5, 0, 0, 0]], "none")
    res = _pointer(FakeDexter([click])).point("Click", frames=FakeFrames(), dispatch=lambda line: True,
                                              stop_after_press=True)
    assert res.status == "pressed"

    def guard(jpeg):
        raise RuntimeError("lit outside")
    server = FakeDexter([])
    res = _pointer(server, guard=guard).point("Click", frames=FakeFrames(), dispatch=lambda line: True)
    assert res.status == "error" and "frame guard" in res.detail
    assert server.sent == []                       # a refused frame never reaches the server


def test_dexter_stops_when_the_display_changes_size():
    click = ([[0.5, 0.5, 1, 0, 0], [0.5, 0.5, 0, 0, 0]], "none")
    ran = []
    res = _pointer(FakeDexter([click] * 5)).point("Click", frames=ResizingFrames(),
                                                   dispatch=lambda line: ran.append(line) or True)
    assert res.status == "error" and "size" in res.detail and ran == []


# ------------------------------------------------------------------ model grounder
class _Block:
    def __init__(self, text):
        self.type, self.text = "text", text


class FakeClient:
    def __init__(self, reply):
        self.reply, self.calls = reply, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return type("R", (), {"content": [_Block(self.reply)]})()


def test_model_grounder_pixels_and_grid():
    fc = FakeClient("click 30 20")
    g = P.ModelGrounder("openai:gpt-6-luna", lambda: fc)
    ran = []
    res = g.point("Click Apply", frames=FakeFrames(), dispatch=lambda line: ran.append(line) or True)
    assert res.status == "done" and ran == ["click 30 20"]
    kw = fc.calls[0]
    assert kw["model"] == "gpt-6-luna" and kw["messages"][0]["content"][0]["type"] == "image"
    g = P.ModelGrounder("openrouter:google/gemini-3.1-flash-lite", lambda: FakeClient("click 500 500"))
    ran = []
    g.point("The icon", frames=FakeFrames(), dispatch=lambda line: ran.append(line) or True, how="double")
    assert ran == ["double 50 40"]
    g = P.ModelGrounder("openai:x", lambda: FakeClient('say "not found"'))
    assert g.point("Click nothing", frames=FakeFrames(), dispatch=lambda line: True).status == "not found"


def test_gated_dispatch_refuses_what_needs_a_yes():
    class NeedsApproval(Exception):
        pass

    class Computer:
        def __init__(self):
            self.ran = []

        def run(self, name, inp, ctx_fn=None):
            if name == "left_click" and inp["coordinate"] == [9, 9]:
                raise NeedsApproval("sends a message")
            self.ran.append(name)

    c, log = Computer(), []
    d = P.gated_dispatch(c, None, log=log)
    assert d("click 1 1") and c.ran == ["left_click"]
    assert not d("click 9 9") and "needs a spoken yes" in log[-1]
    assert not d("explode") and "refused" in log[-1]
    dry = P.gated_dispatch(c, None, dry_run=True, log=log)
    assert dry("click 2 2") and c.ran == ["left_click"] and log[-1].startswith("would run")


def test_from_settings_and_tool_guard():
    assert P.from_settings({"pointer": {"grounder": "off"}}) is None
    g = P.from_settings({"pointer": {"grounder": "model", "model": "openai:gpt-6-luna"}},
                        client_fn=lambda spec: FakeClient("click 1 1"))
    assert isinstance(g, P.ModelGrounder)
    d = P.from_settings({"pointer": {"grounder": "dexter", "url": "ws://127.0.0.1:8770/ws"}},
                        key_fn=lambda v: None, images=FakeImages())
    assert isinstance(d, D.DexterPointer)
    with pytest.raises(W.PointerError):
        P.from_settings({"pointer": {"grounder": "dexter", "url": "ws://10.1.1.1:8770/ws"}}, key_fn=lambda v: None)

    class Brain:
        turn = Turn(Origin.AGENT)
    assert BrainToolsMixin._run_tool(Brain(), "point", {"instruction": "Click"}).startswith("Refused")

