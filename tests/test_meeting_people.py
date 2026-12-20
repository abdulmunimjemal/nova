"""Names for the others in a call, and what they show on the screen (people.py, screens.py)."""
import json

import numpy as np
import pytest

from novakit.assistant.meeting import screens
from tests.meeting_fakes import make, prompt


def voice(i):
    v = np.zeros(8)
    v[i] = 1.0
    return v


@pytest.fixture
def call(tmp_path):
    """A meeting that runs; the sound of a piece is its voiceprint. say(who, text, seconds)."""
    x = make(tmp_path)
    x.parts.voiceprint = lambda audio: audio
    x.ms.call_started("Calls")
    x.ms.command("start")
    x.m = x.ms.m
    x.m.wait_idle()

    def say(i, text="words", seconds=3.0):
        t = x.clock.t
        x.clock.t += seconds
        return x.m.line("them", text, t, x.clock.t, None if i is None else voice(i))
    x.say = say
    return x


def show(x, words, seconds=4.0, i=0):
    """The window shows this while voice i talks."""
    x.m.hearing.audio.open = (None, 1.0, x.clock.t)
    x.parts.window_words = lambda app: words
    t = x.clock.t
    for _ in range(int(seconds)):
        x.clock.t += 1.0
        x.m.naming.look(x.clock.t)
    return x.m.line("them", "words", t, x.clock.t, voice(i))


def test_voices_are_told_apart_and_come_back(call):
    assert [call.say(i)["speaker_id"] for i in (0, 1, 0, 1, 2)] == [1, 2, 1, 2, 3]
    assert [s["name"] for s in call.m.who()] == ["", "", ""] and call.kinds("meeting.speakers")
    assert call.say(5, seconds=0.8)["speaker_id"] is None             # too short for a new voice
    assert call.say(1, seconds=0.8)["speaker_id"] == 2
    assert call.say(None)["speaker_id"] is None


def test_without_the_setting_nobody_is_told_apart(tmp_path):
    x = make(tmp_path, names=False)
    x.parts.voiceprint = lambda audio: 1 / 0
    x.ms.call_started("Calls")
    x.ms.command("start")
    assert x.ms.m.line("them", "hello", 0, 3, voice(0))["speaker_id"] is None


def test_a_line_is_kept_when_the_voice_cannot_be_read(call):
    call.parts.voiceprint = lambda audio: 1 / 0
    assert call.say(0, "hello")["text"] == "hello"


def test_the_window_names_the_voice_that_talks(call):
    def answer(kw):
        lines = prompt(kw).splitlines()
        return json.dumps({"people": ["Maya", "Alex"], "speaking": lines[lines.index("ring") - 1]})
    call.client.default = answer
    before = len(call.client.calls)
    show(call, ["Maya", "ring", "Alex", "share", "chat", "10:01", "hello"])
    show(call, ["Maya", "ring", "Alex", "share", "chat", "10:02", "see you"])     # only a clock and the chat: nobody is asked
    assert len(call.client.calls) == before + 1
    show(call, ["Maya", "Alex", "ring", "10:03"], i=1)
    assert len(call.client.calls) == before + 2
    assert [(s["name"], s["sure"], s["source"]) for s in call.m.who()] == [("Maya", True, "window"), ("Alex", True, "window")]
    assert {ln["speaker"] for ln in call.m.lines if ln["speaker_id"] == 1} == {"Maya"}      # the earlier lines too
    assert call.m.people == ["Maya", "Alex"]


def test_two_voices_that_sound_alike_are_kept_apart_by_the_window(call):
    names = iter(["Maya", "Alex"])
    call.client.default = lambda kw: json.dumps({"people": ["Maya", "Alex"], "speaking": next(names)})
    show(call, ["ring", "Maya", "Alex"], seconds=5)
    assert show(call, ["Maya", "ring", "Alex"], seconds=5)["speaker"] == "Alex"
    assert [s["name"] for s in call.m.who()] == ["Maya", "Alex"]


def test_a_window_that_never_shows_it_is_left_alone(call):
    call.client.default = json.dumps({"people": ["Maya"], "speaking": ""})
    before = len(call.client.calls)
    for i in range(300):
        show(call, ["Maya", "x" * i], seconds=2)
    assert len(call.client.calls) - before == 6


