"""Setup's downloads, the models that run on this Mac: size, disk check, progress, resume, checksum.

What can be downloaded (every file pinned to one revision and one SHA-256):
  speech     the speech recognizer Nova runs on this Mac (speech_engines.MODELS): Fluid Speech Pro by
             default (25 European languages, about 810 MB); Parakeet v2 (English) or v3, about 2.5 GB
  voice      Pocket TTS, Nova's voice on this Mac (novakit/voice/speak/pocket.py FILES), 141 MB
  decider    d1-2B, the decision model (novakit/brain/decide/d1.py FILES), 1.4 GB
  voiceid    the voice ID model (CAM++, voiceid.MODEL_URL), 30 MB

Speed: a file is fetched in pieces of PIECE bytes over several connections at once (the setting
downloads.connections, 8 by default, 1 to 16), as aria2 does; one connection to Hugging Face gives about
4 MB/s on this Mac. The Hugging Face address is resolved once per file to the signed CDN address it redirects
to, and every piece asks that address for its byte range over the worker's own keep-alive connection. A
signed address that ran out (401, 403, 410) is resolved again. Files under SMALL_FILE use one connection,
and a server that ignores byte ranges gets one plain stream from the start.

Resume: each file is written to "<name>.part" (made full size up front; each piece lands at its own offset)
and "<name>.part.json" lists the byte ranges already written, half-done pieces included (each piece's bytes
from its start). The list is written every SAVE_EVERY_S seconds while bytes arrive and when the download
stops, always after the data reached the disk, so a stop, a sleep, a crash or a drop loses at most the last
couple of seconds per connection. The next try asks only for what is missing, from the exact byte where each
piece stopped. A .part with no list is the older front-to-back kind: its whole pieces from the start count
as done. A file gets its real name only after its SHA-256 matched, so a stopped or tampered download
never looks installed; a mismatch throws the .part and its list away.

Network drops never end a download: a refused or reset connection, a failed name lookup, a timeout, a busy
server (429, 5xx) are tried again after 1, 2, 4 ... up to 30 seconds, for as long as it takes, and the
state shows "waiting" meanwhile. After the Mac wakes from sleep the dead connections time out and the
download carries on by itself. Other problems (404, a wrong checksum, a full disk) stop with a plain sentence.
"""
from __future__ import annotations

import collections
import hashlib
import os
import threading
import time
from pathlib import Path
from typing import Callable
from novakit.voice.listen import downloads_plan
from novakit.voice.listen import downloads_net






