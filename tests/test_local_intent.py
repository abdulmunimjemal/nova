"""The local intent of short speech (decider.intent): the question on the local decider, its rules, the live wiring
while Nova works and before the cloud check, the shadow log and its report, and the settings. Fakes only: no MLX
model is loaded."""
import queue
import threading
import time
from collections import deque
from types import SimpleNamespace

import pytest

from novakit.app.conversation import ConversationMixin
from novakit.app.first_run import FirstRunMixin
from novakit.brain.decide import intent as intent_mod
from novakit.brain.decide import local
from novakit.brain.decide import shadow
from novakit.settings import Settings, run_settings_tool
from novakit.settings import decider as decider_settings
from tests.test_local_decider import FakeBackend
from tests.test_talk_key import FakeOrders, StopLoop, loop_nova


class IntentBackend(FakeBackend):
    """Picks the intent from a word in the utterance: stop, sleep, blah (room talk), unsure; else command."""

    def logits(self, tokens, cache, ids):
        cache.extend(tokens)
        text = "".join(chr(t) for t in cache)
        if "Utterance:" not in text:
            return super().logits(tokens, cache, ids)
        said = text.rsplit("Utterance:", 1)[1].lower()
        want = "A" if "stop" in said else "D" if "sleep" in said else "G" if "blah" in said else "E"
        top = 0.5 if "unsure" in said else 6.0
        names = {v: k.strip() for k, v in self.ids.items()}
        return [top if names[i] == want else 0.0 for i in ids]


def make(tmp_path, factory=IntentBackend, **cfg):
    c = {"decider": {"mode": "shadow", "model": "test/fake-model", "intent": "live", **cfg}}
    return local.LocalDecider(c, backend_factory=factory, log_path=tmp_path / "shadow.jsonl")


@pytest.fixture(autouse=True)
def _fresh():
    FakeBackend.instances.clear()


# ------------------------------------------------------------------------------------------------ the question
def test_labels_from_the_letters(tmp_path):
    d = make(tmp_path)
    ctx = intent_mod.context(speaking=True)
    out = d.intent("please stop", ctx, timeout=10)
    assert out["status"] == "ok" and out["label"] == "stop" and out["p"] > 0.9 and out["gap"] > 0.9
    assert set(out["probs"]) == set(intent_mod.NAMES) and out["ms"] >= 0
    assert d.intent("go to sleep", ctx, timeout=10)["label"] == "sleep"
    assert d.intent("blah blah", ctx, timeout=10)["label"] == "other"
    assert d.intent("open safari", ctx, timeout=10)["label"] == "command"
    assert intent_mod.BY_LETTER["G"] == "other" and len(intent_mod.LETTERS) == len(intent_mod.NAMES) == 7


def test_the_state_is_read_once_and_the_suffix_is_short(tmp_path):
    d = make(tmp_path)
    ctx = intent_mod.context(working=True, asked="Shall I send it?")
    assert 'Nova just asked: "Shall I send it?"' in ctx and "working" in ctx
    first = d.intent("open safari", ctx, timeout=10)
    again = d.intent("open mail", ctx, timeout=10)
    assert first["label"] == again["label"]
    be = FakeBackend.instances[0]
    assert sum(1 for f in be.fed if f.startswith("Nova is working")) == 1
    assert sum(1 for f in be.fed if intent_mod.SYSTEM in f) == 1          # the system text once
    suffix = intent_mod.suffix_text("open mail", "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")
    assert suffix == " open mail<|im_end|>\n<|im_start|>assistant\nAnswer:"


def test_long_speech_and_off_are_not_asked(tmp_path):
    d = make(tmp_path)
    assert d.ask(" ".join(["word"] * (intent_mod.MAX_WORDS + 1))) is None
    assert make(tmp_path, intent="off").ask("stop") is None
    assert intent_mod.worth_asking("stop") and not intent_mod.worth_asking("  ")


def test_ask_never_blocks_and_a_late_answer_is_still_logged(tmp_path):
    gate = threading.Event()

    class Slow(IntentBackend):
        def __init__(self, name):
            gate.wait(5)
            super().__init__(name)
    d = make(tmp_path, factory=Slow)
    t0 = time.perf_counter()
    a = d.ask("blah blah", intent_mod.context(), "heard")
    assert a.wait(0.05) is None                         # still loading: the turn goes on without it
    assert time.perf_counter() - t0 < 0.5
    a.done("cloud check: not for me")
    gate.set()
    assert d.wait_idle(10)
    (row,) = shadow.read(tmp_path / "shadow.jsonl")
    assert row["kind"] == "intent" and row["intent"]["label"] == "other" and row["in_time"] is False
    assert row["outcome"] == "cloud check: not for me" and row["alone"] is False and row["where"] == "heard"


