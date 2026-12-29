"""voice.volume: Nova is never louder than the Mac at that slider place, and follows a quieter or muted Mac. A fake output
device stands in for the Mac: nothing here reads the real volume."""
import threading

import numpy as np
import pytest

from novakit.settings import Settings
from novakit.voice.listen.audio_io import AudioIO
from novakit.voice.speak import loudness


class FakeOutput(loudness.Output):
    def __init__(self, volume=1.0, muted=False, dev=7):
        self.v, self.m, self.dev = volume, muted, dev

    def device(self):
        return self.dev

    def volume(self, dev):
        return self.v

    def muted(self, dev):
        return self.m

    def decibels(self, dev, scalar):
        return 63.6 * (scalar - 1.0)


def test_a_loud_mac_is_brought_down_to_the_cap():
    g = loudness.gain(50, FakeOutput(volume=1.0))
    assert g == pytest.approx(10 ** (-31.8 / 20), rel=1e-3)          # as loud as the Mac at 50%


@pytest.mark.parametrize("volume", [0.5, 0.3, 0.0])
def test_a_mac_at_or_below_the_cap_is_followed_unchanged(volume):
    assert loudness.gain(50, FakeOutput(volume=volume)) == 1.0


def test_muted_100_and_no_device_change_nothing_and_zero_is_silent():
    assert loudness.gain(50, FakeOutput(volume=1.0, muted=True)) == 1.0
    assert loudness.gain(100, FakeOutput(volume=1.0)) == 1.0
    assert loudness.gain(50, FakeOutput(dev=None)) == 1.0
    assert loudness.gain(0, FakeOutput(volume=1.0)) == 0.0


def test_a_device_without_its_own_volume_counts_as_full():
    assert loudness.gain(50, FakeOutput(volume=None)) == loudness.gain(50, FakeOutput(volume=1.0))


def test_the_gain_reaches_the_samples_sent_to_the_speaker():
    a = AudioIO.__new__(AudioIO)                       # no helper started: only what play sends is looked at
    a._done_cv, a._next_id, a._pending, sent = threading.Condition(), 0, set(), []
    a._send = lambda kind, payload=b"": sent.append(payload)
    a.gain = lambda: 0.25
    a.play(np.ones(4, dtype=np.float32))
    assert np.frombuffer(sent[-1][4:], dtype=np.float32).tolist() == [0.25] * 4


def test_the_setting_is_checked(tmp_path):
    s = Settings(tmp_path / "settings.json")
    assert s.get()["voice"]["volume"] == 100
    assert "Changed" in s.update({"voice.volume": 40}) and s.get()["voice"]["volume"] == 40
    assert "between" in s.update({"voice.volume": 140}) and s.get()["voice"]["volume"] == 40
