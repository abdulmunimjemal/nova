"""The running apps: which one is in front, find one by name, bring one forward.

Ported from Freefall (MIT; the notice is in ax.py).
"""
from __future__ import annotations

import re
import time

import ApplicationServices as A
import Quartz as Q
from AppKit import NSBundle, NSRunningApplication, NSWorkspace

from novakit.hands import appnames
from novakit.hands import ax

TERMINALS = re.compile(r"\b(terminal|iterm2?|warp|ghostty|kitty|alacritty|wezterm|hyper|tabby)\b", re.I)
BROWSERS = ("google chrome", "chrome", "brave browser", "microsoft edge", "arc", "safari", "chromium", "firefox")


def running(pid: int):
    """The app with this pid (NSRunningApplication), always fresh, or None."""
    return NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)


def app_name(pid: int) -> str:
    try:
        a = running(pid)
        return clean_name(a.localizedName()) if a is not None else "another app"
    except Exception:
        return "another app"


def raise_app(pid: int) -> bool:
    """Bring an app forward through Accessibility (AXFrontmost, then raise its main window). Works where
    activateWithOptions is refused (macOS lets only the active app hand activation to another)."""
    try:
        app = ax.app_element(pid)
        A.AXUIElementSetAttributeValue(app, "AXFrontmost", True)
        w = ax.attr(app, "AXMainWindow") or ax.attr(app, "AXFocusedWindow")
        if w is not None:
            A.AXUIElementPerformAction(w, "AXRaise")
        return True
    except Exception:
        return False


def is_active(pid: int) -> bool:
    """Fresh: is this app the active one."""
    try:
        a = running(pid)
        return bool(a is not None and a.isActive())
    except Exception:
        return True


def has_window(pid: int) -> bool:
    """Fresh: does the app show a normal on-screen window."""
    try:
        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
            b = w.get("kCGWindowBounds") or {}
            if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer", 1) == 0 \
                    and b.get("Width", 0) >= 80 and b.get("Height", 0) >= 60:
                return True
        return False
    except Exception:
        return True


def front_running():
    """The active app as an NSRunningApplication, read fresh. NSWorkspace's frontmostApplication and its app
    list update only on a turning main run loop, which Nova's brain does not have: they kept naming the app
    from minutes ago, so an app opened since was "not in front" and "not running". The window list and
    a per-pid lookup are always fresh: the owner of the frontmost normal window that is active wins."""
    try:
        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        seen = set()
        for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
            pid = w.get("kCGWindowOwnerPID")
            if w.get("kCGWindowLayer", 1) != 0 or not pid or pid in seen:
                continue
            seen.add(pid)
            a = running(pid)
            if a is not None and a.isActive():
                return a
            if len(seen) >= 6:
                break
    except Exception:
        pass
    return NSWorkspace.sharedWorkspace().frontmostApplication()


def _launched_pid(name: str) -> int | None:
    """A just-launched app NSWorkspace's list does not show yet: name -> bundle id -> running instances
    (that lookup is always fresh)."""
    try:
        path = NSWorkspace.sharedWorkspace().fullPathForApplication_(name)
        bid = NSBundle.bundleWithPath_(path).bundleIdentifier() if path else None
        if not bid:
            return None
        live = [a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bid) if not a.isTerminated()]
        return int(live[0].processIdentifier()) if live else None
    except Exception:
        return None


def front_app() -> dict:
    """{name, pid, bundle_id, window_title} of the app in front, or {}."""
    a = front_running()
    if a is None:
        return {}
    pid = int(a.processIdentifier())
    w = ax.attr(ax.app_element(pid), "AXFocusedWindow") or ax.attr(ax.app_element(pid), "AXMainWindow")
    return {
        "name": clean_name(a.localizedName()),
        "pid": pid,
        "bundle_id": str(a.bundleIdentifier() or ""),
        "window_title": ax.as_text(ax.attr(w, "AXTitle")) if w is not None else "",
    }


def is_terminal(pid: int) -> bool:
    try:
        a = running(pid)
        return bool(a is not None and TERMINALS.search(str(a.localizedName() or "")))
    except Exception:
        return False


_INVISIBLE = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"))


def clean_name(name) -> str:
    """App names can carry invisible direction marks (WhatsApp's is "\u200eWhatsApp")."""
    return str(name or "").translate(_INVISIBLE).strip()


def app_pid(name: str) -> int | None:
    """A running app by name or bundle id (invisible marks and case ignored; a regular app wins).
    Falls back to the names the app publishes for every language (Freefall ApplicationNames:
    "System Settings" finds Systemeinstellungen on a German Mac); identity beats a translation,
    and a tie finds nothing."""
    n = clean_name(name).lower().removesuffix(".app")
    if not n:
        return None
    best = None
    listed = list(NSWorkspace.sharedWorkspace().runningApplications())
    for a in listed:
        nm, bid = clean_name(a.localizedName()).lower(), (a.bundleIdentifier() or "").lower()
        if n in (nm, bid):
            if a.activationPolicy() == 0:
                return int(a.processIdentifier())
            best = best or int(a.processIdentifier())
    if best:
        return best
    late = _launched_pid(clean_name(name).removesuffix(".app"))
    if late:
        return late
    hits = {"identity": [], "localized": []}
    for a in listed:
        if a.activationPolicy() != 0 or a.bundleURL() is None:
            continue
        m = appnames.match(n, str(a.bundleURL().path()))
        if m:
            hits[m].append(int(a.processIdentifier()))
    pick = hits["identity"] or hits["localized"]
    return pick[0] if len(set(pick)) == 1 else None


def is_browser(name: str) -> bool:
    return (name or "").lower() in BROWSERS


def bring_forward(el):
    """Make the element's app frontmost and its window the main one (typing goes to the front app)."""
    pid = ax.pid_of(el)
    if not pid:
        return
    win = ax.attr(el, "AXWindow")
    if win is not None:
        ax.perform(win, "AXRaise")
        ax.set_attr(win, "AXMain", True)
    if front_app().get("pid") != pid:
        app = running(pid)
        if app is not None:
            app.activateWithOptions_(2)          # NSApplicationActivateIgnoringOtherApps
            for _ in range(25):
                if front_app().get("pid") == pid:
                    break
                time.sleep(0.02)
