"""Stop works every time: anywhere in what was heard, through Nova's own voice, and nothing is said after it.
The long transcripts are shaped like the session of 19 Dec, where five stops in a row were added to the task."""
from novakit.voice.listen import own_voice

SAID = ["I haven't won a round yet.", "The score is two ties and no wins.",
        "Tell me to go back to Chrome and I'll pick it up from there.", "Chrome is back in front,",
        "and the score now reads two ties, three ties in total.",
        "I'll say the score as it stands: the game is still in progress, and I haven't won a round yet."]
MIXED = ("No, leave the top menu alone, it is the wrong one. Try pressing the blue. Stop. Go to sleep. The "
         "score is two ties and no win. Tell me to go back to Chrome and I'll pick it up from there. Go to sleep. Go "
         "to sleep. Chrome is back to score now reads two ties. Stop. The game is still in progress. Stop.")


def test_novas_own_sentences_are_left_out_of_an_order():
    left = own_voice.without_own(MIXED, SAID)
    assert "pick it up from there" not in left and "the wrong one" in left and "Go to sleep" in left


def test_nova_never_answers_itself():
    assert own_voice.own_share("I've stopped.", ["I've stopped, as you asked."]) == 1.0
    assert own_voice.own_share("Stopped after 40 round.", ["I stopped after forty rounds without finishing."]) == 1.0
    assert own_voice.own_share("open the second one", ["Do you want the first one or the second one?"]) < 0.8


def test_the_users_own_words_stay():
    assert own_voice.without_own("What about the other game?", SAID) == "What about the other game?"


def test_work_goes_on_while_nova_talks(tmp_path, monkeypatch):
    """A reply that goes on to act does not wait for its own words to finish playing."""
    import queue
    import threading
    import time

    from tests.test_voice_smooth import speak
    n, _, _ = speak(tmp_path, monkeypatch, speed=20, learned=20, text="On it.")
    n.audio.speaking = True                             # the last words are still playing
    q = queue.Queue()
    q.put("Opening it now.")
    q.put(None)
    t0 = time.monotonic()
    said, cut = n.speak_stream(q, threading.Event(), wait=lambda: False)
    assert time.monotonic() - t0 < 0.5 and said == "Opening it now." and not cut
