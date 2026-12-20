"""The same tool call a third time in one exchange does not run; the model is told to move on."""
from novakit.hands.screen_run import ScreenRunMixin


def test_third_identical_call_is_not_run():
    m = ScreenRunMixin.__new__(ScreenRunMixin)
    m._same_calls = {}
    assert m._repeat_call("open_app", {"name": "Notes"}) is None
    assert m._repeat_call("open_app", {"name": "Notes"}) is None
    out = m._repeat_call("open_app", {"name": "Notes"})
    assert out and out.startswith("Not run")
    assert m._repeat_call("open_app", {"name": "Safari"}) is None
    assert m._repeat_call("act", {"steps": []}) is None
