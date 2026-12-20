"""A fresh install has no speech model: Nova must still start (setup downloads one), then pick it up."""
import numpy as np
import pytest

from novakit.voice.listen import ears as ears_mod
from novakit.voice.listen import engines


class _FakeEngine:
    def __init__(self, engine="auto", language="en", base_url="", clean_mode=True):
        if not _FakeEngine.installed:
            raise engines.SpeechError("The speech model parakeet-v3 is not downloaded.")
        self.spec, self.language = "parakeet-v2", language

    def configure(self, engine, language, base_url="", clean_mode=True):
        return False

    def transcribe(self, audio):
        return "hello"


@pytest.fixture
def fake(monkeypatch):
    _FakeEngine.installed = False
    monkeypatch.setattr(ears_mod.engines, "Engine", _FakeEngine)
    return _FakeEngine


def test_starts_without_a_model(fake):
    e = ears_mod.Ears("auto", "en")
    assert not e.ready and e.name == "none" and "not downloaded" in e.problem


def test_transcribe_says_why_until_ready(fake):
    e = ears_mod.Ears("auto", "en")
    with pytest.raises(engines.SpeechError):
        e.transcribe(np.zeros(16000, dtype=np.float32))


def test_configure_picks_up_the_download(fake):
    e = ears_mod.Ears("auto", "en")
    with pytest.raises(engines.SpeechError):
        e.configure("auto", "en")
    assert not e.ready
    fake.installed = True
    assert e.configure("auto", "en") is True
    assert e.ready and e.name == "parakeet-v2" and e.problem is None
    assert e.transcribe(np.zeros(16000, dtype=np.float32)) == "hello"


def test_setup_pending_reads_the_setup_file(tmp_path, monkeypatch):
    from novakit.app import runtime
    monkeypatch.setattr(runtime.paths, "DATA", tmp_path)
    nova = runtime.Nova.__new__(runtime.Nova)
    assert nova._setup_pending() is True                    # a new Mac: setup will ask for permissions
    (tmp_path / "onboarding.json").write_text('{"setup": {"finished": true}}')
    monkeypatch.setattr(runtime.setup_flow, "needs_setup", lambda d: False)
    assert nova._setup_pending() is False
