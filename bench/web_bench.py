"""Nova web bench: real tasks on real sites in a headless Chrome. Never touches the user's screen,
mouse, keyboard or Chrome windows. Measures success, time to done and model rounds.

  .venv/bin/python -I bench/web_bench.py            # all tasks
  .venv/bin/python -I bench/web_bench.py hn form    # tasks whose name contains these words
"""
import html
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "bench"))
import isolated  # noqa: E402  (first: the bench's own Nova folders, before any other Nova import)
import websocket  # noqa: E402


from novakit.hands import fasthands  # noqa: E402
from novakit.hands import act_result  # noqa: E402
from novakit.core.types import Origin, Turn  # noqa: E402
from novakit.hands import stepclock  # noqa: E402
from novakit.hands import webpage  # noqa: E402


isolated.no_mac_actions()          # no real keystroke or click can leave this process, whatever the code path
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.safety import loaded as safety_loaded  # noqa: E402
from novakit.safety import rules as safety_rules  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402
from novakit.brain import prompts as nova_prompts  # noqa: E402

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

DOWNLOADS = ""      # where the headless browser saves files (main sets it)


def _downloaded(ext):
    """A finished file of this kind in the bench's download folder."""
    return lambda cdp, answer: any(f.lower().endswith(ext) for f in os.listdir(DOWNLOADS or "."))


def _says_score(cdp, answer):
    """The answer gives the points of the top Hacker News story."""
    score = cdp.js("(document.querySelector('.score') || {}).innerText || ''").split(" ")[0]
    from public_tasks import _spoken_to_digits          # "two hundred fifty-two" counts as 252
    return bool(score) and score in (answer + " " + _spoken_to_digits(answer)).replace(",", "")


# What people ask for every day, as they say it: no site named when they would not name one.
EVERYDAY = [
    ("listen", "https://www.youtube.com/",
     "Find something good to listen to while I work, some lo-fi music, and play it.",
     "location.pathname === '/watch'"),
    ("book-epub", "https://www.gutenberg.org/",
     "Find Pride and Prejudice and download it as an EPUB for me.",
     _downloaded(".epub")),
    ("news", "https://www.bbc.com/news",
     "Open the top story.",
     "/\\/news\\/articles\\/|\\/news\\/[a-z-]+-\\d+/.test(location.pathname)"),
    ("route", "https://www.openstreetmap.org/",
     "How do I get from the Burj Khalifa to Dubai Marina by car? Show me the route.",
     "location.href.includes('route=') || location.pathname.includes('directions')"),
    ("hn-points", "https://news.ycombinator.com/",
     "How many points does the top story have?",
     _says_score),
]




# The whole job is in the headless tab. Every other tool (the user's real mail and calendar accounts, shell, Spotlight,
# agents, timers, Mac switches, memory, the real screen) is neither offered to the model nor run: this bench process
# only, the product is unchanged.
PAGE_TOOLS = {"see", "act", "open_url", "browser", "think_hard", "go_ahead"}
REFUSED_TOOLS: list[str] = []
_all_tools, _real_run_tool = nova_brain.Brain.tools, nova_brain.Brain.run_tool


def _page_tools(self):
    return [t for t in _all_tools(self) if t.get("name") in PAGE_TOOLS]


def _page_run_tool(self, name, inp):
    if name not in PAGE_TOOLS:
        REFUSED_TOOLS.append(name)
        return f"{name} is not available here. Everything is in the open browser tab: use see and act on the page."
    return _real_run_tool(self, name, inp)


nova_brain.Brain.tools = _page_tools
nova_brain.Brain.run_tool = _page_run_tool
# Typing goes into the headless page over the DevTools protocol, never the real keyboard, so the Mac's system-wide
# Secure Event Input (on while any app holds a password field) does not apply; password fields in the page still do.
safety_rules.secure_input_on = lambda: False

