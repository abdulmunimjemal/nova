"""The speak gate, as a table: every kind of line Nova says on its own, at every moment, against what the eight
speaking paths did before the gate (frozen below as `before`), and the owner's sleep rule written out case by case."""
import itertools

import pytest

from novakit.core.types import Presence
from novakit.speech.gate import Say, SayKind, decide

FIELDS = ("asleep", "quiet", "quiet_is_sleep", "reminders_wake", "in_call", "other_listener", "quiet_hours")
MOMENTS = [Presence(**dict(zip(FIELDS, v))) for v in itertools.product((False, True), repeat=len(FIELDS))]


def held_back(p: Presence, reminder: bool, wakes: bool) -> bool:
    """conversation.held_back as it was before the gate."""
    may_wake = p.asleep and (wakes or reminder and p.reminders_wake)
    quiet = p.quiet and not (may_wake and p.quiet_is_sleep)
    return quiet or p.asleep and not may_wake


def keeps_quiet(p: Presence, reminder=False, wakes=False, hours=True) -> bool:
    return p.in_call or p.other_listener or held_back(p, reminder, wakes) or hours and p.quiet_hours


def before(say: Say, p: Presence) -> str:
    """What each path did: say_aside (timers, reminders, problems), on_schedule, on_notice, on_catch_up, guide_say."""
    k, a = say.kind, say.asked
    if k in (SayKind.TIMER, SayKind.REMINDER, SayKind.PROBLEM):
        return "hold" if keeps_quiet(p, reminder=a, hours=not a) else "speak"
    if k is SayKind.SCHEDULE:
        return "show" if keeps_quiet(p, reminder=True, wakes=say.wakes, hours=not a) else "speak"
    if k is SayKind.NOTICE:
        return "hold" if keeps_quiet(p, hours=False) else "speak"
    if k is SayKind.CATCH_UP:
        return "show" if keeps_quiet(p, hours=not a) else "speak"
    if k is SayKind.GUIDE:
        return "show" if keeps_quiet(p, hours=False) else "speak"
    if k is SayKind.MODE:
        return "speak"
    if k is SayKind.NOTIFICATION:       # a Mac notification: never in a call, never asleep (only the wake word), not in quiet hours
        return "show" if keeps_quiet(p) else "speak"
    raise AssertionError(k)


CASES = [Say("x", k, asked=a, wakes=w) for k in SayKind if k is not SayKind.REPLY
         for a in (False, True) for w in ((False, True) if k is SayKind.SCHEDULE else (False,))]


@pytest.mark.parametrize("say", CASES, ids=lambda s: f"{s.kind.value}-asked{int(s.asked)}-wakes{int(s.wakes)}")
def test_the_gate_decides_as_every_path_did(say):
    for p in MOMENTS:
        assert decide(say, p) == before(say, p), p


def test_a_reply_follows_spoken_replies():
    assert decide(Say("x", SayKind.REPLY), Presence(replies_on=True)) == "speak"
    assert decide(Say("x", SayKind.REPLY), Presence(replies_on=False)) == "show"


OWN = [k for k in SayKind if k not in (SayKind.REPLY, SayKind.MODE)]


@pytest.mark.parametrize("kind", OWN)
def test_asleep_nothing_speaks_on_its_own(kind):
    """The owner's rule: asleep means only the wake word; nothing speaks unless they allowed that reminder."""
    asleep = Presence(asleep=True, quiet=True, quiet_is_sleep=True)
    for asked in (False, True):
        assert decide(Say("x", kind, asked=asked), asleep) != "speak"


@pytest.mark.parametrize("kind, asked, speaks", [
    (SayKind.TIMER, True, True), (SayKind.REMINDER, True, True), (SayKind.SCHEDULE, True, True),
    (SayKind.REMINDER, False, False), (SayKind.NOTICE, False, False), (SayKind.CATCH_UP, True, False),
    (SayKind.GUIDE, False, False), (SayKind.PROBLEM, False, False)])
def test_asleep_with_reminders_allowed_only_their_reminders_ring(kind, asked, speaks):
    p = Presence(asleep=True, quiet=True, quiet_is_sleep=True, reminders_wake=True)
    assert (decide(Say("x", kind, asked=asked), p) == "speak") is speaks


@pytest.mark.parametrize("kind", OWN)
def test_never_into_a_call_or_over_another_recorder(kind):
    for p in (Presence(in_call=True), Presence(other_listener=True)):
        assert decide(Say("x", kind, asked=True, wakes=True), p) != "speak"
