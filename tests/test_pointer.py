"""Pointer lane (novakit/hands/pointer.py): wire codec, gestures, lines, Dexter session with a fake server, model grounder.
No network, no real input: the computer and the server are fakes."""
import os
import queue
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("NOVA_NO_KEYCHAIN", "1")

from novakit.hands import pointer as P  # noqa: E402


# ------------------------------------------------------------------ msgpack and wire
def test_decode_rejects_bad_messages():
    with pytest.raises(P.WireError):
        P.decode("text")
    with pytest.raises(P.WireError):
        P.decode(b"\xc1")
    with pytest.raises(P.WireError):
        P.decode(P.pack("server_config", protocol_version=105))
    with pytest.raises(P.WireError):
        P.decode(P.pack("actions", session_id="s1", rows=[[0, 0, 0, 0]], first_frame_id=2, read_frame_id=1,
                        inference_ms=1.0))
    with pytest.raises(P.WireError):
        P.decode(P.pack("actions", session_id="s1", rows=[[0, 0, 0, 0, 0]], first_frame_id=1, read_frame_id=1,
                        inference_ms=1.0))
    with pytest.raises(P.WireError):
        P.decode(P.pack("mystery"))


def _server_config(**over):
    m = dict(protocol_version=106, control_hz=50,
             image_schedule={"request_stride": 1, "images_per_request": 1, "image_stride": 1,
                             "image_on_every_capture": True},
             play={"button_threshold": 0.5, "cursor_deadzone": 0.0, "scroll_threshold": 0.5, "scroll_gain": 1.0},
             combine={"name": "play_steps"}, model="fake-dexter")
    m.update(over)
    return P.pack("server_config", **m)


# ------------------------------------------------------------------ gestures
# ------------------------------------------------------------------ URLs
def test_urls_and_cleartext():
    assert P.check_url("ws://127.0.0.1:8770/ws")
    for bad in ("http://x/ws", "ws://user:pw@host/ws", "ws://host:1/other", "ws://host/ws?k=1"):
        with pytest.raises(P.PointerError) as e:
            P.check_url(bad)
        assert "pw" not in str(e.value)
    assert P.cleartext_remote("ws://10.0.0.5:8770/ws")
    assert not P.cleartext_remote("ws://localhost:8770/ws")
    assert not P.cleartext_remote("wss://gpu.example/ws")
    with pytest.raises(P.PointerError):
        P.pointer_url("ws://10.0.0.5:8770/ws")
    assert P.pointer_url("ws://10.0.0.5:8770/ws", allow_cleartext=True)
    assert P.parse_box("0,0,10,10") == (0, 0, 10, 10)
    with pytest.raises(P.PointerError):
        P.parse_box("1,2,3")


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
        return P.Frame(b"jpeg", 1, 100, 80)


class FakeDexter:
    """Answers the client like a dexter-server: one click, then complete (or endless clicks)."""

    def __init__(self, script):
        self.script = list(script)    # actions maps to send per request
        self.q: queue.Queue = queue.Queue()
        self.sent = []
        self.closed = False

    def send(self, data):
        msg = P.unpackb(data)
        self.sent.append(msg["type"])
        t = msg["type"]
        if t == "config":
            self.q.put(_server_config())
        elif t == "view":
            self.q.put(P.pack("view_set", capture={"x": 0, "y": 0, "w": 100, "h": 80}))
        elif t == "warmup":
            self.q.put(P.pack("warmup_done"))
        elif t == "session_begin":
            self.sid = msg["session_id"]
            self.q.put(P.pack("session_ready", session_id=self.sid))
        elif t == "obs" and msg["request"]:
            rows, status = self.script.pop(0) if self.script else ([[0.5, 0.5, 0, 0, 0]], "none")
            self.q.put(P.pack("actions", session_id=self.sid, rows=rows, first_frame_id=msg["frame_id"] + 1,
                              read_frame_id=msg["frame_id"], inference_ms=5.0, step_status=status))
        elif t == "session_end":
            self.q.put(P.pack("session_ended", session_id=msg["session_id"]))

    def recv(self, timeout=None):
        try:
            return self.q.get(timeout=timeout if timeout is not None else 5)
        except queue.Empty:
            raise TimeoutError from None

    def close(self):
        self.closed = True


def _pointer(server, **kw):
    return P.DexterPointer("ws://127.0.0.1:8770/ws", connect=lambda url: server, images=FakeImages(), **kw)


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
    res = _pointer(FakeDexter([]), guard=guard).point("Click", frames=FakeFrames(), dispatch=lambda line: True)
    assert res.status == "error" and "frame guard" in res.detail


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
    assert isinstance(d, P.DexterPointer)
    with pytest.raises(P.PointerError):
        P.from_settings({"pointer": {"grounder": "dexter", "url": "ws://10.1.1.1:8770/ws"}}, key_fn=lambda v: None)

    class Brain:
        turn_from_user = False
    assert P.run_point_tool(Brain(), {"instruction": "Click"}).startswith("Refused")

