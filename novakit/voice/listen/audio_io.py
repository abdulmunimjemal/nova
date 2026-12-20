"""Python side of the native audio helper (audio/nova_audio).

Microphone frames arrive echo-cancelled at 16 kHz on `mic` (a queue of float32
arrays). `play()` queues 48 kHz audio; `played` tells which buffer ids have
actually come out of the speakers, so we know exactly what Nova said before an
interruption.
"""
import json
import os
import queue
import struct
import subprocess
import threading
import time

import numpy as np
from novakit.core import paths

HELPER = paths.ROOT / "audio" / "nova_audio"


SILENT_S = 2.5          # no microphone frames this long: the device changed or stalled; restart the helper
RETRY_ECHO_S = 20.0    # on the plain microphone this long: try echo cancellation again (longer after each failure)
MIC_FAILED = 5          # helper exit code: the chosen microphone exists but would not open


def list_inputs() -> list[dict]:
    """The microphones macOS knows: [{"uid", "name", "default"}]. Enumerates devices only; it never
    opens a microphone (no permission prompt, nothing recorded)."""
    try:
        r = subprocess.run([str(HELPER), "--list-inputs"], capture_output=True, timeout=10)
        out = json.loads(r.stdout.decode() or "[]")
        return [d for d in out if isinstance(d, dict) and d.get("name")]
    except Exception:
        return []


def resolve_microphone(choice: str, inputs: list[dict]) -> dict | None:
    """The helper's own rule (exact UID, then exact name, then part of a name); None = not connected."""
    c = (choice or "").strip()
    if not c:
        return None
    low = c.lower()
    return (next((d for d in inputs if d.get("uid") == c), None)
            or next((d for d in inputs if str(d.get("name", "")).lower() == low), None)
            or next((d for d in inputs if low in str(d.get("name", "")).lower()), None))


# Where Nova's voice plays (voice.output). call: through the echo-cancelling engine (Apple call processing changes
# the voice: thinner, no highs). clean: untouched, on its own engine. auto: clean on headphones, call on speakers.
OUTPUT_MODES = ("auto", "clean", "call")

