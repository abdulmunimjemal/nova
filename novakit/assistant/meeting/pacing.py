"""How long a meeting waits, keeps and offers, and the words it says at the start and when it asks for consent."""
from __future__ import annotations



SAVE_S = 2.0                     # the most that is lost when Nova stops
RETURN_S = 300.0                 # the same app within this time: the same meeting
NOTES_S = 90.0                   # after the call is gone this long its notes are written
OFFER_S = 30.0                   # the offer in the middle of the screen; after it help can still be started
WARM_S = 240.0                   # the provider forgets the call after five quiet minutes
WARM_FOR_S = 600.0               # no longer warmed when nobody said anything for this long
QUIET_S = 600.0                  # nobody said anything for this long: the window warns that the meeting ends soon
QUIET_LEFT_S = 180.0             # and it ends this much later
PAUSES_S = (10.0, 30.0, 60.0)    # automatic help after a model error
RETIRE_S = 3600.0
TICK_S = 0.2
BRIEF_S = 15.0                   # between two looks at what comes up in the calendar
RECAP = ("WANTED NOW: summarize the part of the call above, so that somebody who reads only this can go on: who said what that "
         "matters, numbers, dates, decisions, open questions, promises and who made them. At most 500 words.")


CONSENT = ("I use an assistant that turns this call into text on my computer, so that I can keep notes. Is that all right "
           "with everyone?")
