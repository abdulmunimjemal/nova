"""The cloud voice (novakit/voice/speak/cloud.py) with a fake HTTP post: request shape, PCM to 48 kHz pieces, fallback to
this Mac's voice, the retry clock, key pickup, and the clips. No network, no keys."""
import struct
from types import SimpleNamespace

import numpy as np

from novakit.voice.speak import cloud as cv
from novakit.settings import speech as speech_settings


class FakeSettings:
    def __init__(self, voice=None):
        self.s = {"voice": {"engine": "auto", **dict(voice or {})}}     # cloud on (the default is this Mac)

    def get(self):
        return self.s


def tone(secs=0.5, rate=24000, f=220.0):
    t = np.arange(int(secs * rate)) / rate
    return (0.3 * np.sin(2 * np.pi * f * t) * 32767).astype("<i2").tobytes()


def chunked(b, n=1001):                 # odd sizes: half samples across chunk edges
    return [b[i:i + n] for i in range(0, len(b), n)]


class FakePost:
    def __init__(self, ctype="audio/pcm;rate=24000;channels=1", data=None, error=None):
        self.ctype, self.data, self.error, self.calls = ctype, data if data is not None else tone(), error, []

    def __call__(self, url, key, body, timeout_s):
        self.calls.append((url, key, body, timeout_s))
        if self.error:
            raise self.error
        return self.ctype, iter(chunked(self.data))


def keys(have=("openrouter",)):
    return cv.Keys(lookup=lambda v: "k-" + v if v in have else "")


def test_request_shape_and_pieces_at_48k():
    post = FakePost()
    v = cv.CloudVoice(keys(), post)
    cfg = cv.config(FakeSettings())
    pick = v.pick(cfg)
    assert pick.engine == "openrouter" and pick.model == "elevenlabs/eleven-turbo-v2.5" and pick.voice == "brian"
    out = list(v.stream(pick, "Hello there.", cfg))
    url, key, body, timeout = post.calls[0]
    assert url == "https://openrouter.ai/api/v1/audio/speech" and key == "k-openrouter"
    assert body == {"model": "elevenlabs/eleven-turbo-v2.5", "input": "Hello there.", "voice": "brian",
                    "response_format": "pcm"}
    total = sum(len(p) for p in out)
    assert abs(total - 0.5 * 48000) < 200
    assert len(out[0]) <= 0.05 * 48000 + 50          # the first piece is small: the first sound comes fast
    assert all(p.dtype == np.float32 for p in out)


def test_settings_choose_model_voice_and_engine():
    v = cv.CloudVoice(keys(("openrouter", "openai")), FakePost())
    p = v.pick(cv.config(FakeSettings({"cloud_model": "google/gemini-3.8-flash-tts", "cloud_voice": "Charon"})))
    assert (p.model, p.voice) == ("google/gemini-3.8-flash-tts", "Charon")
    assert v.pick(cv.config(FakeSettings({"engine": "openai"}))).url == "https://api.openai.com/v1/audio/speech"
    assert v.pick(cv.config(FakeSettings({"engine": "local"}))) is None


def test_no_key_means_this_macs_voice_quietly():
    v = cv.CloudVoice(keys(()), FakePost())
    assert v.pick(cv.config(FakeSettings())) is None
    nova = SimpleNamespace(_settings=lambda: FakeSettings(), problem=lambda *a: (_ for _ in ()).throw(AssertionError))
    assert cv.speak(nova, "hi", v) is None


def test_key_saved_later_is_picked_up_after_the_recheck():
    t = {"now": 0.0, "have": False}
    k = cv.Keys(lookup=lambda v: "k" if t["have"] else "", clock=lambda: t["now"])
    assert k.get("openrouter") == ""
    t["have"] = True
    assert k.get("openrouter") == ""              # not looked up again yet
    t["now"] = cv.KEY_RECHECK_S + 1
    assert k.get("openrouter") == "k"


def test_failure_before_audio_falls_back_and_marks_the_problem():
    problems = []
    post = FakePost(error=cv.CloudVoiceError("HTTP 500", 500))
    clock = {"t": 0.0}
    v = cv.CloudVoice(keys(), post, clock=lambda: clock["t"])
    nova = SimpleNamespace(_settings=lambda: FakeSettings({"cloud_retry_s": 60}), _clips_for="x", _clips_busy=True,
                           problem=lambda k, m: problems.append((k, m)))
    nova._clips_for = v.pick(cv.config(FakeSettings())).ident
    gen = cv.speak(nova, "hi", v)
    assert list(gen) == []                         # nothing came: _tts_raw lets this Mac's voice speak
    assert problems[-1][0] == "voice" and "HTTP 500" in problems[-1][1]
    assert v.pick(cv.config(FakeSettings())) is None          # resting: this Mac's voice
    clock["t"] = 61
    assert v.pick(cv.config(FakeSettings())) is not None


def test_refused_key_rests_ten_minutes_and_is_read_again():
    clock = {"t": 0.0}
    calls = []
    k = cv.Keys(lookup=lambda v: calls.append(v) or "k", clock=lambda: clock["t"])
    v = cv.CloudVoice(k, FakePost(error=cv.CloudVoiceError("HTTP 401", 401)), clock=lambda: clock["t"])
    pick = v.pick(cv.config(FakeSettings()))
    v.failed(pick, cv.CloudVoiceError("HTTP 401", 401), cv.config(FakeSettings()))
    clock["t"] = 120
    assert v.pick(cv.config(FakeSettings())) is None
    clock["t"] = cv.AUTH_RETRY_S + 1
    assert v.pick(cv.config(FakeSettings())) is not None and len(calls) == 2