# ---- harder everyday requests: several pages, comparing, looking things up on the way. Each check reads the truth
# from the source itself when it is run.
def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "curl/8.4.0"}), timeout=20).read().decode()


def _cheapest_titles():
    base = "https://books.toscrape.com/catalogue/category/books/mystery_3/"
    books, page = [], "index.html"
    while page:
        h = _get(base + page)
        books += [(float(p), html.unescape(t)) for t, p in re.findall(
            r'<h3><a href="[^"]+" title="([^"]+)">.*?<p class="price_color">\D*([\d.]+)</p>', h, re.S)]
        nxt = re.search(r'<li class="next"><a href="([^"]+)"', h)
        page = nxt.group(1) if nxt else ""
    low = min(b[0] for b in books)
    return {t for pr, t in books if pr == low}


def _cheapest_mystery(cdp, answer):
    return cdp.js("(document.querySelector('.product_main h1') || {}).innerText || ''").strip() in _cheapest_titles()


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 4}


def _searched_for(cdp, host, titles):
    """The page is a search on `host` whose query holds most of the longer words of one of `titles`."""
    href = urllib.parse.unquote_plus(cdp.js("location.href"))
    if host not in urllib.parse.urlparse(href).netloc:
        return False
    page = _words(href + " " + cdp.js("document.title"))
    return any(len(_words(t) & page) >= 0.6 * max(1, len(_words(t))) for t in titles)


