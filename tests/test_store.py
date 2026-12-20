import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.core.store import Store, sanitize_fts5_query  # noqa: E402


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "nova.db")
    yield s
    s.close()


def test_sessions_and_messages(store):
    sid = store.start_session()
    m1 = store.add_message(sid, "user", "Remind me about the dentist on Friday")
    store.add_message(sid, "nova", "Sure, I added it.", meta={"tool": "add_task"})
    msgs = store.session_messages(sid)
    assert [m["id"] for m in msgs][0] == m1
    assert msgs[1]["meta"] == {"tool": "add_task"}
    store.end_session(sid, title="Dentist reminder", summary="Sam asked for a dentist reminder.")
    first_end = store.get_session(sid)["ended_at"]
    store.end_session(sid)  # second call keeps the first end time
    assert store.get_session(sid)["ended_at"] == first_end
    recent = store.recent_sessions()
    assert recent[0]["title"] == "Dentist reminder" and recent[0]["message_count"] == 2
    with pytest.raises(ValueError):
        store.add_message(sid, "robot", "x")


def test_search_messages_and_summaries(store):
    a = store.start_session()
    store.add_message(a, "user", "What did Priya say about the invoice-v2 template?")
    store.end_session(a, title="Invoice template", summary="Discussed the new invoice layout with Priya.")
    b = store.start_session()
    store.add_message(b, "user", "Book a table for dinner")
    hits = store.search("invoice")
    assert len(hits) == 1 and hits[0]["session_id"] == a   # one hit per conversation
    assert {"session_id", "message_id", "ts", "role", "snippet", "session_title", "root_id",
            "matches"} <= set(hits[0])
    assert hits[0]["matches"] == 2                         # the message and the summary
    summary = store.search("layout")
    assert summary[0]["role"] == "summary" and summary[0]["message_id"] is None
    assert "[" in hits[0]["snippet"]
    # porter stemming, hyphenated term, special characters do not crash
    assert store.search("templates")
    assert store.search("invoice-v2")
    assert store.search('TODO: (fix) "unbalanced') == [] or True
    # all-terms query with no full match falls back to any-term
    assert store.search("dinner spaceship")
    assert store.search("") == []
    # scoped to one session
    assert store.search("invoice", session_id=b) == []


def test_search_newest_first_on_ties(store):
    ids = []
    for _ in range(3):
        sid = store.start_session()
        store.add_message(sid, "user", "pick up the parcel")
        ids.append(sid)
    hits = store.search("parcel", limit=3)
    assert [h["session_id"] for h in hits] == list(reversed(ids))


def test_sanitizer():
    assert sanitize_fts5_query("AND foo OR") == "foo"
    assert sanitize_fts5_query("chat-send") == '"chat-send"'
    assert sanitize_fts5_query('"exact phrase" more') == '"exact phrase" more'


def test_tasks(store):
    t = store.add_task("Reply to Jordan", details="about the milestone", source="check")
    store.add_task("Renew passport", status="waiting_on_user")
    assert store.list_tasks()[0]["status"] == "waiting_on_user"
    store.update_task(t, status="done")
    task = store.get_task(t)
    assert task["status"] == "done" and task["done_at"]
    assert [x["id"] for x in store.list_tasks("done")] == [t]
    with pytest.raises(ValueError):
        store.update_task(t, status="finished")
    with pytest.raises(ValueError):
        store.update_task(t, owner="x")


def test_notices_seen_state(store):
    n = store.add_notice("brief", "Morning brief", "3 meetings today", meta={"items": 3})
    store.add_notice("alert", "Flight moved", "Now 14:05", urgency="urgent")
    assert len(store.list_notices(unread_only=True)) == 2
    store.mark_notice(n, delivered_via="speech", read=True)
    unread = store.list_notices(unread_only=True)
    assert len(unread) == 1 and unread[0]["kind"] == "alert"
    assert store.list_notices()[1]["meta"] == {"items": 3}
    assert not store.seen("gmail:work", "abc")
    store.mark_seen("gmail:work", "abc")
    store.mark_seen("gmail:work", "abc")
    assert store.seen("gmail:work", "abc")
    assert store.get_state("last_brief", "never") == "never"
    store.set_state("last_brief", {"date": "2026-12-16"})
    assert store.get_state("last_brief") == {"date": "2026-12-16"}


def test_reflection_queue(store):
    a = store.start_session()
    store.start_session()  # still open
    store.end_session(a)
    assert [s["id"] for s in store.pending_reflection()] == [a]
    store.mark_reflected(a)
    assert store.pending_reflection() == []


def test_thread_safety(store):
    sid = store.start_session()
    errors = []

    def worker(n):
        try:
            for i in range(50):
                store.add_message(sid, "user", f"message {n} {i} alpha")
                store.search("alpha", limit=2)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(store.session_messages(sid)) == 300


def test_second_connection_sees_writes(tmp_path):
    a, b = Store(tmp_path / "x.db"), Store(tmp_path / "x.db")
    sid = a.start_session()
    a.add_message(sid, "user", "hello from process one")
    assert b.search("process")
