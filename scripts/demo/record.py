"""One scene of the film of Nova at work, recorded as it happens (scripts/demo_film.py runs this, with a home of its own).

    record.py FOLDER URL WIDTH HEIGHT "what the user says" ["a script that is true when the job is done"]

The real model and Nova's real rounds work a page in a hidden Chrome. FOLDER gets the pictures and scene.json: when each
picture came, where Nova clicked, and what it said. Real input is blocked in this process."""
import base64
import json
import os
import sys
import threading
import time
import traceback
import types
from collections import deque
from pathlib import Path

import numpy as np
import Quartz


def blocked(*a, **k):
    raise RuntimeError("the film never posts real input")


Quartz.CGEventPost = Quartz.CGEventPostToPid = blocked
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "bench")]
import web_bench as bench  # noqa: E402
import websocket  # noqa: E402
from novakit.app import runtime  # noqa: E402
from novakit.core.types import Origin, Turn  # noqa: E402
from novakit.hands import apps, capture  # noqa: E402
from novakit.ui import overlay_state  # noqa: E402

SHARP = 1.6
AWAY = {"check_email", "read_email", "draft_email", "send_draft", "calendar", "check_now", "morning_brief", "meeting"}   # nothing is connected in this home
WATCH = """addEventListener('pointerdown', e => filmed(JSON.stringify({x: e.clientX, y: e.clientY})), true);
addEventListener('click', e => { const r = e.target.getBoundingClientRect(); filmed(JSON.stringify(e.detail || e.clientX ?
  {x: e.clientX, y: e.clientY} : {x: r.x + r.width / 2, y: r.y + r.height / 2})) }, true);
addEventListener('focusin', e => { const r = e.target.getBoundingClientRect(); filmed(JSON.stringify({x: r.x + Math.min(r.width / 2, 120),
  y: r.y + Math.min(r.height / 2, 24)})) }, true);"""


class Camera(threading.Thread):
    """Keeps every picture of the page and every click, with its time, over a connection of its own."""

    def __init__(self, folder: Path, w: int, h: int):
        super().__init__(daemon=True)
        self.folder, self.frames, self.clicks, self.n, self.rolling = folder, [], [], 0, True
        tabs = json.loads(bench.urllib.request.urlopen(f"http://127.0.0.1:{bench.PORT}/json").read())
        self.ws = websocket.create_connection(next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"])      # no time limit: a still page sends nothing
        for m, p in (("Runtime.enable", {}), ("Page.enable", {}), ("Runtime.addBinding", {"name": "filmed"}),
                     ("Page.addScriptToEvaluateOnNewDocument", {"source": WATCH}),
                     ("Runtime.evaluate", {"expression": WATCH}),
                     ("Page.startScreencast", {"format": "jpeg", "quality": 92, "maxWidth": int(w * SHARP), "maxHeight": int(h * SHARP)})):
            self.send(m, p)

    def send(self, method, params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))

    def run(self):
        while self.rolling:
            try:
                m = json.loads(self.ws.recv())
            except Exception:
                return
            if m.get("method") == "Page.screencastFrame":
                name = f"{len(self.frames):05}.jpg"
                (self.folder / name).write_bytes(base64.b64decode(m["params"]["data"]))
                self.frames.append((time.perf_counter(), name))
                self.send("Page.screencastFrameAck", {"sessionId": m["params"]["sessionId"]})
            elif m.get("method") == "Runtime.bindingCalled":
                self.clicks.append((time.perf_counter(), json.loads(m["params"]["payload"])))


class Keys:
    """Chrome's own input for the page, letter by letter."""
    CODES = {"return": ("Enter", 13, "\r"), "enter": ("Enter", 13, "\r"), "escape": ("Escape", 27, ""), "tab": ("Tab", 9, "\t")}

    def __init__(self, cdp):
        self.cdp = cdp

    def type(self, text):
        for c in text:
            self.cdp.call("Input.insertText", text=c)
            time.sleep(0.006)

    def key(self, name):
        k, code, ch = self.CODES.get(name.lower(), (name, 0, name if len(name) == 1 else ""))
        self.cdp.call("Input.dispatchKeyEvent", type="rawKeyDown", key=k, windowsVirtualKeyCode=code)
        if ch:
            self.cdp.call("Input.dispatchKeyEvent", type="char", text=ch, key=k)
        self.cdp.call("Input.dispatchKeyEvent", type="keyUp", key=k, windowsVirtualKeyCode=code)


