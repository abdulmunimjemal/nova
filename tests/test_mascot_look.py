"""The mascot's look: the settings mascot.colour, mascot.tip and mascot.cheeks, and the {"look": ...} the app gets."""
import re
import time
from pathlib import Path

import pytest

from novakit import settings as S
from novakit.app import act
from novakit.settings import drawing
from novakit.setup import flow as sf
from novakit.ui import panels
from novakit.ui.overlay.client import Overlay
from novakit.ui.overlay_state import NullOverlay


@pytest.mark.parametrize("key,given,kept", [
    ("mascot.colour", "Teal", "teal"), ("mascot.colour", "#A1b2C3", "#a1b2c3"), ("mascot.tip", "Heart", "heart"),
    ("mascot.tip", "none", "none"), ("mascot.cheeks", "off", False)])
def test_what_the_look_settings_take(key, given, kept):
    assert S._validate(key, given) == (kept, None)


@pytest.mark.parametrize("key,given", [("mascot.colour", "mauve"), ("mascot.colour", "#12345"),
                                       ("mascot.colour", ""), ("mascot.tip", "crown")])
def test_what_they_refuse(key, given):
    clean, err = S._validate(key, given)
    assert clean is None and key in err


class Pipe:
    """The Overlay's message for a look, without a process."""
    look = Overlay.look

    def __init__(self):
        self.sent = []

    def _push(self, msg):
        self.sent.append(msg)


def until(check):
    end = time.time() + 5
    while not check() and time.time() < end:
        time.sleep(0.01)
    return check()


def test_the_app_gets_the_look_at_the_start_and_at_each_change(tmp_path):
    settings, pipe = S.Settings(tmp_path / "settings.json"), Pipe()
    act.follow_look(pipe, settings)
    assert pipe.sent == [{"look": {"colour": "#9d8cfb", "tip": "star", "cheeks": True, "style": "mascot"}}]
    settings.update({"mascot.colour": "green", "mascot.cheeks": "off"})
    assert until(lambda: len(pipe.sent) == 2)
    assert pipe.sent[-1] == {"look": {"colour": "#72d288", "tip": "star", "cheeks": False, "style": "mascot",
                                      "shades": drawing.shades("green")}}
    S.Settings(tmp_path / "settings.json").update({"mascot.tip": "dot"})       # saved by the window's process
    assert until(lambda: len(pipe.sent) == 3) and pipe.sent[-1]["look"]["tip"] == "dot"


def test_without_a_mascot_a_look_is_nothing():
    NullOverlay().look({"colour": "#000000"})


def test_settings_shows_the_look_in_its_own_group():
    group = next(g for g in panels.prefs_schema(S.DEFAULTS)["groups"] if g["id"] == "look")
    items = {it["key"]: it for it in group["items"]}
    colour = items["mascot.colour"]
    assert colour["kind"] == "colour" and colour["swatches"][0] == {"id": "violet", "name": "Violet", "hex": "#9d8cfb"}
    assert all(S._validate("mascot.colour", s["id"])[1] is None for s in colour["swatches"])
    assert items["mascot.tip"]["choices"] == ["star", "heart", "dot", "none"]
    assert items["mascot.cheeks"]["kind"] == "switch"


def test_the_look_step_may_be_skipped_and_leads_to_the_last():
    facts = {"consent": True, "provider": "anthropic", "demo": False, "needs_download": False}
    for move in ("next", "skip"):
        flow = sf.Flow("look")
        assert getattr(flow, move)(facts) and flow.step == "ready"


def test_setup_saves_the_look_and_skipping_changes_nothing(tmp_path, monkeypatch):
    from novakit.ui import backend, setup_api
    from novakit.ui.api_errors import BadRequest
    settings = S.Settings(tmp_path / "settings.json")
    b = backend.Backend(None, None, None, settings, data_dir_path=tmp_path)
    su = setup_api.Setup(b, keystore=(lambda v, k: True, lambda v: False), nova=lambda cmd: {"ok": False}, items=[])
    at_look = lambda: su.store().update(step="look", consent=True, choices={"provider": "anthropic"})    # noqa: E731
    at_look()
    view = su.view()
    assert view["step"] == "look" and view["look"]["is_default"] and view["look"]["colour"] == "violet"
    with pytest.raises(BadRequest):
        su.act({"action": "next", "look": {"colour": "mauve"}})
    out = su.act({"action": "skip", "look": {"colour": "blue"}})
    assert out["step"] == "ready" and settings.get()["mascot"]["colour"] == "violet"
    at_look()
    out = su.act({"action": "next", "look": {"colour": "#123ABC", "tip": "heart", "cheeks": False, "other": 1}})
    assert out["step"] == "ready" and not out["look"]["is_default"]
    assert drawing.mascot_look(settings.get()) == {"colour": "#123abc", "tip": "heart", "cheeks": False,
                                                  "style": "mascot", "shades": drawing.shades("#123abc")}


def test_violet_is_the_look_it_was_drawn_in():
    assert drawing.shades("violet") == drawing.shades("#9d8cfb") == {}


def test_every_part_follows_the_chosen_colour_the_same_way():
    teal = drawing.shades("teal")
    hls = drawing._hls
    # The body's main colour becomes the chosen one; white stays.
    assert teal["#9d8cfb"] == drawing.COLOURS["teal"] and teal["#ffffff"] == "#ffffff"
    turn = hls(drawing.COLOURS["teal"])[0] - hls(drawing.COLOURS["violet"])[0]
    for violet in ("#6a57e6", "#8f7df5", "#3a2c86", "#2a1f66", "#d9d0ff"):
        off = (hls(violet)[0] + turn - hls(teal[violet])[0] + 0.5) % 1 - 0.5
        assert abs(off) * 360 < 1.5                                       # rounded to whole 8-bit steps
    lights = [hls(teal[v])[1] for v in ("#6a57e6", "#9d8cfb", "#d4c8ff", "#fbf8ff")]     # lighter stays lighter
    assert lights == sorted(lights)


def test_a_very_dark_colour_still_leaves_a_face_to_see():
    assert drawing._hls(drawing.shades("#14213d")["#9d8cfb"])[1] > 0.5


def test_every_violet_the_app_and_the_setup_page_look_up_has_a_shade():
    root = Path(__file__).resolve().parents[1]
    asked = set()
    for name in ("Panel/MascotPage.swift", "Look/Mascot.swift"):
        text = (root / "macapp/Sources/NovaApp" / name).read_text()
        asked |= {"#" + c for c in re.findall(r"(?:\bshade|\btint|\bcolour)\(0x([0-9a-f]{6})", text)}
        asked |= {"#" + c for stops in re.findall(r"(?:body\(\[|\[\()(.*?)\], tint\)", text) for c in re.findall(r"0x([0-9a-f]{6})", stops)}
    page = (root / "novakit/ui/web/setup.html").read_text()
    mascot = page[page.index('id="mascot"'):page.index('class="m-q"')]
    asked |= set(re.findall(r'(?:stop-color|class="m-(?:antenna|hand|eyes|happy|worry|mouth|grin|frown)"[^>]*?(?:fill|stroke))="(#[0-9a-f]{6})"', mascot))
    asked -= {"#fff3b0", "#ffd76a", "#none"}                              # the antenna's light keeps its own colour
    assert len(asked) > 12 and asked <= set(drawing.VIOLETS), sorted(asked - set(drawing.VIOLETS))
