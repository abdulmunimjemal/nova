"""A notification banner's full-screen Notification Center overlay never blocks Nova's clicks."""
from novakit.hands import windows


def _w(owner, layer, w, h):
    return {"kCGWindowOwnerName": owner, "kCGWindowLayer": layer,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": w, "Height": h}}


def test_full_screen_notification_overlay_is_click_through():
    assert windows.click_through(_w("Notification Center", 21, 1728, 1117))


def test_real_windows_still_count():
    assert not windows.click_through(_w("Safari", 0, 1728, 1117))
    assert not windows.click_through(_w("Notification Center", 21, 360, 90))   # the banner itself
