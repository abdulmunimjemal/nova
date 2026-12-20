"""Which model does a request: the decider's answer, the move to the smart model, and who may ask. No model runs."""
import time
from types import SimpleNamespace

import pytest

from novakit import settings
from novakit.app.commands import CommandsMixin
from novakit.brain import brain as brain_mod
from novakit.brain.decide import local, questions, road


def answered(name, p=0.9):
    a = road.Ask("x")
    a.answer({"road": name, "p": p, "ms": 50.0})
    return a


def brain(mode="live", vendor="anthropic", smart="claude-opus-5-5", model="claude-haiku-5-5"):
    b = brain_mod.Brain.__new__(brain_mod.Brain)
    cfg = {"router": {"mode": mode}, "smart_model": {"model": smart}, "provider": {"name": vendor, "model": "own"}}
    b.settings, b.keys = SimpleNamespace(get=lambda: cfg), SimpleNamespace(vendor=vendor)
    b.args, b._srlog = SimpleNamespace(model=model, effort="low", fast=True), lambda *a: None
    b.run, b.history, b.system_blocks, b.tools, b.web_search_tool = None, [], lambda: [], lambda: [], lambda: None
    return b


def test_an_answer_never_holds_up_the_turn():
    a, t0 = road.Ask("x"), time.perf_counter()
    assert a.wait() is None and time.perf_counter() - t0 < 0.05
    a.answer({"road": "hard", "p": 0.8, "ms": 60})
    a.answer(None)                                        # the first answer counts
    assert a.wait()["road"] == "hard"
    assert answered("no such road").wait() is None


def test_a_hard_request_goes_to_the_smart_model_and_stays_there():
    b = brain()
    b.road = answered("normal")
    b.move_up()
    assert b.model_override is None
    b.road = answered("hard")
    b.move_up()
    assert b.model_override == "claude-opus-5-5"
    b.road = answered("quick")
    b.move_up()
    assert b.model_override == "claude-opus-5-5"


@pytest.mark.parametrize("mode, hard, stuck", [("live", True, True), ("compare", False, True), ("off", False, False)])
def test_what_each_mode_may_do(mode, hard, stuck):
    b = brain(mode)
    b.road = answered("hard")
    b.move_up()
    assert bool(b.model_override) is hard
    b = brain(mode)
    b.run = SimpleNamespace(recoveries=road.STUCK_AFTER, pushes=0)
    b.move_up()
    assert bool(b.model_override) is stuck


def test_a_task_that_gives_up_moves_up_and_one_failed_way_does_not():
    b = brain("compare")
    b.run = SimpleNamespace(recoveries=1, pushes=0)
    b.move_up()
    assert b.model_override is None
    b.run.pushes = 1
    b.move_up()
    assert b.model_override


def test_no_move_to_a_model_the_provider_does_not_have_or_that_already_talks():
    for b in (brain(vendor="openai"), brain(model="claude-opus-5-5")):
        b.road = answered("hard")
        b.move_up()
        assert b.model_override is None
    b = brain(vendor="openai", smart="their-big-model")
    b.road = answered("hard")
    b.move_up()
    assert b.model_override == "their-big-model"


def test_the_request_fits_the_model_it_goes_to():
    b = brain()
    small = b.request_kwargs()
    b.model_override = "claude-opus-5-5"
    big = b.request_kwargs()
    assert small["thinking"] == {"type": "disabled"} and "speed" not in small and "fallbacks" not in small
    assert big["thinking"]["type"] == "adaptive" and big["speed"] == "fast" and big["fallbacks"] == "default"
    b = brain(model="claude-opus-5-5", smart="claude-sonnet-5-5")
    b.model_override = "claude-sonnet-5-5"
    assert "speed" not in b.request_kwargs()


def test_a_refused_smart_model_hands_back_and_is_not_tried_again():
    b = brain()
    b.road = answered("hard")
    b.move_up()
    kw = b.request_kwargs()
    assert not b.model_refused(kw, {"first_token_at": 1.0})        # it was already talking
    assert b.model_refused(kw, {}) and b.model_override is None
    b.move_up()
    assert b.model_override is None
    assert not b.model_refused(b.request_kwargs(), {})


