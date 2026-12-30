"""Nova's voice on this Mac (novakit/voice/speak/pocket.py): the text it is given, pauses, pieces, and a download
that has not finished. The network itself is faked: no weights, no GPU."""
import threading

import numpy as np
import pytest

from novakit.voice.speak import pocket


class Net:
    """80 ms frames, two for each word; remembers what it was asked."""
    def __init__(self):
        self.asked = []

    def prime(self, v):
        return v

    def frames(self, tokens, primed, longest, tail):
        self.asked.append((tokens, primed, longest, tail))
        for _ in range(2 * len(tokens)):
            yield np.full(1920, 0.1, dtype=np.float32)


def voice(tmp_path):
    v = pocket.PocketVoice(tmp_path)
    v.net, v.primed = Net(), {name: "M" if name == "javert" else "A" for name in pocket.VOICES}
    v.sp = type("SP", (), {"encode": staticmethod(lambda t, out_type: t.split())})
    return v


def test_text_is_given_the_way_the_model_learned_it():
    assert pocket.prepare("on it") == ("On it.", 5)
    assert pocket.prepare("here’s the plan for today,") == ("Here's the plan for today.", 3)
    assert pocket.prepare('she said "stop that now please!"')[0] == 'She said "stop that now please!"'


def test_whole_sentences_are_joined_up_to_the_limit():
    count = lambda s: len(s.split())
    assert pocket.sentences("Dr. Miller called. Call back? Yes.") == ["Dr. Miller called.", "Call back?", "Yes."]
    assert pocket.chunks("One two. Three four.", count) == ["One two. Three four."]
    long = " ".join(["word"] * 40) + "."
    assert pocket.chunks(f"{long} {long}", count) == [long, long]


def test_pieces_are_48_khz_and_the_first_is_short(tmp_path):
    v = voice(tmp_path)
    got = list(v.stream("One two three four five.", "javert"))
    assert [len(p) for p in got] == [3840, 3840, 7680, 7680, 7680, 7680]       # 80, 80, then 160 ms
    assert all(p.dtype == np.float32 for p in got) and v.net.asked[0][1] == "M"
    list(v.stream("Hello there.", "someone else"))
    assert v.net.asked[-1][1] == "A"                                            # unknown: the default voice


def test_silence_before_the_first_word_is_dropped():
    o, quiet, loud = pocket.Onset(), np.full(1920, 0.001, dtype=np.float32), np.full(1920, 0.1, dtype=np.float32)
    assert len(o.feed(quiet)) == 0 and len(o.feed(quiet)) == 0
    assert len(o.feed(loud)) == 960 + 1920 and len(o.feed(quiet)) == 1920       # 40 ms kept; later pauses stay


def test_a_line_that_never_ends_is_stopped(tmp_path):
    v = voice(tmp_path)
    v.net.frames = lambda *a: (np.full(1920, 0.1, dtype=np.float32) for _ in range(500))
    assert 1.5 < sum(len(p) for p in v.stream("Okay.")) / 48000 < 2.0


def test_pause_tags_are_silence_and_never_read(tmp_path):
    v = voice(tmp_path)
    got = list(v.stream("Done.<p:500> Next one.<p:99999>"))
    quiet = [len(p) / 48000 for p in got if not p.any()]
    assert quiet == [0.5, 3.0]
    assert [" ".join(a[0]) for a in v.net.asked] == ["Done.", "Next one."]


def test_two_sentences_at_once_do_not_mix(tmp_path):
    v, out = voice(tmp_path), {}
    def say(k, text):
        out[k] = sum(len(p) for p in v.stream(text))
    ts = [threading.Thread(target=say, args=(i, "a b c d e " * (i + 1))) for i in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert out == {i: 10 * (i + 1) * 3840 for i in range(3)}


def test_not_downloaded_yet_is_silent_then_works(tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(pocket, "log", said.append)
    v = pocket.PocketVoice(tmp_path)
    assert not v.ready and list(v.stream("Hello.")) == [] and list(v.stream("Hello.")) == []
    assert len(said) == 1 and "setup" in said[0]
    with pytest.raises(RuntimeError, match="not downloaded"):
        v.generate("Hello.")
    for name, f in pocket.FILES.items():
        with open(tmp_path / name, "wb") as h:
            h.truncate(f[3])
    assert v.ready


def test_the_rate_changes_are_clean_whatever_the_pieces():
    from novakit.voice.speak.resample import Resampler, to_16k
    tone = np.sin(2 * np.pi * 440 * np.arange(9600) / 24000).astype(np.float32)
    whole, pieces = Resampler(24000), Resampler(24000)
    a = whole.feed(tone)
    b = np.concatenate([pieces.feed(p) for p in np.split(tone, [3, 1923, 5000])])
    assert len(a) == 19200 and np.allclose(a, b, atol=1e-6)
    spectrum = np.abs(np.fft.rfft(a[2000:17000] * np.hanning(15000)))
    assert abs(np.argmax(spectrum) * 48000 / 15000 - 440) < 4
    assert spectrum[4000:].max() < spectrum.max() / 300                    # no mirror of the tone above 12 kHz
    assert len(to_16k(a)) == 6400
