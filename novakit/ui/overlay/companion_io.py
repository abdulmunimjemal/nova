"""What both overlay processes (the mascot and the companion) share: their start flags, the stderr log, the commands
on stdin and the events on stdout."""
from __future__ import annotations

import json
import sys
import threading

name = "nova-companion"   # the log's prefix
debug = False             # --debug: log to stderr
capturable = False        # --debug-capturable: screencapture may see the windows
_emit_lock = threading.Lock()


def log(*args):
    if debug:
        print(f"[{name}]", *args, file=sys.stderr, flush=True)


def emit(ev):
    """One event for Nova, on stdout. Never raises (the parent may be gone)."""
    try:
        with _emit_lock:
            sys.stdout.write(json.dumps(ev, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    except Exception:
        pass


def read_commands(clean, deliver, quit_msg):
    """Reads stdin until it closes: every line that clean() accepts goes to deliver(), then quit_msg."""
    stream = sys.stdin.buffer
    while True:
        try:
            raw = stream.readline()
        except Exception:
            break
        if not raw:
            break
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = clean(json.loads(raw))
        except Exception:
            continue
        if msg:
            deliver(msg)
    log("stdin closed")
    deliver(quit_msg)
