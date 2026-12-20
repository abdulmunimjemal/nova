"""Work that begins while the user is still talking: what starts, what waits, and when Nova talks."""
import queue
import threading
import time
from types import SimpleNamespace
import pytest
from novakit.app import ahead
from novakit.app.runtime import Nova
from novakit.voice.listen import clauses


def whole(*texts):
    """A local model that hears only these as a sentence that could have ended."""
    return SimpleNamespace(turn=lambda t: 0.9 if t.lower() in {x.lower() for x in texts} else 0.001)


@pytest.fixture
def nova():
    n = Nova.__new__(Nova)
    n.listener = SimpleNamespace(utt=4, in_speech=True, ptt_active=False)
    n.events, n.injected, n.inject_lock = queue.Queue(), [], threading.Lock()
    n.interrupt, n.busy, n.awake_until = threading.Event(), False, time.time() + 60
    n.voiceid = None
    n.audio = SimpleNamespace(speaking=False, helper_pid=lambda: 0)
    n.brain = SimpleNamespace(hearing=SimpleNamespace(apply=lambda t: t), archive=lambda *a: None, settings={})
    n._is_echo = lambda t: False
    n._intent_ask = lambda *a, **k: (None, {})
    n.decider = whole("open Safari", "open Safari and then check my email",
                      "open Safari and then check my email and tell me what is urgent")
    return n


def end_sentence(n, text):
    """The user stops: the listener hands over the finished sentence."""
    spec = {"done": threading.Event(), "text": text, "utt": n.listener.utt}
    spec["done"].set()
    n.listener.utt, n.listener.in_speech = n.listener.utt + 1, False
    return spec


def side(n, spec):
    n._side_speech(None, spec)
    n.settle(spec)


def test_tasks_begin_one_by_one_and_the_end_brings_only_the_rest(nova):
    nova.begin_ahead("open", named=True)
    assert nova.events.empty()
    nova.begin_ahead("open Safari and", named=True)                        # one whole task: at once
    kind, audio, _, spec = nova.events.get_nowait()
    assert (kind, audio, spec["text"], spec["ahead"]) == ("speech", None, "Hey Nova, open Safari", True)
    nova.begin_ahead("open Safari and then check my email and tell me", named=True)
    nova.begin_ahead("open Safari and then check my email and tell me what", named=True)     # nothing new
    assert nova.injected == ["and then check my email"] and nova.events.empty()
    side(nova, end_sentence(nova, "Hey Nova, open Safari and then check my email and tell me what is urgent."))
    assert nova.injected == ["and then check my email", "and tell me what is urgent."]


def test_without_the_local_model_nothing_begins_early(nova):
    for d in (None, SimpleNamespace(turn=lambda t: None)):
        nova.decider = d
        nova.begin_ahead("open Safari and then check my email", named=True)
        assert nova.events.empty() and nova._ahead is None


def test_few_questions_to_the_local_model(nova):
    asked = []
    nova.decider = SimpleNamespace(turn=lambda t: asked.append(t) or 0.0)
    nova.begin_ahead(" ".join(f"word{i}" for i in range(40)), named=True)
    assert len(asked) == clauses.MAX_CUTS and asked[0].endswith("word39")


def test_after_a_part_that_came_to_nothing_the_whole_sentence_is_awaited(nova):
    nova.begin_ahead("open Safari", named=True)
    nova.events.get_nowait()
    nova._ahead_running = ""                     # not a request yet, said the model
    nova.begin_ahead("open Safari and then check my email", named=True)
    assert nova.events.empty()                   # not asked again at every word
    whole = "open Safari and then check my email"
    assert nova.rest_of({"utt": nova.listener.utt}, whole) == whole


def test_nothing_begins_for_an_older_task_or_a_finished_sentence(nova):
    nova.busy = True
    nova.begin_ahead("open Safari and then check my email", named=False)
    nova.busy = False
    end_sentence(nova, "")
    nova.begin_ahead("open Safari and then check my email", named=False)
    assert nova.events.empty() and not nova.injected and nova._ahead is None


