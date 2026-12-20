"""Open an app, a folder or a link the way Freefall does, optionally without stealing focus.

Ported from Freefall (FreefallCore/OpenTarget.swift and FreefallClient/Executor.swift open(),
MIT, github.com/walidboulanouar/freefall):

- a name resolves to a well-known folder ("downloads", "desktop"), an existing plain folder
  path, an .app in the usual application folders (case ignored), a running app, or an
  installed app by a translated name (appnames.py). Never a file, a package or a program path.
- links: only http, https and mailto; any other scheme is refused, never looked up as an app.
  A mailto opens a draft in the mail app, it never sends.
- folders always open in Finder, never in the folder's default handler.
- activate=False (Background mode) opens without bringing anything forward
  (NSWorkspaceOpenConfiguration.activates = false); Drive brings it forward.
- 5 s timeout ("open_timeout").

open_target(name, activate) -> {"ok", "kind": app|folder|url|draft, "error", "path", "pid", "name"}
"""
from __future__ import annotations

import os
import re
import threading
import urllib.parse

from novakit.hands import appnames
from novakit.hands import apps

TIMEOUT = 5.0
MAX_CHARS = 200
FOLDERS = {"home": "", "home folder": "", "desktop": "Desktop", "documents": "Documents", "downloads": "Downloads",
           "pictures": "Pictures", "music": "Music", "movies": "Movies", "public": "Public",
           "applications": "/Applications"}


class LinkError(ValueError):
    pass


def link_url(name: str) -> str | None:
    """The link when name is one (http, https or mailto, checked), None when it is not a link.
    Raises LinkError("open_scheme_refused" / "open_invalid_url")."""
    text = str(name or "").strip()
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", text):
        return None
    scheme = text.split(":", 1)[0].lower()
    if scheme not in ("http", "https", "mailto"):
        raise LinkError("open_scheme_refused")
    decoded = urllib.parse.unquote(text)
    if len(text) > MAX_CHARS or "\\" in text or any(ord(c) < 32 or ord(c) == 127 for c in decoded):
        raise LinkError("open_invalid_url")
    p = urllib.parse.urlsplit(text)
    if p.username or p.password:
        raise LinkError("open_invalid_url")
    if scheme == "mailto":
        q = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
        if p.netloc or p.fragment or not re.match(r"^[^@/:,;?&%]+@[\w.\-]+$", p.path) or \
                any(k.lower() not in ("subject", "body") for k, _ in q):
            raise LinkError("open_invalid_url")
    else:
        try:
            port = p.port
        except ValueError:
            raise LinkError("open_invalid_url")
        if not p.hostname or "%" in p.netloc or (port is not None and not 1 <= port <= 65535):
            raise LinkError("open_invalid_url")
    return text


def resolve(name: str, home: str | None = None, is_folder=None, listdir=None) -> tuple[str, str] | None:
    """("folder"|"app", path) for a name, or None. Pure enough for tests (inject is_folder, listdir)."""
    home = home or os.path.expanduser("~")
    is_folder = is_folder or (lambda p: os.path.isdir(p) and not _is_package(p))
    listdir = listdir or (lambda d: os.listdir(d) if os.path.isdir(d) else [])
    n = str(name or "").strip()
    if not n or "\0" in n:
        return None
    if n.startswith("/") or n == "~" or n.startswith("~/"):
        path = os.path.normpath(home + n[1:] if n.startswith("~") else n)
        return ("folder", path) if is_folder(path) else None
    low = n.lower()
    low = re.sub(r"\s+folder$", "", low) if low not in FOLDERS else low
    if low in FOLDERS:
        sub = FOLDERS[low]
        path = sub if sub.startswith("/") else (home if not sub else os.path.join(home, sub))
        if is_folder(path):
            return ("folder", path)
    if "/" in n:
        return None
    want = low if low.endswith(".app") else low + ".app"
    for d in appnames.app_directories(home):
        try:
            hit = next((e for e in listdir(d) if e.lower() == want), None)
        except OSError:
            hit = None
        if hit:
            return ("app", os.path.join(d, hit))
    return None


def _is_package(path: str) -> bool:
    try:
        from AppKit import NSWorkspace
        return bool(NSWorkspace.sharedWorkspace().isFilePackageAtPath_(path))
    except Exception:
        return path.endswith((".app", ".bundle", ".pkg"))


