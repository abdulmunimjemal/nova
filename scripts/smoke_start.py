"""Start nova.py for a few seconds with fakes, then quit it the way `nova stop` does, and check the log.

    .venv/bin/python scripts/smoke_start.py [--seconds 10]

What is real: nova.py run as __main__ (as Nova.app runs it), every import, Nova.__init__ and its wiring,
the settings, store, memory, todo, schedules, activity, the UI server and control socket, the main loop, and
the shutdown path after SIGTERM. What is fake: the microphone and speaker (silence in, nothing out), speech
recognition, the voice, the keyboard shortcuts and the Esc-twice watch (no event taps), and the model
(the Demo provider: no key, no network).

It never touches the running Nova or the user's data: HOME, the data folder and the logs are a temporary
folder, the menu bar process is not started, and nothing may run `open`, `osascript`, `screencapture`,
`security` or Nova.app (each is refused and listed). Exit code 0 when Nova reached "Ready", went to sleep
listening, answered a typed chat turn (the Demo model) and an instant command, quit cleanly with the quit code,
and logged no traceback and no optional part as unavailable.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BOOT = r'''
import json, os, queue, runpy, subprocess, sys, threading, time
import numpy as np
ROOT = sys.argv[1]
REFUSED_LOG = sys.argv[2]
sys.path.insert(0, ROOT)
refused = []

def _refuse(argv):
    a = [str(x) for x in (argv if isinstance(argv, (list, tuple)) else str(argv).split())]
    exe = a[0].rsplit("/", 1)[-1] if a else ""
    if exe in {"open", "osascript", "screencapture", "security", "say", "afplay"} or "Nova.app" in " ".join(a) \
            or "novakit.ui.menubar" in a:
        refused.append(a[:4])
        with open(REFUSED_LOG, "w") as f:
            json.dump(refused, f)
        raise OSError(f"smoke test: {exe} refused")

class GuardedPopen(subprocess.Popen):
    def __init__(self, args, *a, **k):
        _refuse(args)
        super().__init__(args, *a, **k)
subprocess.Popen = GuardedPopen

class FakeAudio:
    """Silence in at the helper's pace (32 ms frames), nothing out."""
    closed = False
    def __init__(self, microphone="", output="auto", guest=False):
        self.mic, self.mic_choice, self.input_device = queue.Queue(), microphone, {"name": "fake"}
        self.output = output
        self.on_device = self.on_played = self.on_status = self.on_users = None
        self.last_frame, self._id, self._closing = time.time(), 0, False
        threading.Thread(target=self._feed, daemon=True).start()
    def _feed(self):
        while not self._closing:
            self.mic.put(np.zeros(512, dtype=np.float32)); self.last_frame = time.time(); time.sleep(0.032)
    def play(self, samples):
        self._id += 1
        if self.on_played: self.on_played(self._id)
        return self._id
    def flush(self): pass
    @property
    def speaking(self): return False
    def wait_until_quiet(self, timeout=None): return True
    def drain_mic(self):
        while not self.mic.empty(): self.mic.get_nowait()
    def set_microphone(self, choice): self.mic_choice = choice
    def set_output(self, mode): self.output = mode
    def microphone_note(self): return None
    def set_guest(self, on, why=""): pass
    def open_mic(self, on): pass
    def helper_pid(self): return None
    def close(self): self._closing = True

class FakeEars:
    name, problem, ready = "fake", None, True
    def __init__(self, *a, **k): pass
    def configure(self, *a, **k): return False
    def transcribe(self, audio): return ""

class FakeVoice:
    """PocketVoice's surface that Nova uses: ready, stream and generate."""
    ready = True
    def __init__(self, *a, **k): pass
    def stream(self, *a, **k): yield np.zeros(4800, dtype=np.float32)
    def generate(self, text, voice=None, output=None, **k):
        a = np.zeros(24000, dtype=np.float32)                    # half a second at 48 kHz, like a short line
        if output is not None:
            import soundfile
            soundfile.write(str(output), a, 48000)
        return a

class FakeHotkeys:
    note = None
    def __init__(self, *a, **k): pass
    def start(self): return self
    def describe(self): return "shortcuts faked"
    def __getattr__(self, name): return lambda *a, **k: None

