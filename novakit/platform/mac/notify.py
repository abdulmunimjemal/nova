"""A macOS notification, shown by Nova.app itself so that it carries Nova's name and icon (launcher/NovaLauncher.swift)."""
from __future__ import annotations

import json
import os
import plistlib
import subprocess
import threading
from pathlib import Path

APP = Path(os.environ.get("NOVA_APP") or (Path.home() / "Applications/Nova.app"))
NOT_ALLOWED = 3


def _can_notify(app: Path) -> bool:
    """Only an app with the marker: an older one would ignore --notify and start a second Nova."""
    try:
        with open(app / "Contents/Info.plist", "rb") as f:
            return bool(plistlib.load(f).get("NovaNotify"))
    except (OSError, plistlib.InvalidFileException):
        return False


def send(title: str, body: str, app: Path = APP, run=subprocess.run) -> bool:
    """Show it and wait until macOS took it. False: it was not shown."""
    try:
        if _can_notify(app):
            r = run([str(app / "Contents/MacOS/Nova"), "--notify"], input=json.dumps({"title": title, "body": body}),
                    text=True, capture_output=True, timeout=95)
            if r.returncode in (0, NOT_ALLOWED):      # the user's no counts for every way of showing it
                return r.returncode == 0
        # No Nova.app (started from a terminal): macOS shows this one under Script Editor's name.
        script = "on run argv\n display notification (item 2 of argv) with title (item 1 of argv)\nend run"
        return run(["osascript", "-e", script, title, body], timeout=5, capture_output=True).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def notify(title: str, body: str) -> None:
    """Show it without making the caller wait. Text goes in as data, never into a script."""
    threading.Thread(target=send, args=(title, body), name="nova-notify", daemon=True).start()
