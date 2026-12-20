"""What setup's last page checks on the running Nova, the first talk, and learning the voice from it. No model, no microphone."""
import threading
import time
from types import SimpleNamespace

import numpy as np

from novakit.app import first_run
from novakit.assistant import first_talk
from novakit.integrations import service_accounts
from novakit.voice.listen.voiceid import VoiceID
from tests.test_mail_services import row


class FakeNova(first_run.FirstRunMixin):
    def __init__(self, tmp_path, settings=None):
        self.args = SimpleNamespace(model="m")
        self.decider = SimpleNamespace(status="ready", enabled=lambda: True, warm=lambda: None)
        self.ears = self.tts = SimpleNamespace(ready=True)
        self.keys = SimpleNamespace(vendor="anthropic")
        self.cfg = {"provider": {"name": "anthropic", "model": "a"}, **(settings or {})}
        self.brain = SimpleNamespace(settings=SimpleNamespace(get=lambda: self.cfg), ask_once=lambda: None)
        self._settings = lambda: self.brain.settings
        self.overlay = SimpleNamespace(caption=lambda t: None, state=lambda s: None)
        self.voiceid = VoiceID(tmp_path / "voice", embedder=lambda x: np.array([1.0, float(np.abs(x).max()) * 0.01], dtype=np.float32))
        self.use_chosen_model = lambda: None
        self.listener = SimpleNamespace(learn=None, in_speech=False)
        self.mic_turn = SimpleNamespace(app="")


def speech(seconds=3.0, level=0.3):
    t = np.arange(int(seconds * 16000)) / 16000
    talk = np.sin(2 * np.pi * 180 * t) * (np.sin(2 * np.pi * 3 * t) > -0.6) * level
    return (talk + np.random.default_rng(1).normal(0, 1e-4, len(t))).astype(np.float32)


def settle(nova):
    for _ in range(100):
        if nova.setup_check(False)["thinking"]["state"] != "checking":
            break
        time.sleep(0.01)
    return nova.setup_check(False)


def test_the_check_tries_the_model_once_and_again_after_a_change(tmp_path):
    n, asked = FakeNova(tmp_path), []
    n.brain.ask_once = lambda: asked.append(1)
    assert settle(n) == {"ok": True, "hearing": True, "speaking": True, "deciding": True, "thinking": {"state": "ok", "message": ""}}
    n.setup_check(False)
    assert len(asked) == 1
    n.cfg["provider"] = {"name": "anthropic", "model": "b"}
    settle(n)
    assert len(asked) == 2

    def broken():
        raise RuntimeError("no")
    n.brain.ask_once = broken
    n.setup_check(True)
    assert "did not answer" in settle(n)["thinking"]["message"]


def test_the_voice_is_learned_from_the_talk_itself_and_only_when_asked(tmp_path):
    n = FakeNova(tmp_path)
    assert "not learned" in n.voice_tool("status")
    for _ in range(5):
        n.keep_voice(speech())
    n.keep_voice(speech(0.4))                                    # too short to learn from
    assert not n.voiceid.enrolled and len(n._voice_kept) == 5
    assert n.voice_tool("learn").startswith("Learned") and n.voiceid.enrolled
    n.keep_voice(speech())
    assert not n._voice_kept                                     # nothing is kept once it is learned
    assert n.whose_voice(speech())[1] == "owner"
    n.voice_tool("forget")
    assert not n.voiceid.enrolled and n.whose_voice(speech()) == (False, None)
    assert not list((tmp_path / "voice").glob("*.npy"))


def test_a_yes_too_early_is_finished_by_itself(tmp_path):
    n = FakeNova(tmp_path)
    n.keep_voice(speech())
    assert n.voice_tool("learn").startswith("Not enough")
    n.keep_voice(speech())
    n.keep_voice(speech())
    for t in threading.enumerate():
        if t.name == "learn-voice":
            t.join(5)
    assert n.voiceid.enrolled


def say(nova, audio):
    nova.listener.learn(audio)
    for t in threading.enumerate():
        if t.name == "voice-lesson":
            t.join(5)
    return nova.voice_lesson("status")


