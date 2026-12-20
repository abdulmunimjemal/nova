"""Notifications come from Nova.app itself, with its name and icon."""
import json
import plistlib
from types import SimpleNamespace

from novakit.platform.mac import notify


def app(tmp_path, **info):
    (tmp_path / "Contents").mkdir()
    (tmp_path / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    return tmp_path


def runner(code, calls):
    return lambda cmd, **kw: calls.append((cmd, kw.get("input"))) or SimpleNamespace(returncode=code)


def test_nova_app_shows_it_and_the_text_stays_off_the_command_line(tmp_path):
    calls = []
    assert notify.send("Nova", "Your tea timer is done.", app(tmp_path, NovaNotify=1), runner(0, calls))
    (cmd, words), = calls
    assert cmd == [str(tmp_path / "Contents/MacOS/Nova"), "--notify"]
    assert json.loads(words) == {"title": "Nova", "body": "Your tea timer is done."}


def test_a_no_to_notifications_is_not_worked_around(tmp_path):
    calls = []
    assert not notify.send("Nova", "x", app(tmp_path, NovaNotify=1), runner(notify.NOT_ALLOWED, calls))
    assert len(calls) == 1


def test_an_app_without_the_marker_is_never_started(tmp_path):
    calls = []
    assert notify.send("Nova", "x", app(tmp_path, NovaLocate=1), runner(0, calls))
    assert calls[0][0][0] == "osascript"


def test_a_failing_app_falls_back(tmp_path):
    calls = []
    notify.send("Nova", "x", app(tmp_path, NovaNotify=1), runner(1, calls))
    assert [c[0][0] for c in calls][1] == "osascript"
