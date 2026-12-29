"""The mascot's mouth follows every sound Nova plays: its loudness, timed to when it plays."""
import time

import numpy as np
import pytest

from novakit.ui.overlay import client
from novakit.voice.listen import audio_io


def tone(seconds, amp=0.1):
    t = np.arange(int(48000 * seconds)) / 48000
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_loudness_is_silent_in_a_pause_and_open_on_a_syllable():
    got = client.loudness(np.concatenate([np.zeros(4800, np.float32), tone(0.1)]))
    assert len(got) == 5 and got[:2] == [0.0, 0.0]
    assert all(v == pytest.approx(0.1 / np.sqrt(2) * 8, abs=0.02) for v in got[3:])


def speaker():
    """The audio layer without its helper process: what it queues is only counted."""
    a = audio_io.AudioIO.__new__(audio_io.AudioIO)
    a._done_cv, a._next_id, a._pending, a._ends_at = __import__("threading").Condition(), 0, set(), 0.0
    a.gain, a._send = (lambda: 1.0), (lambda kind, data=b"": None)
    a.heard = []
    a.on_sound = lambda samples, starts_in: a.heard.append((len(samples) / 48000, starts_in))
    return a


def test_sounds_queued_together_move_the_mouth_one_after_another():
    a = speaker()
    for s in (0.2, 0.3, 0.1):            # a filler, then two pieces of the reply
        a.play(tone(s))
    starts = [at for _, at in a.heard]
    assert starts == pytest.approx([0.0, 0.2, 0.5], abs=0.02)


def test_after_a_stop_the_next_sound_moves_the_mouth_at_once():
    a = speaker()
    a.play(tone(2.0))
    a.flush()
    a.play(tone(0.1))
    assert a.heard[-1][1] == pytest.approx(0.0, abs=0.02)


def test_once_a_sound_has_played_the_next_one_starts_now():
    a = speaker()
    a.play(tone(0.05))
    time.sleep(0.08)
    a.play(tone(0.1))
    assert a.heard[-1][1] == pytest.approx(0.0, abs=0.01)


def test_silence_sends_nothing_to_the_mascot():
    sent = []
    o = client.Overlay.__new__(client.Overlay)
    o._push = sent.append
    o.voice(np.zeros(4800, np.float32), 0.0)
    o.voice(tone(0.1), 0.25)
    assert len(sent) == 1 and sent[0]["talk"]["in"] == 0.25 and sent[0]["talk"]["every"] == client.MOUTH_EVERY
