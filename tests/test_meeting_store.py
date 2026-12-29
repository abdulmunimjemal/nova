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


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "nova.db")
    yield s
    s.close()


def test_delete_leaves_no_word_of_a_meeting_on_disk(store):
    m = store.meetings
    a, b = dev_meeting.seed(m), dev_meeting.seed(m)
    assert m.delete(a) == 1 and m.lines(a) == [] and m.notes(a) is None
    assert {h["meeting_id"] for h in m.search("cookie banner")} == {b}
    assert m.delete() == 1 and m.search("cookie") == []
    store._exec("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"cookie" not in store.path.read_bytes()


def test_old_transcripts_go_and_notes_and_tasks_stay(store):
    m, now = store.meetings, time.time()
    old, new = dev_meeting.seed(m, started=now - 31 * 86400), dev_meeting.seed(m, started=now - 86400)
    action = m.actions(new)[0]["id"]
    task = m.answer_action(new, action, True)["task_id"]
    assert m.answer_action(new, action, True)["task_id"] == task        # yes twice makes one task
    assert m.retire(30) > 0 and m.lines(old) == [] and m.notes(old) and m.lines(new)
    m.delete(new)
    assert store.get_task(task)


def test_a_meeting_still_open_keeps_its_transcript(store):
    m, now = store.meetings, time.time()
    mid = dev_meeting.seed(m, started=now - 40 * 86400)
    m.update(mid, state="writing")                             # Nova stopped while it wrote the notes
    m.retire(30, now=now)
    assert m.lines(mid) and [u["id"] for u in m.unfinished()] == [mid]


@pytest.fixture
def api(monkeypatch):
    d = Path(tempfile.mkdtemp(prefix="nv", dir="/tmp"))        # a Unix socket path must stay short
    monkeypatch.setenv("NOVA_DATA_DIR", str(d))
    store, got = Store(d / "nova.db"), []
    control = ControlServer(lambda cmd: got.append(cmd) or {"ok": True}).start()
    server = start_server(store=store)

    def call(method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        c.request(method, "/api/meetings" + path, json.dumps(body) if body is not None else None,
                  {"X-Nova-Token": server.token})
        r = c.getresponse()
        return r.status, json.loads(r.read())
    call.store, call.nova = store, got
    yield call
    server.stop()
    control.stop()
    store.close()
    shutil.rmtree(d, ignore_errors=True)


def test_api_restores_notes_and_deletes_all_only_when_confirmed(api):
    mid, _ = dev_meeting.seed(api.store.meetings), dev_meeting.seed(api.store.meetings)
    first = api("GET", f"/{mid}/notes/1")[1]["notes"]["body"]
    assert api("POST", f"/{mid}/notes/1/restore")[1]["ok"]
    assert api("GET", f"/{mid}")[1]["notes"]["body"] == first and len(api("GET", f"/{mid}/notes")[1]["versions"]) == 3
    assert api("DELETE", "")[0] == 400 and api("DELETE", "", {"confirm": True})[1]["deleted"] == 2


def test_bad_live_commands_never_reach_nova(api):
    for path, body in (("/live/help", {"kind": "sing"}), ("/live/command", {"cmd": "x"}), ("/ask", {"text": " "})):
        assert api("POST", path, body)[0] == 400
    assert api.nova == []