def test_settings_by_voice():
    v = settings._validate
    assert v("router.mode", "Compare") == ("compare", None) and v("router.mode", "on") == ("live", None)
    assert v("router.enabled", "off") == (False, None)
    assert v("router.mode", "sometimes")[1] and v("router.by", "nobody")[1]
    assert road.config(SimpleNamespace(get=lambda: {"router": {"enabled": False, "mode": "live"}}))["mode"] == "off"


class Nova(CommandsMixin):
    def __init__(self, mode="live"):
        self.brain = brain(mode)
        self.brain.front_app_name = lambda: "Some App"
        self.asked = []
        self.decider = SimpleNamespace(ask_road=lambda t, app: self.asked.append((t, app)) or road.Ask(t))


def test_the_same_words_are_asked_once():
    n = Nova()
    first = n.ask_road("open Safari")                     # at the first quiet
    assert n.ask_road("Open Safari.") is first and n.asked == [("open Safari", "Some App")]
    assert n.ask_road("Open Safari and plan my week.") is not first
    assert Nova("off").ask_road("open Safari") is None
    n = Nova()
    n.decider = None
    assert n.ask_road("open Safari") is None


def test_a_decider_that_fails_changes_nothing():
    n = Nova()
    n.decider = SimpleNamespace(ask_road=lambda t, app: 1 / 0)
    assert n.ask_road("open Safari") is None and n.route_request("open Safari", "") is None


class Native:
    """A decision model that answers the named questions itself."""
    open_now, most = 0, 0

    def __init__(self, name):
        Native.open_now += 1
        Native.most = max(Native.most, Native.open_now)

    def answer(self, question, text, context=""):
        names = questions.QUESTIONS[question]
        return {n: 0.7 if n in ("yes", "stop", "hard") else 0.3 / (len(names) - 1) for n in names}

    def close(self):
        Native.open_now -= 1


def test_one_swappable_model_answers_every_question_and_two_are_never_loaded(tmp_path):
    cfg = {"decider": {"mode": "shadow", "model": "a", "intent": "live", "intent_model": "a"}}
    d = local.LocalDecider(cfg, backend_factory=Native, log_path=tmp_path / "s.jsonl")
    assert d.intent("stop")["label"] == "stop"
    assert d.turn("open Safari", timeout=5) == pytest.approx(0.7)
    got = d.ask_road("plan my week", "Notes").wait(5)
    assert got["road"] == "hard" and got["p"] == pytest.approx(0.7) and got["ms"] >= 0
    cfg["decider"]["intent_model"] = "b"                 # another model: the first one goes before it comes
    assert d.intent("stop")["model"] == "b" and (Native.open_now, Native.most) == (1, 1)


def test_another_decider_fits_in(monkeypatch):
    other = SimpleNamespace(ask_road=lambda t, app: answered("hard"))
    monkeypatch.setitem(road.DECIDERS, "other", lambda nova: other)
    n = Nova()
    n.brain.settings.get()["router"]["by"] = "other"
    n.brain.road = n.ask_road("plan my week")
    n.brain.move_up()
    assert n.brain.model_override and not n.asked


def test_only_a_quick_request_reaches_the_quick_router(monkeypatch):
    from novakit.brain.decide import router
    routed = []
    monkeypatch.setattr(router, "Router", lambda *a, **k: SimpleNamespace(
        route=lambda t, *x: routed.append(t) or {"route": "model", "ms": 1.0}))
    for mode, name, want in (("live", "quick", 1), ("live", "normal", 0), ("compare", "quick", 0)):
        routed.clear()
        n = Nova(mode)
        n.brain.keys.client, n.brain.fast_model_id = None, lambda: "m"
        n.decider = SimpleNamespace(ask_road=lambda t, app: answered(name), shadow=lambda *a: True)
        assert n.route_request("click archive", "e1 Button 'Archive'") is None and len(routed) == want, (mode, name)
