"""Reading a window with hundreds of one control, and a press that opens a menu. No real app is read."""
import pytest

from novakit.hands import ax, axread, axtable


def node(role, title="", kids=(), y=10):
    return {"AXRole": role, "AXTitle": title, "AXChildren": list(kids), "frame": {"x": 10, "y": y, "w": 20, "h": 10}}


def _fake_app(monkeypatch, top):
    for mod, name, fn in ((ax, "app_element", lambda pid: {}), (axread, "windows_of", lambda app: [top]),
                          (axread, "open_layers", lambda app, windows: []), (ax, "enable_web_ax", lambda pid: True),
                          (ax, "attrs", lambda n: n), (ax, "attr", lambda n, k: n.get(k)),
                          (ax, "selected_range", lambda n: (n["caret"], 0) if "caret" in n else None),
                          (ax, "frame_of", lambda d: d.get("frame")), (axtable, "register", lambda el, d, pid, table: d["AXTitle"])):
        monkeypatch.setattr(mod, name, fn)


def test_a_sheet_full_of_cells_leaves_room_for_the_buttons(monkeypatch):
    cells = [node("AXCell", f"cell {i}", y=100 + i * 10) for i in range(900)]
    _fake_app(monkeypatch, node("AXWindow", "Book", [node("AXGroup", "sheet", cells),
                                                     node("AXGroup", "bar", [node("AXButton", f"t{i}", y=2000) for i in range(30)])]))
    got = axtable.elements(app_pid=1, max_items=100)
    assert sum(e["role"] == "AXButton" for e in got) == 30 and len(got) == 100 and got.truncated


def test_a_cut_list_keeps_the_page_over_the_window_around_it(monkeypatch):
    tabs = [node("AXRadioButton", f"tab {i}", y=5) for i in range(40)]          # a browser's tab strip, read first
    page = [node(role, f"result {i}", y=200 + i * 10) for i in range(30) for role in ("AXLink", "AXStaticText")]
    _fake_app(monkeypatch, node("AXWindow", "Browser", [node("AXGroup", "tabs", tabs),
                                                        node("AXWebArea", "Results", page)]))
    got = axtable.elements(app_pid=1, max_items=60)
    assert len(got) == 60 and got.truncated and not any(e["role"] == "AXRadioButton" for e in got)


def test_a_long_text_area_shows_what_leads_up_to_its_caret(monkeypatch):
    session = "Last login: Fri\n" + "\n" * 20 + "x" * 200 + "\n>>> print(6 * 7)\n42\n>>> "
    area = dict(node("AXTextArea", "", y=50), AXValue=session, caret=len(session))
    notes = dict(node("AXTextArea", "Notes", y=90), AXValue="Shopping list: " + "eggs " * 40)  # no caret: its start
    _fake_app(monkeypatch, node("AXWindow", "Shell", [area, notes]))
    got = {e["title"]: e for e in axtable.elements(app_pid=1)}
    shell = next(e for e in got.values() if e["title"].startswith("..."))
    assert "42" in shell["value"] and shell["value"].rstrip().endswith(">>>")
    assert got["Notes"]["value"].startswith("Shopping list")
    assert "42" in axtable.format_ax({"name": "Shell"}, [dict(shell, id="e1")], None)


@pytest.mark.parametrize("err, action, ok", [(0, "AXPress", True), (ax.CANNOT_COMPLETE, "AXPress", True),
                                             (ax.CANNOT_COMPLETE, "AXConfirm", False), (-25205, "AXPress", False)])
def test_a_press_that_opened_a_menu_is_not_pressed_again(monkeypatch, err, action, ok):
    monkeypatch.setattr(ax, "A", type("Api", (), {"AXUIElementPerformAction": staticmethod(lambda el, act: err)}))
    assert ax.perform(object(), action) is ok
