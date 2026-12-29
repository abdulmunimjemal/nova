"""After a click by screen position the act result carries the fresh screen (games, canvases), and look
says when the front app is on another monitor. Fakes only: no real screen, no real input."""
import types

from novakit.hands import actgrammar_space as AGS
from novakit.hands import screen_run as sr
from novakit.brain import tools as bt
from novakit.hands import displays


class _Comp:
    display = {"index": 2}
    size = (1568, 882)

    def screenshot(self):
        return b"\xff\xd8fakejpeg"


def _brain(visual=True, shot=b"\xff\xd8fakejpeg", picture_after_act=True):
    comp = _Comp()
    comp.screenshot = lambda: shot
    run = types.SimpleNamespace(visual=visual, last_shot=None)
    b = types.SimpleNamespace(run=run, computer=comp, _srlog=lambda *_: None,
                              _cfg=lambda _name: {"picture_after_act": picture_after_act})
    b.with_picture = types.MethodType(sr.ScreenRunMixin.with_picture, b)
    b._front_app_elsewhere = types.MethodType(bt.BrainToolsMixin._front_app_elsewhere, b)
    return b


def test_act_by_position_brings_the_screen_back_so_no_look_is_needed(monkeypatch):
    monkeypatch.setattr(sr.displays, "image_block", lambda data: {"type": "image", "n": len(data)})
    b, results = _brain(), []
    b.with_picture(["act"], results)
    assert results[0]["text"].startswith("[screen now]") and "monitor 2" in results[0]["text"].lower()
    assert "no look needed" in results[0]["text"] and results[1]["type"] == "image"


def test_an_unchanged_screen_is_said_so_the_model_does_not_look(monkeypatch):
    monkeypatch.setattr(sr.displays, "image_block", lambda data: {"type": "image"})
    b = _brain()
    b.with_picture(["act"], [])
    results = []
    b.with_picture(["act"], results)
    assert len(results) == 1 and "exactly the same" in results[0]["text"] and "No look needed" in results[0]["text"]


def test_a_failed_picture_says_look_is_needed():
    b = _brain()
    b.computer.screenshot = lambda: (_ for _ in ()).throw(RuntimeError("no screen"))
    results = []
    b.with_picture(["act"], results)
    assert "call look" in results[0]["text"]


def test_no_picture_when_it_is_off_not_by_the_picture_or_the_round_ended_with_a_look():
    for b, names in ((_brain(picture_after_act=False), ["act"]), (_brain(visual=False), ["act"]),
                     (_brain(), ["act", "look"]), (_brain(), ["see"])):
        results = []
        b.with_picture(names, results)
        assert results == []


def test_steps_at_a_screen_position_are_found_in_every_form():
    assert AGS.uses_position(["click 237 365"])
    assert AGS.uses_position('[{"do": "drag", "x": 1, "y": 2, "x2": 5, "y2": 6}]')
    assert AGS.uses_position([{"do": "click_xy", "x": 4, "y": 5}])
    assert not AGS.uses_position(["click w24", "press cmd+t"])


def test_look_on_the_wrong_monitor_says_where_the_app_is(monkeypatch):
    monkeypatch.setattr(displays, "screen_layout", lambda: {"windows": [["Google Chrome", "tic tac toe", {"index": 2}]]})
    b = _brain()
    b.front_app_name = lambda: "Google Chrome"
    assert "on monitor 2" in b._front_app_elsewhere(1)
    assert b._front_app_elsewhere(2) == ""