class AudioIO:
    """Self-healing: whatever device is plugged in or removed, the helper is restarted on the new default
    devices within seconds. If the echo-cancelling microphone stays silent on a device (some Bluetooth
    headsets), it falls back to the plain microphone so Nova always hears."""

    # defaults on the class: the other app's turn is the exception (novakit/voice/listen/mic_turn.py)
    guest = False                             # another app has the microphone: this helper only plays
    _open = True                              # the microphone is open (as a guest only when asked)
    _swap = threading.RLock()                 # one restart at a time: two at once would leave a helper behind, holding the microphone

    def __init__(self, microphone: str = "", output: str = "auto", guest: bool = False):
        if not HELPER.exists():
            raise RuntimeError(f"Audio helper missing. Build it: swiftc -O -o {HELPER} {HELPER}.swift")
        self.mic: queue.Queue = queue.Queue()
        self.ready = threading.Event()
        self._lock = threading.Lock()
        self._next_id = 0
        self._pending: set[int] = set()       # queued, not yet heard
        self._done_cv = threading.Condition()
        self.on_played = None                 # callback(id) when a buffer finished playing
        self.on_status = None                 # callback(text or None): audio trouble, for the mascot
        self.last_frame = time.time()
        self.echo_cancel = not guest
        self.guest, self._open = guest, not guest
        self.on_users = None                  # callback(): some app started or stopped recording
        self._fails = 0
        self._retry_echo = RETRY_ECHO_S
        self._closing = False
        # Microphone picker: a device UID or name ("" = the system default). A choice that is unplugged
        # falls back to the default inside the helper; one that will not open falls back here.
        self.mic_choice = (microphone or "").strip()
        self.output = output if output in OUTPUT_MODES else "auto"   # where the voice plays: voice.output
        self._mic_failed = False
        self.input_device: dict = {}          # what the helper reports it opened: name, uid, fallback
        self.on_device = None                 # callback(info dict) whenever the helper opens a microphone
        self._spawn()
        # The first run under a new app shows the macOS microphone prompt; wait for the user.
        waited = 0
        while not self.ready.wait(5) and self.proc.poll() is None and waited < 300:
            waited += 5
            if waited == 5:
                print("Waiting for microphone permission (check for a macOS prompt)...", flush=True)
        if not self.ready.is_set():
            err = self.proc.stderr.read(4096).decode(errors="replace") if self.proc.poll() is not None else ""
            if self.proc.poll() == MIC_FAILED and self.mic_choice:
                self._mic_failed = True
                self._restart(why="the chosen microphone would not open; using the system default")
            elif "voice processing" in err or self.proc.poll() is not None:
                self._restart(plain=True, why="echo cancellation unavailable on this device")
            if not self.ready.wait(8):
                raise RuntimeError(f"Audio helper did not start. {err}".strip())
        threading.Thread(target=self._watchdog, name="audio-watchdog", daemon=True).start()

    def _spawn(self):
        env = dict(os.environ)
        if not self.echo_cancel:
            env["NOVA_NO_VP"] = "1"
        env.pop("NOVA_MIC_GUEST", None)
        if self.guest:
            env["NOVA_MIC_GUEST"] = "1"
        env.pop("NOVA_MIC", None)
        env["NOVA_OUTPUT"] = getattr(self, "output", "auto")
        if self.mic_choice and not self._mic_failed:
            env["NOVA_MIC"] = self.mic_choice
        self.ready = threading.Event()
        self.proc = subprocess.Popen([str(HELPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0, env=env)
        self.last_frame = time.time()
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        if self.guest and self._open:
            self._send(b"O")

    def _restart(self, plain=False, why="", seen=None):
        """seen: the helper that was found broken; nothing happens when another thread replaced it already."""
        with self._swap:
            if seen is None or seen is self.proc:
                self._replace(plain, why)

    def _replace(self, plain, why):
        old = self.proc
        if plain:
            self.echo_cancel = False
        print(f"  (audio: {why}; restarting{' without echo cancellation' if plain else ''})", flush=True)
        try:
            old.kill()
            old.wait(2)                       # its microphone is closed before the next one opens
        except Exception:
            pass
        with self._done_cv:
            self._pending.clear()
            self._done_cv.notify_all()
        self._spawn()

    def set_guest(self, on: bool, why: str = "") -> None:
        """Another app has the microphone, or it is free again. As a guest the helper runs without a microphone and
        without echo cancellation: Apple's voice processing reconfigures the microphone and fights a call app's own,
        which can leave the call without sound. Switches once; does nothing when it is already so."""
        if on == self.guest:
            return
        with self._swap:
            self.guest, self._open = on, not on
            self.echo_cancel, self._fails = not on, 0
            self._restart(why=why)

    def open_mic(self, on: bool) -> None:
        """Only as a guest: listen beside the other app, or stop that. Nova's own microphone is always open."""
        if self.guest and on != self._open:
            self._open = on
            self._send(b"O" if on else b"C")

    @property
    def closed(self) -> bool:
        """No microphone on purpose: another app has it. Nothing is wrong then."""
        return self.guest and not self._open

    def helper_pid(self) -> int | None:
        p = getattr(self, "proc", None)
        return p.pid if p is not None else None

    def _watchdog(self):
        """Restart the helper whenever the microphone goes silent or the helper exits (device changes)."""
        good_since = time.time()
        while not self._closing:
            time.sleep(0.5)
            if self._closing:                     # quitting: a new helper now would stay behind
                return
            now = time.time()
            proc = self.proc
            dead = proc.poll() is not None
            if self.closed:
                self.last_frame = now
            if not dead and now - self.last_frame < SILENT_S:
                if now - good_since > 30:
                    self._fails = 0
                if not self.echo_cancel and not self.guest and now - good_since > self._retry_echo \
                        and not self.speaking:
                    # Without echo cancellation Nova hears itself on speakers: "stop" drowns in its own words.
                    # The plain microphone is a way through a bad moment, not a place to stay.
                    self._retry_echo = min(self._retry_echo * 3, 900.0)
                    self.echo_cancel, self._fails, good_since = True, 1, now
                    self._restart(why="trying echo cancellation again", seen=proc)
                    self.ready.wait(5)
                    continue
                if self.echo_cancel and now - good_since > 60:
                    self._retry_echo = RETRY_ECHO_S
                if self.on_status and self._fails == 0:
                    self.on_status(None)
                continue
            if dead and proc.returncode == 3:     # devices changed: start fresh on the new devices
                self.echo_cancel, self._fails = not self.guest, 0
                self._mic_failed = False              # the chosen microphone may be back
            self._fails += 1
            # The chosen microphone will not open or stays silent: the system default before anything else.
            if self.mic_choice and not self._mic_failed and (
                    (dead and proc.returncode == MIC_FAILED) or self._fails >= 2):
                self._mic_failed, self._fails = True, 0
            good_since = now
            if self.on_status:
                self.on_status("Reconnecting to the microphone")
            # Echo cancellation keeps failing on this device: use the plain microphone (still hears the user).
            plain = self.echo_cancel and self._fails >= 2
            self._restart(plain=plain, why="the helper stopped" if dead else "the microphone went silent", seen=proc)
            if self._fails >= 6 and not self.echo_cancel:
                time.sleep(5)               # a device that will not open at all: keep trying, slower
            self.ready.wait(5)

    # ------------------------------------------------------------ reading
    def _read_exact(self, n, proc=None):
        buf = b""
        proc = proc or self.proc
        while len(buf) < n:
            try:
                chunk = proc.stdout.read(n - len(buf))
            except (OSError, ValueError):
                return None
            if not chunk:
                return None
            buf += chunk
        return buf

    def _reader(self, proc):
        while True:
            head = self._read_exact(5, proc)
            if head is None:
                break
            kind, n = head[:1], struct.unpack("<I", head[1:])[0]
            payload = self._read_exact(n, proc) if n else b""
            if payload is None:
                break
            if kind == b"M":
                if proc is not self.proc:
                    break                   # an old helper that is being replaced
                self.last_frame = time.time()
                self.mic.put(np.frombuffer(payload, dtype=np.float32).copy())
            elif kind == b"D":
                pid = struct.unpack("<I", payload)[0]
                with self._done_cv:
                    self._pending.discard(pid)
                    self._done_cv.notify_all()
                if self.on_played:
                    self.on_played(pid)
            elif kind == b"U":
                if self.on_users:
                    self.on_users()
            elif kind == b"R":
                self.ready.set()
            elif kind == b"I":
                try:
                    self.input_device = json.loads(payload.decode("utf-8", "replace"))
                except ValueError:
                    self.input_device = {}
                if self.on_device:
                    try:
                        self.on_device(dict(self.input_device))
                    except Exception:
                        pass
        with self._done_cv:
            self._pending.clear()
            self._done_cv.notify_all()

    def set_output(self, mode: str) -> None:
        """voice.output changed (auto, clean or call): restart the helper so the voice plays the new way."""
        mode = mode if mode in OUTPUT_MODES else "auto"
        if mode != self.output:
            self.output = mode
            self._restart(why=f"voice output now {mode}")

    def set_microphone(self, choice: str) -> None:
        """Switch to another microphone (UID or name; "" = the system default). Restarts the helper."""
        choice = (choice or "").strip()
        if choice == self.mic_choice and not self._mic_failed:
            return
        self.mic_choice, self._mic_failed, self._fails = choice, False, 0
        self._restart(why=f"switching to {choice or 'the default microphone'}")

    def microphone_note(self) -> str | None:
        """A plain sentence when the chosen microphone is not the one in use, else None."""
        if not self.mic_choice:
            return None
        if self._mic_failed:
            return f"Your chosen microphone ({self.mic_choice}) would not open, so I am using the default one."
        if self.input_device.get("fallback"):
            return f"Your chosen microphone ({self.mic_choice}) is not connected, so I am using the default one."
        return None

    # ------------------------------------------------------------ writing
    def _send(self, kind: bytes, payload: bytes = b""):
        with self._lock:
            try:
                self.proc.stdin.write(kind + struct.pack("<I", len(payload)) + payload)
            except (BrokenPipeError, OSError):
                pass

    def play(self, samples: np.ndarray) -> int:
        """Queue 48 kHz mono audio. Returns an id reported back once it has been heard."""
        with self._done_cv:
            pid = self._next_id = (self._next_id + 1) % 2**32
            self._pending.add(pid)
        self._send(b"P", struct.pack("<I", pid) + np.ascontiguousarray(samples, dtype=np.float32).tobytes())
        return pid

    def flush(self):
        """Stop speaking immediately and drop everything queued."""
        self._send(b"F")
        with self._done_cv:
            self._pending.clear()
            self._done_cv.notify_all()

    @property
    def speaking(self) -> bool:
        return bool(self._pending)

    def wait_until_quiet(self, timeout=None) -> bool:
        with self._done_cv:
            return self._done_cv.wait_for(lambda: not self._pending, timeout)

    def drain_mic(self):
        while not self.mic.empty():
            self.mic.get_nowait()

    def close(self):
        self._closing = True
        self._send(b"Q")
        try:
            self.proc.wait(2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
