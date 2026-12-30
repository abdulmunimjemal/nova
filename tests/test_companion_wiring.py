"""Guide never acts (guide.refuses), guide show and zoom, and the wiring of drawings, pills, preview and bubble
into Nova (novakit/ui/companion_wiring.py). Fakes only: no companion process, no input."""
from __future__ import annotations

import types

import pytest

from novakit.ui import companion_wiring as W
from novakit.hands import guide as G
from novakit.settings import DEFAULTS


class FakeCompanion:
    def __init__(self):
        self.calls = []
        self.on_event = None

    def __getattr__(self, name):
        def rec(*a, **k):
            self.calls.append((name, a))
        return rec

    def named(self, name):
        return [a for n, a in self.calls if n == name]


class FakeApprovals:
    def __init__(self):
        self.pending = None

    def expired(self):
        return False


class FakeSettings:
    def __init__(self, data=None):
        self.data = data or {"drawing": {"enabled": True}, "companion": {**DEFAULTS["companion"], "confirm_seconds": 4}}

    def get(self):
        return self.data


class FakeGuide:
    def __init__(self, running=False):
        self.running = running

    def status(self):
        return {"running": self.running}


class FakeHands:
    mode = "drive"
    coord_space = "auto"
    model_name = ""

    def __init__(self):
        self.acts = []

    def act(self, steps):
        self.acts.append(steps)
        return "typed"

    def inspect(self, x, y, w, h):
        return f"Inspect of {int(x)},{int(y)} {int(w)}x{int(h)}.", {"type": "image", "source": "x"}


class P:
    def __init__(self, x, y):
        self.x, self.y = x, y


def make(guide_running=False):
    brain = types.SimpleNamespace(
        settings=FakeSettings(), computer=types.SimpleNamespace(size=(2000, 1200), scale=2.0,
                                                                 to_global=lambda xy: P(xy[0] / 2, xy[1] / 2)),
        fast=FakeHands(), guide=FakeGuide(guide_running), user_turns=3, approvals=FakeApprovals(),
        run_act=lambda inp: "acted")
    nova = types.SimpleNamespace(brain=brain, companion=FakeCompanion(), answers=[], stops=[])
    nova._key_answer = nova.answers.append
    nova._hotkey_stop = lambda: nova.stops.append(True)
    return W.attach(nova, start_threads=False), nova


# ---- guide never acts ---------------------------------------------------------------------------------------
def test_refuses_acting_tools_only():
    for name, inp in (("act", {}), ("open_app", {"name": "x"}), ("open_url", {}), ("point", {"instruction": "x"}),
                      ("spotlight", {"query": "x", "open": True}),
                      ("browser", {"action": "open"}), ("draw", {"lines": ["line 0 0 9 9"], "in_app": True})):
        assert G.refuses(name, inp), name
    for name, inp in (("see", {}), ("look", {}), ("draw", {"lines": ["box 1 1 9 9"]}), ("show_answer", {}),
                      ("spotlight", {"query": "x"}), ("browser", {"action": "list_tabs"}), ("guide", {})):
        assert G.refuses(name, inp) is None, name


def test_guide_mode_is_enforced_by_the_wiring():
    w, nova = make()
    assert w.refuses("act", {}) is None                     # not in guide mode
    nova.brain.guide_turn = nova.brain.user_turns           # this request started a guide
    assert w.refuses("act", {})
    nova.brain.user_turns += 1                              # the user spoke again: a new request
    assert w.refuses("act", {}) is None
    nova.brain.fast.mode = "guide"                          # the hands' guide input mode
    assert w.refuses("open_app", {"name": "x"})
    w2, _ = make(guide_running=True)                        # a walk runs
    assert w2.refuses("act", {})


