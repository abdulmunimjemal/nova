"""The native macOS app (novakit/ui/native.py): a broken or missing app is never used, and the old menu bar comes
back when the app stops answering. Nothing real is started."""
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from novakit.ui import native


@pytest.fixture
def data_dir(monkeypatch):
    d = tempfile.mkdtemp(prefix="nv", dir="/tmp")
    monkeypatch.setenv("NOVA_DATA_DIR", d)
    monkeypatch.delenv("NOVA_NATIVE_UI", raising=False)
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


class Replaced(Exception):
    pass


@pytest.fixture
def execv(monkeypatch):
    monkeypatch.setattr(native.os, "execv", lambda _exe, argv: (_ for _ in ()).throw(Replaced(argv[-1])))


def test_an_app_that_is_not_built_is_never_used(data_dir, tmp_path):
    assert native.binary() is None
    native.turn_on(str(tmp_path / "None.app"))
    assert native.binary() is None
    for flag in (json.dumps({"app": str(tmp_path / "Gone.app")}), "not json"):
        (data_dir / native.FLAG).write_text(flag)
        assert native.binary() is None


def test_the_old_menu_bar_comes_back_after_two_missed_answers(data_dir, monkeypatch, execv):
    class Minutes:
        count = 0

        def wait(self, _seconds):
            self.count += 1
            return self.count > 10
    replies = iter([True, False, True, False, False])       # one miss is forgiven, two in a row are not
    for name, fn in (("wait_for_app", lambda: True), ("needs_setup", lambda: False), ("check_updates_once", lambda: None),
                     ("answers", lambda timeout: next(replies))):
        monkeypatch.setattr(native, name, fn)
    monkeypatch.setenv("NOVA_NATIVE_UI", "1")
    with pytest.raises(Replaced, match="novakit.ui.menubar"):
        native.helper(Minutes())


def test_the_old_menu_bar_starts_when_the_app_does_not_answer(data_dir, monkeypatch, execv):
    monkeypatch.setattr(native, "wait_for_app", lambda: False)
    monkeypatch.setenv("NOVA_NATIVE_UI", "1")
    with pytest.raises(Replaced, match="novakit.ui.menubar"):
        native.helper()
    assert native.os.environ["NOVA_NATIVE_UI"] == "0"       # so it does not come straight back here


def test_the_daily_check_leaves_a_private_notice_the_window_shows(data_dir, monkeypatch):
    from novakit.ui import update_notice
    monkeypatch.setattr(native.update_mod, "should_check_daily", lambda: True)
    monkeypatch.setattr(native.update_mod, "check", lambda: {"ok": True, "available": True, "version": "9.9", "notes": "Faster"})
    native.check_updates_once()
    assert update_notice.read(data_dir) == {"version": "9.9", "notes": "Faster"}
    assert (data_dir / "updates" / "notice.json").stat().st_mode & 0o077 == 0     # only this user can read it
    update_notice.dismiss(data_dir)
    assert update_notice.read(data_dir) is None
