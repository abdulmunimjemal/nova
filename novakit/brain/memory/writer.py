"""One writer for memory: every write, from any thread or process, is applied alone and in the order it was asked.

Inside one process the writes wait their turn in order (a ticket lock); across processes (Nova and the window's server)
they also take a lock file in the memory folder, so a forget and a learning step's write never interleave. A write that
starts another write (a forget that rewrites an item) runs at once, it already holds the turn.

Every write also says where it came from: the Provenance set with Memory.by() is kept with the item and its log line.
Whether a turn may write at all is ToolPolicy's call (novakit/agent/policy.py), made before a tool runs; memory does
not check it again.
"""
from __future__ import annotations

import fcntl
import functools
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from novakit.core.types import Turn


@dataclass(frozen=True)
class Provenance:
    """Where a write came from. origin: who asked (a turn's Origin value such as voice or typed, or window, reflect,
    consolidate); session_id and message_ids: the conversation and the lines it came from; source: the short label
    kept with the item."""
    origin: str
    session_id: int | None = None
    message_ids: tuple[int, ...] = field(default_factory=tuple)
    source: str = "said"

    @classmethod
    def of(cls, turn: Turn | None, session_id: int | None = None) -> "Provenance":
        """A write made by a tool in this turn: its origin is the turn's."""
        return cls(turn.origin.value if turn is not None else "self", session_id=session_id, source="said")


class MemoryWriter:
    def __init__(self, lock_path: Path):
        self.lock_path = Path(lock_path)
        self._cond = threading.Condition()
        self._next = 0              # the next ticket to hand out
        self._serving = 0           # the ticket whose turn it is
        self._owner: int | None = None
        self._depth = 0
        self.local = threading.local()

    @contextmanager
    def turn(self):
        me = threading.get_ident()
        with self._cond:
            if self._owner == me:                    # a write inside a write
                self._depth += 1
                ticket = None
            else:
                ticket = self._next
                self._next += 1
                while self._serving != ticket:
                    self._cond.wait()
                self._owner, self._depth = me, 1
        fh = None
        try:
            if ticket is not None:
                self.lock_path.parent.mkdir(parents=True, exist_ok=True)
                fh = open(self.lock_path, "a")
                fcntl.flock(fh, fcntl.LOCK_EX)       # the other process's writer waits here
            yield
        finally:
            if fh is not None:
                fcntl.flock(fh, fcntl.LOCK_UN)
                fh.close()
            with self._cond:
                self._depth -= 1
                if self._depth == 0:
                    self._owner = None
                    self._serving += 1
                    self._cond.notify_all()

    def provenance(self) -> Provenance | None:
        return getattr(self.local, "by", None)


def writes(fn):
    """A Memory method that changes what is stored: it runs through the memory's one writer."""
    @functools.wraps(fn)
    def run(self, *a, **k):
        with self.writer.turn():
            return fn(self, *a, **k)
    return run