def test_names_that_are_not_in_the_window_are_not_taken(call):
    call.client.default = json.dumps({"people": ["Jordan"], "speaking": "Jordan"})
    show(call, ["Maya"])
    assert call.m.people == [] and call.m.who()[0]["name"] == ""


def test_the_only_guest_is_a_guess_until_a_second_voice_talks(call):
    call.m.people = ["Maya"]
    call.say(0)
    first = call.m.who()[0]
    assert (first["name"], first["sure"], first["source"]) == ("Maya", False, "calendar")
    call.say(1)
    assert [s["name"] for s in call.m.who()] == ["", ""]


def test_what_the_user_says_stays(call):
    call.m.people = ["Maya"]
    call.say(0)
    call.m.call_speaker(1, "")
    call.say(0)
    assert call.m.who()[0]["name"] == ""
    call.m.call_speaker(1, "Priya")
    call.say(1)
    assert [s["name"] for s in call.m.who()] == ["Priya", ""]


def test_after_the_call_a_name_needs_its_sentence(call):
    call.say(0, "Hi, this is Maya speaking.")
    call.say(1, "Good morning to you.")
    got = [{"id": 1, "name": "Maya", "quote": "Hi, this is Maya speaking.", "line": 1},
           {"id": 2, "name": "Jordan", "quote": "Thank you Jordan", "line": 2}]
    call.client.default = json.dumps({"speakers": got})
    call.m.naming.from_talk()
    assert [(s["name"], s["sure"], s["source"]) for s in call.m.who()] == [("Maya", False, "talk"), ("", False, "")]
    assert call.store.speakers(call.m.id)[0]["quote"] == "Hi, this is Maya speaking."


# ---- shared screens
def look(x, grid, seconds):
    jpegs = []
    x.parts.window_picture = lambda app: None if grid is None else (grid(x.clock.t) if callable(grid) else grid, lambda: jpegs.append(1) or b"x")
    for _ in range(int(seconds)):
        x.clock.t += 1.0
        x.m.look_window()
    return len(jpegs)


def flat(v):
    return np.full((160, 256), v, dtype=np.uint8)


def test_a_shared_screen_is_described_once_it_rests(call):
    call.client.default = json.dumps({"shared": True, "text": "Budget 2027: 40 thousand"})
    assert look(call, flat(10), 30) == 1                                  # nothing changes after the first description
    ln = call.m.lines[-1]
    assert (ln["channel"], ln["text"], ln["speaker_id"]) == ("screen", "Budget 2027: 40 thousand", None)
    assert call.ms.snapshot()["reading_screen"]
    small = flat(10)
    small[:10, :20] = 200
    assert look(call, small, 20) == 0                                     # a small change is not a new slide
    assert look(call, flat(200), 20) == 1
    content = call.client.calls[-1]["messages"][0]["content"]
    assert content[0]["type"] == "image" and "40 thousand" in content[1]["text"]


def test_faces_that_never_rest_make_no_lines(call):
    call.client.default = json.dumps({"shared": False, "text": ""})
    n = look(call, lambda t: flat(int(t * 40) % 250), 60)
    assert 1 <= n <= 4 and not call.m.lines


def test_no_picture_means_no_question(call):
    before = len(call.client.calls)
    look(call, None, 10)
    assert len(call.client.calls) == before and not call.ms.snapshot()["reading_screen"]


def test_the_setting_and_the_limit_stop_the_reading(call):
    call.m.cfg["read_shared_screen"] = False
    assert look(call, flat(10), 20) == 0
    call.m.cfg.update(read_shared_screen=True, max_cost_usd=0.0001)
    call.m.model.usd = 1.0
    assert look(call, flat(10), 20) == 0


def test_the_picture_is_nowhere_in_what_is_kept(call):
    call.client.default = json.dumps({"shared": True, "text": "A plan"})
    look(call, flat(10), 10)
    call.m.save()
    assert [ln["text"] for ln in call.store.lines(call.m.id)] == ["A plan"]
    assert screens.SCHEMA["required"] == ["shared", "text"]