def test_show_puts_the_answer_first_then_marks():
    w, nova = make()
    out = w.show({"answer": "It is under **File**", "marks": ["box 10 10 50 20", "point 300 300"]})
    sends = [a[0] for n, a in nova.companion.calls if n == "send"]
    draws = [m for m in sends if m.get("cmd") == "draw"]
    assert draws[0]["spec"]["shape"] == "answer" and draws[1]["spec"]["shape"] == "box"
    assert any(m.get("cmd") == "point" for m in sends)
    assert len(out.splitlines()) == 3                       # one result line for the answer and each mark


def test_zoom_returns_text_and_picture():
    w, _ = make()
    out = w.zoom({"x": 10, "y": 20, "w": 100, "h": 50})
    assert out[0]["text"].startswith("Inspect of 10,20") and out[1]["type"] == "image"
    assert "at least" in G.zoom(FakeHands(), 1, 1, 2, 2)


# ---- the confirmation pill follows the pending approval ---------------------------------------------------------
def test_pill_appears_answers_and_goes():
    w, nova = make()
    ap = nova.brain.approvals
    ap.pending = {"key": "step:x", "reason": "it sends a message to Lina", "turn": 3, "at": 1.0}
    w.check_pill()
    (cid, summary, seconds), = nova.companion.named("confirm")
    assert cid == "ask-1" and summary.startswith("It sends a message") and seconds == 4.0
    w.check_pill()
    assert len(nova.companion.named("confirm")) == 1         # shown once
    w.drawer.on_event({"event": "confirm", "id": cid, "approved": True, "timeout": False})
    assert nova.answers == [True]                           # Now: the same path as Return or a spoken yes
    ap.pending = None
    w.check_pill()


def test_pill_withdrawn_when_the_question_ends_and_setting_off():
    w, nova = make()
    ap = nova.brain.approvals
    ap.pending = {"key": "k", "reason": "asks", "turn": 3, "at": 1.0}
    w.check_pill()
    ap.pending = None
    w.check_pill()
    assert nova.companion.named("confirm_done")
    nova.brain.settings.data["companion"]["confirm_pill"] = False
    ap.pending = {"key": "k3", "reason": "asks", "turn": 3, "at": 3.0}
    w.check_pill()
    assert len(nova.companion.named("confirm")) == 1


@pytest.mark.parametrize("how", [{"approved": True}, {"approved": False}, {"approved": False, "timeout": True}])
def test_an_answered_or_run_out_pill_does_not_come_back(how):
    w, nova = make()
    ap = nova.brain.approvals
    ap.pending = {"key": "k", "reason": "asks", "turn": 3, "at": 1.0}
    w.check_pill()
    w.drawer.on_event({"event": "confirm", "id": "ask-1", **how})
    w.check_pill()                                            # the question is still open: the answer is queued
    assert len(nova.companion.named("confirm")) == 1
    ap.pending = {"key": "k", "reason": "asks", "turn": 4, "at": 2.0}      # asked again: a new pill
    w.check_pill()
    assert len(nova.companion.named("confirm")) == 2


# ---- preview flight ---------------------------------------------------------------------------------------------
def test_preview_flies_then_withdraws_when_not_sent():
    w, nova = make()
    assert w.preview_start("left_click", {"coordinate": [400, 200]}, {})
    assert nova.companion.named("preview") == [(200.0, 100.0)]
    w.preview_end("ask")
    assert nova.companion.named("cancel_preview")
    assert w.preview_start("left_click", {"global_points": [[5, 6]]}, {})
    assert not w.preview_start("type", {"text": "x"}, {})
    assert not w.preview_start("left_click", {}, {"target": {"role": "AXButton"}})
    assert w.preview_start("left_click", {}, {"target": {"frame": {"x": 0, "y": 0, "w": 10, "h": 10}}})


def test_insert_goes_through_the_hands():
    w, nova = make()
    w.drawer.insert("Hello")
    assert nova.brain.fast.acts == [[{"do": "insert", "text": "Hello"}]]


def test_no_wiring_without_companion():
    assert W.attach(types.SimpleNamespace(companion=None)) is None