from novakit.voice.listen import audio_io, hotkeys
from novakit.hands import ax, computer, fasthands
from novakit.platform import mic_users
mic_users.recording = lambda: []          # never what the real microphone is doing
audio_io.AudioIO = FakeAudio
hotkeys.Hotkeys = FakeHotkeys
fasthands.FastHands.start_watch = lambda self, enabled=True: None
computer.can_post_events = lambda: True
computer.request_post_events = lambda: None
ax.enable_web_ax = lambda *a, **k: None
''' + "{FAKE_EARS_AND_VOICE}" + r'''
sys.argv = [os.path.join(ROOT, "nova.py"), "--no-overlay", "--no-proactive"]
runpy.run_path(os.path.join(ROOT, "nova.py"), run_name="__main__")
'''

# Where Ears and the voice engine are looked up when nova.py imports them.
FAKE_EARS_AND_VOICE = r'''
from novakit.voice.listen import ears
from novakit.voice.speak import pocket
pocket.PocketVoice = FakeVoice          # the voice need not be downloaded
ears.Ears = FakeEars
'''


# A typed chat turn (the Demo model answers, never acts) and an instant command (no model).
ASK = ("Tell me something nice about the weekend.", "What time is it?")


def _send(sock: Path, cmd: dict) -> dict:
    import socket
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(3)
            c.connect(str(sock))
            c.sendall((json.dumps(cmd) + "\n").encode())
            return json.loads(c.makefile().readline() or "{}")
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


SLOWEST_S = 120          # a Mac that loads the packages for the first time


def run(seconds: float, python: str = sys.executable, keep: bool = False) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="nsm-", dir="/tmp"))      # short: the control socket path has a limit
    home = tmp / "home"
    data = home / "Library/Application Support/Nova"
    data.mkdir(parents=True)
    (data / "settings.json").write_text(json.dumps({
        "provider": {"name": "demo"}, "keys": {"keychain": False}, "mcp": {"enabled": False}}))
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and not k.startswith("NOVA_")}
    env.update(HOME=str(home), NOVA_DATA_DIR=str(data), NOVA_APP=str(tmp / "no-Nova.app"),
               HF_HUB_OFFLINE="1", PYTHONUNBUFFERED="1")
    refused_log = tmp / "refused.json"
    boot = BOOT.replace("{FAKE_EARS_AND_VOICE}", FAKE_EARS_AND_VOICE)
    out = open(tmp / "nova.out", "w")
    p = subprocess.Popen([python, "-u", "-c", boot, str(ROOT), str(refused_log)], cwd=str(ROOT), env=env,
                         stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    t0 = time.time()
    log, asked = "", []
    answered = lambda: "nova: This is the Demo model" in log and log.count("You said:") == len(ASK)      # noqa: E731
    while p.poll() is None and (time.time() - t0 < seconds or not answered() and time.time() - t0 < SLOWEST_S):
        time.sleep(0.25)
        log = (tmp / "nova.out").read_text(errors="replace")
        if "Asleep." in log and not asked:      # typed requests, as from the menu bar box: a whole turn each
            for text in ASK:
                asked.append(_send(data / "control.sock", {"cmd": "ask", "text": text}))
    alive = p.poll() is None
    if alive:
        p.send_signal(signal.SIGTERM)          # what `nova stop` sends (through the launcher)
    try:
        code = p.wait(20)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        code = p.wait(5)
    out.close()
    log = (tmp / "nova.out").read_text(errors="replace")
    refused = json.loads(refused_log.read_text()) if refused_log.exists() else []
    from novakit.app import quitting  # noqa: PLC0415  (repo root is the cwd and on sys.path when run as a script)
    result = {
        "ready": "Ready in" in log,
        "asleep": "Asleep." in log,
        "alive_until_stopped": alive,
        "exit_code": code,
        "clean_quit": code == quitting.QUIT_EXIT_CODE,
        "traceback": "Traceback (most recent call last)" in log,
        "asked": asked,
        "refused": refused,
        "log": log,
        "dir": str(tmp),
    }
    # An optional part that failed to start is logged as "(X unavailable: ...)" and Nova carries on: after a
    # module moves, that is how a stale import shows. Only the menu bar is expected (refused above).
    result["unavailable"] = [m.group(0) for m in re.finditer(r"\(([^()]*) unavailable[^\n]*", log)
                             if m.group(1) != "menu bar" and "is not downloaded" not in m.group(0)]   # optional models
    result["answered"] = answered()
    # The fakes must have been used: a patch that missed would load the real speech model and voice.
    result["faked"] = "(speech engine fake)" in log and "Model: demo demo" in log
    result["ok"] = (result["ready"] and result["asleep"] and alive and result["clean_quit"]
                    and not result["traceback"] and not result["unavailable"] and result["answered"] and result["faked"]
                    and len(asked) == len(ASK) and all(a.get("ok") for a in asked))
    if not keep and result["ok"]:
        subprocess.run(["rm", "-rf", str(tmp)])
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    r = run(a.seconds, keep=a.keep)
    print(r["log"])
    print(json.dumps({k: v for k, v in r.items() if k != "log"}, indent=1))
    print("PASS" if r["ok"] else "FAIL")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
