"""Accessibility helpers with fake element tables: matching, secure fields, key combos and bad ids."""
from novakit.hands import ax, axact, axmatch, axpost, axread


def el(role, title, y, **kw):
    return dict(role=role, title=title, frame=dict(x=10, y=y, w=80, h=20), **kw)


def test_rank_prefers_the_match_on_top_and_finds_nothing_when_nothing_fits():
    table = [el("AXTextField", "Search", 10), el("AXButton", "Send", 500), el("AXButton", "Send", 300, layer="dialog")]
    assert axmatch.rank("send button", table)[0]["layer"] == "dialog"
    assert axmatch.rank("nothing like it", table) == []


def test_a_control_is_found_by_its_name_its_kind_only_tells_them_apart():
    table = [el("AXButton", "Cancel", 10), el("AXButton", "Save", 40), el("AXButton", "Save As…", 70),
             el("AXSearchField", "", 100, description="Search mail"), el("AXStaticText", "Search results", 130)]
    assert [c["title"] for c in axmatch.rank("the Save As button please", table)] == ["Save As…"]
    assert axmatch.rank("search field", table)[0]["role"] == "AXSearchField"
    assert axmatch.rank("Submit button", table) == []            # a kind alone matches nothing
    assert axmatch.rank("löschen", [el("AXButton", "Löschen", 10)])[0]["title"] == "Löschen"   # any script


def test_secure_fields_are_recognised():
    assert ax.is_secure("AXTextField", "AXSecureTextField") and ax.is_secure("AXSecureTextField", "")
    assert not ax.is_secure("AXTextField", "")


def test_background_events_go_to_the_one_app_as_drive_plans_without_their_pauses(monkeypatch):
    from novakit.hands import inputs
    sent = []
    monkeypatch.setattr(axact, "confirm_or_cancel", lambda pid, combo: None)
    monkeypatch.setattr(inputs, "PidPoster", lambda pid: type("P", (), {"post": lambda self, e: sent.append((pid, e))})())
    assert axpost.background_key(7, "cmd+shift+t")["via"] == "pid-events"
    assert [(p, e["kind"], e.get("key")) for p, e in sent] == [
        (7, "key_down", "cmd"), (7, "key_down", "shift"), (7, "key_down", "t"),
        (7, "key_up", "t"), (7, "key_up", "shift"), (7, "key_up", "cmd")]
    assert axpost.background_key(7, "cmd+nope") == {"ok": False, "via": "none", "error": "unknown key 'cmd+nope'"}
    sent.clear()
    monkeypatch.setattr(axread, "hit", lambda x, y, pid: None)
    assert axpost.background_click(7, 40, 50)["ok"]
    assert [e["kind"] for _, e in sent] == ["move", "down", "up"]


def test_unknown_id_fails_cleanly():
    assert axact.press("e999999") is False and axact.set_text("nope", "x") is False
