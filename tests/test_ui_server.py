"""Tests for the Nova window server (novakit/ui/server.py) and the control channel (novakit/ui/control.py).

Offline, no paid calls. Uses the built-in sample data, plus the real Store, Memory, Skills and
Settings in a temporary folder when they are importable.
"""
import http.client
import json
import os
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from novakit.ui import control  # noqa: E402
from novakit.ui import server as uiserver  # noqa: E402


@pytest.fixture
def data_dir(monkeypatch):
    # Unix socket paths must stay short (104 bytes on macOS), so use a short temp folder.
    d = tempfile.mkdtemp(prefix="nv", dir="/tmp")
    monkeypatch.setenv("NOVA_DATA_DIR", d)
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def srv(data_dir):
    s = uiserver.start_server(fake=True)
    yield s
    s.stop()


def call(s, method, path, body=None, token=True, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    h = {"Host": host or f"127.0.0.1:{s.port}"}
    if token:
        h["X-Nova-Token"] = s.token if token is True else token
    if body is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw


# --------------------------------------------------------------------------- security
def test_binds_to_loopback_only_and_writes_private_files(srv, data_dir):
    assert srv.httpd.server_address[0] == "127.0.0.1"
    assert (data_dir / "ui.port").read_text() == str(srv.port)
    tok = data_dir / "ui.token"
    assert tok.read_text() == srv.token
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600
    assert uiserver.read_connection() == (srv.port, srv.token)


def test_files_removed_on_stop(data_dir):
    s = uiserver.start_server(fake=True)
    s.stop()
    assert not (data_dir / "ui.token").exists()
    assert not (data_dir / "ui.port").exists()


def test_token_required_on_every_api_call(srv):
    for path in ("/api/ping", "/api/thread", "/api/tasks", "/api/memory", "/api/skills",
                 "/api/settings", "/api/notices", "/api/search?q=figma", "/api/status"):
        assert call(srv, "GET", path, token=False)[0] == 401, path
        assert call(srv, "GET", path, token="wrong")[0] == 401, path
        assert call(srv, "GET", path)[0] == 200, path
    assert call(srv, "POST", "/api/tasks", {"title": "x"}, token=False)[0] == 401
    assert call(srv, "PATCH", "/api/settings", {"set": {"brief_time": "09:00"}}, token="nope")[0] == 401


def test_static_page_served_without_token_with_csp(srv):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    conn.request("GET", "/", headers={"Host": f"127.0.0.1:{srv.port}"})
    r = conn.getresponse()
    body = r.read()
    assert r.status == 200 and b"<title>Nova</title>" in body
    assert "default-src 'self'" in r.getheader("Content-Security-Policy")
    conn.close()
    assert call(srv, "GET", "/../server.py", token=False)[0] == 404
    assert call(srv, "GET", "/%2e%2e/server.py", token=False)[0] == 404


def test_rejects_foreign_host_and_cross_site_origin(srv):
    assert call(srv, "GET", "/api/ping", host="evil.example:80")[0] == 403
    assert call(srv, "GET", "/", token=False, host=f"attacker.test:{srv.port}")[0] == 403
    st, _ = call(srv, "POST", "/api/tasks", {"title": "x"}, headers={"Origin": "http://evil.example"})
    assert st == 403
    st, _ = call(srv, "POST", "/api/tasks", {"title": "ok"}, headers={"Origin": f"http://127.0.0.1:{srv.port}"})
    assert st == 200


# ------------------------------------------------------------------------------- reads
def test_thread_sessions_and_search(srv):
    st, t = call(srv, "GET", "/api/thread?limit=3")
    assert st == 200 and len(t["sessions"]) == 3 and t["has_more"]
    starts = [s["started"] for s in t["sessions"]]
    assert starts == sorted(starts)  # oldest first, newest at the bottom
    assert all("messages" in s for s in t["sessions"])
    sid = t["sessions"][-1]["id"]
    st, m = call(srv, "GET", f"/api/sessions/{sid}/messages")
    assert st == 200 and m["messages"]
    st, s = call(srv, "GET", "/api/search?q=figma")
    assert st == 200 and s["hits"] and all("figma" in h["snippet"].lower() for h in s["hits"])
    assert call(srv, "GET", "/api/search?q=")[1]["hits"] == []
    assert call(srv, "GET", "/api/nope")[0] == 404


# ------------------------------------------------------------------------------- tasks
def test_tasks_add_update_and_validate(srv):
    st, r = call(srv, "POST", "/api/tasks", {"title": "Call the bank"})
    assert st == 200
    tid = r["id"]
    tasks = call(srv, "GET", "/api/tasks?status=active")[1]["tasks"]
    added = [t for t in tasks if t["id"] == tid][0]
    assert added["source"] == "user"
    assert call(srv, "PATCH", f"/api/tasks/{tid}", {"status": "done"})[0] == 200
    assert any(t["id"] == tid for t in call(srv, "GET", "/api/tasks?status=done")[1]["tasks"])
    assert call(srv, "PATCH", f"/api/tasks/{tid}", {"title": "Call the bank today"})[0] == 200
    assert call(srv, "PATCH", f"/api/tasks/{tid}", {"status": "finished"})[0] == 400
    assert call(srv, "PATCH", f"/api/tasks/{tid}", {"title": "  "})[0] == 400
    assert call(srv, "POST", "/api/tasks", {"title": ""})[0] == 400
    assert call(srv, "GET", "/api/tasks?status=bogus")[0] == 400


# ------------------------------------------------------------------------------ memory
def test_memory_list_keep_correct_and_forget(srv):
    st, m = call(srv, "GET", "/api/memory")
    assert st == 200 and m["items"]
    first = m["items"][0]
    assert {"id", "text", "kind", "date", "about", "strength", "pinned", "state", "session"} <= set(first)
    assert any(a["name"] == "Alex" for it in m["items"] for a in it["about"])
    st, r = call(srv, "POST", "/api/memory", {"text": "Sara, the neighbour in 4B, has a spare key."})
    assert st == 200 and r["ok"]
    assert call(srv, "POST", "/api/memory", {"text": "Sara, the neighbour in 4B, has a spare key."})[1]["ok"] is False
    sara = next(i for i in call(srv, "GET", "/api/memory")[1]["items"] if "Sara" in i["text"])
    assert sara["pinned"]                                    # what the person tells it to keep does not fade
    assert call(srv, "POST", f"/api/memory/{sara['id']}", {"action": "unpin"})[1]["ok"]
    r = call(srv, "POST", f"/api/memory/{sara['id']}", {"action": "edit", "text": "Sara in 4B has a spare key."})[1]
    assert r["ok"]
    items = call(srv, "GET", "/api/memory")[1]["items"]
    assert any(i["text"] == "Sara in 4B has a spare key." and not i["pinned"] for i in items)
    assert call(srv, "POST", f"/api/memory/{sara['id']}", {"action": "forget"})[1]["ok"]
    assert not any("Sara" in i["text"] for i in call(srv, "GET", "/api/memory?past=1")[1]["items"])
    assert call(srv, "POST", f"/api/memory/{sara['id']}", {"action": "pin"})[0] == 404
    assert call(srv, "POST", f"/api/memory/{first['id']}", {"action": "explode"})[0] == 400
    assert call(srv, "POST", f"/api/memory/{first['id']}", {"action": "edit", "text": " "})[0] == 400
    assert call(srv, "POST", "/api/memory", {"text": ""})[0] == 400


# ------------------------------------------------------------------------------ skills
def test_skills_list_and_read_without_counting_a_use(srv):
    skills = call(srv, "GET", "/api/skills")[1]["skills"]
    name, uses = skills[0]["name"], skills[0]["uses"]
    st, r = call(srv, "GET", f"/api/skills/{name}")
    assert st == 200 and r["name"] == name and r["text"].startswith("---")
    assert call(srv, "GET", "/api/skills")[1]["skills"][0]["uses"] == uses
    assert call(srv, "GET", "/api/skills/no-such-skill")[0] == 404
    assert call(srv, "GET", "/api/skills/..%2Fsecrets")[0] in (400, 404)


# ---------------------------------------------------------------------------- settings
def test_settings_view_and_edit(srv):
    st, v = call(srv, "GET", "/api/settings")
    assert st == 200
    for key in ("brief_time", "quiet_start", "quiet_end", "busy_every", "other_every", "rules", "brief_enabled"):
        assert key in v["editable"], key
    st, r = call(srv, "PATCH", "/api/settings", {"set": {"brief_time": "09:15", "quiet_end": "06:30",
                                                        "busy_every": 45, "other_every": 180}})
    assert st == 200 and r["ok"] and r["changed"]
    s = r["settings"]
    assert (s["brief_time"], s["quiet_end"], s["busy_every"], s["other_every"]) == ("09:15", "06:30", 45, 180)
    assert s["quiet_start"] == "22:00"  # untouched half of the pair stays
    assert call(srv, "PATCH", "/api/settings", {"set": {"brief_time": "9am"}})[1]["settings"]["brief_time"] == "09:00"
    assert call(srv, "PATCH", "/api/settings", {"set": {"brief_time": "25:99"}})[0] == 400
    assert call(srv, "PATCH", "/api/settings", {"set": {"busy_every": 2}})[0] == 400
    assert call(srv, "PATCH", "/api/settings", {"set": {"model": "x"}})[0] == 400
    st, r = call(srv, "PATCH", "/api/settings", {"set": {"account:slack": True}})
    assert r["ok"] and [a for a in r["settings"]["accounts"] if a["name"] == "slack"][0]["enabled"] is True
    st, r = call(srv, "PATCH", "/api/settings", {"add_rule": "No calls before 10."})
    assert "No calls before 10." in r["settings"]["rules"]
    st, r = call(srv, "PATCH", "/api/settings", {"remove_rule": "No calls before 10."})
    assert "No calls before 10." not in r["settings"]["rules"]
    assert r["settings"]["changes"], "change history is shown"


def test_a_rule_that_is_refused_says_why(srv):
    srv.backend.settings.update({"rules": [f"Rule number {i}." for i in range(100)]})
    st, r = call(srv, "PATCH", "/api/settings", {"add_rule": "One more rule."})
    assert st == 200 and not r["ok"] and not r["changed"] and "100 rules" in r["message"]
    st, r = call(srv, "PATCH", "/api/settings", {"add_rule": "rule number 7."})     # already there: nothing to do
    assert r["ok"] and not r["changed"]


# ----------------------------------------------------------------------------- notices
def test_notices_newest_first_and_marked_read(srv):
    unread = call(srv, "GET", "/api/notices?unread_only=1")[1]["notices"]
    assert unread and all(not n["read"] for n in unread)
    times = [n["ts"] for n in call(srv, "GET", "/api/notices")[1]["notices"]]
    assert times == sorted(times, reverse=True)
    assert call(srv, "POST", f"/api/notices/{unread[0]['id']}/read")[0] == 200
    assert unread[0]["id"] not in [n["id"] for n in call(srv, "GET", "/api/notices?unread_only=1")[1]["notices"]]
    assert call(srv, "POST", "/api/notices/99999/read")[0] == 404


# ------------------------------------------------------------------------------ events
def test_events_long_poll_wakes_on_change(srv):
    v = call(srv, "GET", "/api/events?since=0&timeout=0")[1]["version"]
    result = {}

    def wait():
        result["r"] = call(srv, "GET", f"/api/events?since={v}&timeout=10")[1]

    t = threading.Thread(target=wait)
    t.start()
    time.sleep(0.3)
    started = time.time()
    call(srv, "POST", "/api/tasks", {"title": "Wake the window"})
    t.join(5)
    assert not t.is_alive() and time.time() - started < 3
    assert "tasks" in result["r"]["areas"]
    srv.publish("state", {"state": "speaking"})
    r = call(srv, "GET", f"/api/events?since={result['r']['version']}&timeout=2")[1]
    assert r["state"] == {"state": "speaking"}
    assert call(srv, "POST", "/api/publish", {"kind": "message", "data": {}})[0] == 200


def test_control_proxy_only_allows_known_commands(srv):
    assert call(srv, "POST", "/api/control", {"cmd": "rm -rf"})[0] == 400
    st, r = call(srv, "POST", "/api/control", {"cmd": "status"})
    assert st == 200 and r["ok"]  # sample mode answers itself when Nova is not running


# ------------------------------------------------------------------------- real modules
def test_works_with_real_modules(data_dir):
    try:
        from novakit.brain.memory.memory import Memory
        from novakit.settings import Settings
        from novakit.brain.memory.skills import Skills
        from novakit.core.store import Store
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"real modules not importable: {exc}")
    st = Store(data_dir / "nova.db")
    sid = st.start_session()
    st.add_message(sid, "user", "Hey Nova, open Figma please")
    st.add_message(sid, "nova", "Opening Figma.")
    st.end_session(sid, title="Figma", summary="Opened Figma.")
    st.add_notice("alert", "Card declined", "The card was declined.", "urgent")
    s = uiserver.start_server(store=st, memory=Memory(data_dir / "memory"), skills=Skills(data_dir / "skills"),
                              settings=Settings(data_dir / "settings.json"))
    try:
        t = call(s, "GET", "/api/thread")[1]
        assert t["sessions"][0]["title"] == "Figma" and isinstance(t["sessions"][0]["started"], float)
        hits = call(s, "GET", "/api/search?q=figma")[1]["hits"]
        assert hits
        n = call(s, "GET", "/api/notices")[1]["notices"][0]
        assert n["urgency"] == "urgent" and n["read"] is False
        assert call(s, "POST", f"/api/notices/{n['id']}/read")[0] == 200
        assert call(s, "GET", "/api/notices?unread_only=1")[1]["notices"] == []
        tid = call(s, "POST", "/api/tasks", {"title": "Real task"})[1]["id"]
        assert call(s, "PATCH", f"/api/tasks/{tid}", {"status": "waiting_on_user"})[0] == 200
        r = call(s, "POST", "/api/memory", {"text": "Prefers tea in the afternoon."})[1]
        assert r["ok"], r
        r = call(s, "PATCH", "/api/settings", {"set": {"brief_time": "09:00", "busy_every": 45,
                                                      "busy_days": ["Mon", "Tue"]}})[1]
        assert r["ok"] and r["settings"]["brief_time"] == "09:00" and r["settings"]["busy_every"] == 45
        assert r["settings"]["busy_days"] == ["Mon", "Tue"]
        r = call(s, "PATCH", "/api/settings", {"set": {"brief_time": "09:00"}})[1]
        assert r["ok"] and not r["changed"]
        r = call(s, "PATCH", "/api/settings", {"add_rule": "Never bother me about newsletters."})[1]
        assert "Never bother me about newsletters." in r["settings"]["rules"]
        r = call(s, "PATCH", "/api/settings", {"remove_rule": "Never bother me about newsletters."})[1]
        assert r["settings"]["rules"] == []
        assert any("brief" in c["text"].lower() for c in r["settings"]["changes"])
        assert call(s, "GET", "/api/skills")[1]["skills"] == []
    finally:
        s.stop()
        st.close()


