"""A fresh install has no speech model: Nova must still start, then pick it up once downloaded."""
import numpy as np
import pytest

from novakit.voice.listen import ears as ears_mod
from novakit.voice.listen import engines


class _FakeEngine:
    installed = False

    def __init__(self, engine="auto", language="en", base_url="", clean_mode=True):
        if not _FakeEngine.installed:
            raise engines.SpeechError("not downloaded")
        self.spec, self.language = "parakeet-v2", language

    def configure(self, engine, language, base_url="", clean_mode=True):
        return False

    def transcribe(self, audio):
        return "hello"


def test_starts_without_a_model_and_picks_up_the_download(monkeypatch):
    _FakeEngine.installed = False
    monkeypatch.setattr(ears_mod.engines, "Engine", _FakeEngine)
    e = ears_mod.Ears("auto", "en")
    assert not e.ready and e.problem
    with pytest.raises(engines.SpeechError):
        e.transcribe(np.zeros(16000, dtype=np.float32))
    _FakeEngine.installed = True
    assert e.configure("auto", "en") is True and e.ready and e.problem is None
    assert e.transcribe(np.zeros(16000, dtype=np.float32)) == "hello"
