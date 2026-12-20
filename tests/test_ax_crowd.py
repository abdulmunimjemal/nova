"""Reading a window whose one kind of control is there by the hundred, and a press that opens a menu. No real app is read."""
import pytest

from novakit.hands import apps, ax, axread, axtable


@pytest.fixture
def window(monkeypatch):
    """A window made of dicts in place of the Accessibility tree."""
    def node(role, title="", kids=(), x=10, y=10):
        return {"AXRole": role, "AXTitle": title, "AXChildren": list(kids), "frame": {"x": x, "y": y, "w": 20, "h": 10}}

    def show(*kids):
        top = node("AXWindow", "Book", kids)
        monkeypatch.setattr(ax, "app_element", lambda pid: {})
        monkeypatch.setattr(axread, "windows_of", lambda app: [top])
        monkeypatch.setattr(axread, "open_layers", lambda app, windows: [])
        monkeypatch.setattr(ax, "enable_web_ax", lambda pid: True)
        monkeypatch.setattr(apps, "is_terminal", lambda pid: False)
        monkeypatch.setattr(ax, "attrs", lambda n: n)
        monkeypatch.setattr(ax, "attr", lambda n, name: n.get(name))
        monkeypatch.setattr(ax, "frame_of", lambda d: d.get("frame"))
        monkeypatch.setattr(axtable, "register", lambda el, d, pid, table: d["AXTitle"])
    return node, show


def test_a_sheet_full_of_cells_leaves_room_for_the_buttons(window):
    node, show = window
    cells = [node("AXCell", f"cell {i}", y=100 + i * 10) for i in range(900)]
    show(node("AXGroup", "sheet", cells), node("AXGroup", "bar", [node("AXButton", f"tool {i}", y=2000) for i in range(30)]))
    got = axtable.elements(app_pid=1, max_items=100)
    assert sum(e["role"] == "AXButton" for e in got) == 30
    assert sum(e["role"] == "AXCell" for e in got) == 70             # the cells fill what is left
    assert got.truncated
    assert not any("_late" in e for e in got)


def test_a_window_that_fits_is_listed_whole_and_in_reading_order(window):
    node, show = window
    show(node("AXGroup", "", [node("AXCell", f"cell {i}", y=100 + i * 10) for i in range(80)]), node("AXButton", "Save", y=2000))
    got = axtable.elements(app_pid=1, max_items=100)
    assert [e["title"] for e in got] == [f"cell {i}" for i in range(80)] + ["Save"]
    assert not got.truncated


@pytest.mark.parametrize("err, action, ok", [(0, "AXPress", True), (ax.CANNOT_COMPLETE, "AXPress", True),
                                             (ax.CANNOT_COMPLETE, "AXShowMenu", True), (ax.CANNOT_COMPLETE, "AXConfirm", False),
                                             (-25205, "AXPress", False)])
def test_a_press_that_opened_a_menu_is_not_pressed_again(monkeypatch, err, action, ok):
    class Api:
        AXUIElementPerformAction = staticmethod(lambda el, act: err)
    monkeypatch.setattr(ax, "A", Api)
    assert ax.perform(object(), action) is ok
