"""Nova day-to-day bench: real everyday jobs in a hidden headless Chrome (never touches the user's screen,
mouse or keyboard). Local pages stand in for apps that must not be touched for real (chat, notes, games).

  NOVA_MODEL=claude-haiku-5-5 BENCH_PORT=9334 ../.venv/bin/python -I day_bench.py [names...]
"""
import functools
import http.server
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import web_bench  # noqa: E402

P = "http://PAGES/"          # replaced by the bench's own local server (a free port) at start


def serve():
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=os.path.join(HERE, "pages"))
    h.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)      # a free port: never another app's server
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}/"


def says(*patterns):
    return lambda cdp, a: all(re.search(p, a or "", re.I) for p in patterns)


_hn_top = {}


def hn_top(cdp, a):
    t = _hn_top.get("t") or ""
    words = [w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 3][:5]
    return bool(words) and sum(w in (a or "").lower() for w in words) >= max(1, len(words) - 1)


TASKS = [
    # (name, start url, what the user says, check, extra info to report, max rounds)
    ("open-site", "about:blank", "Open YouTube.", "location.host.includes('youtube.com')", None, 6),
    ("lookup", "https://en.wikipedia.org/wiki/Main_Page",
     "Look up on Wikipedia when Addis Ababa was founded and tell me the year.", says(r"1886|eighteen eighty[- ]six"), None, 10),
    ("read-page", "https://news.ycombinator.com/",
     "What's the title of the top story on this page? Just tell me.", hn_top, None, 6),
    ("send-msg", P + "chat.html",
     "Send Sara a message saying I'll be 10 minutes late. You have my yes to send it.",
     "(window.sent||[]).some(m => m.to==='Sara' && /10 min/i.test(m.text))", None, 8),
    ("read-msg", P + "chat.html", "What did Omar say about the meeting?", says(r"4:30|four thirty|half past four", r"room b"), None, 8),
    ("reply-msg", P + "chat.html",
     "Reply to Omar: ok, I'll bring the mockups. You have my yes to send it.",
     "(window.sent||[]).some(m => m.to==='Omar' && /mockups/i.test(m.text))", None, 8),
    ("save-note", P + "notes.html", "Save a note titled Groceries with milk, eggs and bread.",
     "JSON.parse(localStorage.notes||'[]').some(n => /groceries/i.test(n.title) && /eggs/i.test(n.body))", None, 8),
    ("draw", P + "draw.html", "Draw a big X across the whole canvas.",
     "ink(.25,.25) && ink(.75,.75) && ink(.75,.25) && ink(.25,.75)", None, 8),
    ("drag-drop", P + "board.html", "Move the Buy milk card to the Done column.", "where('Buy milk')==='done'", None, 8),
    ("game-speed", P + "targets.html",
     "Play this game: hit the red target 5 times. It moves every 3 seconds, so be quick.",
     "(window.game||{}).score >= 5", "'hits ' + game.score + ', missed ' + game.misses", 16),
    ("type-race", P + "typing.html", "Win the type race on this page.", "(window.race||{}).ok === true",
     "race.secs ? 'race ' + race.secs + 's' : 'no finish'", 8),
    ("search", "https://duckduckgo.com/", "Search for weather in Lisbon.",
     "location.href.toLowerCase().includes('weather') && location.href.toLowerCase().includes('lisbon')", None, 8),
    ("form", "https://httpbin.org/forms/post",
     "Fill this pizza order form: customer name Sam, telephone 0501234567, email test@example.com, size large, "
     "topping bacon, then submit the order. This is a test form, you have my yes to submit it.",
     "document.body.innerText.includes('\"custname\": \"Sam\"') && document.body.innerText.includes('large')",
     None, 10),
]


if __name__ == "__main__":
    base = serve()
    TASKS = [(n, u.replace(P, base), t, c, e, m) for n, u, t, c, e, m in TASKS]
    orig = web_bench.run_task

    def run_task(brain, cdp, name, url, task, check, mr=12, extra=None, **kw):
        if name == "read-page":
            cdp.goto(url)
            _hn_top["t"] = cdp.js("document.querySelector('.titleline a').textContent")
        return orig(brain, cdp, name, url, task, check, mr, extra, **kw)
    web_bench.run_task = run_task
    out = os.environ.get("BENCH_OUT") or os.path.join(HERE, "results",
                                                      f"day-{os.environ.get('NOVA_MODEL', 'claude-opus-5-5')}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    web_bench.main(TASKS, out)
