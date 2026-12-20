"""Nova companion: a small on-screen cursor that shows where Nova acts, and the layer Nova draws on.

Runs as its own process, like the mascot. The parent drives it with
newline-delimited JSON on stdin, one command per line. All coordinates are
global screen points with a top-left origin (the same space CGEvent uses), on
any monitor:

    {"cmd": "point", "x": 640, "y": 320, "label": "Send", "hold": 6}
    {"cmd": "click", "x": 640, "y": 320}                  ripple at a click
    {"cmd": "highlight", "x": 100, "y": 80, "w": 240, "h": 40,
     "label": "This one", "seconds": 3}                   (Guide's step box)
    {"cmd": "circle", "x": 400, "y": 300, "r": 30, "label": "Here", "seconds": 3}
    {"cmd": "arrow", "x0": 200, "y0": 500, "x1": 400, "y1": 310,
     "label": "Click here", "seconds": 3}
    {"cmd": "typing", "x": 300, "y": 220}                 caret pulse
    {"cmd": "hide"}      fade the cursor and its own marks out now
    {"cmd": "clear"}     remove the cursor's marks, ripples and the caret
    {"cmd": "quit"}

The model's drawings (novakit/hands/draw.py; specs in drawkit.py):

    {"cmd": "draw", "spec": {...}}              add, or replace the one with the same name
    {"cmd": "move", "id": "d3", "el": {x, y, w, h}}    an anchored element moved
    {"cmd": "shift", "id": "d3", "dx": 4, "dy": 0}     its window moved
    {"cmd": "dismiss", "id": "d3", "by": "client"}     its element or window went away
    {"cmd": "erase", "name": "save"} | {"cmd": "erase", "rect": [x, y, w, h]}
    {"cmd": "clear_drawings", "by": "model"|"user"}
    {"cmd": "settings", "drawing": true, "visible": true, "follow": false, "speed": "normal",
     "confirm_seconds": 10, "bubbles": true}

The companion's pills and bubble:

    {"cmd": "status", "state": "acting", "text": "Sending"}   the stop pill shows while acting
    {"cmd": "confirm", "id": "c1", "summary": "Send the email", "seconds": 10}
    {"cmd": "confirm_done"}
    {"cmd": "preview", "x": 640, "y": 320} | {"cmd": "cancel_preview"}
    {"cmd": "bubble", "style": "transcript"|"say", "text": "..."}
    {"cmd": "notice", "text": "Insert did not run"}

Malformed lines are ignored. The process exits when stdin closes.

Events go back on stdout, one JSON object per line: {"event": "draw", "kind": "dismissed"|"cleared"|
"paused"|"resumed", "ids": [...], "names": [...], "by": "user"|"client"}, {"event": "insert", "text": ...},
{"event": "confirm", "id": ..., "approved": bool, "timeout": bool}, {"event": "stop"}.

Windows: one cursor panel and one drawing panel per display. Neither ever becomes key or main or
activates anything, so the user's app keeps the keyboard. They take the mouse only while the pointer is
on a drawing, a card or a pill (a box's inside stays click-through). The cursor panel is hidden from
screen capture; the drawing panel is too unless "let the model see its drawings" is on. Click a drawing
to dismiss it, right-click for Erase and Pause, Esc clears every drawing. When nothing is on screen the
windows are ordered out and the frame timer stops.

Flags:
    --debug-capturable   let screencapture see the windows (for visual checks)
    --debug              log to stderr
    --draw-shots DIR     render sample drawings offscreen to PNG files and exit (tests, no windows)

This file only starts the process. The parts, each its own file in this folder: messages.py (checks the
commands), controller.py (runs them and the frame timer), screens.py (the windows), cursor.py and
cursor_art.py (the cursor, its marks and its look), drawings.py, drawing_layers.py and cards.py (the model's
drawings), chrome.py (pills, bubble, notice), geometry.py and drawkit.py (pure math and rules), paint.py and
accessibility.py (shared by all that draws), companion_io.py (events and the log) and draw_shots.py.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading

if not __package__:   # started by path, so this folder is on sys.path in place of the repo root
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from novakit.ui.overlay import companion_io, messages  # noqa: E402
from novakit.ui.overlay.companion_io import log  # noqa: E402


def read_commands(on_command):
    """Reads stdin until it closes and hands every good command to on_command, then a quit."""
    stream = sys.stdin.buffer
    while True:
        try:
            raw = stream.readline()
        except Exception:
            break
        if not raw:
            break
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = messages.clean_message(json.loads(raw))
        except Exception:
            continue
        if msg:
            on_command(msg)
    log("stdin closed")
    on_command({"cmd": "quit"})


def run():
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper
    from novakit.ui.overlay.controller import Controller   # lazy: it loads AppKit (allow-listed in test_imports)

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    ctrl = Controller()
    ctrl.build()
    ctrl.watch_screens()

    def deliver(msg):
        try:
            ctrl.handle(msg)
        except Exception as exc:
            log("command error", msg, exc)

    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    threading.Thread(target=read_commands, args=(lambda msg: AppHelper.callAfter(deliver, msg),),
                     name="companion-stdin", daemon=True).start()
    log("ready")
    AppHelper.runEventLoop(installInterrupt=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Nova companion cursor")
    parser.add_argument("--debug-capturable", action="store_true",
                        help="allow screen capture of the companion (for visual checks)")
    parser.add_argument("--debug", action="store_true", help="log to stderr")
    parser.add_argument("--draw-shots", metavar="DIR",
                        help="render sample drawings offscreen to PNG files and exit (no windows, no input)")
    args = parser.parse_args(argv)
    companion_io.debug = args.debug
    companion_io.capturable = args.debug_capturable
    if args.draw_shots:
        from novakit.ui.overlay import draw_shots   # lazy: it loads AppKit (allow-listed in test_imports)
        for p in draw_shots.draw_shots(args.draw_shots):
            print(p)
        return
    run()


if __name__ == "__main__":
    main()
