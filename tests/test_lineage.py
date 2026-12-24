"""Session lineage: a conversation split by compaction stays one conversation for reading and search."""
import sqlite3
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.core import store as store_mod  # noqa: E402
from novakit.brain.memory.memory import Memory, run_memory_tool  # noqa: E402
from novakit.brain.memory.skills import Skills  # noqa: E402
from novakit.core.store import Store  # noqa: E402

OLD_SESSIONS = ",\n    parent_id INTEGER,\n    source TEXT NOT NULL DEFAULT 'voice'"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "nova.db")
    yield s
    s.close()


def compacted(store):
    """One conversation about a booth, split in two by compaction, plus an unrelated one."""
    a = store.start_session()
    store.add_message(a, "user", "Let's plan the Northwind booth layout")
    store.add_message(a, "nova", "Sure, the booth needs a screen wall.")
    store.end_session(a, title="Northwind booth, part one")
    b = store.start_session(parent_id=a)
    store.add_message(b, "event", "[compacted] earlier part of this conversation summarized", {"from_session": a})
    store.add_message(b, "user", "Order the Northwind booth carpet too")
    store.add_message(b, "nova", "Ordered the carpet.")
    other = store.start_session()
    store.add_message(other, "user", "Book a table for dinner")
    return a, b, other


def test_compacted_conversation_reads_back_whole_from_either_id(store):
    a, b, other = compacted(store)
    assert store.lineage(a) == store.lineage(b) == [a, b]
    assert store.lineage_root(b) == a and store.lineage(other) == [other]
    texts = [m["text"] for m in store.lineage_messages(b)]
    assert texts[0].startswith("Let's plan") and texts[-1] == "Ordered the carpet."
    assert [m["text"] for m in store.lineage_messages(a)] == texts
    mem, sk = Memory(store.path.parent / "m"), Skills(store.path.parent / "s")
    for sid in (a, b):
        r = run_memory_tool("recall", {"queries": [], "about": "", "from_date": "", "to_date": "", "include_past": False, "session_id": sid, "around_message_id": 0},
                            mem, sk, store)
        assert "Let's plan the Northwind booth" in r and "Ordered the carpet." in r and "2 parts" in r


def test_search_matching_both_halves_returns_one_hit(store):
    a, b, _ = compacted(store)
    hits = store.search("Northwind booth")
    assert len(hits) == 1 and hits[0]["root_id"] == a and hits[0]["matches"] >= 2
    inside = store.search("Northwind booth", session_id=b)    # scoped: every hit in the whole chain
    assert {h["session_id"] for h in inside} == {a, b}


def test_child_inherits_source_and_scheduled_ranks_lower(store):
    talk = store.start_session(source="typed")
    store.add_message(talk, "user", "the parcel arrives friday")
    sched = store.start_session(source="scheduled")
    store.add_message(sched, "event", "the parcel arrives friday")
    assert store.get_session(store.start_session(parent_id=sched))["source"] == "scheduled"
    hits = store.search("parcel friday")
    assert [h["session_id"] for h in hits] == [talk, sched]
    with pytest.raises(ValueError):
        store.start_session(source="robot")


def test_scroll_window_crosses_the_split(store):
    a, b, _ = compacted(store)
    target = [m for m in store.lineage_messages(a) if m["text"].startswith("Order the Northwind")][0]["id"]
    window = store.messages_around(target, radius=3)
    assert [m["text"] for m in window] == [
        "Let's plan the Northwind booth layout", "Sure, the booth needs a screen wall.",
        "[compacted] earlier part of this conversation summarized", "Order the Northwind booth carpet too",
        "Ordered the carpet."]
    assert store.messages_around(999999) == []
    mem, sk = Memory(store.path.parent / "m"), Skills(store.path.parent / "s")
    r = run_memory_tool("recall", {"queries": ["ignored"], "about": "", "from_date": "", "to_date": "", "include_past": False, "session_id": 0, "around_message_id": target},
                        mem, sk, store)
    assert f"around [{target}]" in r and "Ordered the carpet." in r and "Book a table" not in r
    hit = run_memory_tool("recall", {"queries": ["\"carpet too\""], "about": "", "from_date": "", "to_date": "", "include_past": False, "session_id": 0, "around_message_id": 0},
                          mem, sk, store)
    assert f"message {target}" in hit


def old_db(path):
    """A nova.db as Nova wrote it before lineage: sessions without parent_id and source."""
    db = sqlite3.connect(str(path))
    db.executescript(store_mod._SCHEMA.replace(OLD_SESSIONS, ""))
    cols = {r[1] for r in db.execute("PRAGMA table_info(sessions)")}
    assert "parent_id" not in cols and "source" not in cols
    db.execute("INSERT INTO sessions(started_at, ended_at, title, summary, reflected) "
               "VALUES ('2026-12-01T10:00:00+04:00', '2026-12-01T10:05:00+04:00', 'Old talk', 'About the invoice', 1)")
    db.execute("INSERT INTO messages(session_id, ts, role, text) VALUES (1, '2026-12-01T10:00:00+04:00', 'user', "
               "'send the invoice')")
    db.commit()
    db.close()


def test_migration_runs_on_an_old_schema(tmp_path):
    path = tmp_path / "nova.db"
    old_db(path)
    st = Store(path)
    cols = {r["name"] for r in st._all("PRAGMA table_info(sessions)")}
    assert {"parent_id", "source"} <= cols
    old = st.get_session(1)
    assert old["title"] == "Old talk" and old["reflected"] == 1 and old["parent_id"] is None
    assert old["source"] == "voice" and old["message_count"] == 1
    assert st.search("invoice")[0]["session_id"] == 1
    child = st.start_session(parent_id=1)
    assert st.lineage(child) == [1, child]
    st.close()
    again = Store(path)          # a second open is a no-op
    assert again.get_session(child)["parent_id"] == 1
    again.close()


def test_two_processes_migrating_at_once(tmp_path):
    path = tmp_path / "nova.db"
    old_db(path)
    errors, stores = [], []

    def open_it():
        try:
            stores.append(Store(path))
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=open_it) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(stores) == 4
    for s in stores:
        s.close()
