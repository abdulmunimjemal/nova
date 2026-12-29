"""Typing into a button that opens a field (a search icon): it is clicked, and the text goes to the field it opens."""
from types import SimpleNamespace

import pytest

from novakit.hands import act_run, act_web
from novakit.hands.act_state import STOP, Step


def run_on(page, monkeypatch, focus_after_click):
    clicked, stopped = [], []
    monkeypatch.setattr(act_web.webpage, "web_describe", lambda ids: {i: page[i] for i in ids if i in page})
    monkeypatch.setattr(act_web.webpage, "text_has_focus", lambda: bool(clicked) and focus_after_click)
    monkeypatch.setattr(act_web, "page_step", lambda run, step: clicked.append(step.target))
    run = SimpleNamespace(dry=False, t_mark=0.0, stepped=lambda t: None, until_still=lambda: None,
                          hands=SimpleNamespace(_sleep=lambda s, t: None),
                          stop=lambda why: stopped.append(why) or STOP)
    return run, clicked, stopped


@pytest.mark.parametrize("opens, want", [(True, True), (False, STOP)])
def test_a_button_is_clicked_and_typing_goes_to_the_field_it_opens(monkeypatch, opens, want):
    run, clicked, stopped = run_on({"w7": {"role": "AXButton"}}, monkeypatch, opens)
    got = act_web.opens_field(run, Step({"do": "type", "id": "w7", "text": "hello"}, "type", "w7"))
    assert got == want and clicked == ["w7"]
    assert bool(stopped) is not opens and (opens or "not a field" in stopped[0])


def test_a_real_field_is_typed_into_as_it_is(monkeypatch):
    run, clicked, _ = run_on({"w2": {"role": "AXTextField"}}, monkeypatch, True)
    assert act_web.opens_field(run, Step({"do": "type", "id": "w2", "text": "x"}, "type", "w2")) is False and not clicked


def test_after_the_click_the_text_goes_to_the_focus_not_back_to_the_button():
    step = Step({"do": "type", "id": "w8", "target": "Search", "x": 4, "y": 5, "text": "flexbox", "submit": True}, "type", "w8")
    again = act_run.at_focus(step)
    assert again.target == "" and again.fields == {"do": "type", "text": "flexbox", "submit": True}
