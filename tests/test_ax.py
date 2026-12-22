"""Accessibility helpers with fake element tables: matching, secure fields, key combos and bad ids."""
from novakit.hands import ax, axact, axmatch, axpost


def el(role, title, y, **kw):
    return dict(role=role, title=title, frame=dict(x=10, y=y, w=80, h=20), **kw)


def test_rank_prefers_the_match_on_top_and_finds_nothing_when_nothing_fits():
    table = [el("AXTextField", "Search", 10), el("AXButton", "Send", 500), el("AXButton", "Send", 300, layer="dialog")]
    assert axmatch.rank("send button", table)[0]["layer"] == "dialog"
    assert axmatch.rank("nothing like it", table) == []


def test_secure_fields_are_recognised():
    assert ax.is_secure("AXTextField", "AXSecureTextField") and ax.is_secure("AXSecureTextField", "")
    assert not ax.is_secure("AXTextField", "")


def test_key_combos_parse_and_unknown_keys_are_refused():
    code, flags = axpost.parse_combo("cmd+shift+]")
    assert code == 30 and flags & axpost.Q.kCGEventFlagMaskCommand and flags & axpost.Q.kCGEventFlagMaskShift
    assert axpost.parse_combo("cmd+nope") is None


def test_unknown_id_fails_cleanly():
    assert axact.press("e999999") is False and axact.set_text("nope", "x") is False