def test_a_sentence_begun_and_finished_while_nothing_runs_any_more(nova):
    nova.begin_ahead("open Safari and then check my email", named=False)
    nova.events.get_nowait()
    nova._ahead_running, nova._ahead["ran"] = "running", True
    nova.between_events()                        # the first part is done, the main loop is free
    spec = end_sentence(nova, "Open Safari and then check my email.")
    assert nova.rest_of(spec, spec["text"]) == ""
    nova._ahead["text"] = "open Safari"
    assert nova.rest_of(spec, spec["text"]) == "and then check my email."
    assert nova.rest_of({"utt": 9}, "Open Safari.") == "Open Safari."      # said again later: a new request
    assert nova.rest_of(None, "Open Safari.") == "Open Safari."


def test_words_too_late_for_the_task_become_a_request(nova):
    nova.injected = ["and close it"]
    nova.between_events()
    assert nova.events.get_nowait()[3]["text"] == "and close it" and nova.injected == []


def held(nova, *sentences, stop_reason="end_turn"):
    nova._ahead = {"utt": 4, "text": "open Safari", "named": True, "ran": True, "settled": False, "parts": []}
    q = queue.Queue()
    for s in (*sentences, None):
        q.put(s)
    return ahead.HeldQueue(nova, q, {"message": SimpleNamespace(stop_reason=stop_reason)})


def read(q):
    out = []
    while (s := q.get()) is not None:
        out.append(s)
    return out


def test_the_answer_waits_for_the_end_of_the_sentence(nova):
    q, got = held(nova, "It is open.", "Anything else."), []
    t = threading.Thread(target=lambda: got.extend(read(q)))
    t.start()
    time.sleep(0.15)
    assert got == [] and t.is_alive()
    side(nova, end_sentence(nova, "Open Safari."))
    t.join(3)
    assert got == ["It is open.", "Anything else."] and not nova.unsaid


def test_the_answer_is_dropped_when_more_came(nova):
    q = held(nova, "It is open.")
    nova.busy = True
    side(nova, end_sentence(nova, "Open Safari and read the first story."))
    nova.listener.in_speech, nova.listener.utt = True, 4                # as at the moment the round began
    nova._ahead["settled"] = False
    threading.Timer(0.1, lambda: (nova._ahead.update(settled=True))).start()
    assert read(q) == [] and nova.unsaid and nova.injected == ["and read the first story."]


def test_tools_never_wait_for_the_end_of_the_sentence(nova):
    q = held(nova, "On it, one moment.", stop_reason="tool_use")
    t0 = time.monotonic()
    assert read(q) == [] and time.monotonic() - t0 < 0.5 and not nova.unsaid


def test_a_stop_ends_the_wait(nova):
    q = held(nova, "It is open.")
    threading.Timer(0.1, nova.interrupt.set).start()
    t0 = time.monotonic()
    read(q)
    assert time.monotonic() - t0 < 1


def test_the_models_stream_writes_to_the_held_queue_itself(nova):
    """The stream is given the same object the speaker reads: what it writes must come out (it once hung here)."""
    q, got = held(nova), []
    q.source = queue.Queue()
    reader = threading.Thread(target=lambda: got.extend(read(q)), daemon=True)
    reader.start()
    for s in ("It is open.", None):
        q.put(s)
    side(nova, end_sentence(nova, "Open Safari."))
    reader.join(3)
    assert got == ["It is open."] and not reader.is_alive()


def test_an_answer_waits_for_words_that_are_still_being_read(nova):
    """The user has stopped, but what they said last is not read yet: the answer to the first part is not spoken."""
    q = held(nova, "It is open.")
    spec = end_sentence(nova, "Open Safari and read the first story.")
    assert nova.holding() and not nova.talking_ahead()
    nova.busy = True
    threading.Timer(0.1, lambda: side(nova, spec)).start()
    assert read(q) == [] and nova.unsaid and nova.injected == ["and read the first story."]


