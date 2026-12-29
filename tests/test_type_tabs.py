"""Tabs in typed text are real Tab key presses (spreadsheet cells), newlines real Returns. No real input."""
from novakit.hands import ax
from novakit.hands import computer


def test_tabs_and_newlines_become_keys(monkeypatch):
    seq = []
    c = computer.Computer.__new__(computer.Computer)
    monkeypatch.setattr(ax, "secure_input_on", lambda: False)
    monkeypatch.setattr(c, "key", lambda combo, *a, **k: seq.append(("key", combo)), raising=False)
    monkeypatch.setattr(c, "_type_run", lambda text, check=None: seq.append(("text", text)), raising=False)
    c.type_text("Item\tAmount\nRent\t1200")
    assert seq == [("text", "Item"), ("key", "tab"), ("text", "Amount"), ("key", "return"),
                   ("text", "Rent"), ("key", "tab"), ("text", "1200")]
