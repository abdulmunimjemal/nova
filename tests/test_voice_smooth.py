"""The voice never runs dry mid-sentence, even when this Mac makes speech slower than real time: a fake voice at a set
speed through Nova's real speaking loop, with a playback clock."""
import queue
import threading
import time
from collections import deque

import numpy as np
import pytest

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
        self.first = self.first or now
        self.end = max(now, self.end or now) + len(a) / SR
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
@pytest.mark.parametrize("speed, learned", [(0.6, 0.6), (0.5, 1.4), (4.0, 2.2)])
def test_the_voice_never_stutters_whatever_the_speed(tmp_path, monkeypatch, speed, learned):
    n, gaps, first = speak(tmp_path, monkeypatch, speed=speed, learned=learned,
                           text="Lisbon is very pleasant in December, with mild temperatures.")
    assert sum(gaps) < 0.1, gaps
