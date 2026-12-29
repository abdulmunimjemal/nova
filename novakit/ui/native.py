"""The native macOS app (macapp/) in place of the mascot overlay, the menu bar process and the web window.

install.sh builds it on macOS 27 and turns it on there (auto below). Turn it on or off (Nova reads it when it starts):

    .venv/bin/python -m novakit.ui.native on [PATH/Nova.app]     # default: macapp/build/Nova.app
    .venv/bin/python -m novakit.ui.native off
    .venv/bin/python -m novakit.ui.native auto                   # on, unless you turned it off
    .venv/bin/python -m novakit.ui.native status

How it fits: the overlay client starts the app instead of nova_overlay.py and speaks the same lines to it, so the
app is Nova's own child and leaves with it. The app serves menubar.sock and shows the mascot, the menu bar item, the
window and the meeting windows. The menu bar process then has little left to do and becomes helper() below: first-run setup, the
update checks, and the old menu bar when the app does not answer.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.safety import redact  # noqa: F401  (gives the log its redactor: this module can start a process)
from novakit import settings as settings_mod
from novakit.core import paths
from novakit.setup import flow as setup_flow
from novakit.setup import update as update_mod
from novakit.ui import control, update_notice

FLAG = "native_app.json"
DEFAULT_APP = paths.ROOT / "macapp" / "build" / "Nova.app"
START_SECONDS = 20          # the app must answer on menubar.sock within this, or the old menu bar starts


def flag_path() -> Path:
    return control.data_dir() / FLAG


def binary() -> Path | None:
    """The app's executable when the native app is on and built, else None. NOVA_NATIVE_UI wins over the saved
    choice: 0 for off, 1 for the default place, or the app's path."""
    env = os.environ.get("NOVA_NATIVE_UI", "").strip()
    if env == "0":
        return None
    if env:
        app = DEFAULT_APP if env == "1" else Path(env).expanduser()
    else:
        try:
            app = Path(json.loads(flag_path().read_text())["app"] or "/off")
        except (OSError, ValueError, KeyError, TypeError):
            return None
    exe = app / "Contents" / "MacOS" / "Nova"
    return exe if os.access(exe, os.X_OK) else None


def turn_on(app: str | None = None) -> str:
    path = Path(app).expanduser().resolve() if app else DEFAULT_APP
    if not os.access(path / "Contents" / "MacOS" / "Nova", os.X_OK):
        return f"There is no app at {path}. Build it first: macapp/build.sh"
    flag_path().parent.mkdir(parents=True, exist_ok=True)
    flag_path().write_text(json.dumps({"app": str(path)}))
    return "The native app is on. Restart Nova to see it."


def turn_off() -> str:
    flag_path().parent.mkdir(parents=True, exist_ok=True)
    flag_path().write_text(json.dumps({"app": ""}))                       # kept, so the installer leaves it off
    return "The native app is off. Restart Nova to go back to the menu bar and the mascot."


def auto() -> str:
    """After a build: on, unless a choice was made before (off, or an app somewhere else)."""
    return "The choice of window stays as it is." if flag_path().exists() else turn_on()


def answers(timeout: float = 0.5) -> bool:
    return bool(control.send({"cmd": "ping"}, control.menubar_socket_path(), timeout=timeout).get("ok"))


def wait_for_app(seconds: float = START_SECONDS, step: float = 0.25) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if answers():
            return True
        time.sleep(step)
    return False


def needs_setup() -> bool:
    """The guided setup opens on a first run (setup_flow.needs_setup); finished setup is never asked again. Only real use
    (something the user said, a voiceprint, memory) counts as set up: Nova writes settings.json and an empty nova.db on its
    first start, so those never hide setup from a new user."""
    data = control.data_dir()
    show = settings_mod.Settings(data / "settings.json").get()["setup"]["show_on_first_run"]
    return setup_flow.needs_setup(data, show_on_first_run=show)


def check_updates_once() -> None:
    """The opt-in daily check (updates.check_daily): it only tells; installing is the user's click."""
    if not update_mod.should_check_daily():
        return
    found = update_mod.check()
    if found.get("available"):
        update_notice.write(control.data_dir(), found)


def old_menu_bar() -> None:
    """The app is not there: become the menu bar process after all, so Nova always has its menu."""
    print("(the native app does not answer; starting the menu bar instead)", file=sys.stderr, flush=True)
    os.environ["NOVA_NATIVE_UI"] = "0"
    os.execv(sys.executable, [sys.executable, "-m", "novakit.ui.menubar"])


def helper(stop: threading.Event | None = None) -> None:
    """What is left of the menu bar process while the app runs. Nova ends it like the menu bar (SIGTERM)."""
    stop = stop or threading.Event()
    if not wait_for_app():
        old_menu_bar()
    if needs_setup():
        control.send({"cmd": "open", "section": "setup"}, control.menubar_socket_path())
    confirmed, missed = False, 0
    while not stop.wait(60):
        missed = 0 if answers(timeout=3) else missed + 1
        if missed == 2:
            old_menu_bar()
        if not confirmed and control.send({"cmd": "status"}).get("ok"):
            update_mod.record_start(True)            # Nova answers: the last update started well
            confirmed = True
        check_updates_once()


def become_helper() -> None:
    """Called by the menu bar process: the same process, without AppKit and WebKit in memory."""
    os.execv(sys.executable, [sys.executable, "-m", "novakit.ui.native", "helper"])


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    what = args[0] if args else "status"
    if what == "on":
        print(turn_on(args[1] if len(args) > 1 else None))
    elif what == "off":
        print(turn_off())
    elif what == "auto":
        print(auto())
    elif what == "status":
        exe = binary()
        print(f"The native app is on: {exe.parents[2]}" if exe else "The native app is off.")
    elif what == "helper":
        helper()
    else:
        print("Use on, off, auto or status.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
