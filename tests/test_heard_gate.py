"""Is this for us? The decision on every utterance (novakit/brain/decide/heard_gate.py, decide.for_us). Fakes only, no network."""
import time
from types import SimpleNamespace

import pytest

from novakit.brain.decide import decide
from novakit.brain.decide import heard_gate as hg
from novakit.voice.listen import engines_backends as ENGbackends
from novakit.app import runtime as nova_runtime  # noqa: E402
from pathlib import Path  # noqa: E402


class FakeSettings:
    def __init__(self, speech=None):
        self.s = {"speech": dict(speech or {})}

    def get(self):
        return self.s


class Recorder:
    """A decider that records the state it was given and answers from a callable."""

    def __init__(self, fn):
        self.fn, self.calls = fn, []

    def decide(self, questions, text="", images=(), state=None):
        self.calls.append((questions[0].name, text, state))
        v = self.fn(text, state)
        if isinstance(v, Exception):
            raise v
        return [decide.Answer(questions[0].name, "predicate", probability=v)]


def cfg(**k):
    c = {**hg.DEFAULTS, "decide": "model"}
    c.update(k)
    return c


# ---------------------------------------------------------------------------- which utterances are checked
def test_wake_word_push_to_talk_and_typed_skip_the_decision():
    c = cfg()
    assert not hg.needs_check(c, awake=False, named=True, near=False, ptt=False, typed=False)
    assert not hg.needs_check(c, awake=False, named=False, near=False, ptt=True, typed=False)
    assert not hg.needs_check(c, awake=False, named=False, near=False, ptt=False, typed=True)


def test_asleep_without_the_name_goes_to_the_model():
    assert hg.needs_check(cfg(), awake=False, named=False, near=False, ptt=False, typed=False)


def test_awake_parallel_leaves_it_to_round_queue_and_first_decides_before():
    kw = dict(awake=True, named=False, near=False, ptt=False, typed=False)
    assert not hg.needs_check(cfg(), **kw)
    assert hg.needs_check(cfg(decide_awake="first"), **kw)
    assert not hg.needs_check(cfg(decide_awake="first"), asked=True, **kw)        # answer to Nova's question
    assert not hg.needs_check(cfg(decide_awake="first"), during_speech=True, **kw)


def test_just_asked_window():
    now = 1000.0
    assert hg.just_asked("Should I send it?", now - 10, now)
    assert not hg.just_asked("Should I send it?", now - 60, now)
    assert hg.just_asked("Done.", now - 5, now)           # any line, not only a question: the model judges the reply


# ---------------------------------------------------------------------------- the gate
def test_cost_guard_short_and_busy_room():
    g = hg.Gate(clock=lambda: 0.0)
    d = Recorder(lambda t, s: 0.9)
    assert g.check(d, "Okay.", {}, cfg()).reason == "too short"
    c = cfg(decide_max_per_min=2)
    assert g.check(d, "open the mail please", {}, c).for_us
    assert g.check(d, "open the mail please", {}, c).for_us
    v = g.check(d, "open the mail please", {}, c)
    assert v.reason == "busy room" and not v.for_us and len(d.calls) == 2


def test_silent_and_addressed_paths_and_thresholds():
    g = hg.Gate()
    d = Recorder(lambda text, s: 0.2 if "Mom" in text else 0.6)
    assert not g.check(d, "Mom, I'll call you back", {}, cfg()).for_us
    asleep = g.check(d, "open YouTube for me", {}, cfg(), awake=False)
    awake = g.check(d, "open YouTube for me", {}, cfg(), awake=True)
    assert asleep.p == 0.6 and not asleep.for_us            # asleep bar is 0.65
    assert awake.for_us                                       # awake bar is 0.5


def test_no_verdict_counts_failures():
    g = hg.Gate()
    d = Recorder(lambda *_: RuntimeError("HTTP 500"))
    for _ in range(3):
        v = g.check(d, "what's the weather today", {}, cfg())
        assert v.reason == "no verdict" and not v.for_us
    assert g.fails == 3
    ok = Recorder(lambda *_: 0.9)
    assert g.check(ok, "what's the weather today", {}, cfg()).for_us and g.fails == 0


def test_garbage_reply_from_the_model_is_no_verdict():
    class Garbage:
        def decide(self, questions, text="", images=(), state=None):
            return decide.answers(questions, decide._rows("sure! it is for you"), "x", time.perf_counter())
    v = hg.Gate().check(Garbage(), "open the mail please", {}, cfg())
    assert v.reason == "no verdict"


