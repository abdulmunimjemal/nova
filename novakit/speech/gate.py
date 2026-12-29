"""The speak gate: whether something Nova would say is spoken, shown, or shown and kept for later.

decide() is a pure function of what is to be said (Say), the moment (Presence) and the policy. The policy has one rule
per kind of line, with today's behaviour as the defaults:
- Nothing is spoken into a call or over another app that records.
- Told to be quiet or to sleep, nothing is spoken; a reminder may still speak in its sleep when the user said so
  (reminders_wake, or wakes on that one item).
- In quiet hours only what the user set to ring at that time speaks (asked), and what was weighed against quiet hours
  where it was made (a notice: urgent ones may break them).
- A spoken reply follows voice.replies.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Literal

from novakit.core.types import Presence

Decision = Literal["speak", "show", "hold"]      # hold: shown, and kept for when the user next talks


class SayKind(Enum):
    REPLY = "reply"
    TIMER = "timer"
    REMINDER = "reminder"
    SCHEDULE = "schedule"
    NOTICE = "notice"
    CATCH_UP = "catch-up"
    GUIDE = "guide"
    MODE = "mode"
    PROBLEM = "problem"
    NOTIFICATION = "notification"


@dataclass(frozen=True)
class Say:
    text: str
    kind: SayKind
    asked: bool = False           # the user set it up for this time (a field of the item, never read from its text)
    wakes: bool = False           # this one may wake Nova from a sleep
    context: str = ""             # what the model is told it said, when not the text itself
    title: str = ""               # the banner's title, when not "Nova"
    caption: str = ""             # the caption and the name it is kept under, when not the text itself
    body: str = ""                # the banner's text, when not the text itself
    meta: dict = field(default_factory=dict)      # kept with the archived line and the held notice (an id, approvals)


@dataclass(frozen=True)
class Rule:
    """How one kind of line is gated, and what saying or showing it does (Outbox)."""
    gated: bool = True                                   # False: always spoken (a confirmation of what they asked)
    wakes_with_reminders: Literal["always", "asked", "never"] = "never"
    quiet_hours: Literal["apply", "asked", "ignore"] = "apply"   # asked: apply unless the user set it for now
    held: Decision = "hold"                              # what happens instead of speaking
    banner: Literal["always", "held", "never"] = "held"  # a notification, besides the caption
    noted: bool = True                                   # goes into the conversation and the archive when spoken
    archive_as: Literal["nova", "event"] = "event"
    mood: str = "speaking"                               # the mascot while it speaks


SAID_ASIDE = dict(wakes_with_reminders="asked", quiet_hours="asked", archive_as="nova")
DEFAULT_RULES: dict[SayKind, Rule] = {
    SayKind.REPLY: Rule(gated=False, noted=False, banner="never"),
    SayKind.MODE: Rule(gated=False, noted=False, banner="never"),
    SayKind.TIMER: Rule(**SAID_ASIDE),
    SayKind.REMINDER: Rule(**SAID_ASIDE),
    SayKind.PROBLEM: Rule(**SAID_ASIDE),
    SayKind.SCHEDULE: Rule(wakes_with_reminders="always", quiet_hours="asked", held="show", banner="always",
                           mood="waking"),
    SayKind.NOTICE: Rule(quiet_hours="ignore"),
    # a Mac notification that matters now: told in a few words only when it is fine to speak, otherwise shown in full
    SayKind.NOTIFICATION: Rule(held="show", banner="always", noted=False, mood="waking"),
    SayKind.CATCH_UP: Rule(quiet_hours="asked", held="show", banner="always"),
    SayKind.GUIDE: Rule(quiet_hours="ignore", held="show", banner="never", noted=False),
}


@dataclass(frozen=True)
class SpeakPolicy:
    rules: dict = field(default_factory=lambda: dict(DEFAULT_RULES))


DEFAULT_POLICY = SpeakPolicy()


def decide(say: Say, now: Presence, policy: SpeakPolicy = DEFAULT_POLICY) -> Decision:
    rule = policy.rules[say.kind]
    if say.kind is SayKind.REPLY:
        return "speak" if now.replies_on else "show"
    if not rule.gated:
        return "speak"
    if now.in_call or now.other_listener:
        return rule.held
    reminder = rule.wakes_with_reminders == "always" or rule.wakes_with_reminders == "asked" and say.asked
    may_wake = now.asleep and (say.wakes or reminder and now.reminders_wake)
    quiet = now.quiet and not (may_wake and now.quiet_is_sleep)
    if quiet or now.asleep and not may_wake:
        return rule.held
    if now.quiet_hours and (rule.quiet_hours == "apply" or rule.quiet_hours == "asked" and not say.asked):
        return rule.held
    return "speak"
