"""Walk the Nova overlay through every state with fake audio levels.

Run from the voice-assistant folder:
    .venv/bin/python novakit/ui/overlay/demo.py              # normal (hidden from screen capture)
    .venv/bin/python novakit/ui/overlay/demo.py --capturable # visible to screencapture
    .venv/bin/python novakit/ui/overlay/demo.py --loop       # repeat until Ctrl-C
"""

from __future__ import annotations

import argparse
import math
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from novakit.ui.overlay.client import Overlay  # noqa: E402

STEPS = [
    ("sleeping", 2.5, None, ""),
    ("waking", 1.0, None, ""),
    ("listening", 2.5, "mic", "Listening..."),
    ("thinking", 2.0, None, ""),
    ("speaking", 2.5, "voice", "Sure, opening your notes"),
    ("acting", 2.5, None, "Opening your notes"),
    ("speaking", 1.5, "voice", ""),
    ("error", 2.0, None, "Couldn't find that button"),
    ("listening", 1.5, "mic", ""),
    ("sleeping", 2.5, None, ""),
]


def fake_level(kind: str, t: float) -> float:
    if kind == "mic":
        # bursts of speech with pauses
        env = max(0.0, math.sin(t * 2.3)) ** 0.6
        return min(1.0, env * (0.35 + 0.45 * random.random()))
    if kind == "voice":
        # syllables at ~5 Hz with word gaps
        syl = max(0.0, math.sin(t * 2 * math.pi * 4.8))
        word = 1.0 if math.sin(t * 2 * math.pi * 0.9) > -0.6 else 0.05
        return min(1.0, syl * word * (0.6 + 0.4 * random.random()))
    return 0.0


def run_once(ov: Overlay) -> None:
    for name, secs, kind, cap in STEPS:
        print(f"-> {name}", flush=True)
        ov.state(name)
        if cap:
            ov.caption(cap)
        start = time.monotonic()
        while (elapsed := time.monotonic() - start) < secs:
            if kind:
                ov.level(fake_level(kind, elapsed))
            time.sleep(1 / 60)  # faster than 30/s on purpose: the client rate-limits
        ov.level(0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capturable", action="store_true", help="let screencapture see the overlay")
    ap.add_argument("--loop", action="store_true")
    args = ap.parse_args()
    ov = Overlay(debug_capturable=args.capturable)
    if not ov.alive:
        print("overlay did not start", file=sys.stderr)
    time.sleep(1.5)  # let the web view load
    try:
        while True:
            run_once(ov)
            if not args.loop:
                break
    except KeyboardInterrupt:
        pass
    finally:
        ov.close()


if __name__ == "__main__":
    main()