def test_a_part_that_came_to_nothing_is_asked_again_whole(nova):
    nova.begin_ahead("open Safari and then check my email", named=True)
    nova.events.get_nowait()
    nova._ahead_running, nova._ahead["ran"] = "running", True
    nova.ahead_failed()                          # no answer from the model
    spec = end_sentence(nova, "Open Safari and then check my email.")
    side(nova, spec)                             # the end came while that turn was still closing
    nova.between_events()
    again = nova.events.get_nowait()[3]
    assert again["text"] == "Hey Nova, Open Safari and then check my email." and not nova.injected


def test_nothing_begins_early_while_they_dictate_to_another_app(nova):
    nova.other_listener = lambda: "Notes"
    nova.begin_ahead("open Safari and then check my email", named=False)
    assert nova.events.empty()
    nova.begin_ahead("open Safari and then check my email", named=True)       # Nova's name: for Nova
    assert not nova.events.empty()


def test_a_dropped_part_is_not_cut_from_the_sentence(nova):
    nova.begin_ahead("open Safari and then check my email", named=False)
    nova.events.get_nowait()
    nova._ahead_running = "running"              # not for Nova, or not the user's voice: never taken on
    nova.between_events()
    spec = end_sentence(nova, "Open Safari and then check my email.")
    assert nova.rest_of(spec, spec["text"]) == spec["text"]


def test_a_word_heard_differently_at_the_end_is_told_to_the_model(nova):
    nova._ahead = {"utt": 4, "text": "play some jazz music", "named": True, "ran": True, "settled": False, "parts": []}
    spec = end_sentence(nova, "Play some rock music and open Notes.")
    said = nova.rest_of(spec, spec["text"])
    assert said.startswith("Play some rock music and open Notes.") and "jazz" in said


def lasting(nova):
    nova._ahead = {"utt": 4, "text": "send it", "named": True, "ran": True, "settled": False, "parts": []}
    got = []
    t = threading.Thread(target=lambda: got.append(nova.until_they_stop()))
    t.start()
    time.sleep(0.12)
    assert t.is_alive()                          # still talking: it waits
    return t, got


def test_what_cannot_be_undone_runs_when_nothing_more_came(nova):
    t, got = lasting(nova)
    side(nova, end_sentence(nova, "Send it."))
    t.join(3)
    assert got == [None] and nova.until_they_stop() is None


def test_what_cannot_be_undone_does_not_run_when_they_said_more(nova):
    nova.busy = True
    t, got = lasting(nova)
    side(nova, end_sentence(nova, "Send it, no wait, change the date first."))
    t.join(3)
    assert got == [ahead.MORE_CAME]


def test_what_cannot_be_undone_does_not_run_after_a_stop(nova):
    t, got = lasting(nova)
    nova.interrupt.set()
    t.join(3)
    assert got == [ahead.STOPPED]


def test_the_rest_of_a_sentence_begun_too_early_is_not_lost(nova):
    nova.injected = ["about the trip"]
    nova.drop_injected()
    assert nova.injected == []                   # talk that was not for Nova goes
    nova.begin_ahead("open Safari", named=True)
    nova.events.get_nowait()
    nova._ahead_running, nova._ahead["ran"] = "running", True
    side(nova, end_sentence(nova, "Open Safari settings please."))
    nova.ahead_failed()
    nova.drop_injected()
    nova.between_events()
    assert nova.events.get_nowait()[3]["text"] == "Hey Nova, Open Safari settings please."


def test_the_end_of_a_begun_sentence_reaches_the_model_with_the_whole_sentence(nova):
    nova.begin_ahead("open Safari", named=True)
    nova.events.get_nowait()
    nova._ahead_running, nova._ahead["ran"] = "running", True
    assert nova.whole_of(["open Safari"]) == ""                        # the first words need no explaining
    spec = end_sentence(nova, "Open Safari with the news page.")
    rest = nova.rest_of(spec, spec["text"])
    assert rest == "with the news page."
    assert "Open Safari with the news page." in nova.whole_of([rest])
    assert nova.whole_of(["louder please"]) == "" == nova.whole_of([])  # words of their own
    nova._ahead = None
    assert nova.whole_of([rest]) == ""
