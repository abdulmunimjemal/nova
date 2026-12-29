"""The turn check: the silence that ends a sentence follows the local model, and falls back to the usual one."""
import queue
import threading
import time
from types import SimpleNamespace
import numpy as np
import pytest
from novakit.app.transcribe import TranscribeMixin
from novakit.brain.decide import local, turn
from novakit.voice.listen import listener as L
from tests.test_local_decider import FakeBackend


class EndBackend(FakeBackend):
    def end_odds(self, tokens, cache, ends):
        said = "".join(chr(t) for t in cache + tokens).rsplit('"', 1)[1]
        return 0.9 if said == "Open Safari" else 0.001


def test_the_local_model_reads_the_sentence_without_its_full_stop(tmp_path):
    cfg = {"decider": {"mode": "off", "model": "test/fake-model", "intent": "live"}}
    d = local.LocalDecider(cfg, backend_factory=EndBackend, log_path=tmp_path / "s.jsonl")
    assert d.turn("open Safari.", timeout=10) == 0.9 and d.turn("What's the weather in.", timeout=10) == 0.001
    assert d.turn("", timeout=10) is None
    cfg["decider"]["intent"] = "off"
    assert d.turn("open Safari.", timeout=1) is None


@pytest.mark.parametrize("p, normal, ms", [(0.9, 500, 320), (0.45, 500, 500), (0.001, 500, 1200), (None, 500, 500),
                                           (0.9, 300, 300), (0.001, 2000, 2000)])
def test_silence(p, normal, ms):
    assert turn.silence_ms(p, normal) == ms


@pytest.mark.parametrize("p, sure, ms", [(0.9, 200, 200), (0.7, 200, 320), (0.9, 50, 150), (0.9, 900, 320),
                                         (0.2, 200, 1200)])
def test_a_sentence_surely_ended_ends_sooner_never_under_the_floor(p, sure, ms):
    assert turn.silence_ms(p, 500, sure) == ms           # 0.7: finished, not sure; a pause still waits longer


def frames_until_the_end(end_ms):
    """Speech, then silence: how many quiet frames the listener waits for, with this answer from the turn check."""
    mic = queue.Queue()
    for _ in range(30):
        mic.put(np.full(L.FRAME, 0.001, dtype=np.float32))
    audio = SimpleNamespace(mic=mic, speaking=False, drain_mic=lambda: None)
    lis = L.Listener(audio, queue.Queue(), SimpleNamespace(level=lambda v: None), 0.5)
    lis.set_end_of_speech(0.5, 0.19)
    answered = threading.Event()
    lis.early = lambda a: "open Safari"
    lis.turn = lambda t: answered.set() or end_ms
    threading.Thread(target=lis.run, daemon=True).start()
    for _ in range(20):
        mic.put(np.full(L.FRAME, 0.1, dtype=np.float32))
    for n in range(1, 80):
        mic.put(np.zeros(L.FRAME, dtype=np.float32))
        if n == lis.early_frames:
            answered.wait(2)
        t = time.time() + 1
        while not mic.empty() and time.time() < t:
            time.sleep(0.001)
        time.sleep(0.003)
        if not lis.events.empty():
            spec = lis.events.get()[3]
            assert spec["text"] == "open Safari" and spec["utt"] == 0
            return n
    raise AssertionError("the sentence never ended")


@pytest.mark.parametrize("end_ms, frames", [(320, 10), (None, 16), (1200, 38)])
def test_the_listener_waits_as_long_as_the_turn_check_says(end_ms, frames):
    assert frames <= frames_until_the_end(end_ms) <= frames + 1


def test_words_that_cannot_end_a_sentence_ask_the_local_model_nothing_yet():
    asked, p = [], {"v": 0.1}
    n = SimpleNamespace(_settings=lambda: SimpleNamespace(get=lambda: {"speech": {"turn": "model"}}),
                        awake_until=float("inf"), triage=lambda t, awake: asked.append(t),
                        decider=SimpleNamespace(turn=lambda t: p["v"]))
    TranscribeMixin._turn_silence(n, "open the")
    p["v"] = 0.9
    TranscribeMixin._turn_silence(n, "open the budget file")
    assert asked == ["open the budget file"]


def test_a_bare_wake_word_keeps_the_usual_silence():
    asked = []
    n = SimpleNamespace(_settings=lambda: SimpleNamespace(get=lambda: {"speech": {"turn": "model"}}), awake_until=0,
                        triage=lambda t, awake: None, decider=SimpleNamespace(turn=lambda t: asked.append(t) or 0.9))
    silence = TranscribeMixin._turn_silence
    assert silence(n, "Hey Nova.") is None and asked == []
    assert silence(n, "Hey Nova, open Safari.") == 200 and asked == ["open Safari."]   # sure: the shorter silence
    n._settings = lambda: SimpleNamespace(get=lambda: {"speech": {"turn": "silence"}})
    assert silence(n, "Open Safari.") is None


def test_the_time_of_a_turn_is_split_into_its_steps():
    from novakit.app.conversation import stage_line
    result = {"request_at": 10.3, "first_token_at": 11.5}
    line = stage_line(10.0, {"checked": 10.1, "end_ms": 320}, result, 11.6)
    assert "silence 320, hearing and checks 100, screen and context 200, model 1200, voice 100" in line
    assert stage_line(10.0, {"checked": 10.1}, result, None) == "" and stage_line(10.0, None, {}, 11) == ""

