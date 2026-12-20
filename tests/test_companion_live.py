"""The companion's live controller in test mode: real AppKit panels and layers, never ordered on screen. A
subprocess builds the controller with showing patched out, drives every command and frame step, and reports
what it built. Nothing is shown, no menu opens, the clipboard is not touched and no input is posted."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT = r'''
import json, sys
sys.path.insert(0, ROOT)
from AppKit import NSApplication
NSApplication.sharedApplication().setActivationPolicy_(2)      # prohibited: no Dock icon
from novakit.ui.overlay import accessibility, companion_io, controller, messages, screens

screens.ScreenView.show = lambda self: None                     # test mode: never on screen
screens.ScreenView.dshow = lambda self: None
accessibility.announce = lambda *a, **k: None
events = []
companion_io.emit = events.append
ctrl = controller.Controller()
cursor, drawings, chrome = ctrl.cursor, ctrl.drawings, ctrl.chrome
ctrl.build()
drawings.copy = lambda text: None                               # never the real clipboard
out = {}

def send(m):
    msg = messages.clean_message(m)
    assert msg is not None, m
    ctrl.handle(msg)

def steps(n=8):
    for _ in range(n):
        ctrl.step()

send({"cmd": "settings", "drawing": True, "visible": True, "follow": False, "speed": "fast",
      "confirm_seconds": 3, "bubbles": True})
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
]
for sp in specs:
    send({"cmd": "draw", "spec": sp})
steps()
out["items"] = len(drawings.board.items)
out["cards"] = sorted(drawings.card_views)
out["layered"] = sorted(drawings.layers, key=lambda s: int(s[1:]))
send({"cmd": "move", "id": "d13", "el": {"x": 720, "y": 310, "w": 80, "h": 40}})
send({"cmd": "shift", "id": "d1", "dx": 10, "dy": 0})
out["d1_x"] = drawings.board.get("d1")["place"]["rect"][0]
import time
time.sleep(0.25)                                                 # past the fade-in
r = drawings.board.get("d2")["place"]["rect"]
out["hit_ring"] = drawings.hit_at((r[0], r[1] + r[3] / 2))
send({"cmd": "point", "x": 400, "y": 300, "label": "Here", "hold": 6})
send({"cmd": "highlight", "x": 10, "y": 10, "w": 50, "h": 20, "label": "Guide"})
send({"cmd": "status", "state": "acting", "text": "Working"})
steps(12)
out["stop_pill"] = chrome.stop_view is not None
send({"cmd": "confirm", "id": "ask-1", "summary": "Send the message", "seconds": 3})
steps(3)
out["confirm_pill"] = chrome.confirm is not None and chrome.confirm["view"] is not None
chrome.confirm["start"] -= 10
steps(2)
send({"cmd": "bubble", "style": "say", "text": "Opening Safari now."})
send({"cmd": "notice", "text": "Insert did not run"})
steps(4)
out["bubble"] = chrome.bubble is not None and chrome.bubble["view"] is not None
out["notice"] = chrome.notice is not None and chrome.notice["view"] is not None
send({"cmd": "preview", "x": 200, "y": 200})
out["previewing"] = cursor.previewing
send({"cmd": "cancel_preview"})
send({"cmd": "erase", "name": "save"})
drawings.dismiss("d2", "user")
send({"cmd": "click", "x": 300, "y": 300})
send({"cmd": "typing", "x": 300, "y": 300})
steps(4)
ctrl.build()                                                     # the displays changed
steps(2)
send({"cmd": "clear_drawings", "by": "user"})
send({"cmd": "settings", "follow": True, "speed": "slow"})
steps(30)
out["following"] = cursor.tip is not None
send({"cmd": "clear"})
send({"cmd": "hide"})
steps(2)
out["after_clear"] = len(drawings.board.items)
out["events"] = events
out["visible"] = [bool(v.win.isVisible() or v.dwin.isVisible()) for v in ctrl.screens.views]
print("RESULT " + json.dumps(out))
'''


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit")
def test_live_controller_in_test_mode():
    pytest.importorskip("AppKit")
    env = dict(os.environ)
    r = subprocess.run([sys.executable, "-c", SCRIPT.replace("ROOT", repr(ROOT))], capture_output=True, text=True,
                       timeout=90, env=env, cwd=ROOT)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-4000:]
    out = json.loads(line[7:])
    assert out["items"] == 13
    assert out["cards"] == ["d8", "d9"]
    assert "d1" in out["layered"] and "d13" in out["layered"]
    assert out["d1_x"] == 110.0                                      # shifted by 10 points
    assert out["hit_ring"] == ["shape", "d2"]
    assert out["stop_pill"] and out["confirm_pill"] and out["bubble"] and out["notice"] and out["previewing"]
    assert out["following"]
    assert out["after_clear"] == 0
    ev = out["events"]
    assert {"event": "confirm", "id": "ask-1", "approved": False, "timeout": True} in ev
    assert any(e.get("kind") == "dismissed" and e.get("ids") == ["d2"] for e in ev)
    assert any(e.get("kind") == "cleared" and e.get("by") == "user" for e in ev)
    assert not any(out["visible"])