def test_the_intent_goes_ahead_of_a_window_read(tmp_path):
    d = make(tmp_path)
    d.intent("open safari", "", timeout=10)            # loaded
    d._urgent = 1                                       # an intent question waiting
    with pytest.raises(local._Yield):
        d._prefix_for("Mail", "e1 Button 'x'\n" * 200, [], yield_to_intent=True)
    d._urgent = 0
    assert d._prefix_for("Mail", "e1 Button 'x'\n" * 200, [], yield_to_intent=True)[3] is False


def test_unavailable_model_gives_no_answer(tmp_path):
    def missing(name):
        raise ImportError("No module named 'mlx_lm'", name="mlx_lm")
    d = make(tmp_path, factory=missing)
    a = d.ask("stop", "", "side")
    assert a.wait(2) is None
    assert d.wait_idle(5) and a.result["status"].startswith("unavailable")


# ------------------------------------------------------------------------------------------------ the rules
def res(label, p):
    return {"status": "ok", "label": label, "p": p}


LIVE = {"intent": "live", "intent_threshold": 0.7}


def test_room_talk_while_working_is_dropped_only_when_sure():
    drop = intent_mod.not_for_nova
    assert drop(res("other", 0.85), LIVE) and not drop(res("other", 0.75), LIVE)
    assert not drop(res("command", 0.99), LIVE) and not drop(res("other", 0.95), dict(LIVE, intent="shadow"))
    assert not drop(None, LIVE) and not drop({"status": "busy"}, LIVE)


def test_heard_rules():
    flags = dict(named=False, ptt=False, typed=False, near=False, asked=False, gate_next=True)
    ha = intent_mod.heard_action
    assert ha(res("other", 0.9), LIVE, **flags) == "drop"
    assert ha(res("other", 0.7), LIVE, **flags) is None
    assert ha(res("question", 0.99), LIVE, **flags) is None
    for k in ("named", "ptt", "typed", "near", "asked"):
        assert ha(res("other", 0.99), LIVE, **dict(flags, **{k: True})) is None
    assert ha(res("other", 0.99), LIVE, **dict(flags, gate_next=False)) is None   # no cloud check to save
    assert not intent_mod.heard_may_drop(dict(LIVE, intent="shadow"), **flags)


# ------------------------------------------------------------------------------------------------ settings
def test_settings_by_voice(tmp_path):
    v = decider_settings.validate
    assert v("decider.intent", "on") == ("live", None) and v("decider.intent", "only log") == ("shadow", None)
    assert v("decider.intent", "off") == ("off", None) and v("decider.intent", "sometimes")[1]
    assert v("decider.intent_threshold", "0.8") == (0.8, None) and v("decider.intent_threshold", "85%") == (0.85, None)
    assert v("decider.intent_threshold", "0.2")[1] and v("decider.intent_threshold", "very")[1]
    assert v("decider.intent_model", "best") == (decider_settings.DEFAULT_MODEL, None)
    assert v("decider.intent_model", "rm -rf /")[1]
    st = Settings(tmp_path / "settings.json")
    out = run_settings_tool("update_settings", {"changes": [{"key": "decider.intent", "value": "shadow"},
                                                            {"key": "decider.intent_threshold", "value": "0.9"}]}, st)
    assert "decider.intent from live to shadow" in out
    cfg = decider_settings.config(st)
    assert cfg["intent"] == "shadow" and cfg["intent_threshold"] == 0.9
    assert cfg["model"] == cfg["intent_model"] == decider_settings.DEFAULT_MODEL == cfg["load_model"]


def test_one_model_is_loaded(tmp_path):
    cfg = decider_settings.config({"decider": {"model": "a/one", "intent_model": "b/two"}})
    assert cfg["load_model"] == "b/two"
    assert decider_settings.config({"decider": {"model": "a/one", "intent": "off"}})["load_model"] == "a/one"
    assert decider_settings.config({"decider": {"mode": "off", "intent": "off", "steps": "off"}})["load_model"] == ""
    d = make(tmp_path, intent_model="test/other")          # the router comparison waits for its model
    assert d.shadow("click archive", "Mail", "", [], {"route": "model"}) is False


def test_an_old_saved_small_model_takes_the_new_default(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"decider": {"mode": "shadow", "model": "mlx-community/Qwen3-0.6B-4bit"}}')
    assert decider_settings.config(Settings(p))["model"] == decider_settings.DEFAULT_MODEL


