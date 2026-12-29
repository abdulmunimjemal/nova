"""Files the steps saved: what arrived in the downloads folder while an act call ran, so the model knows a download
finished (or is still coming) without looking for it. Nothing here knows a site or a file kind."""
from __future__ import annotations

import os
import time
from pathlib import Path

PARTIAL = (".crdownload", ".download", ".part", ".partial", ".tmp")    # browsers' files still being written
WAIT_S = 4.0            # a download that started is waited for this long before the result says it is still coming


def snapshot(folder: Path | None) -> dict:
    """{name: size} of the folder now; {} when there is no folder."""
    if not folder:
        return {}
    try:
        return {e.name: e.stat().st_size for e in os.scandir(folder) if e.is_file() and not e.name.startswith(".")}
    except OSError:
        return {}


def _size(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3))} KB"


def arrived(folder: Path | None, before: dict, wait_s: float = WAIT_S, sleep=time.sleep, clock=time.monotonic) -> str:
    """One line on what came into the folder since `before`: the finished files, and any the steps started that are
    still being written after waiting up to wait_s for them. A download that was already running before the steps is
    not theirs: it is neither waited for nor reported until it finishes. "" when nothing came."""
    if not folder:
        return ""
    end = clock() + wait_s
    while True:
        now = snapshot(folder)
        new = {k: v for k, v in now.items() if before.get(k) != v}
        partial = [k for k in new if k.lower().endswith(PARTIAL) and k not in before]
        if not partial or clock() >= end:
            break
        sleep(0.2)
    new = {k: v for k, v in new.items() if not k.lower().endswith(PARTIAL) or k in partial}
    done = [f"{k} ({_size(v)})" for k, v in new.items() if k not in partial]
    out = []
    if done:
        out.append(f"saved in {folder.name}: " + ", ".join(done))
    if partial:
        out.append("still downloading: " + ", ".join(Path(k).stem for k in partial))
    return "; ".join(out)
