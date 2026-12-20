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
def test_msgpack_roundtrip_covers_wire_types():
    obj = {"type": "obs", "frame": b"\xff\xd8" * 200, "state": [0.5, -1.0, 0.0, 1.0, 3.25], "n": -5, "big": 70000,
           "neg": -40000, "ok": True, "none": None, "s": "x" * 40, "list": list(range(20)),
           "map": {str(i): i for i in range(20)}}
    assert P.unpackb(P.packb(obj)) == obj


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


def test_decode_server_config_and_actions():
    kind, cfg = P.decode(_server_config())
    assert kind == "server_config" and cfg.control_hz == 50 and cfg.combine == "play_steps"
    kind, a = P.decode(P.pack("actions", session_id="nv_1", rows=[[0.5, 0.5, 1, 0, 0]], first_frame_id=3,
                              read_frame_id=1, inference_ms=12.5, step_status="none"))
    assert kind == "actions" and a.rows == ((0.5, 0.5, 1.0, 0.0, 0.0),)


# ------------------------------------------------------------------ gestures
def test_classify_and_lane():
    cap = P.Rect(0, 0, 100, 80)
    lane = P.Lane(cap, cursor=(50, 40))
    assert P.classify([(0.5, 0.5, 1, 0, 0), (0.5, 0.5, 0, 0, 0)], False).kind == "click"
    assert P.classify([(0.5, 0.5, 1, 0, 0), (0.5, 0.5, 0, 0, 0), (0.5, 0.5, 1, 0, 0)], False).kind == "double"
    assert P.classify([(0.1, 0.1, 0, 1, 0)], False).kind == "right"
    assert P.classify([(0.1, 0.1, 0, 0, -2)], False).ticks == -2
    assert lane.lines(P.Gesture("click", 0.5, 0.5)) == ["click 50 40"]
    # a hold becomes one drag on release, never a raw button press
    assert lane.lines(P.Gesture("hold", 0.1, 0.1)) == []
    assert lane.lines(P.Gesture("release", 0.9, 0.9)) == ["drag 10 8 90 72"]
    assert lane.lines(P.Gesture("hold", 0.5, 0.5)) == []
    assert lane.lines(P.Gesture("release", 0.51, 0.5)) == ["click 50 40"]
    assert lane.lines(P.Gesture("scroll", 0.5, 0.5, -2)) == ["scroll 50 40 0 80"]
    assert lane.lines(P.Gesture("move", 0.505, 0.5)) == []      # under MOVE_MIN_PX
    assert P.to_px(1.0, 1.0, cap) == (99, 79)


def test_parse_line_and_actions():
    assert P.line_to_action("click 10 20") == ("left_click", {"coordinate": [10, 20]})
    assert P.line_to_action("click(10, 20)") == ("left_click", {"coordinate": [10, 20]})
    assert P.line_to_action("click 10 20 right")[0] == "right_click"
    assert P.line_to_action("click 10 20 middle")[0] == "middle_click"
    assert P.line_to_action("click 10 20 x3")[0] == "triple_click"
    assert P.line_to_action("double 1 2")[0] == "double_click"
    assert P.line_to_action("drag 1 2 3 4") == ("left_click_drag", {"start_coordinate": [1, 2], "coordinate": [3, 4]})
    assert P.line_to_action("scroll 5 5 0 80")[1]["scroll_direction"] == "down"
    assert P.line_to_action("scroll 5 5 0 -120")[1] == {"coordinate": [5, 5], "scroll_direction": "up",
                                                        "scroll_amount": 3}
    assert P.line_to_action("move 3 4") == ("mouse_move", {"coordinate": [3, 4]})
    assert P.line_to_action('type “hello there”') == ("type", {"text": "hello there"})
    assert P.line_to_action("press cmd+t") == ("key", {"text": "cmd+t"})
    assert P.line_to_action('point "Click Apply"') is None
    assert P.parse_line('point "Click Apply"') == ("point", {"instruction": "Click Apply"})
    assert P.parse_line("wait 50000") == ("wait", {"ms": 10000})
    with pytest.raises(ValueError):
        P.parse_line("explode 1 2")
    with pytest.raises(ValueError):
        P.parse_line("type " + "a" * 2001)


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


def test_quartz_images_roundtrip():
    pytest.importorskip("Quartz")
    import Quartz
    from Foundation import NSMutableData
    w, h = 40, 30
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                       Quartz.kCGImageAlphaNoneSkipLast)
    Quartz.CGContextSetRGBFillColor(ctx, 0, 0, 0, 1)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, w, h))
    Quartz.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(10, h - 15, 8, 10))   # top-left (10, 5), 8x10
    data = NSMutableData.data()
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    Quartz.CGImageDestinationAddImage(dest, Quartz.CGBitmapContextCreateImage(ctx),
                                      {Quartz.kCGImageDestinationLossyCompressionQuality: 0.95})
    Quartz.CGImageDestinationFinalize(dest)
    qi = P.QuartzImages()
    img = qi.decode(bytes(data))
    assert qi.size(img) == (40, 30)
    x0, y0, x1, y1 = qi.lit_bbox(img)
    assert abs(x0 - 10) <= 1 and abs(y0 - 5) <= 1 and abs(x1 - 18) <= 1 and abs(y1 - 15) <= 1
    assert qi.lit_outside(img, (9, 4, 18, 15)) < 0.02
    assert qi.lit_outside(img, (0, 0, 5, 5)) > 0.02
    out = qi.encode(img, P.Rect(5, 0, 30, 30), (20, 10))
    assert qi.size(qi.decode(out)) == (30, 30)
    guard = P.make_guard((0, 0, 5, 5), qi)
    with pytest.raises(RuntimeError):
        guard(bytes(data))