def test_success_clears_the_problem_and_wrong_content_type_falls_back():
    problems = []
    v = cv.CloudVoice(keys(), FakePost())
    nova = SimpleNamespace(_settings=lambda: FakeSettings(), _clips_busy=True,
                           problem=lambda k, m: problems.append((k, m)))
    nova._clips_for = v.pick(cv.config(FakeSettings())).ident
    assert sum(len(p) for p in cv.speak(nova, "hi", v)) > 0 and problems[-1] == ("voice", None)
    v2 = cv.CloudVoice(keys(), FakePost(ctype="audio/mpeg"))
    nova._clips_for = v2.pick(cv.config(FakeSettings())).ident
    assert list(cv.speak(nova, "hi", v2)) == [] and "audio/mpeg" in problems[-1][1]


def test_rates_from_header_setting_wav_and_known_models():
    assert cv.rate_from("audio/pcm;rate=16000", "x", 0) == 16000
    assert cv.rate_from("audio/pcm", "heygen/heygen-voice-1", 0) == 44100
    assert cv.rate_from("audio/pcm", "x", 0) == 24000 and cv.rate_from("audio/pcm;rate=16000", "x", 22050) == 22050
    pcm = tone(0.25, 16000)
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000,
                                                                                     32000, 2, 16) + b"data" + \
        struct.pack("<I", len(pcm))
    out = list(cv.pcm_pieces(chunked(header + pcm, 30), 24000))
    assert abs(sum(len(p) for p in out) - 0.25 * 48000) < 200       # the WAV's 16 kHz won over the 24 kHz guess


def test_resampler_is_smooth_across_pieces():
    x = (0.5 * np.sin(2 * np.pi * 200 * np.arange(24000) / 24000)).astype(np.float32)
    for src in (24000, 22050):
        sig = x if src == 24000 else np.interp(np.arange(0, 24000, 24000 / 22050), np.arange(24000), x).astype(np.float32)
        r = cv.Resampler(src)
        out = np.concatenate([r.feed(sig[i:i + 777]) for i in range(0, len(sig), 777)])
        assert abs(len(out) - 48000) < 100
        jumps = np.abs(np.diff(out[200:-200]))
        assert jumps.max() < 0.05                  # a 200 Hz tone at 48 kHz: no clicks at piece edges


def test_speed_is_kept_per_voice(tmp_path, monkeypatch):
    monkeypatch.setattr(cv.paths, "DATA", tmp_path)          # never the real saved speed
    v = cv.CloudVoice(keys(()), FakePost())
    nova = SimpleNamespace(_settings=lambda: FakeSettings())
    cv.load_speed(nova, v)
    assert nova._tts_speed == cv.LOCAL_SPEED and nova._tts_speed_key == "local"
    nova._tts_speed = 1.25
    v.keys = keys()
    cv.load_speed(nova, v)
    assert nova._tts_speed == cv.CLOUD_SPEED and nova._tts_speed_key.startswith("cloud-openrouter")
    nova._tts_speed = 5.0                       # speak_stream learned a burst speed: not used for the cloud
    cv.load_speed(nova, v)
    assert nova._tts_speed == cv.CLOUD_SPEED
    v.keys = keys(())
    cv.load_speed(nova, v)
    assert nova._tts_speed == 1.25              # this Mac's voice gets its own learned speed back


def test_clips_made_once_and_put_in_place(tmp_path):
    post = FakePost(data=tone(0.4))
    v = cv.CloudVoice(keys(), post)
    pick = v.pick(cv.config(FakeSettings()))
    got = cv.clips_for(pick, v, cv.config(FakeSettings()), folder=tmp_path)
    assert set(got) == {k for k, _ in cv.CLIPS} and len(post.calls) == len(cv.CLIPS)
    cv.clips_for(pick, v, cv.config(FakeSettings()), folder=tmp_path)
    assert len(post.calls) == len(cv.CLIPS)                         # kept on disk
    assert all(abs(len(a) / 48000 - 0.4) < 0.02 for a in got.values())


def test_settings_validate():
    assert speech_settings.DEFAULTS["voice"]["engine"] == "local"            # a local voice by default
    assert cv.VOICE.pick(cv.config(SimpleNamespace(get=lambda: {"voice": {}}))) is None
    assert speech_settings.validate("voice.engine", "this mac") == ("local", None)
    assert speech_settings.validate("voice.engine", "caramel") == ("local", None)       # saved before 19 Dec
    assert speech_settings.validate("voice.name", "caramel-2-male") == ("alba", None)
    assert speech_settings.validate("voice.engine", "cloud") == ("auto", None)
    assert speech_settings.validate("voice.engine", "elevenlabs")[1]
    assert speech_settings.validate("voice.cloud_model", "default") == ("", None)
    assert speech_settings.validate("voice.cloud_voice", "en-US-Grant:MAI-Voice-2.1-Flash")[1] is None
    assert speech_settings.validate("voice.cloud_voice", "bad voice; rm")[1]
    assert speech_settings.validate("voice.cloud_timeout_s", "0.2")[1]
