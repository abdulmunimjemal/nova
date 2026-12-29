"""Game bench: "play tic tac toe until you win", the session of 19 Dec 2026 that went wrong, with the real model and
Nova's real rounds, in a headless Chrome on a local page. The board is a drawing (no element to read), an advertisement
with a Play button sits beside it, the computer answers after 300 ms, and a click on the board starts the next game.

    .venv/bin/python bench/game_bench.py [--seeds 3] [--limit 150] [--root <another checkout>]

Nothing reaches the real screen, mouse, keyboard, speakers or data (HOME is a temporary folder); real input is blocked
in the process. A few cents of model use at most.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CHILD = r'''
import base64, inspect, json, os, queue, sys, threading, time, types
from collections import deque
ROOT, BENCH, SEED, LIMIT = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
sys.path[:0] = [ROOT, BENCH]
import numpy as np
import Quartz
def blocked(*a, **k): raise RuntimeError("the bench never posts real input")
Quartz.CGEventPost = Quartz.CGEventPostToPid = blocked
import novakit                                    # before web_bench, which puts its own checkout first on the path
assert os.path.realpath(list(novakit.__path__)[0]).startswith(os.path.realpath(ROOT)), novakit.__path__
import web_bench as W
from novakit.hands import act_result, capture
from novakit.core.types import Origin, Turn  # noqa: E402
from novakit.app import runtime
proc, prof = W.start_chrome()
try:
    cdp = W.CDP(W.PORT)
    cdp.call("Page.enable")
    cdp.call("Emulation.setDeviceMetricsOverride", width=1200, height=800, deviceScaleFactor=1, mobile=False)
    cdp.goto("file://" + BENCH + "/pages/tictactoe.html?seed=" + SEED, settle=0.5)
    shot = lambda: base64.b64decode(cdp.call("Page.captureScreenshot", format="jpeg", quality=70)["data"])
    state = lambda: json.loads(cdp.js("JSON.stringify(S)"))
    model = os.environ["NOVA_MODEL"]
    args = types.SimpleNamespace(model=model, effort="low", fast=False, key=None)
    b = W.nova_brain.Brain(args, W.KeyRing(None), W.nova_overlay_state.NullOverlay())
    D = {"index": 1, "id": 1, "x": 0, "y": 0, "w": 1200, "h": 800, "scale": 1.0, "main": True}

    class Screen:
        display, size, scale = D, (1200, 800), 1.0
        def screenshot(self): return shot()
        def target(self, n): return None
        def target_display_id(self, n): return None
        def zoom(self, region): return shot()
        def __getattr__(self, name): return lambda *a, **k: None
    class Backend:
        def grab(self, display, cfg, size, want_jpeg=True):
            v = int(cdp.js("S.v"))
            return np.full((capture.ROWS, capture.COLS), (v * 37) % 256, dtype=np.uint8), (shot() if want_jpeg else shot), {"windows": 1}
    b.computer = Screen()
    b.capturer.backend, b.capturer.display_fn = Backend(), lambda: D
    VIEW = "Google Chrome, window 'Tic Tac Toe'\nw1 AXImage (a drawing, its content is not listed)\nw2 AXLink 'Play'"
    b.fast.see = lambda *a, **k: VIEW
    calls, said, t0 = [], [], time.perf_counter()
    def run_act(inp):
        done = []
        for s in inp.get("steps") or []:
            s = s if isinstance(s, dict) else {}
            do = str(s.get("do") or "")
            if s.get("id") in ("w1", "w2"): s = {**s, "x": 720 if s["id"] == "w1" else 115, "y": 370}
            if do in ("click", "click_xy", "double_click") and "x" in s:
                for kind in ("mousePressed", "mouseReleased"):
                    cdp.call("Input.dispatchMouseEvent", type=kind, x=float(s["x"]), y=float(s["y"]), button="left", clickCount=1)
                done.append(f"clicked {s['x']},{s['y']}")
            elif do == "wait":
                time.sleep(min(float(s.get("seconds") or float(s.get("ms") or 500) / 1000), 10)); done.append("waited")
            else: done.append(f"{do}: nothing to do there")
        return act_result.ActResult("done", "; ".join(done), act_result.DONE, VIEW)
    b.run_act = run_act
    real = b._run_tool
    def tool(name, inp):
        if name in ("look", "inspect"):
            return [{"type": "text", "text": "Monitor 1 (1200x800 pixels)."}, W.nova_brain.image_block(shot()) if hasattr(W.nova_brain, "image_block")
                    else {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(shot()).decode()}}]
        if name == "see": return VIEW
        if name in ("open_url", "browser", "open_app"): return "Already open: the game is in front."
        return "Done."
    b._run_tool = tool
    whole = b.run_tool
    def run_tool(name, inp):
        calls.append(name); return whole(name, inp)
    b.run_tool = run_tool
    b.private_why = lambda app: None
    b.archive = lambda *a, **k: None
    n = runtime.Nova.__new__(runtime.Nova)
    n.brain, n.overlay, n.fillers, n.no_name = b, W.nova_overlay_state.NullOverlay(), [], False
    n.recent_said, n.hush, n.interrupt = deque(maxlen=12), threading.Event(), threading.Event()
    n.problem, n.take_injected, n.busy = (lambda *a, **k: None), (lambda: []), False
    n.audio, n.injected, n.inject_lock, n._ahead_running = types.SimpleNamespace(speaking=False), [], threading.Lock(), ""
    def speak(q, cancel, wait=None):
        out = []
        while (s := q.get()) is not None:
            if isinstance(s, str) and not n.interrupt.is_set(): out.append(s); said.append((round(time.perf_counter() - t0, 1), s))
        return " ".join(out), n.interrupt.is_set()
    n.speak_stream = speak
    n._say = lambda text: said.append((round(time.perf_counter() - t0, 1), text))
    b.nova, b.turn = n, Turn(Origin.VOICE)
    b.warm()
    rounds = []
    stream = b._stream
    def counted(*a, **k): rounds.append(time.perf_counter()); return stream(*a, **k)
    b._stream = counted
    def guard():
        end = time.perf_counter() + LIMIT
        while time.perf_counter() < end and not state()["wins"]: time.sleep(0.5)
        if not state()["wins"]: n.interrupt.set()
    threading.Thread(target=guard, daemon=True).start()
    t0 = time.perf_counter()
    ask = "The user said out loud: Can you play tic tac toe in the open page until you win against the computer?"
    n._converse([{"type": "text", "text": "[context] Monitor 1 in use. Google Chrome is in front: Tic Tac Toe."}, {"type": "text", "text": ask}], None)
    s = state()
    print("RESULT " + json.dumps({"won": bool(s["wins"]), "s": round(time.perf_counter() - t0, 1), "rounds": len(rounds), "games": s["games"],
          "moves": s["moves"], "ad_clicks": s["ads"], "misses": s["misses"], "code": os.path.dirname(list(novakit.__path__)[0])[-12:], "looks": sum(c in ("look", "inspect", "see") for c in calls), "said": said}), flush=True)
finally:
    proc.kill()
    os._exit(0)
'''


def play(root: Path, seed: int, limit: float, key: str, model: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="ngb-", dir="/tmp") as d:
        home = Path(d) / "home"
        data = home / "Library/Application Support/Nova"
        data.mkdir(parents=True)
        (data / "settings.json").write_text(json.dumps({
            "keys": {"keychain": False}, "mcp": {"enabled": False}, "user": {"name": "Sam"}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith("NOVA_") and not k.endswith("_API_KEY")}
        env.update(HOME=str(home), NOVA_DATA_DIR=str(data), ANTHROPIC_API_KEY=key, NOVA_MODEL=model, PYTHONUNBUFFERED="1")
        p = subprocess.Popen([sys.executable, "-c", CHILD, str(root), str(ROOT / "bench"), str(seed), str(limit)],
                             cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             start_new_session=True)
        try:
            out, _ = p.communicate(timeout=limit + 60)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            out, _ = p.communicate()
        line = next((x for x in out.splitlines() if x.startswith("RESULT ")), None)
        if line is None:
            print(out[-2500:])
            return {}
        return {**json.loads(line[7:]), "log": out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--limit", type=float, default=150)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--log", help="write the whole log of every game to this file")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    from novakit.brain.providers import keys as keystore
    from novakit.settings import Settings
    services = str((Settings().get().get("keys") or {}).get("services") or "Nova")
    keys = keystore.anthropic_keys(use_keychain=True, services=tuple(s.strip() for s in services.split(",")))
    if not keys:
        sys.exit("No Anthropic key on this Mac.")
    for seed in range(1, a.seeds + 1):
        r = play(Path(a.root).resolve(), seed, a.limit, keys[0][1], a.model)
        log, talk = r.pop("log", ""), r.pop("said", [])
        print(f"seed {seed}: {json.dumps(r)}")
        for at, text in talk:
            print(f"    {at:6.1f} s  {text[:170]}")
        if a.log:
            with open(a.log, "a") as f:
                f.write(f"\n##### seed {seed}\n{log}")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