def _running_app_path(name: str) -> str | None:
    try:
        pid = apps.app_pid(name)
        if not pid:
            return None
        from AppKit import NSRunningApplication
        ra = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        url = ra.bundleURL() if ra is not None else None
        return str(url.path()) if url is not None else None
    except Exception:
        return None


def running_pid(path: str) -> int | None:
    try:                                    # by bundle id first: NSWorkspace's list is stale in Nova's brain
        from AppKit import NSBundle, NSRunningApplication
        bid = NSBundle.bundleWithPath_(path).bundleIdentifier()
        if bid:
            live = [a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bid) if not a.isTerminated()]
            if live:
                return int(live[0].processIdentifier())
    except Exception:
        pass
    try:
        from AppKit import NSWorkspace
        want = os.path.realpath(path)
        for a in NSWorkspace.sharedWorkspace().runningApplications():
            u = a.bundleURL()
            if u is not None and os.path.realpath(str(u.path())) == want:
                return int(a.processIdentifier())
    except Exception:
        pass
    return None


def target_for(name: str, apps_only: bool = False) -> dict:
    """What open would do, without doing it: {"kind", "path" or "url"} or {"error"}. apps_only: an
    installed app by name or translated name, never a folder or link ("open music" is the Music app)."""
    if apps_only:
        n = str(name or "").strip()
        if not n or "/" in n or len(n) > MAX_CHARS:
            return {"error": "open_not_found"}
        r = resolve(n, is_folder=lambda p: False)
        p = r[1] if r else (_running_app_path(n) or appnames.installed(n))
        return {"kind": "app", "path": p} if p else {"error": "open_not_found"}
    try:
        url = link_url(name)
    except LinkError as e:
        return {"error": str(e)}
    if url:
        return {"kind": "draft" if url.lower().startswith("mailto:") else "url", "url": url}
    if len(str(name)) > MAX_CHARS:
        return {"error": "open_invalid_name"}
    r = resolve(name)
    if r is None and not str(name).startswith(("/", "~")):
        p = _running_app_path(name) or appnames.installed(name)
        r = ("app", p) if p else None
    if r is None:
        return {"error": "open_not_found"}
    return {"kind": r[0], "path": r[1]}


def perform(t: dict, activate: bool, timeout: float = TIMEOUT) -> str | None:
    """Open a resolved target with NSWorkspace. Returns an error code or None."""
    from AppKit import NSURL, NSWorkspace, NSWorkspaceOpenConfiguration
    ws = NSWorkspace.sharedWorkspace()
    cfg = NSWorkspaceOpenConfiguration.configuration()
    cfg.setActivates_(bool(activate))
    done, box = threading.Event(), {"err": None, "app": None}

    def handler(app, err):
        box["err"], box["app"] = err, app
        done.set()
    kind = t["kind"]
    if kind in ("url", "draft"):
        u = NSURL.URLWithString_(t["url"])
        if u is None:
            return "open_invalid_url"
        ws.openURL_configuration_completionHandler_(u, cfg, handler)
    elif kind == "app":
        ws.openApplicationAtURL_configuration_completionHandler_(NSURL.fileURLWithPath_(t["path"]), cfg, handler)
    elif kind == "folder":
        finder = ws.URLForApplicationWithBundleIdentifier_("com.apple.finder")
        if finder is None:
            return "open_failed"
        ws.openURLs_withApplicationAtURL_configuration_completionHandler_(
            [NSURL.fileURLWithPath_isDirectory_(t["path"], True)], finder, cfg, handler)
    else:
        return "open_failed"
    if not done.wait(timeout):
        return "open_timeout"
    if box["err"] is not None:
        return "open_failed"
    try:
        t["pid"] = int(box["app"].processIdentifier()) if box["app"] is not None else None
    except Exception:
        pass
    return None


def open_target(name: str, activate: bool = True, dry_run: bool = False, apps_only: bool = False) -> dict:
    t = target_for(name, apps_only=apps_only)
    if t.get("error"):
        return {"ok": False, **t}
    if dry_run:
        return {"ok": True, "dry_run": True, **t}
    err = perform(t, activate)
    if err:
        return {"ok": False, "error": err, **t}
    out = {"ok": True, **t}
    if t["kind"] == "app":
        out["pid"] = out.get("pid") or running_pid(t["path"])
        out["name"] = appnames.display_name(t["path"])
    return out
