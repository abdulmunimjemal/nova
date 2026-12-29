"""Memory over simulated years, through MemoryService with an injected clock and a canned daily-pass model: what
happened in a month or a year is still answerable long after its items faded, the conversations of a period or about
a person can be found by when, a forget made while the daily pass reads holds, the tables carry their version, and the
database keeps 7 daily and 12 monthly snapshots."""
import json
import re
import stat
import sqlite3
import sys
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory import consolidate as C  # noqa: E402
from novakit.brain.memory.items import MIGRATIONS  # noqa: E402
from novakit.brain.memory.memory import Memory, run_memory_tool  # noqa: E402
from novakit.brain.memory.service import Fact, ForgetRequest, MemoryService, Provenance  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402
from novakit.core.store import Store  # noqa: E402

VOICE = Provenance("voice", source="said")
EVENTS = ["Sam played five-a-side football with Alex", "Sam cooked a Thai curry for Maya", "Sam fixed the bike",
          "Sam visited the Tate Modern", "Sam had a work review with Priya", "Sam went climbing at the wall"]


class Model:
    """The daily pass's model: a period gist that names the period and the first thing that happened in it."""
    def __init__(self, hold: threading.Event | None = None, started: threading.Event | None = None):
        self.hold, self.started, self.calls = hold, started, 0
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls += 1
        text = kw["messages"][0]["content"]
        if self.started:
            self.started.set()
        if self.hold:
            self.hold.wait(10)
        periods = []
        for n, scale, start, end, body in re.findall(r"PERIOD (\d+): the (\w+) from (\S+) to (\S+)\n(.*?)(?=\n\n|\Z)",
                                                    text, re.S):
            first = json.loads(body.splitlines()[0])["text"].rstrip(".")
            periods.append({"period": int(n), "text": f"In the {scale} from {start} to {end}, {first}."})
        ans = {"gists": [], "duplicates": [], "changes": [], "summaries": [], "raw": [], "periods": periods}
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(ans))])


@pytest.fixture
def clock(monkeypatch):
    now = {"ts": "2027-01-01T09:00:00+00:00"}
    monkeypatch.setattr(store_mod, "now_iso", lambda: now["ts"])
    return now


@pytest.fixture
def svc(tmp_path, clock):
    st = Store(tmp_path / "nova.db")
    return MemoryService(Memory(tmp_path / "memory", store=st), st)


def _live_years(svc, clock, months: int, model=None) -> None:
    """Each month six things happen and a conversation about Alex; every day the daily pass runs."""
    d = date(2027, 1, 1)
    for m in range(months):
        y, mo = 2027 + m // 12, m % 12 + 1
        for n, what in enumerate(EVENTS):
            day = date(y, mo, 3 + 4 * n)
            clock["ts"] = f"{day.isoformat()}T20:00:00+00:00"
            svc.remember(Fact(f"{what} on {day:%d %B %Y}.", kind="event", happens_at=day.isoformat(), importance=2),
                         VOICE)
        sid = svc.store.start_session()
        svc.store.add_message(sid, "user", "Alex and I booked the football pitch")
        svc.store._exec("UPDATE sessions SET summary = ?, started_at = ? WHERE id = ?",
                        (f"Sam talked about football with Alex in {date(y, mo, 1):%B %Y}.", clock["ts"], sid))
        svc.remember(Fact(f"Alex booked the pitch for {date(y, mo, 1):%B %Y}.", about=(
            {"name": "Alex", "type": "person", "relation": "friend"},)), Provenance("reflect", session_id=sid,
                                                                                   source="reflect"))
        nxt = date(y + (mo == 12), mo % 12 + 1, 1)
        while d < nxt:
            clock["ts"] = f"{d.isoformat()}T23:00:00+00:00"
            svc.consolidate(lambda: model, "m" if model else "")
            d += timedelta(days=1)


