"""What the user has been doing: a short, private timeline of the front app, window and web page.

Every few seconds it notes the front app, its window title and, for Chrome, the page title and address.
Only changes are kept, merged per visit, for the last few hours. Never keystrokes, never field
contents, never screenshots, and nothing from password managers or private windows. Kept in memory,
with a small copy on disk so a restart does not forget the last hour.

Nova uses it to resolve "this", "that page", "go back to what I had open", "send this to Priya".
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from novakit.hands import apps
from novakit.hands import webpage

PATH = Path.home() / "Library/Application Support/Nova/activity.json"
SKIP_APPS = {"1Password", "1Password 7", "Bitwarden", "Keychain Access", "Passwords", "LastPass", "Dashlane",
             "loginwindow", "ScreenSaverEngine", "Nova"}
KEEP_S = 4 * 3600


class Activity:
    def __init__(self, reader=None, every_s: float = 5.0, path: Path = PATH, clock=time.time):
        self.reader, self.every_s, self.path, self.clock = reader or read_front, every_s, Path(path), clock
        self.lock = threading.Lock()
        self.visits: list[dict] = []          # {app, title, url, start, end}
        self._stop = threading.Event()
        try:
            data = json.loads(self.path.read_text())
            cut = self.clock() - KEEP_S
            self.visits = [v for v in data if v.get("end", 0) > cut]
        except Exception:
            pass

    def note(self, cur: dict | None):
        """Record one reading of what is in front."""
        now = self.clock()
        if not cur or not cur.get("app") or cur["app"] in SKIP_APPS:
            return
        key = (cur["app"], cur.get("title", ""), cur.get("url", ""))
        with self.lock:
            last = self.visits[-1] if self.visits else None
            if last and (last["app"], last["title"], last["url"]) == key and now - last["end"] < 3 * self.every_s + 60:
                last["end"] = now
            else:
                self.visits.append({"app": key[0], "title": key[1][:120], "url": key[2][:200], "start": now, "end": now})
            cut = now - KEEP_S
            while self.visits and self.visits[0]["end"] < cut:
                self.visits.pop(0)

    def recent(self, minutes: float = 30, max_lines: int = 25) -> str:
        """A short timeline, newest last: '14:05-14:12 Chrome: Tax form (docs.google.com/forms/...)'."""
        cut = self.clock() - minutes * 60
        with self.lock:
            vs = [v for v in self.visits if v["end"] >= cut and (v["end"] - v["start"] >= 3 or v is self.visits[-1])]
        if not vs:
            return "(nothing recorded in that time)"
        lines = []
        for v in vs[-max_lines:]:
            t = time.strftime("%H:%M", time.localtime(v["start"]))
            e = time.strftime("%H:%M", time.localtime(v["end"]))
            where = v["title"] or "(no title)"
            url = f" ({v['url']})" if v["url"] else ""
            lines.append(f"{t}{'' if e == t else '-' + e} {v['app']}: {where}{url}")
        return "\n".join(lines)

    def save(self):
        try:
            with self.lock:
                data = list(self.visits)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            tmp.replace(self.path)
        except Exception:
            pass

    def _loop(self):
        n = 0
        while not self._stop.wait(self.every_s):
            try:
                self.note(self.reader())
            except Exception:
                pass
            n += 1
            if n % 24 == 0:              # about every 2 minutes
                self.save()

    def start(self):
        threading.Thread(target=self._loop, name="activity", daemon=True).start()
        return self

    def stop(self):
        self._stop.set()
        self.save()


def chrome_page() -> tuple:
    """(address, title) of the page in the front Chrome window; () in incognito or with no window."""
    r = webpage.applescript('tell application "Google Chrome" to if (count of windows) > 0 then '
                              'if mode of front window is not "incognito" then '
                              'return (URL of active tab of front window) & "\\n" & (title of active tab of front window)')
    url, _, title = r.partition("\n")
    return (url, title) if r else ()


def read_front() -> dict:
    """The front app and window title; for Chrome also the page address (not in incognito)."""
    f = apps.front_app()
    app, title, url = f.get("name", ""), f.get("window_title", ""), ""
    if app == "Google Chrome":
        try:
            page = chrome_page()
            if not page:
                return {}                   # incognito: not recorded
            url, title = page[0], page[1] or title
        except Exception:
            pass
    return {"app": app, "title": title, "url": url}
