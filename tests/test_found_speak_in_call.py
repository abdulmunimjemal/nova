"""Found by a break-it pass: nothing Nova says on its own may be spoken into a call (speak_policy: "never during a call
or meeting"). A reminder due during a call is shown, not spoken (tests/test_schedule.py); the same reminder must not be
spoken when it comes through another path."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.speech import outbox  # noqa: E402
from novakit.speech.gate import Say, SayKind  # noqa: E402
from novakit.app.commands import CommandsMixin  # noqa: E402
from novakit.app.conversation import ConversationMixin  # noqa: E402


class Nova(ConversationMixin, CommandsMixin):
    """Nova's speaking paths with fakes around them: in a call, awake, not told to be quiet."""

    def __init__(self):
        self.said, self.shown = [], []
        self.brain = SimpleNamespace(history=[], archive=lambda *a: None, drop_approval=lambda *a: None)
        self.overlay = SimpleNamespace(state=lambda s: None, caption=self.shown.append)
        self.listener = SimpleNamespace(show_level=False)
        self._say = self.said.append
        self.follow_up_s, self.other_listener, self.listening_active = lambda: 8, lambda: "", lambda: False
        self.quiet_for_call = lambda: True          # a Teams call is on
        self.quiet_hours_now = lambda: False
        self.pending_notices = []


@pytest.fixture
def nova(monkeypatch):
    monkeypatch.setattr(outbox, "notify", lambda *a: None)
    return Nova()


def test_a_missed_reminder_is_not_spoken_into_a_call(nova):
    p = {"spoken": "While your Mac was asleep, one thing came up: your 3 o'clock reminder, call Omar. Done or snooze?",
         "context": "[while you were away 1] task id 7", "asked": True, "todo_id": 7}
    nova.on_catch_up(p)
    assert nova.said == []


def test_a_queued_heads_up_is_not_spoken_once_a_call_has_started(nova):
    notice = {"id": 1, "title": "New email", "body": "Alex replied about the invoice.",
              "spoken": "Alex replied about the invoice.", "suggested_channel": "speak"}
    nova.outbox.offer(outbox.notice_say(notice))     # taken off the queue after the call began
    assert nova.said == [] and nova.pending_notices[0]["meta"]["notice_id"] == 1


@pytest.mark.parametrize("kind", [k for k in SayKind if k not in (SayKind.REPLY, SayKind.MODE)])
def test_nothing_nova_says_on_its_own_is_spoken_into_a_call(nova, kind):
    nova.outbox.offer(Say("tea: time is up.", kind, asked=True, wakes=True))
    assert nova.said == [] and nova.shown == ["tea: time is up."]
