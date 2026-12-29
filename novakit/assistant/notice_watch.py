"""A notification that matters now is brought forward, with the context it needs.

For each notification that arrives (novakit/hands/notices.py) the fast model judges whether it matters to the user now,
and whether the banner shows only part of it. If it matters:
  1. when the banner is partial, the rest is gathered, read-only and in this order, stopping at the first that answers:
     the connected services, the sending app's window read through Accessibility (no focus change, no click, no
     script), and what Nova already knows (its own memory and recent activity). A cap per hour (notifications.gather_per_hour, which the summary call counts against too)
     bounds this. When the rest can only be had by opening the app, the offer says so and asks;
  2. the model writes a short spoken line (who it is from, what about, a few words) and the summary for the screen;
  3. the Outbox decides (SayKind.NOTIFICATION): spoken only when the speak gate allows, otherwise shown in full.
Never spoken: a code, or the message itself. The spoken line is checked here, whatever the model wrote. Codes are
masked on screen too. Nothing is written to disk or the log. No app names and no phrase rules anywhere.
"""
from __future__ import annotations

import time
from collections import deque

from novakit.hands import notices as notices_mod
from novakit.speech.gate import Say, SayKind

FALLBACK = "Something that looks important just came in. It is on screen."
OPEN_ASK = " It shows only part of the message. Want me to open it?"
MATCH_WORDS = 5          # this many words of the message in a row, in the spoken line, is reading it out


def spoken_ok(spoken: str, notice) -> bool:
    """True when the line neither holds a code nor reads out the message."""
    low = spoken.casefold()
    squeezed = "".join(ch for ch in low if ch.isalnum())
    if any("".join(ch for ch in c.casefold() if ch.isalnum()) in squeezed for c in notice.codes):
        return False
    words = notice.text.casefold().split()
    return not any(" ".join(words[i:i + MATCH_WORDS]) in " ".join(low.split())
                   for i in range(max(0, len(words) - MATCH_WORDS + 1)))


class NoticeWatch:
    """judge(text) -> (matters 0..1 or None, partial 0..1 or None); sources: the callables, each (masked text, masked lines) -> more of the
    message (each read-only), in order; summarize(text, context) -> (spoken, summary) or None; offer(Say)."""

    def __init__(self, store, judge, sources, summarize, offer, settings, clock=time.time):
        self.store, self.judge, self.sources, self.summarize, self.offer = store, judge, list(sources), summarize, offer
        self.settings, self.clock = settings, clock
        self.gathered: deque = deque()

    def cfg(self) -> dict:
        return dict(self.settings() or {})

    def _spend(self) -> bool:
        """One model call or look-up of this hour's allowance (notifications.gather_per_hour); False when it is used up."""
        now = self.clock()
        while self.gathered and now - self.gathered[0] > 3600:
            self.gathered.popleft()
        if len(self.gathered) >= int(self.cfg().get("gather_per_hour", 12)):
            return False
        self.gathered.append(now)
        return True

    def tick(self) -> None:
        """One look at what arrived since the last (a job on the clockwork)."""
        c = self.cfg()
        if not (c.get("read", True) and c.get("surface", True)):
            self.store.fresh()          # nothing is judged; it is not queued for later either
            return
        for n in self.store.fresh():
            try:
                self.consider(n)
            except Exception:
                pass                    # never a word of a notification in an error

    def consider(self, n) -> None:
        matters, partial = self.judge(notices_mod.mask(n.text))
        if matters is None or matters < 0.5:
            return
        context, can_open = "", False
        if partial is not None and partial >= 0.5:
            if self._spend():
                masked = [notices_mod.mask(p) for p in n.parts]
                for source in self.sources:
                    context = (source(notices_mod.mask(n.text), masked) or "").strip()
                    if context:
                        break
            can_open = not context
        got = self.summarize(notices_mod.mask(n.text), notices_mod.mask(context)) if self._spend() else None
        spoken, summary = got if got else ("", "")
        spoken = " ".join(spoken.split())
        if not spoken or not spoken_ok(spoken, n):
            spoken = FALLBACK
        summary = notices_mod.mask(summary or n.text) + (OPEN_ASK if can_open else "")
        if can_open:
            spoken = spoken.rstrip(".") + "." + OPEN_ASK
        self.offer(Say(spoken, SayKind.NOTIFICATION, title="Nova: a message needs a look", body=summary[:600],
                       caption=spoken))
