"""Shell: the window around Nova: the mascot overlay, the window server, the control socket and menu bar process,
the one timer thread, the health check and the commands the menu bar and window send."""

import os
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from novakit.core import paths
from novakit.core.clockwork import Clockwork
from novakit.core.log import log
from novakit.setup import flow as setup_flow
from novakit.ui import box
from novakit.app.startup import model_label
from novakit.assistant import proactive as pro
try:
    from novakit.ui.overlay.client import Overlay
except Exception:  # overlay not built yet
    Overlay = None
try:
    from novakit.ui import control as ui_control
    from novakit.ui.server import start_server as start_ui_server
except Exception:
    ui_control = start_ui_server = None


def setup_problems(nova) -> None:
    """The problems Nova is showing now (the mascot, the window)."""
    nova._problems, nova._problems_lock = {}, threading.Lock()


def start_clockwork(nova) -> None:
    """The one timer thread for everything on a schedule (novakit/core/clockwork.py): each feature registers its jobs."""
    nova.clockwork = Clockwork(log=log).start()
    nova._screen_was_on, nova._screen_off_since = True, None
    nova.clockwork.every("health", 3, nova._health_check)


def start_ui(nova, instrument_history) -> None:
    """Window server (inside Nova), control socket for the menu bar, and the menu bar process."""
    nova.ui = None
    nova.menubar = None
    nova.paused = False
    if not (ui_control and start_ui_server):
        return
    try:
        b = nova.brain
        nova.ui = start_ui_server(store=b.store, memory=b.memory, skills=b.skills, settings=b.settings)
    except Exception as e:
        log(f"(window server unavailable: {e})")
    instrument_history(nova)          # task history: six clocks per action and the live step list
    try:
        nova.control = ui_control.ControlServer(nova.on_control).start()
    except Exception as e:
        log(f"(control socket unavailable: {e})")
    try:
        nova.menubar = subprocess.Popen([paths.python(), "-m", "novakit.ui.menubar"], cwd=str(paths.ROOT),
                                        stdout=subprocess.DEVNULL, stderr=open(paths.LOG_DIR / "menubar.log", "ab"))
    except Exception as e:
        log(f"(menu bar unavailable: {e})")


def log_ready(nova) -> None:
    log(f"Ready in {time.perf_counter() - nova._t0:.1f}s. Model: {model_label(nova.keys, nova.args)}, keys: "
        f"{', '.join(n for n, _ in nova.keys.entries)}")


# Menu bar and window commands: the command name, and the Nova method that answers it.
BOX_COMMANDS = ("ask", "listen", "stop", "retry", "live", "permissions")    # the menu bar box (novakit/ui/box.py)
HANDLERS = {
    "status": "_cmd_status", "listen_mode": "_cmd_listen_mode", "pause_listening": "_cmd_pause_listening",
    "resume_listening": "_cmd_resume_listening", "brief_now": "_cmd_brief_now", "meeting": "_cmd_meeting",
    "quit": "_cmd_quit", "setup_check": "_cmd_setup_check", "connections": "_cmd_connections",
    "voice_lesson": "_cmd_voice_lesson", "first_talk": "_cmd_first_talk", "setup_problem": "_cmd_setup_problem",
    "test_voice": "_cmd_test_voice", "list_microphones": "_cmd_list_microphones",
    "record_shortcut": "_cmd_record_shortcut", "speech_engines": "_cmd_speech_engines",
    "install_speech_model": "_cmd_install_speech_model",
}


class ShellMixin:
    def _settings(self):
        b = getattr(self, "brain", None)
        return b.settings if b is not None else self._speech_settings0

    def _health_check(self):
        """Problems Nova notices on its own (a job on the clockwork, every 3 s): the microphone going silent, last
        night's self-check; and opening the laptop after a while, when Nova says hello first."""
        try:
            on = pro.screen_is_on()
            if not on and self._screen_was_on:
                self._screen_off_since = time.time()
            elif on and not self._screen_was_on and self._screen_off_since \
                    and time.time() - self._screen_off_since > 300 and self.hello is not None:
                self.clockwork.after(1.0, "welcome back", self._welcome_back, slow=True)
            self._screen_was_on = on
        except Exception:
            pass
        lf = getattr(self.listener, "last_frame", time.time())
        self.problem("mic", "My microphone stopped working" if time.time() - lf > 6 else None, speak=False)
        if (Path.home() / "Library/Application Support/Nova/nightly/alert.txt").exists():
            self.problem("selfcheck", "My nightly self-check found a problem")

    def _setup_pending(self) -> bool:
        """True while first-run setup is not finished: setup asks for permissions at its own step, so Nova
        does not pop System Settings over it at start."""
        try:
            return setup_flow.needs_setup(paths.DATA)
        except Exception:
            return False

    def _overlay_event(self, ev: dict):
        """Mascot events (background thread): double-click opens the Nova window."""
        if ev.get("event") == "open_window":
            self.open_window()
    def open_window(self, section="thread"):
        if not ui_control:
            return "The Nova window is not available."
        r = ui_control.send({"cmd": "open", "section": section}, ui_control.menubar_socket_path())
        return "Opened." if r.get("ok") else f"Could not open the window: {r.get('error')}"

    def quiet_hours_now(self) -> bool:
        """The clock is inside the quiet hours the user set."""
        try:
            a, b = self.brain.settings.snapshot().get("quiet_hours") or [None, None]
            if not (a and b):
                return False
            now = datetime.now().strftime("%H:%M")
            return (a <= now < b) if a < b else (now >= a or now < b)
        except Exception:
            return False

    def on_control(self, cmd: dict):
        c = cmd.get("cmd")
        if c in BOX_COMMANDS:
            return box.handle(self, cmd)
        name = HANDLERS.get(c)
        if name:
            return getattr(self, name)(cmd)
        return {"ok": False, "error": f"Unknown command {c}."}

    def _cmd_quit(self, cmd: dict) -> dict:
        # SIGINT ends run() like Ctrl+C; main() then exits quitting.QUIT_EXIT_CODE so the launcher stays quit
        threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
        return {"ok": True}

    def _cmd_setup_check(self, cmd: dict) -> dict:       # setup's last page: does everything work?
        return self.setup_check(bool(cmd.get("ask")))

    def _cmd_voice_lesson(self, cmd: dict) -> dict:      # setup's voice page: start | status | stop | forget
        return self.voice_lesson(str(cmd.get("do") or "status"))

    def _cmd_first_talk(self, cmd: dict) -> dict:
        self.events.put(("first_talk", None))
        return {"ok": True}

    def _cmd_setup_problem(self, cmd: dict) -> dict:     # setup's key test (novakit/ui/setup_api.py): the mascot turns red and says it once
        msg = str(cmd.get("message") or "")[:160]
        self.problem("setup", msg, speak=bool(cmd.get("speak")) and bool(msg))
        return {"ok": True}
