"""The switch to the native macOS app (novakit/ui/native.py): off by default, and what changes when it is on.
Nothing real is started: the app is a stand-in file, and processes are recorded, not run."""
import json
import shutil
import subprocess
import tempfile
import threading
import types
from pathlib import Path

import pytest

from novakit.ui import companion_wiring, control, native
from novakit.ui.overlay import client


@pytest.fixture
def data_dir(monkeypatch):
    d = tempfile.mkdtemp(prefix="nv", dir="/tmp")          # short: Unix socket paths have a limit
    monkeypatch.setenv("NOVA_DATA_DIR", d)
    monkeypatch.delenv("NOVA_NATIVE_UI", raising=False)
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def app(tmp_path):
    exe = tmp_path / "Nova.app" / "Contents" / "MacOS" / "Nova"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    return tmp_path / "Nova.app"


@pytest.fixture
def started(monkeypatch):
    """Commands that would have been started."""
    cmds = []

    def popen(cmd, **kwargs):
        cmds.append(cmd)
        raise OSError("not in a test")
    monkeypatch.setattr(subprocess, "Popen", popen)
    return cmds


def test_off_by_default(data_dir, started):
    assert native.binary() is None
    client.Overlay()
    assert [Path(c[1]).name for c in started] == ["nova_overlay.py"]


def test_on_and_off(data_dir, app, started):
    assert "Restart Nova" in native.turn_on(str(app))
    exe = app.resolve() / "Contents" / "MacOS" / "Nova"
    assert native.binary() == exe
    client.Overlay(debug_capturable=True, state_file="/x")
    assert started == [[str(exe), "--pipe", "--debug-capturable"]]
    native.turn_off()
    assert native.binary() is None


def test_an_app_that_is_not_built_is_never_used(data_dir, tmp_path, monkeypatch):
    assert "Build it first" in native.turn_on(str(tmp_path / "None.app"))
    (data_dir / native.FLAG).write_text(json.dumps({"app": str(tmp_path / "Gone.app")}))
    assert native.binary() is None
    (data_dir / native.FLAG).write_text("not json")
    assert native.binary() is None


def test_the_environment_wins(data_dir, app, monkeypatch):
    native.turn_on(str(app))
    monkeypatch.setenv("NOVA_NATIVE_UI", "0")
    assert native.binary() is None
    monkeypatch.setenv("NOVA_NATIVE_UI", str(app))
    assert native.binary() == app / "Contents" / "MacOS" / "Nova"


def test_words_reach_the_panel_only_when_on(data_dir, app):
    sent = []
    nova = types.SimpleNamespace(ui=types.SimpleNamespace(publish=lambda kind, data: sent.append((kind, data))))
    wiring = companion_wiring.Wiring.__new__(companion_wiring.Wiring)
    wiring.nova, wiring.companion = nova, None
    wiring.transcript("Open the deck")
    assert sent == []
    native.turn_on(str(app))
    wiring.transcript("Open the deck")
    wiring.reply("Done.")
    wiring.reply("")
    assert sent == [("heard", {"text": "Open the deck"}), ("said", {"text": "Done."})]


class Replaced(Exception):
    pass


@pytest.fixture
def execv(monkeypatch):
    def replace(_exe, argv):
        raise Replaced(argv[-1])
    monkeypatch.setattr(native.os, "execv", replace)


def test_the_old_menu_bar_comes_back_when_the_app_is_gone_for_good(data_dir, monkeypatch, execv):
    class Minutes:                                          # stands in for the stop event: no real waiting
        count = 0

        def wait(self, _seconds):
            self.count += 1
            return self.count > 10
    replies = iter([True, False, True, False, False])       # one missed answer is forgiven, two in a row are not
    monkeypatch.setattr(native, "wait_for_app", lambda: True)
    monkeypatch.setattr(native, "needs_setup", lambda: False)
    monkeypatch.setattr(native, "check_updates_once", lambda: None)
    monkeypatch.setattr(native, "answers", lambda timeout: next(replies))
    monkeypatch.setenv("NOVA_NATIVE_UI", "1")
    minutes = Minutes()
    with pytest.raises(Replaced, match="novakit.ui.menubar"):
        native.helper(minutes)
    assert minutes.count == 5


def test_the_old_menu_bar_starts_when_the_app_does_not_answer(data_dir, monkeypatch, execv):
    monkeypatch.setattr(native, "wait_for_app", lambda: False)
    monkeypatch.setenv("NOVA_NATIVE_UI", "1")
    with pytest.raises(Replaced, match="novakit.ui.menubar"):
        native.helper()
    assert native.os.environ["NOVA_NATIVE_UI"] == "0"       # so it does not come straight back here


def test_the_helper_opens_setup_on_a_first_run(data_dir, monkeypatch):
    got = []
    server = control.ControlServer(lambda c: (got.append(c), {"ok": True})[1], control.menubar_socket_path()).start()
    try:
        monkeypatch.setattr(native, "needs_setup", lambda: True)
        stop = threading.Event()
        stop.set()
        native.helper(stop)
    finally:
        server.stop()
    assert got == [{"cmd": "ping"}, {"cmd": "open", "section": "setup"}]
