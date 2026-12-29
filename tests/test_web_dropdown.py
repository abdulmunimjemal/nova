"""A dropdown on a page: the view shows what it holds and offers, and typing into it chooses an option."""
from types import SimpleNamespace

from novakit.hands import act_web, webpage
from novakit.hands.act_state import NEXT, Step


def test_the_view_shows_a_dropdowns_choice_and_options():
    v = {"title": "Tasks", "url": "https://tasks.example/", "scroll": 0, "height": 800, "more": 0, "elements": [
        {"id": "w20", "role": "select", "label": "Priority", "value": "medium", "options": ["low", "medium", "high"], "view": True}]}
    assert "w20 select 'Priority' value='medium' options: low, medium, high" in webpage.format_web(v)


def test_typing_into_a_dropdown_chooses_an_option(monkeypatch):
    queued = []
    monkeypatch.setattr(act_web.webpage, "web_describe", lambda ids: {i: {"role": "AXPopUpButton"} for i in ids})
    monkeypatch.setattr(act_web, "_judge", lambda run, step: NEXT)
    run = SimpleNamespace(web_frames={}, dry=False, mode="drive", clicking=True, queue_web=queued.append,
                          hands=SimpleNamespace(web_only=False, _show=lambda *a: None))
    step = Step({"do": "type", "id": "w20", "text": "low"}, "type", "w20")
    assert act_web.page_step(run, step) == NEXT
    assert queued == [{"do": "select", "id": "w20", "text": "low"}]
