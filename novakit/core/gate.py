"""Gate: a round's sentences on their way to the voice, held until Nova knows they may be said.

The model's stream puts sentences in (and None at the end of the reply); the voice reads them out with get(). Three
things may hold them, each optional:

  opens()               asked once, at the first read: False ends the round without a word (a quick check said the
                        words were not for Nova, or the task was already done).
  holds(gate)           while True, sentences are collected instead of passed on (the reply is still being written,
                        the user is still talking). gate.held and gate.ended say what has come so far.
  judge(gate, items)    what of the collected sentences is said. An empty answer drops them all and reads the rest
                        of the reply away unsaid. After a release the rest of the reply passes straight through.

keep(item) says which items are collected while holding (others are let go). source: the queue the stream really
writes to, when this gate stands in front of another one (put goes there).

One class for every hold: a quick check before a round speaks, a screen task's later rounds that say only their
closing reply, and an answer written while the user is still talking."""
from __future__ import annotations

import queue


class Gate(queue.Queue):

    def __init__(self, opens=None, holds=None, judge=None, keep=None, source: queue.Queue | None = None):
        super().__init__()
        self.opens, self.holds, self.judge, self.keep, self.source = opens, holds, judge, keep, source
        self.held: list = []
        self.out: list = []
        self.ended = False            # the reply's end (None) has been read
        self.free = False             # released: what comes next passes straight through
        self._open = None

    def put(self, item, block=True, timeout=None):
        if self.source is not None:
            self.source.put(item)
        else:
            super().put(item, block, timeout)

    def _next(self):
        return self.source.get() if self.source is not None else super().get(True, None)

    def get(self, block=True, timeout=None):
        if self._open is None:
            try:
                self._open = bool(self.opens()) if self.opens is not None else True
            except Exception:
                self._open = True
        if not self._open:
            return None
        if self.out:
            return self.out.pop(0)
        if self.free or self.holds is None:
            if self.ended:
                return None
            if self.source is not None:
                return self.source.get()
            return super().get(block, timeout)
        while not self.ended and self.holds(self):
            s = self._next()
            if s is None:
                self.ended = True
            elif self.keep is None or self.keep(s):
                self.held.append(s)
        items, self.held = self.held, []
        said = list(self.judge(self, items)) if self.judge is not None and items else items
        if not said:
            while not self.ended:                   # dropped: the rest of the reply goes unsaid too
                self.ended = self._next() is None
            return None
        self.free = True
        self.out = said + ([None] if self.ended else [])
        return self.out.pop(0)