# ---------------------------------------------------------------------------- running Nova wiring
def test_check_logs_counts_not_words_and_raises_the_problem_after_three_failures(monkeypatch):
    monkeypatch.setattr(hg, "GATE", hg.Gate())
    lines, problems = [], []
    nova = SimpleNamespace(recent_said=[], _said_at=0.0, problem=lambda k, m: problems.append((k, m)),
                           brain=SimpleNamespace(settings=FakeSettings({"decide": "model"}), session_id=None,
                                                 decider=Recorder(lambda *_: RuntimeError("down"))))
    for _ in range(3):
        hg.check(nova, "secret plans for the weekend", False, log=lines.append)
    assert all("secret" not in ln for ln in lines)
    assert problems and problems[-1][0] == "decide" and problems[-1][1]
    nova.brain.decider = Recorder(lambda *_: 0.1)
    v = hg.check(nova, "secret plans for the weekend", False, log=lines.append)
    assert not v.for_us and problems[-1] == ("decide", None) and "not for me" in lines[-1]


def test_voice_check_hint_never_drops_gate_does():
    class Vid:
        barge_in_threshold = 0.5

        def __init__(self, owner):
            self.owner = owner

        def verify(self, audio, threshold=None):
            return {"is_owner": self.owner, "score": 0.3}

        def adapt(self, *a):
            pass
    assert hg.voice_check(Vid(False), None, False, "hint", log=lambda *_: None) == (False, "other")
    assert hg.voice_check(Vid(False), None, False, "gate", log=lambda *_: None) == (True, "other")
    assert hg.voice_check(Vid(True), None, False, "hint", log=lambda *_: None) == (False, "owner")
    unsure = Vid(False)
    unsure.verify = lambda audio, threshold=None: {"is_owner": False, "score": 0.4, "confident": False}
    assert hg.voice_check(unsure, None, False, "hint", log=lambda *_: None) == (False, "unknown")   # too short to tell


def test_a_strangers_words_are_judged_before_anything_is_done():
    ask = dict(awake=True, named=False, near=False, ptt=False, typed=False, asked=True)
    assert not hg.needs_check(dict(hg.DEFAULTS), **ask) and hg.needs_check(dict(hg.DEFAULTS), **ask, stranger=True)
    from novakit.brain.prompts import said_block
    assert said_block("buy it now", True, stranger=True).startswith("Another voice, not ")


# ---------------------------------------------------------------------------- instant short lines (nova.py)
def speaker(tts, voice):
    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    n.tts, n.voice_name, n.fillers, n.let_me = tts, lambda: voice, [], None
    return n


def test_a_short_line_is_kept_only_when_nova_hears_it_right(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    takes = []

    class TTS:
        ready = True
        def generate(self, text, voice):                         # take 1 runs on, take 2 is misheard, take 3 is right
            takes.append(text)
            return np.full(int((3.0 if takes.count(text) == 1 else 0.5) * 48000), 0.1, dtype=np.float32)

        def stream(self, text, voice):
            yield "made"
    n = speaker(TTS(), "alba")
    n.ears = SimpleNamespace(ready=True, transcribe=lambda a: takes[-1].upper() if takes.count(takes[-1]) == 3 else "Bonnet.")
    n._load_acks()
    assert takes.count("On it.") == 3 and n.on_it is not None
    n._settings = lambda: None
    monkeypatch.setattr("novakit.voice.speak.cloud.speak", lambda nova, text: None)
    assert [len(p) for p in n._tts_raw("On it!")] == [24000]     # said again later: the checked take, at once
    assert list(n._tts_raw("Yes?")) == ["made"] and list(n._tts_raw("On it now.")) == ["made"]
    n.voice_name = lambda: "javert"
    assert list(n._tts_raw("On it.")) == ["made"]                # another voice: not this one's take


def test_a_short_line_is_kept_when_speech_recognition_fails(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))

    def broken(audio):
        raise RuntimeError("no model")
    tts = SimpleNamespace(ready=True, generate=lambda text, voice: np.full(24000, 0.1, dtype=np.float32))
    n = speaker(tts, "alba")
    n.ears = SimpleNamespace(ready=True, transcribe=broken)
    n._load_acks()
    assert n.on_it is not None and sum(map(len, n.fillers.values())) == 4


