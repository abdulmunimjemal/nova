"""Found by a break-it pass: after "stop" or "go to sleep", a guide ("show me how to ...") that was running must not
go on speaking, and its end must not start a turn of the model on its own."""
from types import SimpleNamespace

import pytest

from novakit.app.commands import CommandsMixin
from novakit.speech.gate import Say, SayKind
from novakit.core.types import Origin, Turn
from novakit.app.conversation import ConversationMixin
from novakit.app.loop import LoopMixin


class Nova(LoopMixin, ConversationMixin, CommandsMixin):
    def __init__(self):
        self.said, self.turns = [], []
        self.asleep_until = self.quiet_until = 0.0
        self.brain = SimpleNamespace(history=[], archive=lambda *a: None, drop_approval=lambda *a: None,
                                     sleep_requested=False, turn=Turn(Origin.AGENT))
        self.overlay = SimpleNamespace(state=lambda s: None, caption=lambda t: None)
        self.listener = SimpleNamespace(show_level=False)
        self.audio = SimpleNamespace(flush=lambda: None)
        self.interrupt = SimpleNamespace(set=lambda: None)
        self._say = self.said.append
        self.converse = lambda content: self.turns.append(content)
        self.listening_active, self.other_listener = lambda: False, lambda: ""
        self.quiet_for_call, self.quiet_hours_now = lambda: False, lambda: False


@pytest.fixture
def asleep():
    n = Nova()
    n.halt("go to sleep", "sleep")              # what "go to sleep" does at once
    n.asleep_until = float("inf")               # and go_to_sleep() after the turn
    assert n.told_asleep()
    return n


def test_a_running_guide_does_not_speak_once_told_to_sleep(asleep):
    asleep._not_speech(("offer", Say("Take your time. Click Settings.", SayKind.GUIDE)))
    assert asleep.said == []


def test_a_guide_ending_while_asleep_does_not_start_a_turn(asleep):
    asleep._not_speech(("guide_done", {"status": "timeout", "reason": "nothing was clicked for five minutes"}))
    assert asleep.turns == [] and not asleep.brain.turn.trusted


def test_stop_ends_a_running_guide_and_drops_the_end_it_already_sent():
    n = Nova()
    stopped = []
    n.brain.guide = SimpleNamespace(stop=lambda: stopped.append(True))
    ended_before = {"status": "timeout", "reason": "nothing was clicked", "at": 1.0}
    n.halt("stop", "stop")
    assert stopped == [True] and not n.told_asleep()
    n._not_speech(("guide_done", ended_before))         # queued before the stop, taken after it
    assert n.turns == []
    n._not_speech(("guide_done", {**ended_before, "at": n.halted_at + 1}))   # a later guide that ends: its turn runs
    assert len(n.turns) == 1 and n.brain.turn.origin is Origin.GUIDE and not n.brain.turn.trusted   # nobody asked: read only


def test_a_guide_line_is_shown_not_spoken_in_a_call():
    n = Nova()
    shown = []
    n.overlay.caption, n.quiet_for_call = shown.append, lambda: True
    n._not_speech(("offer", Say("Click Settings.", SayKind.GUIDE)))
    assert n.said == [] and shown == ["Click Settings."]
