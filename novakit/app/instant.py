"""The small things Nova does itself at once: media keys, quitting and hiding apps, system switches, timers. What to do is decided
elsewhere, by the model on this Mac (novakit/brain/decide/direct.py) or the bigger one (the `mac` and `timer` tools)."""
from __future__ import annotations

import re
import subprocess
import threading
import time
from datetime import datetime

# ------------------------------------------------------------------ media keys and system bits
_MEDIA_CODES = {"vol_up": 0, "vol_down": 1, "bright_up": 2, "bright_down": 3, "mute": 7, "play": 16,
                "next": 17, "previous": 18}


def media_key(name: str):
    """A hardware media key (volume, brightness, play/pause, next): shows the system HUD like the real key."""
    import Quartz
    from AppKit import NSEvent
    code = _MEDIA_CODES[name]
    for down in (True, False):
        flags = 0xA00 if down else 0xB00
        data1 = (code << 16) | ((0xA if down else 0xB) << 8)
        ev = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), flags, 0, 0, None, 8, data1, -1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev.CGEvent())


def running_app(name: str, apps=None):
    """The running app the user named: exact name first, then a name that contains it as a word ("excel" ->
    "Microsoft Excel", "code" -> "Visual Studio Code"). None when nothing running matches or it is ambiguous."""
    try:
        if apps is None:
            from AppKit import NSWorkspace
            apps = NSWorkspace.sharedWorkspace().runningApplications()
        apps = [a for a in apps if a.activationPolicy() == 0 and a.localizedName()]
    except Exception:
        return None
    want = " ".join(str(name or "").lower().split())
    if not want:
        return None
    exact = [a for a in apps if str(a.localizedName()).lower() == want]
    if exact:
        return exact[0]
    word = re.compile(r"\b" + re.escape(want) + r"\b")
    near = [a for a in apps if word.search(str(a.localizedName()).lower())]
    return near[0] if len(near) == 1 else None


def quit_app(name: str) -> bool:
    """Quit an app the polite way (what Cmd+Q does: it may still ask to save). Never AppleScript by name,
    which pops a "Where is Excel?" dialog when the name is not the app's full name."""
    app = running_app(name)
    if app is None or not app.terminate():
        return False

    def show_question():
        # Still running a moment later: it is asking something (save changes?). Bring it forward so the
        # question is not hidden behind other windows.
        time.sleep(1.5)
        try:
            if not app.isTerminated():
                app.activateWithOptions_(1 << 1)      # NSApplicationActivateIgnoringOtherApps
        except Exception:
            pass
    threading.Thread(target=show_question, daemon=True).start()
    return True


def hide_app(name: str) -> bool:
    app = running_app(name)
    return bool(app is not None and app.hide())


def osa(script: str, *args, timeout=4) -> bool:
    r = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode == 0


class Timers:
    """Spoken timers. Each ends at a wall-clock time, checked twice a second, so a
    sleeping Mac cannot stretch it; kept in the store (state "timers"), so one set before a restart still rings
    after it. held(end) -> True: it ended while the Mac slept or Nova was off; the catch-up says it, not this."""

    KEY = "timers"

    def __init__(self, on_done, store=None, held=None, clock=time.time, poll_s: float = 0.5, start: bool = True):
        self.on_done, self.store, self.held, self.clock = on_done, store, held, clock
        self.poll_s = poll_s
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.items: list[dict] = []          # {"label", "end" (epoch seconds)}
        if store is not None:
            try:
                saved = store.get_state(self.KEY, []) or []
                self.items = [{"label": str(i["label"]), "end": float(i["end"])} for i in saved
                              if isinstance(i, dict) and "label" in i and "end" in i]
            except Exception:
                self.items = []
        if start:
            threading.Thread(target=self._loop, daemon=True, name="timers").start()

    def _save(self):
        if self.store is not None:
            try:
                self.store.set_state(self.KEY, list(self.items))
            except Exception:
                pass

    def add(self, secs: float, label: str):
        with self._lock:
            self.items.append({"label": label, "end": self.clock() + float(secs)})
            self._save()

    def cancel_all(self) -> int:
        with self._lock:
            n = sum(1 for t in self.items if t["end"] > self.clock())
            self.items.clear()
            self._save()
        return n

    def stop(self):
        """Quitting: stop checking, keep the saved timers (they ring after the next start)."""
        self._stop.set()

    def tick(self) -> list[str]:
        """Ring every timer whose time has come (one that is held is left for the catch-up)."""
        now, rung = self.clock(), []
        with self._lock:
            due = [t for t in self.items if t["end"] <= now]
            if not due:
                return []
            for t in due:
                if self.held is not None and self.held(datetime.fromtimestamp(t["end"])):
                    continue
                self.items.remove(t)
                rung.append(t["label"])
            if rung:
                self._save()
        for label in rung:
            try:
                self.on_done(label)
            except Exception:
                pass
        return rung

    def missed(self, in_gap) -> list[dict]:
        """Timers that ended inside a gap (in_gap(end)): taken off the list and returned, {"label", "end"}."""
        now = self.clock()
        with self._lock:
            out = [t for t in self.items if t["end"] <= now and in_gap(datetime.fromtimestamp(t["end"]))]
            if out:
                self.items = [t for t in self.items if t not in out]
                self._save()
        return out

    def _loop(self):
        while not self._stop.wait(self.poll_s):
            try:
                self.tick()
            except Exception:
                time.sleep(1)
