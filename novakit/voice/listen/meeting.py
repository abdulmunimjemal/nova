"""Spotting a call: another app is recording from the microphone. An app on meetings.apps counts at once, one on
meetings.ignore_apps never. Any other app counts when it has held the microphone for HELD_S, plays sound too, and judge(app)
says it is a call; a no is asked again every AGAIN_S (the window changes when the call begins); when judge cannot tell,
the call begins as "not sure" and the user is asked, whose no is final. Nova's own processes never
count. A call ends END_S after the app let go, so a short gap (switching devices, a muted moment) does not flap.

    w = MeetingWatch(settings, on_start=lambda app, sure: ..., on_end=lambda: ..., judge=lambda app: True | False | None)
    w.start()
"""
from __future__ import annotations

import os
import threading
import time

from novakit.platform import mic_users
from novakit.settings import meetings as meetings_settings

POLL_S = 2.0
END_S = 12.0
HELD_S = 4.0
AGAIN_S = 30.0


class MeetingWatch:
    def __init__(self, settings, on_start, on_end, own_pids=None, judge=lambda app: False, read=None, log=print):
        self.settings, self.on_start, self.on_end, self.judge = settings, on_start, on_end, judge
        self.own_pids = own_pids or (lambda: set())
        self.read = read or mic_users.recording
        self.log = log
        self.app = ""                    # the app of the call in progress, "" when none
        self._held: dict[str, list] = {}         # app -> [since when it has the microphone, last seen, what was decided, when the judge is asked next]
        self._stop = threading.Event()

    @property
    def in_call(self) -> bool:
        return bool(self.app)

    def not_a_call(self, app: str) -> None:
        """The user says so: it does not count until it lets go of the microphone."""
        if app in self._held:
            self._held[app][2:] = [(False,), None]

    def _look(self, cfg: dict, now: float) -> dict[str, bool]:
        """The apps in a call now -> is that sure?"""
        own = {os.getpid()} | set(self.own_pids() or ())
        users: dict[str, bool] = {}
        for u in self.read():
            if u.get("pid") not in own and u.get("app"):
                users[u["app"]] = users.get(u["app"], False) or bool(u.get("plays"))
        for app in [a for a, (_, seen, *_) in self._held.items() if a not in users and now - seen >= END_S]:
            del self._held[app]
        out = {}
        for app, plays in users.items():
            held = self._held.setdefault(app, [now, now, None, now + HELD_S])
            held[1] = now
            name = app.lower()
            if name in cfg["ignore_apps"]:
                continue
            if held[2] is None and name in cfg["apps"] and now > held[0]:          # two looks in a row
                held[2:] = [(True,), None]
            elif held[3] is not None and plays and now >= held[3]:
                answer = self.judge(app)
                held[2:] = [(answer,), now + AGAIN_S if answer is False else None]
            if held[2] and held[2][0] is not False:
                out[app] = bool(held[2][0])
        return out

    def step(self, now: float | None = None) -> None:
        """One look. Calls on_start(app, sure) or on_end() when the state changes."""
        now = time.time() if now is None else now
        cfg = meetings_settings.config(self.settings)
        calls = self._look(cfg, now) if cfg["enabled"] else {}
        if self.app:
            held = self._held.get(self.app)
            if self.app not in calls and (not cfg["enabled"] or held is None or held[2] == (False,)):
                self.log(f"  (call ended: {self.app})")
                self.app = ""
                self._fire(self.on_end)
        elif calls:
            self.app = next((a for a, sure in calls.items() if sure), next(iter(calls)))
            self.log(f"  (call: {self.app} is using the microphone; Nova goes quiet)")
            self._fire(self.on_start, self.app, calls[self.app])

    def _fire(self, fn, *a):
        try:
            fn(*a)
        except Exception as e:
            self.log(f"  (call handler error: {type(e).__name__}: {e})")

    def start(self) -> None:
        def run():
            while not self._stop.wait(POLL_S):
                try:
                    self.step()
                except Exception:
                    pass
        threading.Thread(target=run, name="meeting-watch", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
