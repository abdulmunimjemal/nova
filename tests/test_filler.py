"""The short word said while the reply is on its way fits the request, judged only from what the model on this Mac
already said about this turn. No model, no sound, no Mac."""
import threading
import time

import pytest

from novakit.app import conversation
from novakit.brain.decide.local import StepAsk
from novakit.brain.decide.road import Ask
from novakit.voice.speak import cloud


def step(talk=0.1, do=None, show=0.0, to_me=1.0):
    return {"talk": talk, "do": do, "show": show, "to_me": to_me}


@pytest.mark.parametrize("got, road, want", [
    (step(talk=0.9), "quick", None),                          # thanks, small talk
    (step(talk=0.9), "normal", None),                         # a fact or a chat
    (step(talk=0.9), None, None),
    (step(talk=0.9), "hard", "thinking"),                     # only an answer, but one to work out
    (step(do=("step", ())), "normal", "doing"),
    (step(do=("step", ())), None, "doing"),
    (step(), "quick", "doing"),
    (step(), "normal", "thinking"),
    (step(), "hard", "thinking"),
    (step(talk=0.9, show=0.9), "normal", "thinking"),         # wants to be shown: not mere talk
    (step(), None, None),                                     # the road is not in
    (step(to_me=0.2), "quick", None),                         # said to somebody else
    (None, "hard", None),                                     # the step is not in
])
def test_each_judgment_gives_its_group_or_none(got, road, want):
    assert conversation.filler_purpose(got, road) == want


def nova(wake_named=False):
    n = conversation.ConversationMixin.__new__(conversation.ConversationMixin)
    n.played = []
    n.audio = type("Audio", (), {"play": lambda _self, clip: n.played.append(clip)})()
    n.interrupt, n.hush = threading.Event(), threading.Event()
    n.wake_named = wake_named
    cloud.put_clips(n, {k: k for k, _text in cloud.CLIPS})     # the audio of a clip is its key here
    return n


def asks(got=None, road=None):
    s, r = StepAsk("words", "App"), Ask("words")
    if got is not None:
        s.result = got
        s.done.set()
    if road is not None:
        r.answer({"road": road})
    return s, r


def turn(n, judging, ago=1.0):
    n.first_audio_at, n.acked_this_turn, n._judging = None, False, judging
    before = set(threading.enumerate())
    n._start_filler(time.perf_counter() - ago)
    for t in set(threading.enumerate()) - before:
        t.join(5)
    return n.played


def test_a_thing_to_do_and_a_thing_to_think_about_get_their_own_words():
    assert turn(nova(), asks(step(), "quick"))[0] in cloud.FILLERS["doing"]
    assert turn(nova(), asks(step(), "hard"))[0] in cloud.FILLERS["thinking"]
    assert turn(nova(), asks(step(talk=0.9), "normal")) == []


@pytest.mark.parametrize("judging", [None, (None, None), asks(), asks(road="hard")])
def test_nothing_is_said_when_the_judgments_are_late(judging):
    n = nova()
    assert turn(n, judging) == [] and not n.acked_this_turn and n.first_audio_at is None


def test_called_by_name_it_speaks_as_soon_as_it_is_judged():
    n = nova(wake_named=True)
    s, r = asks(road="quick")

    def answer():
        s.result = step()
        s.done.set()
    threading.Timer(0.02, answer).start()
    t0 = time.perf_counter()
    assert len(turn(n, (s, r), ago=0.0)) == 1 and time.perf_counter() - t0 < conversation.FILLER_AFTER_S


def test_judgments_belong_to_one_turn():
    n = nova()
    turn(n, asks(step(), "quick"))
    n.first_audio_at, n.acked_this_turn = None, False
    n._start_filler(time.perf_counter() - 1)
    time.sleep(0.05)
    assert len(n.played) == 1


def test_the_same_word_is_never_said_twice_in_a_row():
    n = nova()
    for _ in range(30):
        turn(n, asks(step(), "quick"))
    assert len(n.played) == 30 and all(a != b for a, b in zip(n.played, n.played[1:]))
    assert set(n.played) == set(cloud.FILLERS["doing"])


def test_every_grouped_clip_is_made():
    keys = {k for k, _text in cloud.CLIPS}
    assert all(set(group) <= keys for group in cloud.FILLERS.values())
    assert not {"f_right", "f_okay"} & keys
