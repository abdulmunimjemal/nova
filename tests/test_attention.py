"""With several monitors, Nova looks where the mouse is: the monitor it picks and what the model is told."""
from novakit import settings as settings_mod
from novakit.hands import capture, displays

A = {"index": 1, "id": 11, "main": True, "name": "Built-in", "x": 0, "y": 0, "w": 1728, "h": 1117}
B = {"index": 2, "id": 22, "main": False, "name": "Studio Display", "x": 1728, "y": 0, "w": 2560, "h": 1440}


def test_the_monitor_under_the_mouse_is_picked_even_when_the_front_window_is_elsewhere(tmp_path):
    mode = settings_mod.Settings(tmp_path / "s.json").get()["capture"]["display"]
    assert mode == "pointer"
    assert capture.pick_display(mode, [A, B], pointer=(2000, 300), front_display_id=11) is B


def test_the_model_is_told_where_the_mouse_is_and_what_is_under_it():
    lay = {"displays": [A, B], "windows": [("Warp", "nova", A), ("Chrome", "Design review", B)], "active": A,
           "pointer": B, "under_pointer": ("Chrome", "Design review")}
    text = displays.describe_layout(lay)
    assert "the mouse is on" in text and displays.monitor_label(B) in text
    assert "Under the mouse: Chrome: Design review." in text
