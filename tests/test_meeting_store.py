"""What is kept of a meeting (novakit/core/meetings.py) and the window's API on it (novakit/ui/meetings_api.py).

Real store in a temporary folder, real window server and control socket; a stub answers for the running Nova."""
import http.client
import json
import shutil
import tempfile
import time
from pathlib import Path

import pytest

from novakit.core.store import Store
from novakit.ui import dev_meeting
from novakit.ui.control import ControlServer
from novakit.ui.server import start_server

DAY = 86400


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "nova.db")
    yield s
    s.close()


def test_delete_leaves_no_word_of_a_meeting_on_disk(store):
    m = store.meetings
    a, b = dev_meeting.seed(m), dev_meeting.seed(m)
    assert {h["meeting_id"] for h in m.search("cookie banner")} == {a, b}
    assert m.delete(a) == 1
    assert {h["meeting_id"] for h in m.search("cookie banner")} == {b} and m.lines(a) == [] and m.notes(a) is None
    assert m.delete() == 1 and m.page() == [] and m.search("cookie") == []
    store._exec("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"cookie" not in store.path.read_bytes()


def test_old_transcripts_go_and_notes_stay(store):
    m, now = store.meetings, time.time()
    old, new = dev_meeting.seed(m, started=now - 31 * DAY), dev_meeting.seed(m, started=now - DAY)
    assert m.retire(0) == 0 and m.retire(30) > 0
    assert m.lines(old) == [] and m.cards(old) == [] and m.notes(old)["version"] == 2 and m.marks(old)
    assert len(m.lines(new)) == len(dev_meeting.LINES)


def test_new_notes_keep_the_answered_actions(store):
    m = store.meetings
    mid = dev_meeting.seed(m)
    first = m.actions(mid)[0]
    task = m.answer_action(mid, first["id"], True)["task_id"]
    assert m.answer_action(mid, first["id"], True)["task_id"] == task       # yes twice makes one task
    assert store.get_task(task)["source"] == "meeting"
    m.set_actions(mid, m.add_notes(mid, dev_meeting.NOTES)["id"], [{"text": first["text"]}, {"text": "Call the bank"}])
    assert [(a["text"], a["state"]) for a in m.actions(mid)] == [(first["text"], "accepted"), ("Call the bank", "proposed")]
    m.delete(mid)
    assert store.get_task(task)


def test_find_looks_at_titles_people_notes_and_lines(store):
    m = store.meetings
    mid = dev_meeting.seed(m)
    other = m.create(title="100% plan", people=["Jordan"])
    assert [list(m.find(q)) for q in ("launch", "maya", "after the call", "100%", "nothing like it")] == \
        [[mid], [mid], [mid], [other], []]
    assert m.find("after the call")[mid] == {"line_id": 5, "t": 27.0, "speaker": "Alex",
                                             "text": "I can send the numbers around after the call."}
    assert m.find("100%") == {other: None}


@pytest.fixture
def api(monkeypatch):
    d = Path(tempfile.mkdtemp(prefix="nv", dir="/tmp"))        # a Unix socket path must stay short
    monkeypatch.setenv("NOVA_DATA_DIR", str(d))
    store, got = Store(d / "nova.db"), []

    def nova(cmd):
        got.append(cmd)
        return {"ok": True, "state": "live"} if cmd["do"] == "live" else {"ok": cmd["do"] not in ("change", "speaker")}
    control, server = ControlServer(nova).start(), start_server(store=store)

    def call(method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        c.request(method, "/api/meetings" + path, json.dumps(body) if body is not None else None,
                  {"X-Nova-Token": server.token})
        r = c.getresponse()
        return r.status, json.loads(r.read())
    call.store, call.nova, call.server = store, got, server
    yield call
    server.stop()
    control.stop()
    store.close()
    shutil.rmtree(d, ignore_errors=True)


def test_api_reads_and_edits(api):
    mids = [dev_meeting.seed(api.store.meetings, started=1000.0 + i) for i in range(3)]
    _, page = api("GET", "?limit=2")
    assert [i["id"] for i in page["items"]] == mids[:0:-1]
    assert [i["id"] for i in api("GET", f"?limit=2&before={page['next']}")[1]["items"]] == mids[:1]
    assert api("GET", "?q=nothing+like+it")[1]["items"] == []
    _, lines = api("GET", f"/{mids[0]}/lines?after=2&limit=3")
    assert [x["id"] for x in lines["lines"]] == [3, 4, 5] and lines["next"] == 5
    assert api("PATCH", f"/{mids[0]}", {"title": " New  name "})[1]["meeting"]["title"] == "New name"
    assert api("PUT", f"/{mids[0]}/notes", {"body": {"summary": "Mine"}})[1]["version"] == 3
    page = api("GET", f"/{mids[0]}")[1]
    assert page["notes"]["written_by"] == "user" and len(page["actions"]) == 3
    aid = page["actions"][0]["id"]
    assert api("POST", f"/{mids[0]}/actions/{aid}", {"action": "accept"})[1]["action"]["task_id"]
    assert api("DELETE", f"/{mids[0]}")[0] == 200 and api("GET", f"/{mids[0]}")[0] == 404
    assert api("DELETE", "")[0] == 400 and api("DELETE", "", {"confirm": True})[1]["deleted"] == 2


def test_api_versions_of_the_notes(api):
    mid = dev_meeting.seed(api.store.meetings)
    _, got = api("GET", f"/{mid}/notes")
    assert [(v["version"], v["instruction"]) for v in got["versions"]] == [(2, "With more detail"), (1, "")]
    first = api("GET", f"/{mid}/notes/1")[1]["notes"]["body"]
    assert api("POST", f"/{mid}/notes/1/restore")[1] == {"ok": True, "version": 3}
    notes = api("GET", f"/{mid}")[1]["notes"]
    assert notes["version"] == 3 and notes["body"] == first and len(api("GET", f"/{mid}/notes")[1]["versions"]) == 3
    assert api("GET", f"/{mid}/notes/9")[0] == 404 and api("POST", f"/{mid}/notes/9/restore")[0] == 404


def test_api_names_and_found_lines(api):
    mid = dev_meeting.seed(api.store.meetings)
    _, r = api("POST", f"/{mid}/speakers/3", {"name": " Jordan "})
    assert [(s["id"], s["name"], s["sure"], s["source"]) for s in r["speakers"]][2] == (3, "Jordan", True, "user")
    assert api("GET", f"/{mid}/lines?after=10&limit=1")[1]["lines"][0]["speaker"] == "Jordan"
    assert api("GET", f"/{mid}")[1]["speakers"] == r["speakers"]
    assert api("POST", f"/{mid}/speakers/3", {"name": ""})[1]["speakers"][2]["sure"] is False
    assert api("POST", f"/{mid}/speakers/9", {"name": "Alex"})[0] == 404
    assert api("GET", "?q=cookie+banner")[1]["items"][0]["match"]["line_id"] == 11
    assert api("GET", "")[1]["items"][0]["match"] is None


def test_live_commands_go_to_nova_and_bad_ones_do_not(api):
    assert api("GET", "/live")[1]["running"] is True
    assert api("POST", "/live/help", {"kind": "say"})[1]["ok"]
    assert (api.nova[-1]["do"], api.nova[-1]["kind"]) == ("help", "say")
    n = len(api.nova)
    for path, body in (("/live/help", {"kind": "sing"}), ("/live/command", {"cmd": "x"}), ("/live/marks", {}),
                       ("/1/cards/1", {"action": "x"}), ("/ask", {"text": " "})):
        assert api("POST", path, body)[0] == 400
    assert len(api.nova) == n and api("POST", "/1/nope", {})[0] == 404


def test_meeting_events_share_one_area_and_a_gap_asks_for_a_reload(api):
    b = api.server.backend
    v = b.version
    b.publish("meeting.line", {})
    assert b.wait(v, 0)["areas"] == ["meeting"]
    for _ in range(41):
        b.publish("meeting.card", {})
    assert b.wait(v, 0)["areas"] == ["all"]
