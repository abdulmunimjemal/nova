"""Nova.app's launcher: a quit on purpose stays quit, a crash is restarted.

Builds launcher/NovaLauncher.swift into a temp folder and runs it with NOVA_DIR pointing at a fake project
whose .venv/bin/python is a small script (the fake nova.py). The real Nova is never started or touched:
the binary lives under tmp_path (so `nova stop`'s pkill pattern never matches it) and logs go to tmp_path.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from novakit.app import quitting

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "launcher" / "NovaLauncher.swift"


def test_exit_code_matches_the_launcher():
    assert f"let deliberateQuitCode: Int32 = {quitting.QUIT_EXIT_CODE}" in SRC.read_text()


def test_sigterm_becomes_a_clean_quit():
    """nova.py's main() turns SIGTERM into KeyboardInterrupt (finally blocks run) and exits QUIT_EXIT_CODE."""
    code = textwrap.dedent(f"""
        import os, signal, sys, time
        sys.path.insert(0, {str(ROOT)!r})
        from novakit.app import quitting
        quitting.install_sigterm_handler()
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(5)
        except KeyboardInterrupt:
            sys.exit(quitting.QUIT_EXIT_CODE)
        sys.exit(1)
    """)
    r = subprocess.run([sys.executable, "-I", "-c", code], timeout=20)
    assert r.returncode == quitting.QUIT_EXIT_CODE


needs_swift = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"),
                                 reason="needs macOS and swiftc")