def sha256_file(path: Path, on_bytes: Callable[[int], None] = lambda n: None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(downloads_plan.CHUNK):
            h.update(chunk)
            on_bytes(len(chunk))
    return h.hexdigest()


def fetch_file(f: downloads_plan.File, dest: Path, *, connections: int = downloads_plan.DEFAULT_CONNECTIONS,
               on_bytes: Callable[[int], None] = lambda n: None, cancel: threading.Event | None = None,
               on_verify: Callable[[int], None] = lambda n: None, on_wait: Callable[[bool], None] = lambda w: None,
               resolver: Callable[[str], downloads_net.Source] = downloads_net.resolve, conn_factory: Callable[[], downloads_net.Conn] = downloads_net.Conn) -> Path:
    """Download one file into dest, carrying on from what is there, then check its SHA-256. Returns the
    final path. on_bytes gets the new bytes (negative when a stopped piece is given back); on_wait(True)
    while no connection gets through."""
    dest.mkdir(parents=True, exist_ok=True)
    final, part, side = downloads_plan._paths(f, dest)
    if final.is_file() and final.stat().st_size == f.size:
        return final
    cancel = cancel if cancel is not None else threading.Event()
    if cancel.is_set():
        raise downloads_plan.DownloadError(downloads_plan.PAUSED)
    done = downloads_plan.done_ranges(f, dest)
    if part.is_file() and not done and (side.is_file() or part.stat().st_size > f.size):
        part.unlink()                   # a list for another file, or a part larger than the file: start again
    try:
        downloads_plan._write_list(side, f, done)      # the list first: a .part without one is the older front-to-back kind
        fd = os.open(part, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as e:
        raise downloads_plan._disk_error(f, e) from None
    try:
        try:
            if os.fstat(fd).st_size != f.size:
                os.ftruncate(fd, f.size)
        except OSError as e:
            raise downloads_plan._disk_error(f, e) from None
        if downloads_plan.covered(done) < f.size:
            crew = downloads_net._Crew(on_wait)
            try:
                downloads_net._Download(f, fd, side, done, connections=connections, on_bytes=on_bytes, cancel=cancel,
                          crew=crew, resolver=resolver, conn_factory=conn_factory).run()
            except downloads_plan._Halted:
                raise downloads_plan.DownloadError(downloads_plan.PAUSED) from None
    finally:
        os.close(fd)
    if sha256_file(part, on_verify) != f.sha256:
        part.unlink(missing_ok=True)
        side.unlink(missing_ok=True)
        raise downloads_plan.DownloadError(f"{f.name} did not match its checksum, so it was thrown away. Download it again.")
    part.replace(final)
    side.unlink(missing_ok=True)
    return final


# ------------------------------------------------------------------------------------------ the job
class Job:
    """Downloads a list of items on a background thread. progress() is a snapshot for the window.
    state: idle, running, waiting (no connection gets through; it carries on by itself), paused, error, done."""

    def __init__(self, items: list[downloads_plan.Item], *, connections: int | None = None, clock=time.monotonic,
                 resolver: Callable[[str], downloads_net.Source] = downloads_net.resolve, conn_factory: Callable[[], downloads_net.Conn] = downloads_net.Conn):
        self.items = items
        self.connections = int(connections or downloads_plan.DEFAULT_CONNECTIONS)
        self.resolver, self.conn_factory = resolver, conn_factory
        self.clock = clock
        self.cancel = threading.Event()
        self._lock = threading.Lock()
        self.total = sum(it.size for it in items)
        self.done = sum(it.size if it.installed() else it.have_bytes() for it in items)
        self.verified = 0
        self.state = "idle"
        self.current = ""
        self.message = ""
        self._samples: collections.deque = collections.deque([(clock(), self.done)])
        self.thread: threading.Thread | None = None

    def _add(self, n: int) -> None:
        with self._lock:
            self.done += n
            now = self.clock()
            if now - self._samples[-1][0] >= 0.1:
                self._samples.append((now, self.done))

    def _waiting(self, flag: bool) -> None:
        with self._lock:
            if self.state in ("running", "waiting"):
                self.state, self.message = ("waiting", downloads_plan.WAITING) if flag else ("running", "")

    def run(self) -> None:
        with self._lock:
            self.state, self.message = "running", ""
            self._samples = collections.deque([(self.clock(), self.done)])
        try:
            for it in self.items:
                if it.installed():
                    continue
                self.current = it.name
                for f in it.files:
                    fetch_file(f, it.dest, connections=self.connections, on_bytes=self._add, cancel=self.cancel,
                               on_verify=lambda n: setattr(self, "verified", self.verified + n),
                               on_wait=self._waiting, resolver=self.resolver, conn_factory=self.conn_factory)
            with self._lock:
                self.state, self.current, self.message = "done", "", "Everything is downloaded and checked."
        except Exception as e:
            msg = str(e) if isinstance(e, downloads_plan.DownloadError) else (
                f"The download stopped ({type(e).__name__}). Try again; it will carry on where it stopped.")
            with self._lock:
                self.state = "paused" if self.cancel.is_set() else "error"
                self.message = msg

    def start(self) -> "Job":
        if self.thread and self.thread.is_alive():
            return self
        self.cancel.clear()
        self.thread = threading.Thread(target=self.run, name="nova-downloads", daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.cancel.set()

    def speed(self) -> float:
        """Bytes a second over the last SPEED_WINDOW_S seconds (0 when nothing moved in that time)."""
        now = self.clock()
        with self._lock:
            done, s = self.done, self._samples
            while len(s) > 1 and s[1][0] <= now - downloads_plan.SPEED_WINDOW_S:
                s.popleft()
            t0, d0 = s[0]
        el = now - t0
        return max(0.0, (done - d0) / el) if el >= 0.5 else 0.0

    def progress(self) -> dict:
        with self._lock:
            done, state = self.done, self.state
        speed = self.speed() if state == "running" else 0.0
        left = max(0, self.total - done)
        return {"state": state, "current": self.current, "message": self.message,
                "done": done, "total": self.total, "fraction": (done / self.total) if self.total else 1.0,
                "done_text": downloads_plan.human(done), "total_text": downloads_plan.human(self.total),
                "speed_text": (downloads_plan.human(int(speed)) + "/s") if speed else "",
                "eta_s": int(left / speed) if speed > 0 else None,
                "items": [it.view() for it in self.items]}


class SampleJob(Job):
    """Sample mode: progress moves on its own and nothing is written."""

    def __init__(self, items: list[downloads_plan.Item], seconds: float = 8.0, clock=time.monotonic):
        super().__init__(items, clock=clock)
        self.done = 0
        self._samples = collections.deque([(clock(), 0)])
        self.seconds = seconds

    def run(self) -> None:
        self.state = "running"
        self._samples = collections.deque([(self.clock(), self.done)])
        step = self.total / max(1, int(self.seconds * 10))
        while self.done < self.total and not self.cancel.is_set():
            time.sleep(0.1)
            self._add(int(min(step, self.total - self.done)))
            self.current = next((it.name for it in self.items if True), "")
        self.state = "paused" if self.cancel.is_set() else "done"
        self.message = downloads_plan.PAUSED if self.cancel.is_set() else "Everything is downloaded and checked."

    def progress(self) -> dict:
        """As on a new Mac: items fill in order with the pretend bytes, whatever this Mac has installed."""
        p = super().progress()
        left, views = p["done"], []
        for it in self.items:
            got = max(0, min(it.size, left))
            left -= got
            views.append(dict(it.view(), installed=got >= it.size, have=got, resumable=False))
            if 0 < got < it.size or (got == 0 and not p["current"]):
                p["current"] = p["current"] or it.name
        p["items"] = views
        cur = next((v for v in views if not v["installed"]), None)
        if cur and p["state"] == "running":
            p["current"] = cur["name"]
        return p
