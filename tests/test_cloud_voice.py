"""The cloud voice (novakit/voice/speak/cloud.py) with a fake HTTP post: audio parsing, and falling back to this
Mac's voice when the cloud fails, then trying again. No network, no keys."""
import struct
from types import SimpleNamespace

import numpy as np

from novakit.voice.speak import cloud as cv

CFG = SimpleNamespace(get=lambda: {"voice": {"engine": "auto", "cloud_retry_s": 60}})


def tone(secs=0.5, rate=24000):
    return (0.3 * np.sin(2 * np.pi * 220 * np.arange(int(secs * rate)) / rate) * 32767).astype("<i2").tobytes()


def chunked(b, n=1001):                 # odd sizes: half samples across chunk edges
    return [b[i:i + n] for i in range(0, len(b), n)]


def post(ctype="audio/pcm;rate=24000", error=None):
    def send(url, key, body, timeout_s):
        if error:
            raise error
        return ctype, iter(chunked(tone()))
    return send


def keys(have=True):
    return cv.Keys(lookup=lambda v: "k" if have else "")


def nova_for(v, problems):
    n = SimpleNamespace(_settings=lambda: CFG, _clips_busy=True, problem=lambda k, m: problems.append(m))
    pick = v.pick(cv.config(CFG))
    n._clips_for = pick.ident if pick else None
    return n


def test_audio_comes_as_48k_pieces_and_a_wav_header_sets_the_rate():
    v, problems = cv.CloudVoice(keys(), post()), []
    out = list(cv.speak(nova_for(v, problems), "hi", v))
    assert abs(sum(len(p) for p in out) - 0.5 * 48000) < 200 and problems[-1] is None
    pcm = tone(0.25, 16000)
    wav = (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
           + b"data" + struct.pack("<I", len(pcm)))
    assert abs(sum(len(p) for p in cv.pcm_pieces(chunked(wav + pcm, 30), 24000)) - 0.25 * 48000) < 200


def test_no_key_or_wrong_audio_falls_back_to_this_macs_voice():
    assert cv.CloudVoice(keys(False), post()).pick(cv.config(CFG)) is None
    v, problems = cv.CloudVoice(keys(), post(ctype="audio/mpeg")), []
    assert list(cv.speak(nova_for(v, problems), "hi", v)) == [] and "audio/mpeg" in problems[-1]


def test_a_failure_rests_the_cloud_then_tries_again():
    clock = {"t": 0.0}
    v, problems = cv.CloudVoice(keys(), post(error=cv.CloudVoiceError("HTTP 500", 500)), clock=lambda: clock["t"]), []
    assert list(cv.speak(nova_for(v, problems), "hi", v)) == [] and "HTTP 500" in problems[-1]
    assert v.pick(cv.config(CFG)) is None
    clock["t"] = 61
    assert v.pick(cv.config(CFG)) is not None


def test_a_refused_key_rests_and_the_key_is_read_again():
    clock, reads = {"t": 0.0}, []
    k = cv.Keys(lookup=lambda v: reads.append(v) or "k", clock=lambda: clock["t"])
    v = cv.CloudVoice(k, post(), clock=lambda: clock["t"])
    v.failed(v.pick(cv.config(CFG)), cv.CloudVoiceError("HTTP 401", 401), cv.config(CFG))
    clock["t"] = 120
    assert v.pick(cv.config(CFG)) is None
    clock["t"] = cv.AUTH_RETRY_S + 1
    assert v.pick(cv.config(CFG)) is not None and len(reads) == 2
