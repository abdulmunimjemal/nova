"""Natural fading and following up, on a made-up clock: what is not used drifts out of mind by its importance, use keeps
it alive, events wait for their day, and an event that happened is asked about once."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory.consolidate import consolidate_if_due  # noqa: E402
from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402


@pytest.fixture
def clock(monkeypatch):
    now = {"ts": "2027-01-01T10:00:00+00:00"}
    monkeypatch.setattr(store_mod, "now_iso", lambda: now["ts"])
    return now


@pytest.fixture
def mem(tmp_path, clock):
    return Memory(tmp_path / "memory")


def at(clock, day):
    clock["ts"] = f"{day}T10:00:00+00:00"


def test_unused_things_fade_by_importance_and_nothing_is_deleted(mem, clock):
    trivia = mem.remember("Maya's toe hurt a bit on Friday.", importance=1)
    ordinary = mem.remember("Maya tried a new coffee shop.", kind="event", importance=2)
    gym = mem.remember("Maya's gym friend Ines made paella.", kind="event", importance=2,
                       about=[{"name": "Ines", "type": "person"}])
    lasting = mem.remember("Maya is a nurse.", importance=4)
    holds = mem.remember("Maya's friend Rafi is vegan.", importance=2, about=[{"name": "Rafi", "type": "person"}])
    at(clock, "2027-01-20")
    assert consolidate_if_due(mem) == {"day": "2027-01-20", "faded": 1}
    assert consolidate_if_due(mem) is None                          # once a day
    assert mem.item(trivia)["status"] == "faded" and mem.item(ordinary)["status"] == "live"
    at(clock, "2027-03-20")
    consolidate_if_due(mem)
    assert mem.item(ordinary)["status"] == "faded" and mem.item(lasting)["status"] == "live"
    assert [i["id"] for i in mem.current()] == [lasting, holds] and mem.item(gym)["status"] == "faded"
    assert mem.recall_items("how was the weekend?") == []             # it no longer comes up on its own
    assert mem.recall_items("my toe hurt") == [mem.item(trivia)]      # a clear cue in their words still finds it
    assert mem.recall_items("did Ines make paella?") == [mem.item(gym)]   # naming who it is about brings it back
    assert [i["id"] for i in mem.search_items(["toe"], include_past=True)] == [trivia]      # but can be found


def test_use_after_a_long_gap_keeps_a_thing_alive_longer(mem, clock):
    a = mem.remember("Maya's neighbour Tomas played the cello at a party.", kind="event", importance=2)
    b = mem.remember("Maya's neighbour Ines gave her tomatoes.", kind="event", importance=2)
    at(clock, "2027-01-01T11:00:00+00:00"[:10])
    mem.came_up([a])                                                  # an hour later: almost no change
    assert mem.item(a)["half_life_days"] == pytest.approx(14, abs=0.1)
    at(clock, "2027-01-15")
    mem.came_up([b])                                                  # after a full half-life: doubled
    assert mem.item(b)["half_life_days"] == pytest.approx(28)
    at(clock, "2027-03-05")
    consolidate_if_due(mem)
    assert mem.item(b)["status"] == "live" and mem.item(a)["status"] == "faded"
    mem.came_up([a])                                                  # it comes up again: live again
    assert mem.item(a)["status"] == "live"
    before = [(i["last_used_at"], i["uses"]) for i in mem.items()]
    mem.came_up([])                                                   # nothing came up: nothing changes
    assert [(i["last_used_at"], i["uses"]) for i in mem.items()] == before


def test_an_event_does_not_fade_before_it_happens(mem, clock):
    ev = mem.remember("Maya's cousin's wedding is on Sat 5 Jun 2027.", kind="event", happens_at="2027-06-05",
                      importance=2)
    at(clock, "2027-05-30")
    consolidate_if_due(mem)
    assert mem.item(ev)["status"] == "live" and mem.strength(mem.item(ev)) == 1.0
    assert "Coming up" in mem.active_block()


def test_an_event_that_happened_is_asked_about_once(mem, clock):
    at(clock, "2026-11-02")                                            # told about before it happens
    exam = mem.remember("Maya's board exam is on Fri 13 Nov 2026.", kind="event", happens_at="2026-11-13",
                        importance=4, source="reflect")
    small = mem.remember("Maya's parcel comes on Fri 13 Nov 2026.", kind="event", happens_at="2026-11-13",
                         importance=1, source="reflect")
    at(clock, "2026-11-12")
    assert mem.follow_ups() == [] and "To ask about" not in mem.active_block()
    assert not mem.set_follow_up(exam, "asked")                       # wishing luck the day before is not asking
    at(clock, "2026-11-14")
    assert [i["id"] for i in mem.follow_ups()] == [exam]               # passing mentions are not followed up
    assert "To ask about\n- Happened yesterday: Maya's board exam is on Fri 13 Nov 2026. (Fri 13 Nov)" in mem.active_block()
    assert mem.set_follow_up(exam, "asked")
    assert mem.follow_ups() == [] and not mem.set_follow_up(exam, "closed")
    late = mem.remember("Maya's dentist check is on Mon 16 Nov 2026.", kind="event", happens_at="2026-11-16",
                        importance=3, source="said")
    told = mem.remember("Maya ran a 10k on Sun 8 Nov 2026.", kind="event", happens_at="2026-11-08", importance=4,
                        source="said")
    assert mem.item(told)["follow_up"] == ""                           # told after it happened: nothing to ask
    at(clock, "2026-11-25")
    assert mem.follow_ups() == []                                      # more than a week ago: let it be
    assert small and late
    at(clock, "2026-11-15")
    mem.relate(late, "refine", "Maya's dentist check is on Mon 16 Nov 2026 at nine.", source="reflect")
    assert mem.item(late)["follow_up"] == "open"                       # news before its day: still to ask after
    at(clock, "2026-11-17")
    mem.relate(late, "refine", "Maya's dentist check on Mon 16 Nov 2026 found no cavities.", source="reflect")
    assert mem.item(late)["follow_up"] == "closed"                     # told how it went: nothing left to ask


def test_what_still_holds_never_fades_and_comes_back_if_it_had(mem, clock):
    diet = mem.remember("Maya's friend Rafi is vegan.", importance=2)
    mem.store._exec("UPDATE memories SET status = 'faded' WHERE id = ?", (diet,))     # faded by an older rule
    old = mem.remember("Maya lives in Leeds.", importance=2)
    mem.relate(old, "change", "Maya lives in York.")
    at(clock, "2028-01-01")
    consolidate_if_due(mem)
    assert mem.item(diet)["status"] == "live" and mem.item(old)["valid_until"]      # what ended stays ended


def test_after_a_long_gap_what_happened_since_the_last_talk_is_still_asked_about(mem, clock):
    at(clock, "2027-01-02")
    mem.store.start_session()                                          # they talk, then not for months
    interview = mem.remember("Maya's job interview at the museum.", kind="event", happens_at="2027-01-09",
                             importance=3, source="reflect")
    at(clock, "2027-04-20")
    assert [i["id"] for i in mem.follow_ups()] == [interview]
    mem.store.start_session()
    at(clock, "2027-04-21")
    assert mem.follow_ups() == []                                       # they talked since: old news