def test_a_failed_voice_test_is_tried_once_more_and_then_skipped(tmp_path):
    n = FakeNova(tmp_path)
    me = n.voiceid._embedder
    n.voice_lesson("start")
    for left in (1, 0):
        n.voiceid._embedder = me
        for _ in range(3):
            got = say(n, speech())
        assert got["state"] == "testing"
        n.voiceid._embedder = lambda x: np.array([-1.0, 0.0], dtype=np.float32)
        got = say(n, speech())
        assert not n.voiceid.enrolled and got["have"] == 0
        assert got["state"] == ("learning" if left else "failed") and len(got["fails"]) == 2 - left
    assert n.listener.learn is None and got["fails"][0]["score"] < got["fails"][0]["needed"]
    assert n.voice_lesson("stop")["state"] == "off"              # the page was left: next time from the start


def test_sentences_that_never_sound_alike_count_as_a_failed_try(tmp_path):
    n = FakeNova(tmp_path)
    n.voice_lesson("start")
    turn = iter(range(10 ** 6))
    n.voiceid._embedder = lambda x: np.eye(64, dtype=np.float32)[next(turn) % 64]
    notes = [say(n, speech()) for _ in range(6)]
    assert notes[2]["note"] and not notes[2]["fails"]
    assert len(notes[-1]["fails"]) == 1 and notes[-1]["have"] == 0 and notes[-1]["state"] == "learning"


def test_setup_learns_the_voice_from_three_sentences(tmp_path, monkeypatch):
    n = FakeNova(tmp_path)
    assert n.voice_lesson("status")["state"] == "off" and n.listener.learn is None
    n.keep_voice(speech())                                       # from before: this lesson does not count it
    assert n.voice_lesson("start")["have"] == 0
    assert "too short" in say(n, speech(0.8))["note"]
    assert "too quiet" in say(n, speech(level=0.002))["note"]
    got = say(n, speech())
    assert got["have"] == 1 and got["note"] == "" and got["state"] == "learning"
    say(n, speech())
    got = say(n, speech())
    assert got["state"] == "testing" and n.voiceid.enrolled
    assert "too short" in say(n, speech(0.8))["note"]            # not a failed test
    got = say(n, speech())
    assert got["state"] == "learned" and got["passed"] and n.listener.learn is None
    got = n.voice_lesson("stop")
    assert got["state"] == "learned" and not got["passed"]
    assert n.voice_lesson("start")["state"] == "testing"         # known already: only the test
    n.voice_lesson("forget")
    assert not n.voiceid.enrolled and n.listener.learn is None
    n.mic_turn.app = "Teams"
    assert n.voice_lesson("start")["note"].startswith("Teams is using the microphone")
    n.call_app = "Teams"
    assert "in a call" in n.voice_lesson("start")["note"] and n.listener.learn is None
    n.call_app = ""
    monkeypatch.setattr(first_run, "LESSON_IDLE_S", 0.0)
    n.voice_lesson("start")
    for t in threading.enumerate():
        if t.name == "voice-lesson-end":
            t.join(5)
    assert n.listener.learn is None                              # the page was closed


def test_the_brief_carries_the_facts():
    b = first_talk.brief(["Their name: Sam.", ""], began=True)
    assert "- Their name: Sam.\n\n" in b and "You speak first" in b and "{" not in b
    assert "You speak first" not in first_talk.brief([], began=False)


def test_the_first_talk_knows_what_was_connected_elsewhere():
    assert "Nothing they connected" in first_run.FirstRunMixin._found_services(None)
    place = {"id": "mcp:x", "name": "Editor", "agent": "mcp"}
    services = {"a": {**row("Days", ["calendar"]), "ok": True, "state": "ok"}, "b": {**row("Board", []), "ok": False, "state": "sign-in"}}
    service_accounts.keep(place, {"name": "Editor", "agent": "mcp", "services": services})
    said = first_run.FirstRunMixin._found_services(None)
    assert "no new sign-in: Account Editor: Days." in said and "want a sign-in in their own program first: Board (Editor)" in said