# ----------------------------------------------------------------------------- control
def test_control_round_trip(data_dir):
    seen = []

    def handler(cmd):
        seen.append(cmd)
        if cmd["cmd"] == "boom":
            raise RuntimeError("bad thing")
        if cmd["cmd"] == "status":
            return {"listening": True, "state": "sleeping"}
        return None

    with control.ControlServer(handler):
        path = control.nova_socket_path()
        assert path.exists() and stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert control.send({"cmd": "status"}) == {"ok": True, "listening": True, "state": "sleeping"}
        assert control.send({"cmd": "brief_now"}) == {"ok": True}
        r = control.send({"cmd": "boom"})
        assert r["ok"] is False and "bad thing" in r["error"]
        # raw protocol: two lines on one connection, plus a bad line
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(path))
        s.sendall(b'{"cmd": "ping"}\nnot json\n')
        f = s.makefile("rb")
        assert json.loads(f.readline()) == {"ok": True}
        assert json.loads(f.readline())["ok"] is False
        s.close()
        with pytest.raises(RuntimeError):
            control.ControlServer(handler).start()  # second listener refused
    assert not control.nova_socket_path().exists()
    assert control.send({"cmd": "status"})["unreachable"] is True
    assert [c["cmd"] for c in seen][:3] == ["status", "brief_now", "boom"]


