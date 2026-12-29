"""The companion's live controller in test mode: real AppKit panels and layers, never ordered on screen. A subprocess
builds the controller on two fake displays with a fake pointer, drives commands and frame steps, presses the buttons
in code and reports what happened. Nothing is shown, no menu opens, the clipboard is not touched, no input is posted,
and nothing live is read: not the displays, the pointer, the Esc key or the accessibility settings."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT = r'''
import json, sys, time
sys.path.insert(0, ROOT)
from AppKit import NSApplication
from Foundation import NSMakeRect
import Quartz
NSApplication.sharedApplication().setActivationPolicy_(2)      # prohibited: no Dock icon
from novakit.ui.overlay import accessibility, companion_io, controller, drawkit as K, messages, screens


class FakeScreen:
    def __init__(self, x, y, w, h):
        self.f = NSMakeRect(x, y, w, h)
    def frame(self):
        return self.f
    def backingScaleFactor(self):
        return 2.0
    def respondsToSelector_(self, _sel):
        return True
    def localizedName(self):
        return "Test display"


DISPLAYS = [FakeScreen(0, 0, 1440, 900), FakeScreen(1440, 0, 1920, 900)]   # side by side, global x 0 and 1440
POINTER = [(5.0, 5.0)]
ESC = [False]
screens.NSScreen = type("FakeNSScreen", (), {"screens": staticmethod(lambda: DISPLAYS)})
screens.Screens.pointer = lambda self: POINTER[0]
Quartz.CGEventSourceKeyState = lambda *_: ESC[0]
for name in ("reduce_motion", "increase_contrast", "reduce_transparency"):
    setattr(accessibility, name, lambda: False)
accessibility.announce = lambda *a, **k: None
screens.ScreenView.show = lambda self: None                     # test mode: never on screen
screens.ScreenView.dshow = lambda self: None
events = []
companion_io.emit = events.append
ctrl = controller.Controller()
cursor, drawings, chrome = ctrl.cursor, ctrl.drawings, ctrl.chrome
ctrl.build()
copied = []
drawings.copy = copied.append                                   # never the real clipboard
out = {}

def send(m):
    msg = messages.clean_message(m)
    assert msg is not None, m
    ctrl.handle(msg)

def steps(n=8, pause=0.0):
    for _ in range(n):
        ctrl.step()
        time.sleep(pause)

def kinds():
    return [e.get("kind") or e["event"] for e in events]

send({"cmd": "settings", "drawing": True, "visible": True, "follow": False, "speed": "fast",
      "confirm_seconds": 3, "bubbles": True})

# A drawing the board refuses (too many kept) is not drawn, and the cursor does not trace it.
for k in range(K.MAX_KEPT):
    send({"cmd": "draw", "spec": {"id": f"k{k}", "shape": "box", "nums": [10 * k, 10, 5, 5], "keep": True}})
send({"cmd": "draw", "spec": {"id": "pen", "shape": "pen", "nums": [100, 400, 300, 420], "keep": True}})
out["refused"] = {"items": len(drawings.board.items), "pen": drawings.board.get("pen") is not None,
                  "cursor_moved": cursor.flight is not None or cursor.trace is not None}
send({"cmd": "clear_drawings", "by": "model"})
out["model_clear_events"] = kinds()

specs = [
    {"id": "d1", "shape": "box", "nums": [100, 100, 200, 80], "text": "Save", "color": "red", "name": "save"},
    {"id": "d2", "shape": "circle", "nums": [400, 200, 40]},
    {"id": "d3", "shape": "arrow", "nums": [50, 300, 250, 220], "text": "Here", "straight": True},
    {"id": "d4", "shape": "step", "nums": [500, 300], "step": 3, "text": "Then"},
    {"id": "d5", "shape": "pen", "nums": [100, 400, 150, 380, 200, 420], "speed": 1600},
    {"id": "d6", "shape": "label", "nums": [300, 50], "text": "v2", "icon": "star.fill"},
    {"id": "d7", "shape": "text", "nums": [600, 100], "text": "Fill this"},
    {"id": "d8", "shape": "card", "nums": [300, 300], "text": "A note"},
    {"id": "d9", "shape": "answer", "nums": [], "text": "## Hi\n1. One\n- two"},
    {"id": "d10", "shape": "highlight", "nums": [50, 500, 300, 30], "keep": True},
    {"id": "d11", "shape": "marker", "nums": [400, 500, 500, 500]},
    {"id": "d12", "shape": "line", "nums": [600, 500, 700, 550], "width": 6},
    {"id": "d13", "shape": "ellipse", "nums": [700, 300, 80, 40], "el": {"x": 700, "y": 300, "w": 80, "h": 40}},
    {"id": "d14", "shape": "box", "nums": [1600, 100, 100, 50]},
]
for sp in specs:
    send({"cmd": "draw", "spec": sp})
steps()
out["items"] = len(drawings.board.items)
out["cards"] = sorted(drawings.card_views)
out["drawn"] = sorted(i for i, layers in drawings.layers.items() if layers)
out["d14_on"] = [k for k, v in enumerate(ctrl.screens.views)
                 if any(layer in list(v.droot.sublayers() or []) for layer in drawings.layers["d14"])]

send({"cmd": "move", "id": "d13", "el": {"x": 720, "y": 310, "w": 80, "h": 40}})
send({"cmd": "shift", "id": "d1", "dx": 10, "dy": 0})
out["d13_x"] = drawings.board.get("d13")["place"]["rect"][0]
out["d1_x"] = drawings.board.get("d1")["place"]["rect"][0]

time.sleep(0.25)                                                 # past the fade-in
r = drawings.board.get("d2")["place"]["rect"]
POINTER[0] = (r[0], r[1] + r[3] / 2)                             # on the ring
steps(1)
out["on_ring"] = {"takes_mouse": ctrl.screens.views[0].dmouse, "close_button": drawings.close_layer is not None}
ctrl.build()                                                     # the displays changed
steps(1)
out["close_button_after_rebuild"] = drawings.close_layer in list(ctrl.screens.views[0].droot.sublayers() or [])
POINTER[0] = (210.0, 140.0)                                      # inside the box d1: the app under it keeps clicks
steps(1)
out["inside_box"] = {"takes_mouse": ctrl.screens.views[0].dmouse, "close_button": drawings.close_layer is not None}
POINTER[0] = (5.0, 5.0)

send({"cmd": "status", "state": "acting", "text": "Working"})
steps(2)
chrome.stop_view.stop_button.press()
send({"cmd": "confirm", "id": "ask-1", "summary": "Send the message", "seconds": 3})
steps(2)
chrome.confirm["view"].buttons[1].press()                        # Now
send({"cmd": "confirm", "id": "ask-2", "summary": "Delete the file", "seconds": 3})
steps(2)
chrome.confirm["start"] -= 10                                    # nobody answered
steps(2)
send({"cmd": "status", "state": "idle"})

card = drawings.card_views["d9"]
card.buttons["insert"].press()
card.buttons["copy"].press()
out["copied"] = copied

send({"cmd": "point", "x": 400, "y": 300, "label": "Here"})
send({"cmd": "bubble", "style": "say", "text": "Opening it now."})
send({"cmd": "notice", "text": "Insert did not run"})
steps(4)
out["bubble"] = chrome.bubble is not None and chrome.bubble["view"] is not None
out["notice"] = chrome.notice is not None and chrome.notice["view"] is not None

send({"cmd": "settings", "follow": True, "speed": "slow"})
POINTER[0] = (600.0, 400.0)
steps(90, 1 / 60)                                                # a second and a half of frames
out["follow_tip"] = cursor.tip
POINTER[0] = (5.0, 5.0)

ESC[0] = True
steps(1)
ESC[0] = False
out["after_esc"] = len(drawings.board.items)

drawings.pause()
send({"cmd": "draw", "spec": {"id": "late", "shape": "box", "nums": [0, 0, 10, 10]}})
out["after_pause"] = len(drawings.board.items)
send({"cmd": "highlight", "x": 10, "y": 10, "w": 50, "h": 20, "label": "Guide"})
out["marks"] = len(cursor.marks)
send({"cmd": "clear"})
out["marks_after_clear"] = len(cursor.marks)
out["events"] = events
out["visible"] = [bool(v.win.isVisible() or v.dwin.isVisible()) for v in ctrl.screens.views]
print("RESULT " + json.dumps(out))
'''


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit")
def test_live_controller_in_test_mode():
    pytest.importorskip("AppKit")
    r = subprocess.run([sys.executable, "-c", SCRIPT.replace("ROOT", repr(ROOT))], capture_output=True, text=True,
                       timeout=90, cwd=ROOT)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-4000:]
    out = json.loads(line[7:])
    ev = out["events"]
    assert out["refused"] == {"items": 8, "pen": False, "cursor_moved": False}
    assert out["model_clear_events"] == []                               # only the user's clears are reported
    assert out["items"] == 14 and out["cards"] == ["d8", "d9"]
    assert set(out["drawn"]) == {f"d{i}" for i in range(1, 15)} - {"d8", "d9"}
    assert out["d14_on"] == [1]                                          # only on the display it is on
    assert out["d13_x"] == 710.0                                         # followed its element (inset by 10)
    assert out["d1_x"] == 110.0                                          # moved with its window
    assert out["on_ring"] == {"takes_mouse": True, "close_button": True}
    assert out["close_button_after_rebuild"]
    assert out["inside_box"] == {"takes_mouse": False, "close_button": False}
    assert {"event": "stop"} in ev
    assert {"event": "confirm", "id": "ask-1", "approved": True, "timeout": False} in ev
    assert {"event": "confirm", "id": "ask-2", "approved": False, "timeout": True} in ev
    assert {"event": "insert", "text": "## Hi\n1. One\n- two"} in ev and out["copied"] == ["## Hi\n1. One\n- two"]
    assert out["bubble"] and out["notice"]
    tx, ty = out["follow_tip"]
    assert abs(tx - 624) < 10 and abs(ty - 420) < 10                     # resting beside the pointer
    assert out["after_esc"] == 0
    assert any(e.get("kind") == "cleared" and e.get("by") == "user" for e in ev)
    assert {"event": "draw", "kind": "paused", "by": "user"} in ev and out["after_pause"] == 0
    assert out["marks"] == 1 and out["marks_after_clear"] == 0
    assert not any(out["visible"])
