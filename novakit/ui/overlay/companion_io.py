"""What every part of the companion process shares: its two start flags, the stderr log and the events on stdout."""
from __future__ import annotations

import json
import sys
import threading

debug = False           # --debug: log to stderr
capturable = False      # --debug-capturable: screencapture may see the windows
_emit_lock = threading.Lock()


def log(*args):
    if debug:
        print("[nova-companion]", *args, file=sys.stderr, flush=True)


def emit(ev):
    """One event for Nova, on stdout. Never raises (the parent may be gone)."""
    try:
        with _emit_lock:
            sys.stdout.write(json.dumps(ev, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    except Exception:
        pass
