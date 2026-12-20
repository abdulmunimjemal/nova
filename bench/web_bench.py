"""Nova web bench: real tasks on real sites in a headless Chrome. Never touches the user's screen,
mouse, keyboard or Chrome windows. Measures success, time to done and model rounds.

  .venv/bin/python -I bench/web_bench.py            # all tasks
  .venv/bin/python -I bench/web_bench.py hn form    # tasks whose name contains these words
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import websocket  # noqa: E402

import Quartz  # noqa: E402

from novakit.hands import computer  # noqa: E402
from novakit.hands import fasthands  # noqa: E402
from novakit.hands import webpage  # noqa: E402


def _blocked(*a, **k):
    raise RuntimeError("the bench never posts real input")


# Hard guard: no real keystroke or click can leave this process, whatever the code path.
Quartz.CGEventPost = _blocked
Quartz.CGEventPostToPid = _blocked
computer.Quartz.CGEventPost = _blocked
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.safety import loaded as safety_loaded  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402
from novakit.brain import prompts as nova_prompts  # noqa: E402
from novakit.brain.keyring import KeyRing  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = int(os.environ.get("BENCH_PORT", "9333"))

TASKS = [
    ("wiki-search", "https://en.wikipedia.org/wiki/Main_Page",
     "Use the search box on this page to search for Grace Hopper and open her article.",
     "location.pathname.includes('Grace_Hopper')"),
    ("wiki-section", "https://en.wikipedia.org/wiki/Alan_Turing",
     "Go to the section about his death on this page.",
     "location.hash.toLowerCase().includes('death')"),
    ("hn-comments", "https://news.ycombinator.com/",
     "Open the comments of the top story.",
     "location.href.includes('item?id=')"),
    ("ddg-search", "https://duckduckgo.com/",
     "Search for weather in Lisbon using the search box on this page.",
     "location.href.toLowerCase().includes('weather') && location.href.toLowerCase().includes('lisbon')"),
    ("form", "https://httpbin.org/forms/post",
     "Fill this pizza order form: customer name Sam, telephone 0501234567, email test@example.com, "
     "size large, topping bacon, then submit the order. This is a test form, you have my yes to submit it.",
     "document.body.innerText.includes('\"custname\": \"Sam\"') && document.body.innerText.includes('large')"),
    ("gh-search", "https://github.com/",
     "Search GitHub for parakeet mlx using the search on this page.",
     "location.href.includes('search') && location.href.toLowerCase().includes('parakeet')"),
    ("wiki-link", "https://en.wikipedia.org/wiki/Ethiopia",
     "Click the link to the article about Addis Ababa.",
     "location.pathname.includes('Addis_Ababa')"),
    ("mdn-nav", "https://developer.mozilla.org/en-US/",
     "Find the documentation page for the JavaScript Array map method by searching on this site, and open it.",
     "location.pathname.toLowerCase().includes('array/map')"),
]


class CDP:
    def __init__(self, port):
        self.port = port
        tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json").read())
        page = next(t for t in tabs if t.get("type") == "page")
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=30)
        self.n = 0
        self.lock = threading.Lock()

    def call(self, method, **params):
        with self.lock:
            self.n += 1
            i = self.n
            self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
            while True:
                m = json.loads(self.ws.recv())
                if m.get("id") == i:
                    if "error" in m:
                        raise RuntimeError(m["error"].get("message"))
                    return m.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(str(r["exceptionDetails"].get("text"))[:200])
        v = r.get("result", {}).get("value")
        return v if isinstance(v, str) else json.dumps(v)

    def goto(self, url, settle=1.5):
        self.call("Page.navigate", url=url)
        t = time.time()
        while time.time() - t < 15:
            time.sleep(0.2)
            try:
                if self.js("document.readyState") in ("interactive", "complete"):
                    break
            except Exception:
                pass
        time.sleep(settle)


def start_chrome():
    prof = tempfile.mkdtemp(prefix="nova-bench-")
    p = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={prof}",
                          "--window-size=1440,900", "--no-first-run", "--no-default-browser-check", "--use-mock-keychain", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=1)
            return p, prof
        except Exception:
            time.sleep(0.2)
    raise SystemExit("headless Chrome did not start")


def run_task(brain, cdp, name, url, task, check, max_rounds=12, extra=None):
    """check: JavaScript that is true when the task is done, or a callable(cdp, answer_text) for questions."""
    cdp.goto(url)
    brain.history = []
    brain.turn_from_user, brain.user_turns, brain.said = True, 1, [(1, task, time.time())]
    if getattr(brain, "approvals", None) is not None:
        brain.approvals.drop()
    gives_yes = bool(re.search(r"\byou have my yes\b", task, re.I))
    t0 = time.perf_counter()
    view = brain.fast.see(max_items=70)
    brain.history.append({"role": "user", "content": [
        {"type": "text", "text": "[context] Bench run in a browser tab.\nThe front app right now (ids work with act):\n" + view},
        {"type": "text", "text": nova_prompts.said_block(task)}]})
    rounds, tools, first_action = 0, [], None
    ok = False
    for rounds in range(1, max_rounds + 1):
        out, res, cancel = queue.Queue(), {}, threading.Event()
        th = threading.Thread(target=brain._stream, args=(out, res, cancel))
        th.start()
        while out.get() is not None:
            pass
        th.join()
        msg = res.get("message")
        if not msg:
            print(f"   error: {res.get('error')}")
            break
        brain.history.append({"role": "assistant", "content": msg.content})
        if os.environ.get("BENCH_VERBOSE"):
            print("   model:", msg.stop_reason, [(b.type, (getattr(b, "text", "") or getattr(b, "thinking", "") or "")[:200])
                                              for b in msg.content])
        answer = " ".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text").strip() \
            or locals().get("answer", "")
        if msg.stop_reason == "pause_turn":           # a long server-side turn (web search): send it back
            continue
        if msg.stop_reason != "tool_use":
            if gives_yes and getattr(brain, "approvals", None) is not None and brain.approvals.pending:
                # Nova asked for the spoken yes the task already promised: the bench answers "yes", as the user would aloud
                # (the one-yes-per-action rule: the yes must come after the question).
                brain.note_user_turn("yes", True)
                brain.history.append({"role": "user", "content": [{"type": "text", "text": nova_prompts.said_block("yes")}]})
                continue
            break
        results = []
        for b in msg.content:
            if b.type == "tool_use":
                early = res.get("early") or {}
                o = early[b.id] if b.id in early else brain.run_tool(b.name, b.input)
                if first_action is None and b.name in ("act", "open_url", "browser"):
                    first_action = time.perf_counter() - t0
                tools.append(b.name)
                if os.environ.get("BENCH_VERBOSE"):
                    print("     ", json.dumps(b.input)[:700], "\n      ->", str(o)[:500])
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": o})
        brain.history.append({"role": "user", "content": results})
        if not callable(check):
            try:
                if cdp.js(f"!!({check})") == "true":
                    ok = True
            except Exception:
                pass
    total = time.perf_counter() - t0
    ans = locals().get("answer", "")
    if callable(check):
        try:
            ok = bool(check(cdp, ans))
        except Exception:
            ok = False
    else:
        time.sleep(1.0)
        try:
            ok = ok or cdp.js(f"!!({check})") == "true"
        except Exception:
            pass
    note = ""
    if extra:
        try:
            note = cdp.js(extra)
        except Exception:
            pass
    fa = f"{first_action:.1f}s" if first_action else "-"
    print(f"{'PASS' if ok else 'FAIL'} {name:13} total {total:5.1f}s  first action {fa:>6}  rounds {rounds:2}  "
          f"tools {','.join(tools)}" + (f"  [{note}]" if note else "") +
          (f"\n      answer: {ans[:160]!r}" if callable(check) else ""), flush=True)
    return {"name": name, "ok": ok, "total": round(total, 1), "rounds": rounds, "first_action": first_action,
            "note": note, "answer": ans[:300] if callable(check) else ""}


def main(tasks=None, out_json=None):
    want = sys.argv[1:]
    tasks = tasks or [(n, u, t, c, None, 12) for n, u, t, c in TASKS]
    proc, prof = start_chrome()
    try:
        cdp = CDP(PORT)
        cdp.call("Page.enable")
        webpage.JS_RUNNER = cdp.js

        class TrustedInput:
            """Chrome's own input pipeline inside the headless page: trusted like real keys, no OS input."""
            KEYS = {"return": ("Enter", 13, "\r"), "enter": ("Enter", 13, "\r"), "escape": ("Escape", 27, ""),
                    "tab": ("Tab", 9, "\t"), "/": ("/", 191, "/")}

            def type(self, text):
                cdp.call("Input.insertText", text=text)

            def key(self, name):
                k, code, ch = self.KEYS.get(name.lower(), (name, 0, name if len(name) == 1 else ""))
                cdp.call("Input.dispatchKeyEvent", type="rawKeyDown", key=k, windowsVirtualKeyCode=code)
                if ch:
                    cdp.call("Input.dispatchKeyEvent", type="char", text=ch, key=k)
                cdp.call("Input.dispatchKeyEvent", type="keyUp", key=k, windowsVirtualKeyCode=code)
        webpage.BENCH_INPUT = TrustedInput()
        model = os.environ.get("NOVA_MODEL", "claude-opus-5-5")
        args = types.SimpleNamespace(model=model, effort=os.environ.get("NOVA_EFFORT", "low"),
                                     fast=model.startswith("claude-opus"), key=None)
        brain = nova_brain.Brain(args, KeyRing(None), nova_overlay_state.NullOverlay())
        brain.archive = lambda *a, **k: None
        risk = os.environ.get("BENCH_RISK_CHECK")       # e.g. offline: this bench process only, never saved
        if risk:
            base_safety = brain.safety_settings
            brain.safety_settings = lambda: {**base_safety(), "risk_check": risk}
            print(f"(safety.risk_check {risk} in this bench run only)", flush=True)
        brain.fast = fasthands.FastHands(safety=brain._safety if safety_loaded.ok else None, web_only=True)
        real = brain.run_tool

        def run_tool(name, inp):
            # Navigation goes to the headless tab, never the user's browser.
            if name == "open_url" or (name == "browser" and inp.get("action") == "open"):
                u = str(inp.get("url") or "")
                cdp.goto(u if u.startswith("http") else "https://" + u, settle=0.8)
                return f"Opened {u}.\n" + brain.fast.see()
            if name == "browser":
                a = inp.get("action")
                if a in ("back", "forward"):
                    cdp.js(f"history.{a}()")
                    time.sleep(1.0)
                elif a == "reload":
                    cdp.js("location.reload()")
                    time.sleep(1.0)
                return "Done.\n" + brain.fast.see()
            if name in ("open_app", "look"):
                return "Not available in this bench; use see and act on the page."
            return real(name, inp)
        brain.run_tool = run_tool
        brain.warm()
        res = []
        for name, url, task, check, extra, mr in tasks:
            if want and not any(w in name for w in want):
                continue
            try:
                res.append(run_task(brain, cdp, name, url, task, check, mr, extra))
            except Exception as e:
                print(f"FAIL {name:13} crashed: {e}", flush=True)
                res.append({"name": name, "ok": False, "total": 0, "rounds": 0, "note": f"crash {e}"})
        n = sum(1 for r in res if r["ok"])
        print(f"\n{n}/{len(res)} passed, median {sorted(r['total'] for r in res)[len(res) // 2]:.1f}s")
        if out_json:
            with open(out_json, "w") as f:
                json.dump({"model": model, "results": res}, f, indent=1)
    finally:
        proc.terminate()
        shutil.rmtree(prof, ignore_errors=True)


if __name__ == "__main__":
    main()