@pytest.fixture(scope="module")
def launcher(tmp_path_factory):
    out = tmp_path_factory.mktemp("launcher") / "NovaLauncherTest"
    r = subprocess.run(["swiftc", "-O", "-o", str(out), str(SRC)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    return out


class Fake:
    """A fake project: .venv/bin/python runs `body` (bash) and records each start in runs.txt."""

    def __init__(self, tmp: Path, body: str):
        self.dir = tmp / "proj"
        self.runs = tmp / "runs.txt"
        self.pid = tmp / "child.pid"
        py = self.dir / ".venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text("#!/bin/bash\n"
                      f'echo start >> "{self.runs}"\n'
                      f'N=$(wc -l < "{self.runs}" | tr -d " ")\n'
                      f'echo $$ > "{self.pid}"\n' + textwrap.dedent(body))
        py.chmod(0o755)
        (self.dir / "nova.py").write_text("# fake\n")
        self.env = {**os.environ, "NOVA_DIR": str(self.dir), "NOVA_LOG_DIR": str(tmp / "logs"),
                    "NOVA_DATA_DIR": str(tmp / "data")}

    def starts(self) -> int:
        return len(self.runs.read_text().splitlines()) if self.runs.exists() else 0

    def wait_started(self, n=1, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            if self.starts() >= n and self.pid.exists():
                return int(self.pid.read_text())
            time.sleep(0.05)
        raise AssertionError("the fake nova.py never started")


def run(launcher, fake):
    return subprocess.Popen([str(launcher)], env=fake.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def finish(p, timeout):
    try:
        return p.wait(timeout=timeout)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@needs_swift
def test_quit_code_stops_the_launcher(launcher, tmp_path):
    fake = Fake(tmp_path, f"exit {quitting.QUIT_EXIT_CODE}\n")
    assert finish(run(launcher, fake), 10) == 0
    assert fake.starts() == 1


@needs_swift
def test_crash_is_restarted_then_quit_stays_quit(launcher, tmp_path):
    fake = Fake(tmp_path, f'if [ "$N" = 1 ]; then exit 1; fi\nexit {quitting.QUIT_EXIT_CODE}\n')
    assert finish(run(launcher, fake), 20) == 0     # one crash (4 s back-off), then the quit
    assert fake.starts() == 2


@needs_swift
def test_crash_by_signal_is_restarted(launcher, tmp_path):
    fake = Fake(tmp_path, f'if [ "$N" = 1 ]; then kill -KILL $$; fi\nexit {quitting.QUIT_EXIT_CODE}\n')
    assert finish(run(launcher, fake), 20) == 0
    assert fake.starts() == 2


@needs_swift
def test_sigterm_to_the_launcher_stops_both(launcher, tmp_path):
    """`nova stop`: SIGTERM to the launcher interrupts the child and nothing comes back."""
    fake = Fake(tmp_path, "exec sleep 60\n")
    p = run(launcher, fake)
    child = fake.wait_started()
    p.send_signal(signal.SIGTERM)
    assert finish(p, 10) == 0
    time.sleep(0.3)
    assert not alive(child)
    assert fake.starts() == 1


@needs_swift
def test_sigterm_to_the_child_is_a_quit(launcher, tmp_path):
    fake = Fake(tmp_path, "exec sleep 60\n")
    p = run(launcher, fake)
    child = fake.wait_started()
    os.kill(child, signal.SIGTERM)
    assert finish(p, 10) == 0
    assert fake.starts() == 1


@needs_swift
def test_menu_bar_quit_path(launcher, tmp_path):
    """The menu bar's "quit" makes nova.py SIGINT itself; main() ends with QUIT_EXIT_CODE. Same shape here,
    with a real Python child using novakit/app/quitting.py, so the launcher sees exactly what nova.py does."""
    script = tmp_path / "fake_nova.py"
    script.write_text(textwrap.dedent(f"""
        import os, signal, sys, threading, time
        sys.path.insert(0, {str(ROOT)!r})
        from novakit.app import quitting
        quitting.install_sigterm_handler()
        threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGINT)).start()   # control "quit"
        quit_on_purpose = False
        try:
            time.sleep(30)
        except KeyboardInterrupt:
            quit_on_purpose = True
        if quit_on_purpose:
            sys.exit(quitting.QUIT_EXIT_CODE)
    """))
    fake = Fake(tmp_path, f'exec "{sys.executable}" -I "{script}"\n')
    assert finish(run(launcher, fake), 15) == 0
    assert fake.starts() == 1


@needs_swift
def test_the_log_is_cut_while_nova_runs(launcher, tmp_path):
    """One older part is kept, and Nova's later lines go to the start of the new file."""
    fake = Fake(tmp_path, "printf '%01000d\\n' 0\nsleep 8\necho after\nexec sleep 60\n")
    fake.env["NOVA_LOG_LIMIT"] = "500"
    log = tmp_path / "logs" / "nova.log"
    p = run(launcher, fake)
    try:
        end = time.time() + 20
        while time.time() < end and not (log.exists() and log.read_bytes() == b"after\n"):
            time.sleep(0.2)
        assert log.read_bytes() == b"after\n"            # no hole where the old text was
        assert len((log.parent / "nova.log.1").read_bytes()) == 1001
    finally:
        p.send_signal(signal.SIGTERM)
        finish(p, 10)


def with_core(launcher, tmp_path, body: str) -> Path:
    """A Nova.app around the launcher whose NovaCore is a small script that notes each start."""
    app = tmp_path / "Nova Test.app" / "Contents"
    for d in ("MacOS", "Helpers/NovaCore.app/Contents/MacOS"):
        (app / d).mkdir(parents=True)
    shutil.copy(launcher, app / "MacOS" / "NovaLauncherTest")
    (app / "Info.plist").write_text('<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleExecutable</key>'
                                    '<string>NovaLauncherTest</string><key>CFBundleIdentifier</key>'
                                    '<string>local.nova.test</string></dict></plist>')
    core = app / "Helpers/NovaCore.app/Contents/MacOS/Nova"
    core.write_text(f'#!/bin/bash\necho "$NOVA_PYTHON|$NOVA_CORE|$*" >> "{tmp_path}/core.txt"\n' + body)
    core.chmod(0o755)
    return app / "MacOS" / "NovaLauncherTest"


@needs_swift
def test_nova_runs_in_its_own_process_not_pythons(launcher, tmp_path):
    fake = Fake(tmp_path, "exit 1\n")
    exe = with_core(launcher, tmp_path, f"exit {quitting.QUIT_EXIT_CODE}\n")
    assert finish(run(exe, fake), 15) == 0
    python, core, args = (tmp_path / "core.txt").read_text().strip().split("|")
    assert python == str(fake.dir / ".venv/bin/python") and core.endswith("NovaCore.app/Contents/MacOS/Nova")
    assert args == f"-u {fake.dir}/nova.py" and fake.starts() == 0


@needs_swift
def test_python_runs_nova_when_novacore_keeps_failing(launcher, tmp_path):
    fake = Fake(tmp_path, f"exit {quitting.QUIT_EXIT_CODE}\n")
    exe = with_core(launcher, tmp_path, "exit 1\n")
    assert finish(run(exe, fake), 40) == 0
    assert len((tmp_path / "core.txt").read_text().splitlines()) == 2 and fake.starts() == 1


def test_novas_windows_start_with_the_same_program(monkeypatch, tmp_path):
    from novakit.core import paths
    monkeypatch.delenv("NOVA_CORE", raising=False)
    assert paths.python() == sys.executable
    core = tmp_path / "Nova"
    core.write_text("#!/bin/bash\n")
    core.chmod(0o755)
    monkeypatch.setenv("NOVA_CORE", str(core))
    monkeypatch.setenv("NOVA_PYTHON", sys.executable)
    assert paths.python() == str(core)
    core.unlink()                                   # the app was moved: plain Python
    assert paths.python() == sys.executable
