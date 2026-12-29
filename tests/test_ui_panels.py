"""The Settings panel and the command box placement (novakit/ui/panels.py). Pure logic: no AppKit, no window."""
from novakit import settings as S
from novakit.ui import panels


def items():
    return [it for g in panels.prefs_schema(S.DEFAULTS)["groups"] for it in g["items"]]


def test_every_value_a_control_offers_is_one_the_settings_accept():
    for it in items():
        for value in (it.get("min"), it.get("max"), *(it["choices"] or [])):
            if value is not None:
                _clean, err = S._validate(it["key"], value, S.DEFAULTS)
                assert err is None, (it["key"], value, err)


def test_the_panel_shows_saved_values_with_their_defaults():
    saved = {**S.DEFAULTS, "stay_awake_min": 7}
    shown = {it["key"]: it for g in panels.prefs_schema(saved)["groups"] for it in g["items"]}
    assert shown["stay_awake_min"]["value"] == 7 and shown["stay_awake_min"]["default"] == S.DEFAULTS["stay_awake_min"]
    assert shown["hotkeys.talk"]["kind"] == "shortcut"
    assert all(it["key"] in panels.LABELS for it in shown.values())


def test_command_box_is_a_popover_only_under_a_visible_icon_clear_of_the_notch():
    screen = (0, 0, 1512, 982)
    notch = panels.notch((0, 950, 660, 32), (852, 950, 660, 32))
    assert notch == (660, 950, 192, 32)
    assert panels.presentation((1200, 955, 24, 22), True, screen, notch) == "popover"
    assert panels.presentation((700, 955, 24, 22), True, screen, notch) == "floating"     # behind the notch
    assert panels.presentation((1200, 955, 24, 22), False, screen, notch) == "floating"   # hidden by another app
    assert panels.presentation((1600, 955, 24, 22), True, screen, notch) == "floating"    # on another screen
    assert panels.notch(None, (852, 950, 660, 32)) is None                                 # a Mac without a notch


def test_floating_box_sits_centred_under_the_menu_bar():
    assert panels.floating_origin((360, 560), (0, 0, 1512, 950)) == (576, 378)
