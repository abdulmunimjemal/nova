"""The active block: what Nova has in mind about the person when a conversation starts. Everything while it fits, the
strongest within the budget when it does not, and the same text all day for the same memory. Temp folders and a
made-up clock only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory.memory import Memory, human_day, relative_day  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402


@pytest.fixture
def clock(monkeypatch):
    now = {"ts": "2027-01-04T10:00:00+00:00"}
    monkeypatch.setattr(store_mod, "now_iso", lambda: now["ts"])
    return now


@pytest.fixture
def mem(tmp_path, clock):
    return Memory(tmp_path / "memory")


LENA = [{"name": "Lena", "type": "person", "relation": "sister"}]


def test_while_everything_fits_everything_is_there_in_its_place(mem):
    mem.remember("Maya is vegetarian.", kind="preference", importance=4)
    mem.remember("Lena lives in Porto.", about=LENA)
    mem.remember("Maya's driving test is on Fri 15 Jan 2027.", kind="event", happens_at="2027-01-15")
    block = mem.active_block()
    about, people, coming = block.index("About "), block.index("Close people"), block.index("Coming up")
    assert about < people < coming
    assert "- Maya is vegetarian. (said 4 Jan 2027)" in block
    assert "- Lena, sister: Lena lives in Porto." in block
    assert "- Is in 11 days, Friday next week: Maya's driving test is on Fri 15 Jan 2027. (Fri 15 Jan)" in block
    assert mem.active_block() == block                       # same memory, same day: the same text


def test_over_budget_the_pinned_and_strongest_stay_and_the_rest_are_named(mem, clock):
    mem.remember("Maya wants short spoken answers.", kind="preference", pinned=True, importance=2)
    for n in range(40):
        mem.remember(f"Maya mentioned small thing number {n} about her week, nothing much.", importance=1)
    for n in range(12):
        mem.remember(f"Friend{chr(65 + n)} plays chess with Maya on Sundays at the club.", importance=2,
                     about=[{"name": f"Friend{chr(65 + n)}", "type": "person", "relation": "friend"}])
    big = mem.remember("Maya became a mother on 2 Dec 2026.", kind="event", importance=5)
    block = mem.active_block(tokens=300)
    assert len(block) <= 300 * 4 + 200
    assert "short spoken answers" in block and mem.item(big)["text"] in block
    assert "small thing number 39" not in block
    assert "What else you know about:" in block                 # the rest is still known, by name
    clock["ts"] = "2027-01-04T22:30:00+00:00"
    assert mem.active_block(tokens=300) == block                 # later the same day: the same bytes


def test_a_changed_fact_is_a_timeline_with_what_holds_now_marked(mem, clock):
    leeds = mem.remember("Felix lives in Leeds.")
    york = mem.relate(leeds, "change", "Felix lives in York.", valid_from="2027-01-02")
    assert ("- Changed over time, in order:\n"
            "    1. until Sat 2 Jan (ended 2 days ago): Felix lives in Leeds.\n"
            "    2. NOW, since Sat 2 Jan (2 days): Felix lives in York.") in mem.active_block()
    clock["ts"] = "2027-03-20T10:00:00+00:00"
    hull = mem.relate(york, "change", "Felix lives in Hull.", valid_from="2027-03-20")
    clock["ts"] = "2027-06-01T10:00:00+00:00"
    block = mem.active_block()
    assert ("    1. until early January 2027 (Sat the 2nd) (ended 4 months and 30 days ago): Felix lives in Leeds.\n"
            "    2. from early January 2027 (Sat the 2nd) to mid March 2027 (Sat the 20th) (2 months and 18 days, "
            "ended 2 months and 12 days ago): Felix lives in York.\n"
            "    3. NOW, since mid March 2027 (Sat the 20th) (2 months and 12 days): Felix lives in Hull.") in block
    assert mem.active_block() == block and hull in mem.active_ids


def test_past_events_leave_coming_up(mem, clock):
    mem.remember("Maya's exam is on Tue 5 Jan 2027.", kind="event", happens_at="2027-01-05")
    assert "Coming up" in mem.active_block()
    clock["ts"] = "2027-01-09T10:00:00+00:00"
    block = mem.active_block()
    assert "Coming up" not in block and "4 days ago" in block


def test_relative_days_read_like_a_person_says_them():
    assert relative_day("2027-01-05", "2027-01-04") == "tomorrow"
    assert relative_day("2027-01-04", "2027-01-04") == "today"
    assert relative_day("2026-11-23", "2027-01-04") == "42 days ago, last year"       # counted, never guessed
    assert relative_day("2027-01-15", "2027-01-04", week=True) == "in 11 days, Friday next week"
    assert relative_day("2027-01-08", "2027-01-04", week=True) == "in 4 days, Friday this week"
    assert relative_day("2026-12-29", "2027-01-04", week=True) == "6 days ago, Tuesday last week"
    assert relative_day("2027-06-04", "2027-01-04") == "in 5 months"
    assert relative_day("2024-10-04", "2027-01-04") == "2 years and 3 months ago"


def test_a_trip_over_several_days_is_coming_then_going_on_then_asked_about_after_its_last_day(mem, clock):
    trip = mem.remember("Maya is in Kyoto from Fri 8 Jan to Mon 18 Jan 2027.", kind="event", happens_at="2027-01-08",
                        ends_at="2027-01-18", importance=4, source="said")
    assert "- Is in 4 days, Friday this week: Maya is in Kyoto from Fri 8 Jan to Mon 18 Jan 2027. (Fri 8 Jan to Mon 18 Jan 2027)" in \
        mem.active_block()
    clock["ts"] = "2027-01-12T10:00:00+00:00"
    block = mem.active_block()
    assert "- Going on now: Maya is in Kyoto" in block.split("Coming up")[1] and mem.follow_ups() == []
    assert not mem.set_follow_up(trip, "asked")                    # still there: not yet the time to ask
    clock["ts"] = "2027-01-20T10:00:00+00:00"
    assert [i["id"] for i in mem.follow_ups()] == [trip] and "Happened 2 days ago: Maya is in Kyoto" in mem.active_block()
    assert mem.remember("A trip that ends before it starts.", kind="event", happens_at="2027-02-02",
                        ends_at="2027-02-01") and not mem.items()[-1]["ends_at"]


def test_dates_read_at_a_grain_that_fits_their_distance():
    assert human_day("2027-01-08", "2027-01-04") == "Fri 8 Jan"                       # this week: the weekday
    assert human_day("2026-12-30", "2027-01-04") == "Wed 30 Dec 2026"
    assert human_day("2027-02-01", "2027-01-04") == "Mon 1 Feb 2027"                  # weeks away: the day
    assert human_day("2026-11-27", "2027-03-01") == "late November 2026 (Fri the 27th)"   # months away: part of the month
    assert human_day("2026-10-01", "2026-07-01", "month") == "October 2026, day not known"   # never an invented day


def test_an_event_says_where_it_stands_today(mem, clock):
    mem.remember("Maya's recital is on Sat 9 Jan 2027.", kind="event", happens_at="2027-01-09")
    assert "- Is in 5 days, Saturday this week: Maya's recital" in mem.active_block()
    clock["ts"] = "2027-01-09T08:00:00+00:00"
    assert "- Is today: Maya's recital" in mem.active_block()
    clock["ts"] = "2027-01-12T08:00:00+00:00"
    assert "Happened 3 days ago: Maya's recital" in mem.active_block()


def test_what_was_told_in_confidence_stands_apart(mem):
    mem.remember("Maya is vegetarian.", kind="preference")
    mem.remember("Maya has started seeing a therapist.", private=True)
    block = mem.active_block()
    private = block.split("Between you and the user only\n")[1]
    assert "therapist" in private and "therapist" not in block.split("Between you and")[0]
    assert "This is everything you know about" in block


def test_a_change_told_without_a_day_shows_only_when_it_was_heard(mem, clock):
    liked = mem.remember("Maya loves the open-plan office.", kind="opinion")
    clock["ts"] = "2027-02-10T10:00:00+00:00"
    tired = mem.relate(liked, "change", "Maya finds the open-plan office draining.")
    clock["ts"] = "2027-03-01T10:00:00+00:00"
    mem.relate(tired, "change", "Maya loves the open-plan office again.")
    clock["ts"] = "2027-03-03T10:00:00+00:00"
    block = mem.active_block()
    assert "1. said Mon 4 Jan 2027 until said otherwise Wed 10 Feb 2027 (37 days, ended 21 days ago)" in block
    assert "NOW, said Mon 1 Mar, 2 days ago: Maya loves the open-plan office again." in block
    assert "since" not in block.split("Changed over time")[1].split("\n\n")[0]
