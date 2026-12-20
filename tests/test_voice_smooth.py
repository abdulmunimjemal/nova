"""The voice never runs dry mid-sentence, even when this Mac makes speech slower than real time (a busy Mac
measured 0.5x on 17 Dec): a fake voice at a set speed through Nova's real speaking loop, with a playback clock."""
import queue
import threading
import time
from collections import deque

import numpy as np
import pytest

from novakit.voice.speak import player
from novakit.voice.speak import cloud as cloud_voice
from tests.test_speech_port import bare_nova

SR, PIECE = 48000, 3840            # 80 ms pieces


class Clock:
    """Plays pieces back to back from the moment each arrives; records every silence between two pieces."""
    def __init__(self):
        self.end, self.gaps, self.first, self.speaking, self.flushed, self.on_played = None, [], None, False, 0, None

    def play(self, a):
        now = time.perf_counter()
        if self.end is not None and now > self.end + 0.01:
            self.gaps.append(now - self.end)
        start = max(now, self.end or now)
        self.first = self.first or now
        self.end = start + len(a) / SR
        return id(a)

    def flush(self):
        self.flushed += 1


def speak(tmp_path, monkeypatch, speed, learned, text="Tomorrow in Porto expect sun."):
    monkeypatch.setattr(cloud_voice.paths, "DATA", tmp_path)
    n = bare_nova(tmp_path)
    n.audio = Clock()
    n.recent_said = deque(maxlen=8)
    n.hush, n.wiring, n.first_audio_at, n.ui_state = threading.Event(), None, None, "listening"
    n._force_replies = True
    n._tts_speeds, n._tts_speed_key, n._tts_speed = {"local": learned}, "local", learned
    seconds = 0.068 * len(text) + 0.2

    def fake(s):
        for _ in range(int(seconds * SR / PIECE)):
            time.sleep(PIECE / SR / speed)
            yield np.full(PIECE, 0.1, dtype=np.float32)
    n._tts_stream = fake
    q = queue.Queue()
    q.put(text)
    q.put(None)
    t0 = time.perf_counter()
    n.speak_stream(q, threading.Event())
    return n, n.audio.gaps, n.audio.first - t0


@pytest.mark.realtime
def test_a_slow_voice_holds_back_enough_and_never_stutters(tmp_path, monkeypatch):
    n, gaps, first = speak(tmp_path, monkeypatch, speed=0.6, learned=0.6)
    assert sum(gaps) < 0.05, gaps
    assert first < 2.4                                   # held under half the sentence's making time, no more


@pytest.mark.realtime
def test_slower_than_learned_recovers_with_one_pause_not_a_stutter(tmp_path, monkeypatch):
    n, gaps, first = speak(tmp_path, monkeypatch, speed=0.5, learned=1.1)
    assert len(gaps) <= 2, gaps                          # it re-holds once instead of stuttering every piece
    assert abs(n._tts_speed - 1.1) > 0.1                 # and learns the real speed
    assert cloud_voice._saved_speed() == round(n._tts_speed, 3)


@pytest.mark.realtime
def test_a_busy_mac_never_plays_a_syllable_then_stalls(tmp_path, monkeypatch):
    # 17 Dec live: learned 1.4x from a quiet moment, 0.5x during the reply: "Du..." then 3 s of silence
    n, gaps, first = speak(tmp_path, monkeypatch, speed=0.5, learned=1.4,
                           text="Lisbon is very pleasant in December, with mild temperatures.")
    assert sum(gaps) < 0.1, gaps                         # measured on the first two pieces, held for that


@pytest.mark.realtime
def test_a_fast_voice_starts_at_once(tmp_path, monkeypatch):
    n, gaps, first = speak(tmp_path, monkeypatch, speed=4.0, learned=2.2)
    assert sum(gaps) < 0.05 and first < 0.5


def test_hold_needed():
    assert player.hold_needed(4.0, 2.0) == 0.15
    assert abs(player.hold_needed(4.0, 0.5) - (4.0 * 0.55 + 0.15)) < 1e-9


def test_short_comma_tails_stay_with_their_clause():
    from novakit.brain.brain import first_clause_parts as f
    assert f("I'm not tied to Python, Sam. If you") == ["I'm not tied to Python, Sam.", "If you"]
    assert f("I'm not tied to Python, Ab") == ["I'm not tied to Python, Ab"]           # wait for the rest
    assert f("Tomorrow in Porto, you can expect a pleasant day with")[0] == "Tomorrow in Porto,"
    assert f("Sure. Here it") == ["Sure.", "Here it"]


def test_the_mascot_never_draws_at_every_screen_refresh():
    from pathlib import Path
    html = (Path(player.__file__).parents[2] / "ui" / "overlay" / "nova.html").read_text()
    assert "minGap" in html and "requestAnimationFrame(frame); return;" in html


def test_voice_output_setting_reaches_the_audio_helper(monkeypatch):
    from novakit.settings import _validate
    from novakit.voice.listen import audio_io
    assert _validate("voice.output", "natural") == ("clean", None) and _validate("voice.output", "loud")[1]
    seen = {}

    class P:
        pid, stdout, stderr = 1, None, None
        def poll(self): return None
    monkeypatch.setattr(audio_io.subprocess, "Popen", lambda argv, **kw: (seen.update(kw["env"]), P())[1])
    monkeypatch.setattr(audio_io.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda s: None})())
    a = audio_io.AudioIO.__new__(audio_io.AudioIO)
    a.echo_cancel, a.mic_choice, a._mic_failed, a.output = True, "", False, "clean"
    a._spawn()
    assert seen["NOVA_OUTPUT"] == "clean"
