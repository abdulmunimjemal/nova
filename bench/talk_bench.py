"""Talk bench: whole spoken requests through Nova's real start, listener, speech model, local decider, model and main
loop. When does work begin, when does the turn end, and when does the answer start, counted from the last spoken word?

    .venv/bin/python bench/talk_bench.py [--only early|old]

Real: everything named above (a few model requests, well under a cent). Fake: the microphone (macOS `say` clips written
to a file, never played), the speaker and the voice (nothing sounds), the screen, and every tool: each call is written
down and gets a canned answer. Nothing is opened, clicked, typed or sent. HOME and the data are a temporary folder.
"old" is the same Nova with a fixed 500 ms silence and no work before the end. One process at a time, for the memory.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# (name, [words or seconds of silence, ...], what one turn should do)
TALKS = (
    ("question", ["Hey Nova, what is the capital of Kenya?"]),
    ("pause in the middle", ["Hey Nova, what is the distance between", 0.8, "Nairobi and Mombasa?"]),
    ("two lookups", ["Hey Nova, check my email and my calendar for tomorrow."]),
    ("long request", ["Hey Nova, open Safari, and then check my email, and then look at my calendar for tomorrow, "
                      "and tell me what is the most urgent thing."]),
    ("later words change nothing begun", ["Hey Nova, check my calendar for today and then open Notes", 0.3,
                                          "and tell me when my first meeting starts."]),
)

BOOT = r'''
import json, os, queue, runpy, signal, subprocess, sys, threading, time, types
import numpy as np
ROOT, CLIPS, OUT = sys.argv[1:4]
sys.path.insert(0, ROOT)
import mlx.core as mx
mx.set_memory_limit(4 * 1024 ** 3)
T0, lines, tools = time.perf_counter(), [], []
now = lambda: time.perf_counter() - T0
from novakit.core import log as log_module
plain = log_module.log
def log(*a, **k):
    lines.append((now(), " ".join(str(x) for x in a)))
    plain(*a, **k)
log_module.log = log

def refuse(*a, **k): raise OSError("talk bench: refused")
class GuardedPopen(subprocess.Popen):
    def __init__(self, args, *a, **k):
        words = [str(x) for x in (args if isinstance(args, (list, tuple)) else str(args).split())]
        exe = words[0].rsplit("/", 1)[-1] if words else ""
        if exe in {"open", "osascript", "screencapture", "security", "say", "afplay"} or "Nova.app" in " ".join(words) \
                or "novakit.ui.menubar" in words:
            refuse()
        super().__init__(args, *a, **k)
subprocess.Popen = GuardedPopen
import Quartz
import ApplicationServices
Quartz.CGEventPost = Quartz.CGEventPostToPid = refuse
ApplicationServices.AXUIElementPerformAction = ApplicationServices.AXUIElementSetAttributeValue = refuse

class FakeAudio:
    """The microphone plays the clips at the real pace; the speaker keeps time and stays silent."""
    closed, on_users = False, None
    def __init__(self, microphone="", output="auto", guest=False):
        self.mic, self.mic_choice, self.input_device = queue.Queue(), microphone, {"name": "fake"}
        self.output, self.on_device, self.on_played, self.on_status = output, None, None, None
        self.last_frame, self._id, self.until, self.clip, self.ended_at = time.time(), 0, 0.0, [], None
        self.rng = np.random.default_rng(1)
        threading.Thread(target=self._feed, daemon=True).start()
    def _feed(self):
        due = time.perf_counter()
        while True:
            f = self.rng.normal(0, 0.0004, 512).astype(np.float32)
            if self.clip:
                f = f + self.clip.pop(0)
                if not self.clip: self.ended_at = now()
            self.mic.put(f); self.last_frame = time.time()
            due += 0.032
            time.sleep(max(0.0, due - time.perf_counter()))
    def play(self, samples):
        self._id += 1
        self.until = max(self.until, time.perf_counter()) + len(samples) / 48000
        if self.on_played: self.on_played(self._id)
        return self._id
    def flush(self): self.until = 0.0
    @property
    def speaking(self): return time.perf_counter() < self.until
    def wait_until_quiet(self, timeout=None):
        while self.speaking: time.sleep(0.02)
        return True
    def drain_mic(self):
        while not self.mic.empty(): self.mic.get_nowait()
    def set_microphone(self, choice): self.mic_choice = choice
    def set_output(self, mode): self.output = mode
    def microphone_note(self): return None
    def helper_pid(self): return None
    def set_guest(self, on, why=""): pass
    def open_mic(self, on): pass
    def close(self): pass

class FakeVoice:
    ready = True
    def __init__(self, *a, **k): pass
    def stream(self, text="", *a, **k):
        for _ in range(2): yield np.zeros(int(48000 * (0.1 + 0.02 * len(str(text)))), dtype=np.float32)
    def generate(self, text, voice=None, output=None, **k):
        a = np.zeros(24000, dtype=np.float32)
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

ANSWERS = {
    "check_email": "3 unread. 1: Lina, 'Contract: needs your signature before 10 tomorrow'. 2: Newsletter. 3: Omar, 'Lunch?'",
    "calendar": "Today: 15:00 Design review. Tomorrow: 09:30 Call with Lina (30 min), 14:00 Dentist.",
}
def run_tool(self, name, inp):
    tools.append((now(), name, json.dumps(inp, default=str)[:200]))
    time.sleep(0.6 if name in ANSWERS else 0.15)
    return ANSWERS.get(name, "Done.")

from novakit.voice.listen import audio_io, hotkeys
from novakit.voice.speak import pocket
from novakit.hands import ax, computer, fasthands, opener, screen_run
audio_io.AudioIO, hotkeys.Hotkeys, pocket.PocketVoice = FakeAudio, FakeHotkeys, FakeVoice
fasthands.FastHands.start_watch = lambda self, enabled=True: None
fasthands.FastHands.see = lambda self, *a, **k: "Notes, window 'Notes'\ne1 Button 'New Note'\ne2 TextField 'Search'"
computer.can_post_events = lambda: True
computer.request_post_events = lambda: None
ax.enable_web_ax = lambda *a, **k: None
def open_target(name, *a, **k):
    tools.append((now(), "open (instant)", str(name)))
    return {"ok": True, "name": str(name), "kind": "app", "message": f"Opened {name}."}
opener.open_target, opener.perform = open_target, refuse
from novakit.brain.brain import Brain
Brain.run_tool = run_tool
Brain.run_computer = lambda self, blocks, *a, **k: [{"type": "tool_result", "tool_use_id": b.id, "content": "Done."} for b in blocks]
Brain.done_check = lambda self, spoken: "done"
for cls in Brain.__mro__:
    for name in ("streamed_act",):
        if name in vars(cls): setattr(cls, name, lambda self, *a, **k: None)
from novakit.app import runtime
made, start = {}, runtime.Nova.__init__
def init(self, args):
    made["nova"] = self
    start(self, args)
    made["ready"] = True
runtime.Nova.__init__ = init

def drive():
    while not made.get("ready"): time.sleep(0.1)
    n = made["nova"]
    n.ears.transcribe(np.zeros(16000, dtype=np.float32))
    n.decider.turn("Open Safari", timeout=120)
    out = []
    for talk in json.load(open(CLIPS)):
        while n.busy or n.audio.speaking: time.sleep(0.05)
        n.awake_until = 0.0
        n.brain.begin_session()
        time.sleep(1.5)
        a = np.load(talk["clip"])
        first_line, first_tool, n.audio.ended_at = len(lines), len(tools), None
        n.audio.clip = [a[i:i + 512] for i in range(0, len(a) - 511, 512)]
        while n.audio.ended_at is None: time.sleep(0.02)
        end, quiet = n.audio.ended_at, None
        while now() - end < 40:
            calm = not (n.busy or n._ahead_running or n.audio.speaking or n.listener.in_speech or n.injected) \
                and n.events.empty() and any("nova:" in t for _, t in lines[first_line:])
            quiet = (quiet or now()) if calm else None
            if quiet and now() - quiet > 2.0: break
            time.sleep(0.05)
        out.append({"name": talk["name"], "lines": [(round(t - end, 2), s) for t, s in lines[first_line:]],
                    "tools": [(round(t - end, 2), *r) for t, *r in tools[first_tool:]]})
        json.dump(out, open(OUT, "w"))
    os.kill(os.getpid(), signal.SIGTERM)
threading.Thread(target=drive, daemon=True).start()
sys.argv = [os.path.join(ROOT, "nova.py"), "--no-overlay", "--no-proactive"]
runpy.run_path(os.path.join(ROOT, "nova.py"), run_name="__main__")
'''


def clips(folder: Path) -> Path:
    import numpy as np
    out = []
    for i, (name, parts) in enumerate(TALKS):
        sound = []
        for j, p in enumerate(parts):
            if not isinstance(p, str):
                sound.append(np.zeros(int(16000 * p), dtype=np.float32))
                continue
            aiff, wav = folder / f"{i}-{j}.aiff", folder / f"{i}-{j}.wav"
            subprocess.run(["/usr/bin/say", "-o", str(aiff), p], check=True, timeout=30)
            subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)],
                           check=True, timeout=30)
            with wave.open(str(wav)) as w:
                a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
            loud = np.flatnonzero(np.abs(a) > 0.01)
            sound.append(a[loud[0]:loud[-1]])            # `say` adds silence at both ends
        np.save(folder / f"{i}.npy", np.concatenate(sound))
        out.append({"name": name, "clip": str(folder / f"{i}.npy")})
    path = folder / "clips.json"
    path.write_text(json.dumps(out))
    return path


def run(speech: dict, key: str, limit: float = 300) -> list:
    with tempfile.TemporaryDirectory(prefix="ntk-", dir="/tmp") as d:
        tmp = Path(d)
        home = tmp / "home"
        data = home / "Library/Application Support/Nova"
        data.mkdir(parents=True)
        real = Path.home() / "Library/Application Support/Nova/models"
        (data / "models").symlink_to(real)
        (data / "settings.json").write_text(json.dumps({
            "keys": {"keychain": False}, "mcp": {"enabled": False},
            "user": {"name": "Sam"}, "speech": speech}))
        env = {k: v for k, v in os.environ.items() if not k.startswith("NOVA_") and not k.endswith("_API_KEY")}
        env.update(HOME=str(home), NOVA_DATA_DIR=str(data), NOVA_APP=str(tmp / "no-Nova.app"), PYTHONUNBUFFERED="1",
                   HF_HUB_OFFLINE="1", HF_HOME=str(Path.home() / ".cache/huggingface"), ANTHROPIC_API_KEY=key)
        result = tmp / "out.json"
        with open(tmp / "nova.out", "w") as log:
            p = subprocess.Popen([sys.executable, "-u", "-c", BOOT, str(ROOT), str(clips(tmp)), str(result)],
                                 cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            p.wait(limit)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            print("stopped: it took too long")
        if not result.exists():
            print((tmp / "nova.out").read_text()[-3000:])
            return []
        return json.loads(result.read_text())


def show(label: str, talks: list):
    for t in talks:
        print(f"\n## {label}: {t['name']}")
        for at, *what in sorted([(a, "tool " + n, i) for a, n, i in t["tools"]] + [(a, s) for a, s in t["lines"]]):
            text = " ".join(what).strip()
            if text.startswith(("tool ", "you", "nova:", "(begun", "(turn:", "(first sound", "(time in", "(not said",
                                "[error", "(heard while", "(stop")):
                print(f"  {at:+6.2f} s  {text[:170]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=("early", "old"))
    ap.add_argument("--json")
    a = ap.parse_args()
    from novakit.brain.providers import keys as keystore
    from novakit.settings import Settings
    services = str((Settings().get().get("keys") or {}).get("services") or "Nova")
    keys = keystore.anthropic_keys(use_keychain=True, services=tuple(s.strip() for s in services.split(",")))
    if not keys:
        sys.exit("No Anthropic key on this Mac.")
    modes = {"early": {"turn": "model", "act_early": "work"},
             # not "instant" and 250: the start moves those saved old defaults to the new ones
             "old": {"turn": "silence", "act_early": "stop", "early_pause_ms": 260}}
    got = {}
    for label in ([a.only] if a.only else modes):
        t0 = time.time()
        got[label] = run(modes[label], keys[0][1])
        show(label, got[label])
        print(f"\n({label}: {time.time() - t0:.0f} s)")
    if a.json:
        Path(a.json).write_text(json.dumps(got, indent=1))


if __name__ == "__main__":
    main()
