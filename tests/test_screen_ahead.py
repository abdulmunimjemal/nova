"""A picture of the screen goes with the request when the local model says the words are about it, and never when the
screen is private."""
import io
import types

import pytest
from PIL import Image

from novakit.app import commands
from novakit.app.commands import CommandsMixin
from novakit.hands.capture import CaptureRefused

out = io.BytesIO()
Image.new("RGB", (1456, 941)).save(out, "JPEG")
JPEG = out.getvalue()


def a_nova(got, shot=lambda: JPEG):
    n = CommandsMixin.__new__(CommandsMixin)
    n.brain = types.SimpleNamespace(computer=types.SimpleNamespace(screenshot=shot), target_attention=lambda *a: None, settings=types.SimpleNamespace(
        get=lambda: {"decider": {"see_cut": 0.5}, "chat": {"screen_every_s": 30}}))
    n.ask_road = lambda text: types.SimpleNamespace(wait=lambda timeout=0.0: got)
    return n


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(commands, "log", lambda *a: None)


@pytest.mark.parametrize("got, chatting, sent", [
    ({"see": 0.8}, False, True), ({"see": 0.2}, False, False), ({"see": 0.2}, True, True), (None, False, False)])
def test_when_a_picture_goes_with_the_words(got, chatting, sent):
    out = a_nova(got).screen_ahead("is this a good deal", chatting)
    assert bool(out) is sent and (not sent or out[1]["type"] == "image")


def test_a_private_screen_sends_nothing_and_never_stops_the_request():
    def refused():
        raise CaptureRefused("Private mode")
    assert a_nova({"see": 0.9}, shot=refused).screen_ahead("what is this", True) == []
    n = a_nova({"see": 0.9})
    n.brain = None
    assert n.screen_ahead("what is this", True) == []
