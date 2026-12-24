"""Quiet hours: Nova's own notices are shown, not spoken; what the user set up (a reminder) rings anyway."""
from types import SimpleNamespace

import pytest

from novakit.voice.speak import player


@pytest.mark.parametrize("asked, spoken", [(False, False), (True, True)])
def test_quiet_hours_silence_only_novas_own_notices(monkeypatch, asked, spoken):
    monkeypatch.setattr(player, "notify", lambda *a: None)
    said, shown = [], []
    n = SimpleNamespace(in_quiet_hours=lambda: True, told_asleep=lambda: False, after_own_words=lambda: None,
                        _say=said.append, pending_notices=[],
                        overlay=SimpleNamespace(caption=shown.append, state=lambda s: None),
                        brain=SimpleNamespace(archive=lambda *a: None, history=[]),
                        listener=SimpleNamespace(show_level=False), follow_up_s=lambda: 8)
    player.SpeechMixin.say_aside(n, "A notice.", asked=asked)
    assert bool(said) is spoken and (spoken or shown)