class Screen:
    """The hidden page in place of the Mac's screen, for Nova's looks at what it did."""

    def __init__(self, cdp, w, h):
        self.cdp, self.size, self.scale = cdp, (w, h), 1.0
        self.display = {"index": 1, "id": 1, "x": 0, "y": 0, "w": w, "h": h, "scale": 1.0, "main": True}

    def screenshot(self):
        return base64.b64decode(self.cdp.call("Page.captureScreenshot", format="jpeg", quality=70)["data"])

    def grab(self, display, cfg, size, want_jpeg=True):
        shot = self.screenshot()
        small = np.frombuffer(shot[-4096:].ljust(4096, b"0"), dtype=np.uint8)
        return np.full((capture.ROWS, capture.COLS), int(small.sum()) % 256, dtype=np.uint8), (shot if want_jpeg else lambda: shot), {"windows": 1}

    def zoom(self, region):
        return self.screenshot()

    def target(self, n):
        return None

    target_display_id = target

    def __getattr__(self, name):
        return lambda *a, **k: None


def main():
    folder, url, w, h, ask = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
    check = sys.argv[6] if len(sys.argv) > 6 else "true"
    chrome, _prof = bench.start_chrome()
    try:
        cdp = bench.CDP(bench.PORT)
        cdp.call("Page.enable")
        cdp.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=SHARP, mobile=False)
        cdp.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
        cdp.goto(url, settle=2.5)
        camera = Camera(folder, w, h)               # only now: a page that is being filmed does not open another site
        camera.start()
        bench.webpage.JS_RUNNER, bench.webpage.BENCH_INPUT = cdp.js, Keys(cdp)
        title = cdp.js("document.title")
        args = types.SimpleNamespace(model=os.environ["NOVA_MODEL"], effort="low", fast=False, key=None)
        b = bench.nova_brain.Brain(args, bench.KeyRing(None), overlay_state.NullOverlay())
        b.fast = bench.fasthands.FastHands(safety=b._safety if bench.safety_loaded.ok else None, web_only=True)
        screen = b.computer = Screen(cdp, w, h)
        apps.front_app = lambda: {"name": "Google Chrome", "window_title": title, "pid": 0, "bundle_id": "com.google.Chrome"}
        b.capturer.backend, b.capturer.display_fn = screen, lambda: screen.display
        b.archive, b.private_why = (lambda *a, **k: None), (lambda app: None)
        tool, calls = b.run_tool, []

        def run_tool(name, inp):
            calls.append((time.perf_counter(), name))
            if name in ("open_url", "open_app", "browser"):
                return "The page is open already and in front; use see and act on it."
            if name in ("look", "inspect"):
                return [{"type": "text", "text": "The page in front."}, {"type": "image", "source": {
                    "type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(screen.screenshot()).decode()}}]
            return tool(name, inp)
        b.run_tool = run_tool
        n, said = runtime.Nova.__new__(runtime.Nova), []
        n.brain, n.overlay, n.fillers, n.no_name = b, overlay_state.NullOverlay(), [], False
        n.recent_said, n.hush, n.interrupt = deque(maxlen=12), threading.Event(), threading.Event()
        n.problem, n.take_injected, n.busy = (lambda *a, **k: None), (lambda: []), False
        n.audio, n.injected, n.inject_lock, n._ahead_running = types.SimpleNamespace(speaking=False), [], threading.Lock(), ""

        def speak(q, cancel, wait=None):
            out = []
            while (s := q.get()) is not None:
                if isinstance(s, str) and s.strip():
                    out.append(s)
                    said.append((time.perf_counter(), s.strip()))
            return " ".join(out), False
        n.speak_stream, n._say = speak, lambda text: said.append((time.perf_counter(), text))
        b.nova, b.turn = n, Turn(Origin.VOICE)
        b.note_user_turn(ask, False)
        offered = b.tools
        b.tools = lambda: [t for t in offered() if t["name"] not in AWAY]
        b.warm()
        time.sleep(0.5)
        t0 = time.perf_counter()
        view = b.fast.see(max_items=70)
        n._converse([{"type": "text", "text": "[context] Google Chrome is in front.\nThe front app right now (ids work with act):\n" + view},
                     {"type": "text", "text": bench.nova_prompts.said_block(ask)}], None)
        end = time.perf_counter()
        time.sleep(1.2)
        done = cdp.js(f"!!({check})") == "true"
        camera.rolling = False
        at = lambda rows: [(round(t - t0, 3), x) for t, x in rows]  # noqa: E731
        (folder / "view.txt").write_text(view)
        (folder / "scene.json").write_text(json.dumps({"ask": ask, "done": done, "took": round(end - t0, 2), "frames": at(camera.frames),
                                                       "clicks": at(camera.clicks), "said": at(said), "tools": at(calls)}))
        print(json.dumps({"done": done, "took": round(end - t0, 2), "said": at(said), "tools": at(calls), "pictures": len(camera.frames),
                          "clicks": len(camera.clicks)}), flush=True)
        code = 0
    except Exception:
        traceback.print_exc()
        code = 1
    chrome.kill()
    os._exit(code)


main()
