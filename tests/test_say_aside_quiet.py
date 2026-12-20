"""Quiet hours: Nova's own notices are shown, not spoken; what the user set up (a timer, a reminder at its
time) is spoken anyway, like an alarm clock."""
from types import SimpleNamespace

from novakit.voice.speak import player


def _nova(quiet):
    said, shown = [], []
    n = SimpleNamespace(in_quiet_hours=lambda: quiet, _say=said.append, pending_notices=[],
                        overlay=SimpleNamespace(caption=lambda t: shown.append(t), state=lambda s: None),
                        brain=SimpleNamespace(archive=lambda *a: None, history=[]),
                        listener=SimpleNamespace(show_level=False), follow_up_s=lambda: 8)
    return n, said, shown


def test_own_notice_is_quiet_at_night(monkeypatch):
    monkeypatch.setattr(player, "notify", lambda *a: None)
    n, said, shown = _nova(True)
    player.SpeechMixin.say_aside(n, "Time for a check-in.")
    assert said == [] and shown


def test_what_he_set_rings_at_night(monkeypatch):
    monkeypatch.setattr(player, "notify", lambda *a: None)
    n, said, _ = _nova(True)
    player.SpeechMixin.say_aside(n, "Reminder: drink some water. Done, snooze, or drop it?", asked=True)
    assert said == ["Reminder: drink some water. Done, snooze, or drop it?"]
