"""Speech starts on the first clause and the next sentence is made while the current one plays: a fake voice (made
at a set speed) and a fake speaker clock through Nova's real speaking loop. Nothing real is played or loaded."""
import queue
import threading
import time
from collections import deque

import numpy as np
import pytest

from novakit.brain.brain import clause_parts
from novakit.voice.speak import cloud as cloud_voice
from novakit.voice.speak import player
from novakit.voice.speak.lookahead import Lookahead
from tests.test_speech_port import bare_nova
from tests.test_voice_smooth import Clock, PIECE, SR


def fake_voice(speed, calls=None, startup=0.0):
    def make(text):
        if calls is not None:
            calls.append((text, time.perf_counter()))
        time.sleep(startup)
        seconds = 0.068 * len(text) + 0.2
        for _ in range(int(seconds * SR / PIECE)):
            time.sleep(PIECE / SR / speed)
            yield np.full(PIECE, 0.1, dtype=np.float32)
    return make


def nova(tmp_path, monkeypatch, make, learned=2.0):
    monkeypatch.setattr(cloud_voice.paths, "DATA", tmp_path)
    n = bare_nova(tmp_path)
    n.audio = Clock()
    n.recent_said = deque(maxlen=8)
    n.hush, n.wiring, n.first_audio_at, n.ui_state = threading.Event(), None, None, "listening"
    n._force_replies = True
    n.acked_this_turn = False
    n._tts_speeds, n._tts_speed_key, n._tts_speed = {"local": learned}, "local", learned
    n._tts_stream = make
    return n


def test_the_next_text_is_made_while_the_current_one_is_still_being_read():
    calls = []
    look = Lookahead(fake_voice(50.0, calls), lambda: False, depth=2)
    first, second = look.submit("First one here."), look.submit("Second one there.")
    got = next(first.pieces())                  # the player has taken one piece of the first; the rest waits
    assert got[1].shape == (PIECE,)
    deadline = time.perf_counter() + 2
    while len(calls) < 2 and time.perf_counter() < deadline:
        time.sleep(0.01)
    assert [c[0] for c in calls] == ["First one here.", "Second one there."]
    assert second.done_at or list(second.pieces())
    look.close()


def test_the_worker_stops_making_speech_at_once_when_told_to_stop():
    stop, made = threading.Event(), []

    def slow(text):
        for _ in range(100):
            time.sleep(0.01)
            made.append(1)
            yield np.zeros(10, dtype=np.float32)
    look = Lookahead(slow, stop.is_set)
    job = look.submit("A long sentence that goes on.")
    next(job.pieces())
    stop.set()
    assert list(job.pieces()) is not None       # ends, does not hang
    time.sleep(0.1)
    n = len(made)
    time.sleep(0.1)
    assert len(made) == n and n < 20
    look.close()


@pytest.mark.realtime
def test_no_gap_between_sentences_when_the_voice_is_faster_than_the_speaker(tmp_path, monkeypatch):
    n = nova(tmp_path, monkeypatch, fake_voice(3.0, startup=0.15))
    q = queue.Queue()
    for s in ("Lisbon is very pleasant in December.", "Expect mild sun and a light breeze.",
              "Bring a jacket for the evening."):
        q.put(s)
    q.put(None)
    n.speak_stream(q, threading.Event())
    assert sum(n.audio.gaps) < 0.05, n.audio.gaps


@pytest.mark.realtime
def test_the_gap_between_sentences_is_logged(tmp_path, monkeypatch):
    lines = []
    monkeypatch.setattr(player, "log", lines.append)
    n = nova(tmp_path, monkeypatch, fake_voice(4.0))
    q = queue.Queue()
    q.put("Lisbon is very pleasant in December.")
    q.put("Expect mild sun and a light breeze.")
    q.put(None)
    n.speak_stream(q, threading.Event())
    assert sum("speech gap between sentences" in line for line in lines) == 1


@pytest.mark.realtime
def test_stop_interrupts_speaking_at_once_and_no_more_is_made(tmp_path, monkeypatch):
    calls = []
    n = nova(tmp_path, monkeypatch, fake_voice(1.0, calls))
    q = queue.Queue()
    for s in ("This sentence goes on for quite a while yet.", "And a second one follows it.",
              "And a third one after that."):
        q.put(s)
    q.put(None)
    done = {}
    t0 = time.perf_counter()

    def run():
        done["r"] = n.speak_stream(q, threading.Event())
        done["t"] = time.perf_counter() - t0
    th = threading.Thread(target=run)
    th.start()
    time.sleep(0.4)
    n.interrupt.set()
    th.join(3)
    assert not th.is_alive()
    assert done["t"] < 1.0 and done["r"][1] is True
    made = len(calls)
    time.sleep(0.3)
    assert len(calls) == made