def test_the_list_of_connected_services_and_leaving_one_alone(srv):
    def states():
        return {s["name"]: s["state"] for g in call(srv, "GET", "/api/connections")[1]["groups"] for s in g["services"]}
    assert states()["Linear"] == "sign-in" and states()["Gmail"] == "ok"
    assert call(srv, "PATCH", "/api/connections", {"name": "Gmail", "use": False})[1]["changed"] and states()["Gmail"] == "off"
    assert srv.backend._prefs_store().get()["checks"]["services_skip"] == ["Gmail"]
    call(srv, "PATCH", "/api/connections", {"name": "Gmail", "use": True})
    assert states()["Gmail"] == "ok" and not srv.backend._prefs_store().get()["checks"]["services_skip"]
    assert call(srv, "PATCH", "/api/connections", {"name": "Gmail"})[0] == 400



def test_the_window_asks_the_running_nova_whether_it_is_looking_for_connected_services(data_dir, monkeypatch):
    from novakit.integrations import service_accounts
    from novakit.settings import Settings
    monkeypatch.setattr(service_accounts, "found", lambda skip=(): [])        # never reads this Mac's own programs
    seen = []
    with control.ControlServer(lambda cmd: (seen.append(cmd), {"ok": True, "looking": True})[1]):
        s = uiserver.start_server(settings=Settings(data_dir / "settings.json"))
        try:
            st, r = call(s, "GET", "/api/connections")
            assert st == 200 and r == {"groups": [], "looking": True, "on": True}
            call(s, "POST", "/api/connections", {"do": "look"})
        finally:
            s.stop()
    assert seen == [{"cmd": "connections", "do": "status"}, {"cmd": "connections", "do": "look"}]


def test_the_setup_page_asks_for_the_shades_of_a_colour(srv):
    st, shades = call(srv, "GET", "/api/shades?colour=%23123abc")
    assert st == 200 and shades["#ffffff"] == "#ffffff" and shades["#9d8cfb"] != "#9d8cfb"
    assert call(srv, "GET", "/api/shades?colour=violet") == (200, {})
    assert call(srv, "GET", "/api/shades?colour=mauve")[0] == 400