# ------------------------------------------------------------------------------------------------ the report
def test_report_has_intent_stats(tmp_path, capsys):
    rows = [
        {"kind": "intent", "mode": "live", "intent": {"label": "other", "p": 0.95, "ms": 40}, "in_time": True,
         "outcome": "dropped: not for me", "alone": True},
        {"kind": "intent", "mode": "live", "intent": {"label": "stop", "p": 0.9, "ms": 60}, "in_time": True,
         "outcome": "stop", "alone": True},
        {"kind": "intent", "mode": "live", "intent": {"label": "command", "p": 0.9, "ms": 50}, "in_time": True,
         "outcome": "to the brain", "alone": False},
        {"kind": "intent", "mode": "shadow", "intent": None, "intent_status": "loading", "outcome": "to the brain"},
        {"cloud": {"road": "model", "ms": 800}, "local": {"road": "model", "p": 0.9, "ms": 30, "prefix_ready": True}},
    ]
    s = shadow.intent_summary(rows)
    assert s["n"] == 4 and s["answered"] == 3 and s["alone"] == 2 and s["in_time"] == 3 and s["live"] == 3
    assert s["labels"] == {"other": 1, "stop": 1, "command": 1} and sorted(s["ms"]) == [40.0, 50.0, 60.0]
    assert shadow.summary(rows)["rows"] == 1                # the road numbers leave intent lines out
    text = shadow.report(rows)
    assert "Intent questions: 4 short utterances (3 live), 3 answered" in text
    assert "decided alone (stop, sleep or not for Nova with nothing else asked): 2/4 (50%)" in text
    assert "median 50 ms" in text and "loading (1)" in text
    p = tmp_path / "s.jsonl"
    for r in rows:
        shadow.append(r, 10 ** 6, p)
    assert shadow.main(["report", str(p)]) == 0
    assert "Intent questions" in capsys.readouterr().out


def test_the_log_line_is_redacted(tmp_path):
    secret = "sk-ant-api03-" + "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9cD1fG3hJ5"
    d = make(tmp_path)
    a = d.ask(f"type {secret}", "", "side")
    a.wait(5)
    a.done("added to the task")
    assert d.wait_idle(5)
    raw = (tmp_path / "shadow.jsonl").read_text()
    assert secret not in raw and '"kind": "intent"' in raw


# ------------------------------------------------------------------------------------------------ live wiring
class FakeAsk:
    def __init__(self, result, delay=0.0):
        self.result, self.delay, self.outcome, self.alone, self.waited = result, delay, None, None, None

    def wait(self, timeout):
        self.waited = timeout
        if self.delay:
            time.sleep(min(self.delay, timeout))
            return None
        return self.result

    def done(self, outcome, alone=False):
        self.outcome, self.alone = outcome, alone


class FakeDecider(FakeOrders):
    def __init__(self, result=None, mode="live", delay=0.0, **heard):
        super().__init__(**(heard.get("heard") or {}))
        self.result, self.mode, self.delay, self.asked = result, mode, delay, []

    def config(self):
        return {"intent": self.mode, "intent_threshold": 0.7}

    def ask(self, text, ctx, where):
        a = FakeAsk(self.result, self.delay)
        self.asked.append((text, ctx, where, a))
        return a


class SideNova(ConversationMixin, FirstRunMixin):
    def __init__(self, decider, for_me=True):
        self.side_q = queue.Queue()
        self.applied, self.checked, self.logs = [], [], []
        self.brain = SimpleNamespace(hearing=SimpleNamespace(apply=self._apply), drop_approval=lambda c: None,
                                     sleep_requested=False, archive=lambda *a: None,
                                     side_speech_for_me=lambda t: self.checked.append(t) or for_me)
        self.voiceid, self.listen_mode, self.decider = None, None, decider
        self.audio, self.ptt = SimpleNamespace(speaking=True, flush=lambda: None), []
        self.interrupt, self.inject_lock, self.injected = threading.Event(), threading.Lock(), []
        self.stop_note, self.recent_said, self._said_at, self.last_active = None, deque(maxlen=12), 0.0, 0.0
        threading.Thread(target=self._side_worker, daemon=True).start()

    def _apply(self, t):
        self.applied.append(t)
        return t

    def hear(self, text):
        """Say text while Nova works, then a marker; returns once the text is fully handled."""
        for t in (text, "marker words here"):
            done = threading.Event()
            done.set()
            self.side_q.put((None, None, None, {"done": done, "text": t}))
        t_end = time.time() + 5
        while self.applied.count("marker words here") < 1 + self.heard and time.time() < t_end:
            time.sleep(0.005)
        self.heard += 1

    def add_words(self, text, **spec):
        self.injected.append(text)

    def was_wrong(self, text):
        return ""

    def own_step(self, text):
        return None

    heard = 0
    busy = True