def test_clauses_split_by_punctuation_and_length_only():
    assert clause_parts("Sure, I can do that for you, give me one more moment") == \
        ["Sure, I can do that for you,", "give me one more moment"]
    assert clause_parts("Okay, so the plan is simple and short") == ["Okay, so the plan is simple and short"]
    long = "The forecast for tomorrow in Porto looks sunny and warm, with a light wind from the west later on."
    assert clause_parts(long, 45)[0].endswith("warm,")
    short_later = "Yes, that works fine and I will do it right now."
    assert clause_parts(short_later, 45) == [short_later]
    assert clause_parts("One sentence. Another one is coming") == ["One sentence.", "Another one is coming"]


def test_a_voice_that_never_reports_played_does_not_hold_nova_forever(tmp_path, monkeypatch):
    """The audio helper died after the sound was queued: nothing will ever say it played. Nova waits as long as
    the sound lasts, plus a little, and goes on (once it waited all night)."""
    monkeypatch.setattr(player, "PLAYED_LATE_S", 0.2)
    n = nova(tmp_path, monkeypatch, fake_voice(3.0, startup=0.0))
    n.audio.on_played = None
    monkeypatch.setattr(type(n.audio), "speaking", property(lambda self: True), raising=False)  # never reported played
    q = queue.Queue()
    q.put("It is time.")
    q.put(None)
    t0 = time.perf_counter()
    n.speak_stream(q, threading.Event())
    assert time.perf_counter() - t0 < 5.0


@pytest.mark.parametrize("speed, learned", [(1.5, 2.0), (0.6, 0.6)])     # playing piece by piece, and still holding
def test_nothing_more_is_queued_once_the_user_starts_talking(tmp_path, monkeypatch, speed, learned):
    n = nova(tmp_path, monkeypatch, fake_voice(speed), learned=learned)
    after, real = [], n.audio.play

    def play(a):
        if n.hush.is_set():
            after.append(len(a))
        return real(a)
    n.audio.play = play

    def barge():                                  # what _barge_in does
        n.hush.set()
        n.audio.flush()
    threading.Timer(0.5, barge).start()
    q = queue.Queue()
    q.put("This sentence goes on for quite a while and then some more words.")
    q.put(None)
    n.speak_stream(q, threading.Event())
    assert n.hush.is_set() and not after


def test_a_failure_while_taking_sentences_in_ends_the_reply(tmp_path, monkeypatch):
    def bad(s):
        raise ValueError("anything raising on the intake thread")
    lines = []
    monkeypatch.setattr(player, "clean_for_speech", bad)
    monkeypatch.setattr(player, "log", lines.append)
    n = nova(tmp_path, monkeypatch, fake_voice(5.0))
    q = queue.Queue()
    q.put("Hello.")
    q.put(None)
    th = threading.Thread(target=n.speak_stream, args=(q, threading.Event()), daemon=True)
    th.start()
    th.join(3)
    stuck = th.is_alive()
    n.interrupt.set()
    assert not stuck and any("ValueError" in line for line in lines)


def test_a_line_of_nova_s_own_is_heard_after_a_barge_in(tmp_path, monkeypatch):
    """A timer or "Done." outside a model round: the hush of an earlier interruption is over once they stop talking."""
    n = nova(tmp_path, monkeypatch, fake_voice(20.0))
    queued, real = [], n.audio.play
    n.audio.play = lambda a: queued.append(len(a)) or real(a)
    n.hush.set()
    n.listener.in_speech = True                    # still talking: stay quiet
    n._say("Your tea is ready.")
    assert not queued
    n.listener.in_speech = False
    n._say("Your tea is ready.")
    assert queued and not n.hush.is_set()


def test_a_voice_that_fails_on_one_sentence_does_not_end_the_reply(tmp_path, monkeypatch):
    """A failure inside the voice skips that sentence; the next one still plays (it once could end Nova)."""
    good = fake_voice(3.0, startup=0.0)

    def make(text):
        if "broken" in text:
            raise RuntimeError("voice model failed")
        return good(text)
    n = nova(tmp_path, monkeypatch, make)
    q = queue.Queue()
    for s in ("This one is broken.", "This one plays."):
        q.put(s)
    q.put(None)
    n.speak_stream(q, threading.Event())
    assert n.audio.first is not None                         # the second sentence reached the speaker
