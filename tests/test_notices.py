"""Seeing the Mac's notifications: a code is found in any wording, nothing is kept or logged, the setting turns it off,
and a one-time-code field is offered only a code that arrived after the task began. Fakes only: no real banner."""
import logging

import pytest

from novakit.hands import notices
from novakit.hands.notices import Notices, candidates
from novakit.agent import policy
from novakit.brain import tools  # noqa: F401  (a tool declares its effect where it is declared)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(on=True, texts=()):
    clock, state = Clock(), {"on": on, "texts": list(texts)}
    n = Notices(reader=lambda: list(state["texts"]), enabled=lambda: state["on"], clock=clock)
    return n, clock, state


@pytest.mark.parametrize("text,code", [
    ("Your verification code is 482913. Do not share it.", "482913"),
    ("رمز التحقق الخاص بك هو ٤٨٢٩١٣", "482913"),
    ("Votre code est 123-456", "123456"),
    ("Dein Code: 123 456, gültig 10 Minuten", "123456"),
    ("验证码 839201，请勿泄露给他人", "839201"),
    ("Tu código es 4829", "4829"),
    ("Sign-in code: A7K9Q2", "A7K9Q2"),
    ("G-654321 is your code", "654321"),
])
def test_a_code_is_found_in_varied_wording_and_formats(text, code):
    assert code in candidates(text)


@pytest.mark.parametrize("text", ["Meeting at 12:30 on 2024-12-24", "Pay $1,234.56 now", "Call 555 123 4567"])
def test_times_dates_amounts_and_phone_numbers_are_not_codes(text):
    assert candidates(text) == []


def test_an_ambiguous_notification_hands_every_candidate_to_the_model():
    n, _, state = make(texts=["Order 2024 shipped. Your PIN is 7788"])
    n.look()
    out = n.report()
    assert "2024" in out and "7788" in out and "Order" in out


def test_nothing_is_kept_after_the_time_limit():
    n, clock, state = make(texts=["Code 482913"])
    n.look()
    assert n.recent()
    clock.t += notices.KEEP_S + 1
    state["texts"] = []
    n.look()
    assert n.recent(minutes=60) == [] and n.items == []
    assert "No notification" in n.report()


def test_the_same_banner_seen_twice_is_one_notice():
    n, _, _ = make(texts=["Code 482913"])
    n.look(); n.look()
    assert len(n.items) == 1


def test_turning_the_setting_off_stops_reading_and_forgets(caplog):
    n, _, state = make(texts=["Code 482913"])
    n.look()
    state["on"] = False
    assert n.recent() == [] and n.items == []
    assert "turned off" in n.report()
    n.look()
    assert n.items == []


def test_the_setting_is_on_by_default_and_changes_like_any_other():
    from novakit.settings import screen
    assert screen.DEFAULTS["notifications"]["read"] is True
    assert screen.validate("notifications.read", "off") == (False, None)


def test_the_reader_failing_leaks_nothing(caplog):
    def boom():
        raise RuntimeError("Code 482913 leaked")
    n = Notices(reader=boom)
    with caplog.at_level(logging.DEBUG):
        n.look()
    assert "482913" not in caplog.text and n.items == []


def test_nothing_reaches_logs_or_the_record(caplog, capsys):
    n, _, _ = make(texts=["Your code is 482913"])
    with caplog.at_level(logging.DEBUG):
        n.look(); n.report(); n.offer()
    out = capsys.readouterr()
    assert "482913" not in caplog.text + out.out + out.err
    assert "recent_notifications" in policy.PRIVATE_RESULTS


def test_reading_is_a_read_effect_so_a_turn_not_from_the_user_may_use_it():
    assert policy.effect("recent_notifications", {}) == "read"


def test_a_code_field_is_offered_only_a_code_newer_than_the_task():
    n, clock, state = make(texts=["Old code 111111"])
    n.look()
    clock.t += 30
    n.task_began()
    assert n.offer() == ""                      # arrived before the task
    clock.t += 5
    state["texts"] = ["New code 482913"]
    n.look()
    offer = n.offer()
    assert "482913" in offer and "111111" not in offer


def test_no_offer_without_a_task_or_with_reading_off():
    n, clock, state = make(texts=["Code 482913"])
    n.look()
    assert n.offer() == ""
    n.task_began(clock.t - 10)
    assert "482913" in n.offer()
    state["on"] = False
    assert n.offer() == ""


def test_the_page_listing_marks_a_code_field_and_offers_the_code(monkeypatch):
    from novakit.hands import webpage
    n, clock, _ = make(texts=["Code 482913"])
    n.task_began(clock.t - 5)
    n.look()
    monkeypatch.setattr(webpage, "notices", type("M", (), {"NOTICES": n}))
    view = {"url": "u", "title": "t", "scroll": 0, "height": 1, "view": 1, "more": 0, "text": "",
            "elements": [{"id": "w1", "role": "text field", "label": "Code", "view": True, "code": True, "secret": True}]}
    text = webpage.format_web(view)
    assert "one-time-code field" in text and "482913" in text