def _most_points(cdp, answer):
    m = re.search(r"item\?id=(\d+)", cdp.js("location.href"))
    if not m:
        return False
    ids = json.loads(_get("https://hacker-news.firebaseio.com/v0/topstories.json"))[:10]
    score = {i: json.loads(_get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json")).get("score", 0) for i in ids}
    return int(m.group(1)) in score and score[int(m.group(1))] >= 0.95 * max(score.values())


def _einstein_on_life(cdp, answer):
    said, page = [], "/tag/life/"
    while page:
        h = _get("https://quotes.toscrape.com" + page)
        said += [html.unescape(q) for q, who in re.findall(
            r'<span class="text" itemprop="text">(.*?)</span>.*?<small class="author" itemprop="author">(.*?)</small>', h, re.S)
            if "Einstein" in who]
        nxt = re.search(r'<li class="next">\s*<a href="([^"]+)"', h)
        page = nxt.group(1) if nxt else ""
    norm = lambda t: re.sub(r"\W+", " ", t).lower().strip()
    return any(norm(q)[:30] in norm(answer) for q in said)


def _top_hn_titles():
    ids = json.loads(_get("https://hacker-news.firebaseio.com/v0/topstories.json"))[:30]
    items = [json.loads(_get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json")) for i in ids]
    best = max(i.get("score", 0) for i in items)
    return [i.get("title", "") for i in items if i.get("score", 0) >= 0.95 * best]


def _hn_to_search(cdp, answer):
    return _searched_for(cdp, "duckduckgo.com", _top_hn_titles())


def _cheap_book_elsewhere(cdp, answer):
    return _searched_for(cdp, "openlibrary.org", [t.split("(")[0] for t in _cheapest_titles()])


def _abuja_on_map(cdp, answer):
    href = urllib.parse.unquote_plus(cdp.js("location.href"))
    if "openstreetmap.org" not in href:
        return False
    m = re.search(r"map=\d+/(-?[\d.]+)/(-?[\d.]+)", href)
    return "abuja" in href.lower() or bool(m) and 8.7 < float(m.group(1)) < 9.4 and 7.1 < float(m.group(2)) < 7.8


def _latest_python_whatsnew(cdp, answer):
    cycle = json.loads(_get("https://endoflife.date/api/python.json"))[0]["cycle"]
    return "docs.python.org" in cdp.js("location.host") and cdp.js("location.pathname").endswith(f"whatsnew/{cycle}.html")


def _top_gutenberg_author(cdp, answer):
    h = _get("https://www.gutenberg.org/browse/scores/top")
    top = re.search(r'<li><a href="/ebooks/\d+">(.*?)</a>', h[h.index("Top 100 EBooks yesterday"):]).group(1)
    author = re.sub(r"\s*\(\d+\)$", "", html.unescape(top).rsplit(" by ", 1)[-1])
    path = urllib.parse.unquote(cdp.js("location.pathname")).replace("_", " ")
    return "wikipedia.org" in cdp.js("location.host") and author.split()[-1] in path and "Special:" not in path


ACROSS = [
    ("hn-to-search", "https://news.ycombinator.com/",
     "Take the story with the most points on the Hacker News front page and search the web for it on DuckDuckGo.",
     _hn_to_search),
    ("book-elsewhere", "https://books.toscrape.com/",
     "Find the cheapest mystery book in this shop, then look it up on Open Library.", _cheap_book_elsewhere),
    ("capital-map", "https://en.wikipedia.org/wiki/Main_Page",
     "Find the capital of the most populous country in Africa and show it to me on OpenStreetMap.", _abuja_on_map),
    ("python-new", "https://www.python.org/",
     "Check on python.org which Python version is the newest stable one, then open the What's New page for that "
     "version in the docs.", _latest_python_whatsnew),
    ("gutenberg-author", "https://www.gutenberg.org/",
     "Which book was downloaded most on Project Gutenberg yesterday? Open its author's Wikipedia page.",
     _top_gutenberg_author),
    ("repo-to-pypi", "https://github.com/",
     "Find the most popular parakeet mlx repository on GitHub and open its package on PyPI.",
     "location.host === 'pypi.org' && location.pathname.replace(/\\/$/, '').toLowerCase() === '/project/parakeet-mlx'"),
]


COMPLEX = [
    ("shop-cheapest", "https://books.toscrape.com/",
     "I want a cheap mystery novel. Find the cheapest one in the mystery section and open its page.", _cheapest_mystery),
    ("hn-best", "https://news.ycombinator.com/",
     "Of the top ten stories right now, open the comments of the one with the most points.", _most_points),
    ("wiki-hop", "https://en.wikipedia.org/wiki/Main_Page",
     "Open the Wikipedia page of the college the inventor of the World Wide Web studied at.",
     "/Queen(%27|')s_College,_Oxford/.test(location.pathname)"),
    ("gh-releases", "https://github.com/",
     "Find the most popular parakeet mlx repository and show me its releases.",
     "location.pathname.toLowerCase().startsWith('/senstella/parakeet-mlx/releases')"),
    ("africa-pop", "https://en.wikipedia.org/wiki/Main_Page",
     "Which African country has the most people? Open its Wikipedia article.", "location.pathname === '/wiki/Nigeria'"),
    ("py-sort", "https://docs.python.org/3/",
     "How do I sort a list of dictionaries by one of their keys in Python? Find the page in the official docs that explains it.",
     "location.pathname.includes('howto/sorting')"),
    ("quote", "https://quotes.toscrape.com/",
     "Find a quote by Albert Einstein about life and read it to me.", _einstein_on_life),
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


class PageCapturer:
    """Pictures of the bench's headless page for Nova's done check, in place of the screen capturer: a bench run never
    takes a picture of the real screen. A frame every half second while a task runs; a frame differs when its bytes do."""

    def __init__(self, cdp, every=0.5):
        from novakit.hands import capture
        self.cdp, self.every, self.capture = cdp, every, capture
        self.ring, self.running, self.refused, self.last_error = capture.FrameRing(), False, None, None
        self._last, self._stop = None, threading.Event()

    def grab(self):
        import base64
        try:
            jpeg = base64.b64decode(self.cdp.call("Page.captureScreenshot", format="jpeg", quality=70)["data"])
        except Exception as e:
            self.last_error = str(e)[:120]
            return None
        changed = jpeg != self._last
        self._last = jpeg
        return self.ring.push(self.capture.Frame(time.monotonic(), 1440, 900, jpeg, changed=changed))

    def start(self):
        if self.running:
            return
        self.running = True
        self._stop.clear()

        def loop():
            while not self._stop.is_set():
                self.grab()
                self._stop.wait(self.every)
        threading.Thread(target=loop, daemon=True, name="bench-page-capture").start()

    def stop(self):
        self._stop.set()
        self.running = False

    def fresh(self, after, timeout=5.0):
        self.start()
        return self.ring.wait_newer(after, timeout)


def start_chrome():
    prof = tempfile.mkdtemp(prefix="nova-bench-")
    p = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={prof}",
                          "--window-size=1440,900", "--mute-audio", "--no-first-run", "--no-default-browser-check", "--use-mock-keychain", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=1)
            return p, prof
        except Exception:
            time.sleep(0.2)
    raise SystemExit("headless Chrome did not start")


def run_task(brain, cdp, name, url, task, check, max_rounds=30, extra=None, says_yes=False):   # live has no cap: its stuck guard ends it
    """check: JavaScript that is true when the task is done, or a callable(cdp, answer_text) for questions."""
    cdp.goto(url)
    brain.history = []
    brain.turn, brain.user_turns, brain.said = Turn(Origin.VOICE), 0, []
    brain.note_user_turn(task)          # the request as Nova keeps a spoken one
    if getattr(brain, "approvals", None) is not None:
        brain.approvals.drop()
    gives_yes = says_yes or bool(re.search(r"\byou have my yes\b", task, re.I))
    t0 = time.perf_counter()
    brain.model_override = brain.refused_model = None
    brain.begin_run([{"type": "text", "text": nova_prompts.said_block(task)}])   # as a live turn: limits, checks
    view = brain.last_view = brain.fast.see(max_items=70)     # kept for the checks, as a live turn keeps it
    brain.history.append({"role": "user", "content": [
        {"type": "text", "text": "[context] Bench run in a browser tab.\nThe front app right now (ids work with act):\n" + view},
        {"type": "text", "text": nova_prompts.said_block(task)}]})
    rounds, tools, first_action = 0, [], None
    firsts = []                                   # per round: request sent -> the model's first token or tool call
    ok = False
    for rounds in range(1, max_rounds + 1):
        if brain.round_start():                     # a run limit ended it
            break
        out, res, cancel = queue.Queue(), {}, threading.Event()
        th = threading.Thread(target=brain._stream, args=(out, res, cancel))
        th.start()
        while out.get() is not None:
            if "request_at" in res and len(firsts) < rounds:
                firsts.append(time.perf_counter() - res["request_at"])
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
            if rounds < max_rounds and brain.quits_unacted(answer):   # as live: gave up before doing anything
                if os.environ.get("BENCH_VERBOSE"):
                    print("   (it gave up before trying; going on)")
                brain.history.append({"role": "user", "content": brain.round_notes()})
                continue
            if rounds < max_rounds and brain.push_on(answer):     # as live: a reply that gives up is not said
                if os.environ.get("BENCH_VERBOSE"):
                    print("   (not said, it gave up too early; going on)")
                brain.history.append({"role": "user", "content": brain.round_notes()})
                answer = ""
                continue
            if rounds < max_rounds and brain.done_check(answer) == "continue":
                brain.history.append({"role": "user", "content": brain.round_notes()})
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
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": act_result.as_text(o)})
        brain.round_end()
        results.extend(brain.round_notes())
        brain.history.append({"role": "user", "content": results})
        stepclock.mark(brain, "ready")              # as the live turn: the step's results go with the next request
        if not callable(check):
            try:
                if cdp.js(f"!!({check})") == "true":
                    ok = True
            except Exception:
                pass
    total = time.perf_counter() - t0
    model_used = brain.model_override or ""
    brain.end_run()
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
    step = total / max(rounds, 1)
    print(f"{'PASS' if ok else 'FAIL'} {name:13} total {total:5.1f}s  per step {step:4.2f}s  first action {fa:>6}  rounds {rounds:2}  "
          f"tools {','.join(tools)}" + (f"  [{note}]" if note else "") +
          (f"\n      answer: {ans[:160]!r}" if callable(check) else ""), flush=True)
    return {"name": name, "ok": ok, "total": round(total, 1), "rounds": rounds, "first_action": first_action,
            "per_step": round(step, 2), "first_out": [round(x, 2) for x in firsts],
            "note": note, "answer": ans[:300] if callable(check) else "", "smart_model": model_used}


def save_results(out_json, model, res):
    """The results so far, written after every task: a run that is cut short still leaves what it finished."""
    if out_json:
        with open(out_json, "w") as f:
            json.dump({"model": model, "results": res}, f, indent=1)


def main(tasks=None, out_json=None):
    want = sys.argv[1:]
    out_json = out_json or os.environ.get("NOVA_BENCH_JSON")     # the nightly check reads this, not the printed lines
    global DOWNLOADS
    tasks = tasks or [(n, u, t, c, None, 12) for n, u, t, c in TASKS + EVERYDAY + COMPLEX + ACROSS]
    proc, prof = start_chrome()
    try:
        cdp = CDP(PORT)
        cdp.call("Page.enable")
        DOWNLOADS = os.path.join(prof, "downloads")
        os.makedirs(DOWNLOADS, exist_ok=True)
        cdp.call("Page.setDownloadBehavior", behavior="allow", downloadPath=DOWNLOADS)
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
        # Its own Nova: empty memory, history and skills, default settings, nothing of the owner's (bench/isolated.py).
        isolated.point_at(isolated.BOOT / "data")
        isolated.bench_settings()
        brain = nova_brain.Brain(args, isolated.bench_keys(), nova_overlay_state.NullOverlay())
        brain.archive = lambda *a, **k: None
        think = os.environ.get("BENCH_THINK")           # 1 / 0: provider.think in this bench process only, never saved
        if think in ("0", "1"):
            brain.provider_think = lambda: think == "1"
            print(f"(provider.think {think == '1'} in this bench run only)", flush=True)
        strict = os.environ.get("BENCH_STRICT")         # 1 / 0: provider.strict_tools in this bench process only
        if strict in ("0", "1"):
            brain.settings.update({"provider.strict_tools": strict == "1"})
            print(f"(provider.strict_tools {strict == '1'} in this bench run only)", flush=True)
        risk = os.environ.get("BENCH_RISK_CHECK")       # e.g. offline: this bench process only, never saved
        if risk:
            base_safety = brain.safety_settings
            brain.safety_settings = lambda: {**base_safety(), "risk_check": risk}
            print(f"(safety.risk_check {risk} in this bench run only)", flush=True)
        brain.fast = fasthands.FastHands(safety=brain._safety if safety_loaded.ok else None, web_only=True)
        brain.fast.downloads = Path(DOWNLOADS)
        brain.capturer = PageCapturer(cdp)          # the done check sees the test page, never the real screen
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
        for name, url, task, check, extra, _mr, *more in tasks:     # as live, no round limit of its own: the stuck guard ends it
            if want and not any(w in name for w in want):
                continue
            try:
                res.append(run_task(brain, cdp, name, url, task, check, extra=extra, says_yes=bool(more and more[0])))
            except Exception as e:
                print(f"FAIL {name:13} crashed: {e}", flush=True)
                res.append({"name": name, "ok": False, "total": 0, "rounds": 0, "note": f"crash {e}"})
            save_results(out_json, model, res)
        n = sum(1 for r in res if r["ok"])
        print(f"\n{n}/{len(res)} passed, median {sorted(r['total'] for r in res)[len(res) // 2]:.1f}s")
        save_results(out_json, model, res)
    finally:
        proc.terminate()
        shutil.rmtree(prof, ignore_errors=True)


if __name__ == "__main__":
    main()