def test_a_loaded_speech_model_works_on_any_thread():
    import threading
    import mlx.core as mx
    import mlx.nn as nn

    class Part(nn.Module):
        def __init__(self):
            super().__init__()
            self.weight = mx.ones((4,)) * 2
            self._private = mx.arange(4, stream=mx.cpu) * 1.5      # not a parameter: model loaders leave it unfinished

    class Model(nn.Module):
        def __init__(self):
            super().__init__()
            self.parts = [Part()]
    model, got = ENGbackends.settle(Model()), []
    t = threading.Thread(target=lambda: got.append((model.parts[0]._private + model.parts[0].weight).tolist()))
    t.start()
    t.join()
    assert got == [[2.0, 3.5, 5.0, 6.5]]


def test_short_lines_are_made_once_per_voice_and_kept(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    made = []

    class TTS:
        ready = True
        def generate(self, text, voice):
            made.append((voice, text))
            return np.full(int(0.5 * 48000), 0.1, dtype=np.float32)

    for voice in ("alba", "javert"):
        me = speaker(TTS(), voice)
        nova_runtime.Nova._load_acks(me)
        assert me.ack is not None and me.here is not None and me.on_it is not None and sum(map(len, me.fillers.values())) == 4
        assert set(me.mode_clips) == {"active", "passive"}           # the listening mode confirmations
    assert len(made) == 18 and {v for v, _ in made} == {"alba", "javert"}
    assert ("alba", "I'm here.") in made and ("javert", "One sec.") in made
    assert ("alba", "Listening to everything.") in made and ("javert", "Only when you call me.") in made
    me = speaker(TTS(), "alba")
    nova_runtime.Nova._load_acks(me)
    assert len(made) == 18                                  # kept on disk: nothing made again


def test_context_survives_an_idle_close():
    # After an idle close session_id is None but the talk continues from the closed session: the decision
    # must still see the recent turns.
    import types
    from novakit.brain.decide import heard_gate
    store = types.SimpleNamespace(session_messages=lambda sid: [{"role": "user", "text": "set a timer"},
                                                                {"role": "nova", "text": "For how long?"}] if sid == 7 else [])
    brain = types.SimpleNamespace(session_id=None, _continue_from=7, store=store)
    nova = types.SimpleNamespace(brain=brain, recent_said=[], _said_at=0.0, awake_until=0.0)
    st = heard_gate.state_for(nova, awake=True)
    assert st["recent_turns"] == ["owner: set a timer", "Nova: For how long?"]


def test_the_decision_knows_another_app_hears_them():
    st = hg.state_for(SimpleNamespace(other_listener=lambda: "Notes"), awake=True)
    assert "Notes is recording" in st["microphone"]
    assert "microphone" not in hg.state_for(SimpleNamespace(other_listener=lambda: ""), awake=True)


def test_who_else_records(monkeypatch):
    from novakit.platform import mic_users
    users = [{"pid": 7, "app": "nova_audio", "system": False}, {"pid": 8, "app": "corespeechd", "system": True}]
    monkeypatch.setattr(mic_users, "recording", lambda: users)
    assert mic_users.elsewhere({7}) == ""
    users.append({"pid": 9, "app": "Notes", "system": False})
    assert mic_users.elsewhere({7}) == "Notes"


def test_an_app_the_user_ignores_does_not_silence_nova(monkeypatch):
    from novakit.platform import mic_users
    users = [{"pid": 9, "app": "Huddly", "system": False}]
    monkeypatch.setattr(mic_users, "recording", lambda: users)
    st = {"meetings": {"ignore_apps": "Huddly"}}
    nova = SimpleNamespace(own_pids=lambda: {7}, _settings=lambda: st)
    assert nova_runtime.Nova.other_listener(nova) == ""
    users.append({"pid": 10, "app": "Notes", "system": False})
    assert nova_runtime.Nova.other_listener(nova) == "Notes"
    st["meetings"]["ignore_apps"] = ""
    assert nova_runtime.Nova.other_listener(nova) == "Huddly"


def test_awake_or_asleep_is_read_at_the_moment_given():
    nova = SimpleNamespace(awake_until=1000.0, recent_said=["Which one?"], _said_at=990.0)
    st = hg.state_for(nova, now=995.0)
    assert st["nova_state"].startswith("awake") and st["nova_asked_a_question"] and st["seconds_since_nova_spoke"] == 5
    assert hg.state_for(nova, now=2000.0)["nova_state"].startswith("asleep")


def test_every_question_is_worded_once_and_built_by_name():
    for name, (kind, text) in decide.QUESTIONS.items():
        q = decide.question(name)
        assert (q.name, q.kind, q.instructions) == (name, kind, text)
    decide.validate([decide.question(n) for n in decide.QUESTIONS])
    with pytest.raises(KeyError):
        decide.question("no_such_question")