def test_last_spring_still_has_an_answer_years_later_after_its_items_faded(svc, clock):
    model = Model()
    _live_years(svc, clock, 30, model)
    clock["ts"] = "2029-09-15T10:00:00+00:00"
    svc.memory.fade("2029-09-15")
    spans = {(p["scale"], p["start"]): p for p in svc.memory.periods()}
    assert {("month", "2027-04-01"), ("year", "2027-01-01"), ("year", "2028-01-01")} <= set(spans)
    april = spans[("month", "2027-04-01")]
    assert april["end"] == "2027-04-30" and april["text"].startswith("In the month from 2027-04-01")
    covered = april["covers"]
    assert len(covered) == 7 and all(svc.memory.item(i) for i in covered)          # links back, items kept
    old = svc.memory.item(covered[0])
    assert old["status"] == "faded"                                               # the small thing itself faded
    # the time line tells the past: nothing on it is an item, so nothing on it is ever shown as true now
    assert not any(i["text"].startswith("In the ") for i in svc.memory.items())
    assert "In the month from" not in svc.active_block()
    out = run_memory_tool("recall", {"queries": [], "about": "", "from_date": "2027-03-01", "to_date": "2027-05-31",
                                     "include_past": False, "session_id": 0, "around_message_id": 0},
                          svc.memory, None, svc.store)
    for month in ("2027-03-01", "2027-04-01", "2027-05-01"):
        assert f"the month from {month} to" in out and f"In the month from {month}" in out
    assert "Conversations then:" in out and "football with Alex in April 2027" in out
    # no period that has not ended is on the time line
    assert ("year", "2029-01-01") not in spans and ("month", "2029-09-01") not in spans


def test_the_conversations_about_a_person_are_found_by_when(svc, clock):
    _live_years(svc, clock, 14)
    out = run_memory_tool("recall", {"queries": [], "about": "Alex", "from_date": "", "to_date": "",
                                     "include_past": True, "session_id": 0, "around_message_id": 0},
                          svc.memory, None, svc.store)
    talk = out.split("Conversations then:", 1)[1]
    months = [datetime.strptime(m, "%B %Y") for m in re.findall(r"football with Alex in (\w+ \d{4})", talk)]
    assert len(months) == 8 and months == sorted(months)                           # the newest, in time order
    assert months[-1] == datetime(2028, 2, 1)


def test_a_forget_made_while_the_daily_pass_reads_holds(svc, clock):
    hold, started = threading.Event(), threading.Event()
    _live_years(svc, clock, 2)
    clock["ts"] = "2027-03-05T23:00:00+00:00"
    svc.memory.store.set_state(C.DAY_KEY, "")
    svc.store._exec("DELETE FROM periods")
    model = Model(hold, started)
    t = threading.Thread(target=svc.consolidate, args=(lambda: model, "m"))
    t.start()
    assert started.wait(10)
    ids = tuple(i["id"] for i in svc.memory.items() if "football" in i["text"])
    svc.forget(ForgetRequest(ids=ids, words=("football",)), VOICE)
    hold.set()
    t.join(10)
    assert model.calls == 1
    assert not any("football" in i["text"].lower() for i in svc.memory.items())
    assert not any("football" in p["text"].lower() for p in svc.memory.periods())


def test_the_tables_carry_their_version_and_a_second_start_runs_no_step_again(tmp_path):
    st = Store(tmp_path / "nova.db")
    Memory(tmp_path / "memory", store=st)
    assert Memory(tmp_path / "memory", store=st).schema_version() == MIGRATIONS[-1][0]
    cols = {r["name"] for r in st._all("PRAGMA table_info(memories)")}
    assert {"origin", "covers"} <= cols
    old = tmp_path / "old"
    old.mkdir()
    st2 = Store(old / "nova.db")
    st2._exec("DROP TABLE IF EXISTS schema_version")
    m = Memory(old / "memory", store=st2)                         # a database from before versions moves forward
    assert m.schema_version() == MIGRATIONS[-1][0]


def test_the_database_keeps_seven_daily_and_twelve_monthly_snapshots(svc, clock):
    svc.remember(Fact("Sam's locker code is in the blue notebook."), VOICE)
    d = date(2027, 1, 1)
    while d <= date(2028, 3, 10):
        clock["ts"] = f"{d.isoformat()}T23:00:00+00:00"
        svc.memory.snapshots.make(d.isoformat())
        d += timedelta(days=1)
    folder = svc.memory.dir.parent / "snapshots"
    names = sorted(p.name for p in folder.glob("*.db"))
    assert [n for n in names if n.startswith("daily-")] == [f"daily-2028-03-{x:02d}.db" for x in range(4, 11)]
    assert [n for n in names if n.startswith("monthly-")] == (
        [f"monthly-2027-{m:02d}.db" for m in range(4, 13)] + [f"monthly-2028-{m:02d}.db" for m in range(1, 4)])
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    snap = folder / "monthly-2027-06.db"
    assert stat.S_IMODE(snap.stat().st_mode) == 0o600
    with sqlite3.connect(snap) as con:                             # a whole, readable copy
        assert con.execute("SELECT text FROM memories").fetchall() == [("Sam's locker code is in the blue notebook.",)]
    assert not list(folder.glob("*-wal")) and not list(folder.glob("*.part"))
