"""Screenshots for the user: one window or one monitor, as a file where macOS puts its own and on the clipboard."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

try:
    import Quartz
except ImportError:
    Quartz = None


def window_of(app: str, windows=None) -> int | None:
    """The front window of an app, by its name (its start is enough), also when it is behind others."""
    if windows is None:
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []
    mine = [(str(w.get("kCGWindowOwnerName") or "").lower(), w.get("kCGWindowNumber")) for w in windows
            if w.get("kCGWindowLayer", 1) == 0 and min((w.get("kCGWindowBounds") or {}).get(k, 0) for k in ("Width", "Height")) >= 60]
    want = app.lower()
    return next((n for name, n in mine if name == want), None) or next((n for name, n in mine if name.startswith(want)), None)


def folder(run=subprocess.run) -> Path:
    """Where macOS saves screenshots: the user's choice, else the Desktop."""
    got = run(["defaults", "read", "com.apple.screencapture", "location"], capture_output=True, text=True, timeout=5)
    chosen = Path((got.stdout or "").strip()).expanduser() if got.returncode == 0 and (got.stdout or "").strip() else None
    return chosen if chosen and chosen.is_dir() else Path.home() / "Desktop"


def to_clipboard(path: Path) -> bool:
    from AppKit import NSPasteboard, NSPasteboardTypePNG      # heavy, and only here
    from Foundation import NSData
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    return bool(board.setData_forType_(NSData.dataWithContentsOfFile_(str(path)), NSPasteboardTypePNG))


def take(app: str, display: int, run=subprocess.run, find=window_of, copy=to_clipboard) -> str:
    """Take it and say where it is, for the model."""
    what = ["-D", str(display)]
    if app:
        wid = find(app)
        if wid is None:
            return f"{app} has no window on any monitor now. Open it, or leave app out for the whole monitor."
        what = ["-o", "-l", str(wid)]                           # -o: no shadow around the window
    path = folder(run) / f"Screenshot {time.strftime('%Y-%m-%d at %H.%M.%S')}.png"
    run(["screencapture", "-x", *what, str(path)], capture_output=True, timeout=10)
    if not path.exists() or not path.stat().st_size:
        return "macOS did not make the picture. Nova needs the Screen Recording permission for it."
    return (f"Taken: {app + "'s window" if app else f'monitor {display}'}, saved as {path.name} in {path.parent.name}"
            + (", and on the clipboard." if copy(path) else ". Copying it to the clipboard did not work."))
