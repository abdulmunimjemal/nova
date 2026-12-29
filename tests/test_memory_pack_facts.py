"""What the recall pack hands the model as fact, worked out by code: that something was let go (never "you never
told me"), which of two people with one name is which, how long ago a thing was told, the gap from the first of
several events, and a period on the time line going with a forgotten item. Temp folders, a made-up clock, no model."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory.memory import Memory, recall_context, run_memory_tool  # noqa: E402
from novakit.brain.memory.render import in_order  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402
from novakit.core.store import Store  # noqa: E402


@pytest.fixture
def world(tmp_path, monkeypatch):
    clock = {"ts": "2027-03-01T10:00:00+00:00"}
    monkeypatch.setattr(store_mod, "now_iso", lambda: clock["ts"])
    st = Store(tmp_path / "nova.db")
    return st, Memory(tmp_path / "memory", store=st), clock


def test_after_a_forget_a_search_that_finds_nothing_is_never_told_it_was_not_said(world):
    st, mem, _ = world
    mem.remember("Maya rents a flat on Rua Augusta.")
    crush = mem.remember("Maya has a crush on Verity from the climbing gym.",
                         about=[{"name": "Verity", "type": "person", "relation": "crush"}])
    ask = {"queries": ["someone I was keen on"], "about": "", "from_date": "", "to_date": "", "include_past": True,
           "session_id": 0, "around_message_id": 0}
    assert "let some things go" not in run_memory_tool("recall", dict(ask), mem, None, st)    # nothing let go yet
    assert run_memory_tool("forget", {"items": ["Verity"], "words": ["Verity"]}, mem, None, st).startswith("Forgotten")
    assert mem.item(crush) is None
    out = run_memory_tool("recall", dict(ask), mem, None, st)          # no word of it was ever marked
    assert "let some things go" in out and "never that they did not tell you" in out
    assert "Verity" not in out and "climbing" not in out
    # the pack before a search never says it: it would stop the search for what is still known
    assert "let some things go" not in recall_context(mem, st, "who was I keen on back then?")


def test_two_people_with_one_name_are_told_apart(world):
    st, mem, _ = world
    mem.remember("Charlie is getting married in July 2027.",
                 about=[{"name": "Charlie", "type": "person", "relation": "cousin"}])
    mem.remember("Charlie and Maya went climbing on Saturday.",
                 about=[{"name": "Charlie", "type": "person", "relation": "friend from the gym"}])
    assert len([e for e in mem.entities() if e["name"] == "Charlie"]) == 2
    out = run_memory_tool("recall", {"queries": ["Charlie"], "about": "", "from_date": "", "to_date": "",
                                     "include_past": False, "session_id": 0, "around_message_id": 0}, mem, None, st)
    assert "2 different people share a name here: Charlie (cousin); Charlie (friend from the gym)" in out
    assert "(about Charlie (cousin))" in out and "(about Charlie (friend from the gym))" in out


def test_how_long_ago_something_was_told_is_counted_not_guessed(world):
    st, mem, clock = world
    clock["ts"] = "2027-07-16T10:00:00+00:00"
    mem.remember("Maya's landlord is called Wilma.")
    clock["ts"] = "2027-08-06T10:00:00+00:00"
    assert "(said 16 Jul 2027, 21 days ago)" in mem.active_block()


def test_the_gap_from_the_first_of_several_events_is_given():
    items = [{"id": n, "text": t, "happens_at": d, "precision": ""} for n, (t, d) in enumerate([
        ("the wine tasting", "2025-12-22"), ("the driving test", "2026-01-01"), ("the wisdom tooth", "2026-01-20")])]
    line = in_order(items, "2026-02-01")
    assert "then the wisdom tooth" in line and "19 days later (29 days after the first)" in line


def test_a_period_drawn_from_a_forgotten_item_goes_with_it(world):
    st, mem, _ = world
    ex = mem.remember("Maya met her ex for coffee and it went badly.", kind="event", happens_at="2027-02-10")
    keep = mem.remember("Maya started pottery.", kind="event", happens_at="2027-02-12")
    assert mem.keep_period("month", "2027-02-01", "2027-02-28", "In February Maya had a rough meeting and began a hobby.",
                           [ex, keep])
    assert run_memory_tool("forget", {"items": ["met her ex for coffee"], "words": ["coffee"]}, mem, None, st
                           ).startswith("Forgotten")
    assert mem.item(ex) is None and mem.periods() == []                # its words named none of it
