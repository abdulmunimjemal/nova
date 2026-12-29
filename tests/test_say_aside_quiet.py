"""Quiet hours: Nova's own notices are shown, not spoken; what the user set up (a reminder at its time) rings anyway."""
from types import SimpleNamespace

import pytest

from novakit.app.conversation import ConversationMixin
from novakit.speech import outbox
from novakit.speech.gate import Say, SayKind


@pytest.mark.parametrize("asked, spoken", [(False, False), (True, True)])
def test_quiet_hours_silence_only_novas_own_notices(monkeypatch, asked, spoken):
    monkeypatch.setattr(outbox, "notify", lambda *a: None)
    said, shown = [], []
    n = ConversationMixin()
    vars(n).update(quiet_for_call=lambda: False, other_listener=lambda: "", quiet_hours_now=lambda: True,
                   listening_active=lambda: False, after_own_words=lambda: None, _say=said.append, pending_notices=[],
                   overlay=SimpleNamespace(caption=shown.append, state=lambda s: None),
                   brain=SimpleNamespace(archive=lambda *a: None, history=[]))
    n.outbox.offer(Say("Reminder: call Maya.", SayKind.REMINDER, asked=asked))
    assert bool(said) is spoken and bool(shown) is not spoken
    assert bool(n.pending_notices) is not spoken          # what was only shown is told to the model when they talk
