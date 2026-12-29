"""Values that cross from one part of Nova to another. Frozen: whoever gets one cannot change it for the rest."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from enum import Enum


class Origin(Enum):
    """Where a turn came from."""
    VOICE = "voice"            # the user spoke
    PTT = "ptt"                # the user held the talk key
    TYPED = "typed"            # the user typed in the command box
    LIVE = "live"              # the user, through the live voice session
    SCHEDULED = "scheduled"    # a request the user scheduled earlier, in their own words, now due
    GUIDE = "guide"            # a guide the user started ended on its own (timed out, the view changed)
    AGENT = "agent"            # another program connected to Nova (MCP) sent a task
    SELF = "self"              # Nova began on its own (its first talk after setup)


# The turns that carry the user's own words. A scheduled request carries the words they said when they set it up.
FROM_USER = frozenset({Origin.VOICE, Origin.PTT, Origin.TYPED, Origin.LIVE, Origin.SCHEDULED})
_ids = itertools.count(1)


@dataclass(frozen=True)
class Turn:
    """One turn: made once where it enters, never changed. What it may do follows from its origin alone."""
    origin: Origin
    id: int = field(default_factory=lambda: next(_ids))

    @property
    def trusted(self) -> bool:
        return self.origin in FROM_USER


NO_TURN = Turn(Origin.SELF, 0)       # before any turn: nothing the user asked for


@dataclass(frozen=True)
class Presence:
    """What Nova may do with its voice right now, read once (conversation.presence) and handed to the speak gate."""
    asleep: bool = False          # told to sleep and not called since
    quiet: bool = False           # told to be quiet
    quiet_is_sleep: bool = False  # that quiet came with the sleep (it ends with it)
    reminders_wake: bool = False  # told to sleep, but reminders and timers may still speak
    in_call: bool = False         # a call, or another app recording that Nova did not start
    other_listener: bool = False  # another app has the microphone (a dictation, a recorder)
    quiet_hours: bool = False     # the clock is inside the quiet hours the user set
    replies_on: bool = True       # spoken replies are on (voice.replies) and nothing holds them
