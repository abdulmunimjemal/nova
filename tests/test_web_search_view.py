"""Searching a web page finds controls by their names and by the details of the item they sit in."""
from novakit.hands import webpage

VIEW = {"title": "Shop", "url": "https://shop.example/list", "scroll": 0, "height": 900, "more": 0, "elements": [
    {"id": "w1", "role": "link", "label": "Home", "view": True},
    {"id": "w2", "role": "link", "label": "Night Train", "row": "£21.10 In stock", "view": True},
    {"id": "w3", "role": "link", "label": "Low Tide", "row": "£9.40 In stock", "view": False}]}


def test_a_search_lists_the_items_whose_details_hold_its_words():
    out = webpage.format_web(VIEW, "£")
    assert "2 controls match" in out and "w2" in out and "w3" in out and "Home" not in out


def test_a_search_that_matches_nothing_shows_the_whole_page():
    out = webpage.format_web(VIEW, "price")
    assert "Nothing matches" in out and all(i in out for i in ("w1", "w2", "w3"))


def test_a_target_not_on_the_page_comes_back_with_what_is_there(monkeypatch):
    from novakit.hands import fasthands, seeing
    monkeypatch.setattr(seeing, "RESOLVE_WAIT", 0.05)
    monkeypatch.setattr(webpage, "find_text", lambda text, typing=False: {})
    monkeypatch.setattr(webpage, "web_view", lambda max_items=60: {**VIEW, "elements": VIEW["elements"] + [
        {"id": "w9", "role": "button", "label": "More actions", "view": True}]})
    hands = fasthands.FastHands(web_only=True)
    hands.pointer_lane = None
    err = hands.resolve_target("Forward", None)["error"]
    assert "could not find 'Forward' on the page" in err and "w9" in err and "More actions" in err
