"""After a click by screen position the act result carries a fresh screenshot (games, canvases), and look
says when the front app is on another monitor. Fakes only: no real screen, no real input."""
import types

from novakit.brain import tools as bt


class _Comp:
    display = {"index": 2}
    size = (1568, 882)

    def screenshot(self):
        return b"\xff\xd8fakejpeg"


def _brain(web_only=False):
    b = types.SimpleNamespace(fast=types.SimpleNamespace(web_only=web_only, note_look=lambda: None),
                              computer=_Comp())
    b._after_position_act = types.MethodType(bt.BrainToolsMixin._after_position_act, b)
    b._front_app_elsewhere = types.MethodType(bt.BrainToolsMixin._front_app_elsewhere, b)
    return b


def test_position_click_returns_a_fresh_screenshot(monkeypatch):
    monkeypatch.setattr(bt, "image_block", lambda data: {"type": "image", "n": len(data)})
    monkeypatch.setattr(bt.handswire, "after_look", lambda brain: "")
    monkeypatch.setattr("time.sleep", lambda s: None)
    b = _brain()
    note, img = b._after_position_act({"steps": ["click 237 365"]}, "Done: clicked.")
    assert img["type"] == "image" and "monitor 2" in note and "replaces your last look" in note


def test_id_clicks_failures_and_headless_get_no_screenshot(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    b = _brain()
    assert b._after_position_act({"steps": ["click w24"]}, "Done.") is None
    assert b._after_position_act({"steps": ["click 237 365"]}, "Nothing ran: no steps.") is None
    assert _brain(web_only=True)._after_position_act({"steps": ["click 237 365"]}, "Done.") is None


def test_look_on_the_wrong_monitor_says_where_the_app_is(monkeypatch):
    monkeypatch.setattr(bt.displays_mod, "screen_layout", lambda: {"windows": [["Google Chrome", "tic tac toe", {"index": 2}]]})
    b = _brain()
    b.front_app_name = lambda: "Google Chrome"
    assert "on monitor 2" in b._front_app_elsewhere(1)
    assert b._front_app_elsewhere(2) == ""
