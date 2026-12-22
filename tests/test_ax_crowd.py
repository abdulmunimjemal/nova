"""Reading a window with hundreds of one control, and a press that opens a menu. No real app is read."""
import pytest

from novakit.hands import apps, ax, axread, axtable


def node(role, title="", kids=(), y=10):
    return {"AXRole": role, "AXTitle": title, "AXChildren": list(kids), "frame": {"x": 10, "y": y, "w": 20, "h": 10}}


def test_a_sheet_full_of_cells_leaves_room_for_the_buttons(monkeypatch):
    cells = [node("AXCell", f"cell {i}", y=100 + i * 10) for i in range(900)]
    top = node("AXWindow", "Book", [node("AXGroup", "sheet", cells), node("AXGroup", "bar", [node("AXButton", f"t{i}", y=2000) for i in range(30)])])
    for mod, name, fn in ((ax, "app_element", lambda pid: {}), (axread, "windows_of", lambda app: [top]),
                          (axread, "open_layers", lambda app, windows: []), (ax, "enable_web_ax", lambda pid: True),
                          (apps, "is_terminal", lambda pid: False), (ax, "attrs", lambda n: n), (ax, "attr", lambda n, k: n.get(k)),
                          (ax, "frame_of", lambda d: d.get("frame")), (axtable, "register", lambda el, d, pid, table: d["AXTitle"])):
        monkeypatch.setattr(mod, name, fn)
    got = axtable.elements(app_pid=1, max_items=100)
    assert sum(e["role"] == "AXButton" for e in got) == 30 and len(got) == 100 and got.truncated


@pytest.mark.parametrize("err, action, ok", [(0, "AXPress", True), (ax.CANNOT_COMPLETE, "AXPress", True),
                                             (ax.CANNOT_COMPLETE, "AXConfirm", False), (-25205, "AXPress", False)])
def test_a_press_that_opened_a_menu_is_not_pressed_again(monkeypatch, err, action, ok):
    monkeypatch.setattr(ax, "A", type("Api", (), {"AXUIElementPerformAction": staticmethod(lambda el, act: err)}))
    assert ax.perform(object(), action) is ok
