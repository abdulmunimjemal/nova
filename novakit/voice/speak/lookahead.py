"""Speech made ahead of the speaker: a worker makes the audio for the next text while the current one plays, so
the speaker is never waiting for synthesis to begin. Texts are made in order, one at a time (the voice is one
model); each text's pieces land in its own queue. `depth` texts may be made ahead of the one being played."""
from __future__ import annotations

import queue
import threading
import time


class Job:
    """One text being made. pieces() yields (when it was made, the audio) for each piece, as they are made."""

    def __init__(self, text: str):
        self.text = text
        self.out: queue.Queue = queue.Queue()
        self.error: BaseException | None = None
        self.started_at: float | None = None      # when the worker began making it
        self.done_at: float | None = None         # when its last piece was ready

    def pieces(self):
        while True:
            piece = self.out.get()
            if piece is None:
                if self.error is not None:
                    raise self.error
                return
            yield piece


class Lookahead:
    def __init__(self, make, stop, depth: int = 2):
        """make(text) yields audio pieces; stop() is true once speaking must end at once (the user said stop)."""
        self._make, self._stop = make, stop
        self._jobs: queue.Queue = queue.Queue(maxsize=max(1, depth))
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="speech-lookahead", daemon=True)
        self._thread.start()

    def submit(self, text: str) -> Job:
        """Queue a text to be made. Waits while `depth` texts are already waiting (no work for a reply that may be
        cut off)."""
        job = Job(text)
        while not self._closed.is_set() and not self._stop():
            try:
                self._jobs.put(job, timeout=0.05)
                return job
            except queue.Full:
                continue
        job.out.put(None)                         # closed: nothing will be made
        return job

    def close(self):
        self._closed.set()

    def _run(self):
        while True:
            try:
                job = self._jobs.get(timeout=0.05)
            except queue.Empty:
                if self._closed.is_set():
                    return
                continue
            if self._closed.is_set() or self._stop():
                job.out.put(None)
                continue
            job.started_at = time.perf_counter()
            try:
                for piece in self._make(job.text):
                    if self._stop() or self._closed.is_set():
                        break
                    job.out.put((time.perf_counter(), piece))
            except BaseException as e:           # the player decides what a failed text means
                job.error = e
            finally:
                job.done_at = time.perf_counter()
                job.out.put(None)
