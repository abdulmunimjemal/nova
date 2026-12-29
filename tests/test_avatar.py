"""The avatar in the mascot's place: its settings, the colours worked out for it, and what the windows get."""
import random
import re

import pytest

from novakit import settings as S
from novakit.app import act
from novakit.settings import avatar, drawing
from novakit.ui import avatar_shots, panels

HEX = re.compile(r"#[0-9a-f]{6}([0-9a-f]{2})?")


def test_the_mascot_is_the_default():
    assert S.DEFAULTS["mascot"]["style"] == "mascot"
    assert "avatar" not in drawing.mascot_look(S.DEFAULTS)


def test_every_part_asked_for_can_be_picked():
    assert {"curls", "afro", "long", "braids", "bun", "short", "bald"} <= set(avatar.options("hair"))
    assert {"none", "beanie", "cap", "hijab", "turban"} <= set(avatar.options("headwear"))
    assert {"none", "round", "square"} <= set(avatar.options("glasses"))
    assert {"none", "stubble", "moustache", "full"} <= set(avatar.options("beard"))
    assert {"none", "studs", "hoops"} <= set(avatar.options("earrings"))
    assert 8 <= len(avatar.options("skin")) <= 10
    assert all(slot["default"] in avatar.options(name) for name, slot in avatar.SLOTS.items())


@pytest.mark.parametrize("key,given,kept", [("mascot.style", "Avatar", "avatar"), ("mascot.avatar.hair", "Afro", "afro"),
                                            ("mascot.avatar.skin", "deep", "deep")])
def test_what_the_avatar_settings_take(key, given, kept):
    assert S._validate(key, given) == (kept, None)


@pytest.mark.parametrize("key,given", [("mascot.style", "robot"), ("mascot.avatar.hair", "mohawk"),
                                       ("mascot.avatar.skin", "#aabbcc"), ("mascot.avatar.wings", "big")])
def test_what_they_refuse(key, given):
    clean, err = S._validate(key, given)
    assert clean is None and key in err


def test_the_look_carries_every_colour_the_art_names():
    for name, look in avatar_shots.looks().items():
        colours = look["avatar"]["colours"]
        assert all(HEX.fullmatch(v) for v in colours.values()), name
        art = avatar.PARTS
        shapes = [s for layer in art["base"].values() for s in layer] + [art["cheeks"]["shape"]] + art["eye"]["iris"]
        shapes += [s for slot in art["slots"] for o in slot.get("options", {}).values()
                   for layer in o.values() if isinstance(layer, list) for s in layer if isinstance(s, dict)]
        named = {s.get(k) for s in shapes for k in ("fill", "stroke")} - {None}
        named |= {stop[1] for g in art["gradients"].values() for stop in g["stops"]}
        missing = {n for n in named if not n.startswith("#") and n not in art["gradients"] and n not in colours}
        assert not missing, (name, missing)


def test_dark_hair_has_a_light_rim_and_deep_skin_its_own_brow():
    def colours(**parts):
        return avatar.look({"avatar": parts})["colours"]
    assert not colours(hair_colour="black")["hairRim"].endswith("00")
    assert colours(hair_colour="blonde")["hairRim"].endswith("00")
    assert colours(skin="ebony", hair_colour="white")["brow"] == "#160b0c"
    assert colours(skin="fair", hair_colour="white")["brow"] != "#160b0c"


def test_a_saved_pick_that_is_gone_is_the_default():
    assert avatar.chosen({"avatar": {"hair": "gone", "skin": "deep"}})["hair"] == "curls"
    assert avatar.chosen({})["skin"] == "tan"


def test_surprise_is_always_a_whole_avatar_that_can_be_saved():
    for seed in range(200):
        patch = avatar.surprise(random.Random(seed))
        assert patch["mascot.style"] == "avatar" and len(patch) == len(avatar.SLOTS) + 1
        assert all(S._validate(k, v)[1] is None for k, v in patch.items())
        assert not (patch["mascot.avatar.headwear"] == "hijab" and patch["mascot.avatar.beard"] != "none")


def test_asking_for_an_avatar_reaches_the_app(tmp_path):
    settings, sent = S.Settings(tmp_path / "settings.json"), []

    class Pipe:
        look = staticmethod(sent.append)

    act.follow_look(Pipe(), settings)
    said = S.run_settings_tool("update_settings", {"changes": [{"key": "mascot.style", "value": "avatar"},
                                                               {"key": "mascot.avatar.glasses", "value": "round"}]},
                               settings)
    assert said.startswith("Changed")
    look = drawing.mascot_look(settings.get())
    assert look["avatar"]["parts"]["glasses"] == "round" and look["avatar"]["colours"]["skin"].startswith("#")
    assert settings.get()["mascot"]["avatar"]["glasses"] == "round"


def test_settings_shows_each_character_its_own_choices():
    view = panels.prefs_schema(S.DEFAULTS)
    items = {it["key"]: it for g in view["groups"] if g["id"] == "look" for it in g["items"]}
    assert items["mascot.style"]["choices"] == ["mascot", "avatar"]
    assert items["mascot.colour"]["show_if"] == {"key": "mascot.style", "value": "mascot"}
    hair, skin = items["mascot.avatar.hair"], items["mascot.avatar.skin"]
    assert hair["show_if"]["value"] == "avatar" and hair["kind"] == "select" and "Short curls" in hair["names"]
    assert skin["kind"] == "swatches" and [s["id"] for s in skin["swatches"]] == skin["choices"]
    assert view["look"]["style"] == "mascot" and view["surprise"]["mascot.style"] == "avatar"


def test_setup_saves_the_avatar(tmp_path):
    from novakit.ui import backend, setup_api
    settings = S.Settings(tmp_path / "settings.json")
    b = backend.Backend(None, None, None, settings, data_dir_path=tmp_path)
    su = setup_api.Setup(b, keystore=(lambda v, k: True, lambda v: False), nova=lambda cmd: {"ok": False}, items=[])
    su.store().update(step="look", consent=True, choices={"provider": "anthropic"})
    assert su.view()["look"]["avatar"]["hair"] == "curls"
    out = su.act({"action": "next", "look": {"style": "avatar", "avatar": {"hair": "bun", "skin": "brown", "x": "y"}}})
    assert out["step"] == "ready" and not out["look"]["is_default"]
    assert drawing.mascot_look(settings.get())["avatar"]["parts"]["hair"] == "bun"