def test_a_stop_in_any_words_stops_the_task_and_is_not_added_to_it():
    n = SideNova(FakeDecider(heard={"okay that's plenty now": "stop"}))
    n.hear("okay that's plenty now")
    assert n.interrupt.is_set() and n.stop_note == "stop" and "okay that's plenty now" not in n.injected


def test_told_to_sleep_while_working():
    n = SideNova(FakeDecider(heard={"we are finished for today": "sleep"}))
    n.hear("we are finished for today")
    assert n.interrupt.is_set() and n.stop_note == "sleep" and n.brain.sleep_requested is True


def test_told_to_be_quiet_stops_and_goes_to_the_model_for_how_long():
    n = SideNova(FakeDecider(heard={"not a word for an hour": "quiet"}))
    n.hear("not a word for an hour")
    assert n.interrupt.is_set() and n.injected[0] == "not a word for an hour"


def test_the_bare_stop_works_without_a_model():
    n = SideNova(FakeDecider())
    n.decider.ask_choice = lambda *a: None
    n.hear("Stop.")
    assert n.interrupt.is_set() and n.stop_note == "stop"


def test_sure_room_talk_is_dropped_without_the_cloud_check():
    d = FakeDecider(res("other", 0.9))
    n = SideNova(d)
    n.hear("did you feed the cat")
    assert n.checked == [] and "did you feed the cat" not in n.injected and not n.interrupt.is_set()
    assert d.asked[0][3].outcome == "dropped: not for me" and d.asked[0][3].alone is True


def test_unsure_falls_back_to_the_cloud_check():
    d = FakeDecider(res("other", 0.6))
    n = SideNova(d)
    n.hear("click the blue one")
    assert n.checked[0] == "click the blue one" and n.injected[0] == "click the blue one"
    assert d.asked[0][3].outcome == "added to the task" and d.asked[0][3].alone is False


def test_a_busy_decider_falls_back_after_a_moment():
    d = FakeDecider(res("other", 0.99), delay=5.0)            # would drop it, but answers too late
    n = SideNova(d, for_me=False)
    t0 = time.perf_counter()
    n.hear("did you feed the cat")
    assert time.perf_counter() - t0 < 1.0
    assert n.checked[0] == "did you feed the cat" and d.asked[0][3].outcome == "cloud check: not for me"


def test_the_wake_word_is_never_dropped_while_working():
    d = FakeDecider(res("other", 0.99))
    n = SideNova(d)
    n.hear("hey nova open the other file")
    assert n.injected and n.injected[0] == "open the other file"


def test_idle_room_talk_is_dropped_before_the_cloud_check(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", ["did you feed the cat this morning"], monkeypatch)
    d = n.decider = FakeDecider(res("other", 0.93))
    with pytest.raises(StopLoop):
        n.run()
    assert n.decided == [] and n.converse_calls == []         # no cloud check, nothing to the brain
    (text, ctx, where, a), = d.asked
    assert where == "heard" and "Nova is asleep." in ctx and a.outcome == "dropped: not for me" and a.alone


def test_idle_unsure_goes_to_the_cloud_check_as_before(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", ["what's a good name for a cat"], monkeypatch)
    d = n.decider = FakeDecider(res("other", 0.55))
    with pytest.raises(StopLoop):
        n.run()
    assert n.decided == ["what's a good name for a cat"] and len(n.converse_calls) == 1
    assert d.asked[0][3].outcome == "cloud check: for me"


def test_idle_late_answer_goes_on_as_before(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", ["what's a good name for a cat"], monkeypatch)
    n.decider = FakeDecider(res("other", 0.99), delay=5.0)
    t0 = time.perf_counter()
    with pytest.raises(StopLoop):
        n.run()
    assert time.perf_counter() - t0 < 1.5 and n.decided == ["what's a good name for a cat"]


def test_an_answer_to_novas_question_passes_through(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", ["yeah go for it"], monkeypatch)
    d = n.decider = FakeDecider(res("other", 0.99))
    n.recent_said.append("Shall I send it now?")
    n._said_at = time.time()
    with pytest.raises(StopLoop):
        n.run()
    (text, ctx, where, a), = d.asked
    assert 'Nova just asked: "Shall I send it now?"' in ctx and a.waited is None    # recorded, not waited on
    assert a.outcome != "dropped: not for me"


def test_the_wake_word_skips_the_question(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", ["Hey Nova, what's a good name for a cat"], monkeypatch)
    d = n.decider = FakeDecider(res("other", 0.99))
    with pytest.raises(StopLoop):
        n.run()
    assert d.asked == [] and len(n.converse_calls) == 1
