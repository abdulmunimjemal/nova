"""The menu bar command box: server routes in sample mode and the control commands in novakit/ui/box.py.
Offline. Sample mode never changes this Mac (login item, System Settings, updates); no input is posted."""
import queue
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from novakit.ui import box  # noqa: E402
from novakit.ui import server as uiserver  # noqa: E402
from tests.test_ui_server import call  # noqa: E402


@pytest.fixture
def srv(monkeypatch):
    d = tempfile.mkdtemp(prefix="nv", dir="/tmp")
    monkeypatch.setenv("NOVA_DATA_DIR", d)
    s = uiserver.start_server(fake=True)
    yield s
    s.stop()
    shutil.rmtree(d, ignore_errors=True)


def test_popover_page_served_with_csp(srv):
    st, body = call(srv, "GET", "/popover.html", token=False)
    assert st == 200 and b"popover.js" in body


def test_live_and_ask(srv):
    st, live = call(srv, "GET", "/api/live")
    assert st == 200 and live["task"]["steps"]
    st, r = call(srv, "POST", "/api/ask", {"text": "open the deck"})
    assert st == 200 and r["ok"]
    st, r = call(srv, "POST", "/api/ask", {"text": "   "})
    assert st == 400
    st, r = call(srv, "POST", "/api/ask", {"text": "x" * 2001})
    assert st == 400


def test_control_box_commands(srv):
    for cmd in ("stop", "retry", "live"):
        st, r = call(srv, "POST", "/api/control", {"cmd": cmd})
        assert st == 200 and r["ok"], cmd
    st, r = call(srv, "POST", "/api/control", {"cmd": "listen", "on": True})
    assert st == 200 and r["ok"]
    st, _ = call(srv, "POST", "/api/control", {"cmd": "ask"})       # ask goes through /api/ask only
    assert st == 400


def test_prefs_round_trip_and_bad_value(srv):
    st, v = call(srv, "GET", "/api/prefs")
    assert st == 200 and v["sample"] and v["groups"]
    st, r = call(srv, "PATCH", "/api/prefs", {"set": {"history.keep_tasks": 50}})
    assert st == 200 and r["changed"]
    items = {i["key"]: i for g in r["prefs"]["groups"] for i in g["items"]}
    assert items["history.keep_tasks"]["value"] == 50
    st, r = call(srv, "PATCH", "/api/prefs", {"set": {"history.keep_tasks": 3}})
    assert not r["changed"] and r["message"]


def test_login_permissions_and_update_never_change_the_mac_in_sample_mode(srv):
    st, r = call(srv, "PATCH", "/api/login", {"enabled": False})
    assert st == 200 and r["ok"] and "Sample" in r["message"]
    st, r = call(srv, "GET", "/api/login")
    assert r["enabled"] is False
    st, r = call(srv, "POST", "/api/permissions/open", {"name": "Accessibility"})
    assert r.get("sample")
    st, r = call(srv, "POST", "/api/update/install")
    assert not r["ok"]
    st, r = call(srv, "POST", "/api/update/rollback")
    assert not r["ok"]


def test_history_list_detail_and_replay(srv):
    st, r = call(srv, "GET", "/api/history")
    assert st == 200 and r["tasks"]
    tid = r["tasks"][0]["id"]
    st, d = call(srv, "GET", f"/api/history/{tid}")
    assert st == 200 and d["task"]["id"] == tid and d["replay"]
    st, rr = call(srv, "POST", f"/api/history/{tid}/replay")
    assert st == 200 and rr["ok"]
    st, _ = call(srv, "GET", "/api/history/nope")
    assert st == 404


# --------------------------------------------------------------------- novakit/ui/box.py against a fake Nova
class FakeNova:
    def __init__(self):
        self.events = queue.Queue()
        self.paused = False
        self.states = []
        self.overlay = SimpleNamespace(state=self.states.append)
        self.audio = SimpleNamespace(play=lambda s: None, flush=lambda: None)
        self.ack = object()
        self.listener = SimpleNamespace(show_level=False)
        self.awake_until = 0
        self.slept = 0
        self.interrupt = threading.Event()
        self.brain = SimpleNamespace(guide=None, sleep_requested=False)
        self.history = None
        self._problems = {}
        self._problems_lock = threading.Lock()
        self.ui_state = "sleeping"

    def follow_up_s(self):
        return 8

    def go_to_sleep(self):
        self.slept += 1

    def problem(self, key, why):
        if why:
            self._problems[key] = why
        else:
            self._problems.pop(key, None)


def test_box_ask_queues_typed_event():
    n = FakeNova()
    assert box.handle(n, {"cmd": "ask", "text": "  open   the deck "})["ok"]
    assert n.events.get_nowait() == ("typed", "open the deck")
    assert not box.handle(n, {"cmd": "ask", "text": ""})["ok"]
    assert not box.handle(n, {"cmd": "ask", "text": "x", "dry_run": True})["ok"]   # dry runs need history
    assert n.events.empty()


def test_box_listen_and_stop():
    n = FakeNova()
    assert box.handle(n, {"cmd": "listen", "on": True})["awake"]
    assert n.listener.show_level and n.awake_until > 0 and "listening" in n.states
    box.handle(n, {"cmd": "listen", "on": False})
    assert n.slept == 1
    n.paused = True
    assert not box.handle(n, {"cmd": "listen"})["ok"]
    assert box.handle(n, {"cmd": "stop"})["ok"] and n.interrupt.is_set() and n.stop_note == "stop"


def test_box_live_reports_problems():
    n = FakeNova()
    n.problem("brain", "I can't reach the model")
    r = box.handle(n, {"cmd": "live"})
    assert r["problems"] == ["I can't reach the model"] and r["task"] is None
