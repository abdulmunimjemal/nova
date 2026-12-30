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
from collections import deque

import numpy as np
from novakit.core import paths, telemetry

HELPER = paths.ROOT / "audio" / "nova_audio"


SILENT_S = 2.5          # no microphone frames this long: the device changed or stalled; restart the helper
RETRY_ECHO_S = 20.0    # on the plain microphone this long: try echo cancellation again (longer after each failure)
MIC_FAILED = 5          # helper exit code: the chosen microphone exists but would not open
QUIT_S = 1.0            # a helper asked to quit has this long to stop its engines before it is killed
WRITE_S = 3.0           # a ready helper that takes nothing from its stdin for this long is hung: restart it
UNSENT_MAX = 32 << 20   # bytes of sound waiting to be written (about 3 minutes); more is dropped
BACKOFF_BASE_S = 0.5    # the wait before a restart that follows a quick failure; doubles with each one, up to BACKOFF_CAP_S
BACKOFF_CAP_S = 30.0
START_TRIES = 4         # tries after a failed first start before Nova gives up on sound (waits of 2, 4 and 8 s)
QUICK_S = 20.0          # a helper that stopped within this long of its start counts as a quick failure
START_S = 30.0          # a new helper has this long to report ready before its silence counts
STORM_AFTER = 8         # this many quick failures in a row: wait for a device change (or STORM_WAIT_S) before trying again
STORM_WAIT_S = 120.0
DEVICE_POLL_S = 2.0     # how often the list of microphones is looked at while waiting
SUMMARY_S = 60.0        # a streak of restarts is told in one line at most this often


def list_inputs() -> list[dict]:
    """The microphones macOS knows: [{"uid", "name", "default"}]. Enumerates devices only; it never
    opens a microphone (no permission prompt, nothing recorded)."""
    try:
        r = subprocess.run([str(HELPER), "--list-inputs"], capture_output=True, timeout=10)
        out = json.loads(r.stdout.decode() or "[]")
        return [d for d in out if isinstance(d, dict) and d.get("name")]
    except Exception:
        return []


# Where Nova's voice plays (voice.output). call: through the echo-cancelling engine (Apple call processing changes
# the voice: thinner, no highs). clean: untouched, on its own engine. auto: clean on headphones, call on speakers.
OUTPUT_MODES = ("auto", "clean", "call")


MIC_FRAMES_KEPT = 320        # about 10 s of 32 ms frames: far more than the listener ever lags, never unbounded


def keep_newest(q: queue.Queue, item) -> None:
    """Put without ever blocking the reader: when the queue is full the oldest frame makes room (old audio is the
    least useful; a full queue means nobody is listening)."""
    while True:
        try:
            q.put_nowait(item)
            return
        except queue.Full:
            try:
                q.get_nowait()
            except queue.Empty:
                pass

class RestartBackoff:
    """How long to wait before restarting a helper that keeps stopping, and what to say about it. The first restarts
    of a streak are told one by one; after that one summary line says how many there were. A helper that ran for
    QUICK_S or more ends the streak. Pure: the clock is passed in."""

    def __init__(self):
        self.quick = 0                  # quick failures in a row
        self.last = 0.0                 # when the last restart was made
        self.held = 0                   # restarts not told yet
        self.told_at = 0.0
        self.changed = False            # this streak has had its prompt retry for a device change

    def storm(self) -> bool:
        return self.quick >= STORM_AFTER

    def note(self, now: float) -> float:
        """A restart is wanted now. Returns the seconds to wait first (0 for the first of a streak)."""
        if self.last and now - self.last < QUICK_S:
            self.quick += 1
        else:
            self.recovered()
        return 0.0 if self.quick == 0 else min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2 ** (self.quick - 1))

    def line(self, text: str, now: float) -> str | None:
        """What to print for a restart now: the line itself while the streak is short, then a count once in SUMMARY_S."""
        self.last = now
        if self.quick < 3:
            self.told_at, self.held = now, 0
            return text
        self.held += 1
        if now - self.told_at >= SUMMARY_S:
            n, self.told_at, self.held = self.held, now, 0
            return f"  (audio: the helper stopped {n} more times in the last {SUMMARY_S:.0f}s; still trying, slowly)"
        return None

    def recovered(self) -> None:
        self.quick, self.changed = 0, False

    def device_changed(self) -> bool:
        """A device was plugged in or removed. True: retry promptly. Once per streak, so a device list that keeps
        changing cannot keep the backoff at zero."""
        if self.changed:
            return False
        self.quick, self.changed = 0, True
        return True


class _Writer:
    """Writes to one helper's stdin on a thread of its own, so no caller ever waits on a helper that stopped reading:
    a hung one is seen by stalled() and killed, which ends the write."""

    def __init__(self, proc):
        self.proc = proc
        self._since = None            # when the write now under way last moved
        self._queue: deque = deque()  # (message, event set once it is written or given up)
        self._size = 0
        self._closed = False
        self._cv = threading.Condition()
        threading.Thread(target=self._run, name="audio-writer", daemon=True).start()

    def put(self, message: bytes) -> threading.Event:
        done = threading.Event()
        with self._cv:
            if message[:1] == b"F":       # stop now: sound not yet written is not wanted either
                for item in [i for i in self._queue if i[0][:1] == b"P"]:
                    self._queue.remove(item)
                    self._size -= len(item[0])
                    item[1].set()
            if self._closed or (message[:1] == b"P" and self._size + len(message) > UNSENT_MAX):
                done.set()
                return done
            self._queue.append((message, done))
            self._size += len(message)
            self._cv.notify()
        return done

    def stalled(self, limit: float) -> bool:
        since = self._since
        return since is not None and time.monotonic() - since > limit

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self._cv.notify()

    def _run(self):
        while True:
            with self._cv:
                while not self._queue and not self._closed:
                    self._cv.wait()
                if not self._queue:
                    return
                message, done = self._queue.popleft()
                self._size -= len(message)
            try:
                left = memoryview(message)
                while left:
                    self._since = time.monotonic()
                    part = left[:65536]
                    n = self.proc.stdin.write(part)
                    left = left[len(part) if n is None else n:]
            except Exception:             # the helper is gone: nothing more can reach it
                with self._cv:
                    self._closed = True
                    for _, event in self._queue:
                        event.set()
                    self._queue.clear()
            finally:
                self._since = None
                done.set()


def input_signature() -> tuple:
    """The microphones that exist and which one is the default: a change means something was plugged in or out."""
    return tuple(sorted((str(d.get("uid")), bool(d.get("default"))) for d in list_inputs()))


class AudioIO:
    """Self-healing: whatever device is plugged in or removed, the helper is restarted on the new default
    devices within seconds. If the echo-cancelling microphone stays silent on a device (some Bluetooth
    headsets), it falls back to the plain microphone so Nova always hears."""

    # defaults on the class: the other app's turn is the exception (novakit/voice/listen/mic_turn.py)
    guest = False                             # another app has the microphone: this helper only plays
    gain = staticmethod(lambda: 1.0)         # what the voice is multiplied by (voice.volume, novakit/voice/speak/loudness.py)
    _open = True                              # the microphone is open (as a guest only when asked)
    _swap = threading.RLock()                 # one restart at a time: two at once would leave a helper behind, holding the microphone

    on_sound = None                           # callback(samples, starts_in seconds): every sound queued, for the mouth
    _ends_at = 0.0                            # when what is queued ends (perf_counter)
    _writer: _Writer | None = None            # the current helper's stdin

    def __init__(self, microphone: str = "", output: str = "auto", guest: bool = False):
        if not HELPER.exists():
            raise RuntimeError(f"Audio helper missing. Build it: swiftc -O -o {HELPER} {HELPER}.swift")
        self.mic: queue.Queue = queue.Queue(MIC_FRAMES_KEPT)   # bounded: a listener that stops can never fill memory
        self.ready = threading.Event()
        self._lock = threading.Lock()
        self._next_id = 0
        self._pending: set[int] = set()       # queued, not yet heard
        self._done_cv = threading.Lock()   # guards _pending
        self.on_played = None                 # callback(id) when a buffer finished playing
        self.on_status = None                 # callback(text or None): audio trouble, for the mascot
        self.last_frame = time.time()
        self.echo_cancel = not guest
        self.guest, self._open = guest, not guest
        self.on_users = None                  # callback(): some app started or stopped recording
        self._fails = 0
        self._retry_echo = RETRY_ECHO_S
        self._closing = False
        self._backoff = RestartBackoff()
        self._devices = input_signature         # tests swap it; only lists devices, never opens a microphone
        self._sleep = time.sleep
        self._sig = None                        # the microphones as last seen (a change ends a wait)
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
            tries = 1
            while not self.ready.wait(8):          # right after a wake the sound system may need a moment
                if tries >= START_TRIES:
                    raise RuntimeError(f"Audio helper did not start. {err}".strip())
                self._sleep(BACKOFF_BASE_S * 4 * 2 ** (tries - 1))
                tries += 1
                self._restart(plain=not self.echo_cancel, why=f"the audio helper did not start, try {tries} of {START_TRIES}")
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
        told = self._backoff.line(f"  (audio: {why}; restarting{' without echo cancellation' if plain else ''})", time.time())
        if told:
            print(told, flush=True)
        self._stop(old)                       # its microphone is closed before the next one opens
        with self._done_cv:
            self._pending.clear()
        try:
            self._spawn()
        except OSError as e:                  # no process to be had right now: the watchdog tries again, backing off
            print(f"  (audio: the helper could not be started: {e})", flush=True)

    def _stop(self, proc) -> None:
        """Ask a helper to quit and wait for it: it stops its engines, so Apple's call processing is undone in order. A
        killed helper leaves Core Audio to undo it later, while another app may just be opening the same microphone (a
        call that starts, or the user who unmutes). Killed only when it does not quit in QUIT_S."""
        try:
            if proc.poll() is None:
                until = time.monotonic() + QUIT_S
                self._writer_for(proc).put(b"Q" + struct.pack("<I", 0)).wait(QUIT_S)
                proc.wait(max(0.0, until - time.monotonic()))
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(2)
        except Exception:
            pass
        if self._writer is not None and self._writer.proc is proc:
            self._writer.close()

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
        """_watch, for as long as Nova runs: one failure in it must not end the healing of the sound."""
        while not self._closing:
            try:
                self._watch()
            except Exception as e:
                print(f"  (audio: the watchdog tripped, {type(e).__name__}: {e}; carrying on)", flush=True)
                time.sleep(1)

    def _watch(self):
        """Restart the helper whenever the microphone goes silent or the helper exits (device changes)."""
        good_since = time.time()
        newest, born = None, 0.0
        while not self._closing:
            time.sleep(0.5)
            if self._closing:                     # quitting: a new helper now would stay behind
                return
            now = time.time()
            proc = self.proc
            dead = proc.poll() is not None
            if proc is not newest:
                newest, born = proc, now
            if not dead and not self.ready.is_set() and now - born < START_S:
                continue                          # still starting: a permission prompt, a wake from sleep
            if self.closed:
                self.last_frame = now
            writer = self._writer
            hung = self.ready.is_set() and writer is not None and writer.proc is proc and writer.stalled(WRITE_S)
            if not dead and not hung and now - self.last_frame < SILENT_S:
                if now - good_since > 30:
                    self._fails = 0
                    self._backoff.recovered()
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
                sig = self._devices()
                if sig != self._sig:                  # a real change: a short wait, once; a flapping list still backs off
                    self._sig = sig
                    self._backoff.device_changed()
            self._fails += 1
            # The chosen microphone will not open or stays silent: the system default before anything else.
            if self.mic_choice and not self._mic_failed and (
                    (dead and proc.returncode == MIC_FAILED) or self._fails >= 2):
                self._mic_failed, self._fails = True, 0
            good_since = now
            if self.on_status:
                self.on_status("Reconnecting to the microphone")
            wait = self._backoff.note(now)
            if wait:
                self._pause(wait, self._backoff.storm())
                if self._closing:
                    return
                if self.proc is not proc:
                    continue                      # replaced meanwhile (a guest switch, a new microphone): nothing to fix
            # Echo cancellation keeps failing on this device: use the plain microphone (still hears the user).
            plain = self.echo_cancel and self._fails >= 2
            telemetry.emit("nova_audio_restart", reason="stopped" if dead else "silent", echo_cancel=bool(self.echo_cancel))
            self._restart(plain=plain, why="the helper stopped" if dead else
                          "the helper stopped listening" if hung else "the microphone went silent", seen=proc)
            if self._fails >= 6 and not self.echo_cancel:
                time.sleep(5)               # a device that will not open at all: keep trying, slower
            self.ready.wait(5)

    def _pause(self, seconds: float, storm: bool) -> bool:
        """Wait before a restart, in short steps. Ends early when Nova is closing, when another app takes the microphone
        (the restart is then a guest's: the wait is over) or when the list of microphones changes (a device was plugged in
        or the default changed; once per streak). In a storm the wait is STORM_WAIT_S unless that happens. True when a
        device change ended it."""
        left = STORM_WAIT_S if storm else seconds
        was, guest = self._devices() if left > DEVICE_POLL_S else None, self.guest
        while left > 0 and not self._closing and self.guest == guest:
            step = min(DEVICE_POLL_S if was is not None else left, left)
            self._sleep(step)
            left -= step
            if was is not None and left > 0:
                now_sig = self._devices()
                if now_sig != was:
                    was = self._sig = now_sig
                    if self._backoff.device_changed():
                        return True
        return False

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
                keep_newest(self.mic, np.frombuffer(payload, dtype=np.float32).copy())
            elif kind == b"D":
                pid = struct.unpack("<I", payload)[0]
                with self._done_cv:
                    self._pending.discard(pid)
                if self.on_played:
                    self.on_played(pid)
            elif kind == b"U":
                if self.on_users:
                    self.on_users()
            elif kind == b"R":
                if proc is self.proc:
                    self.last_frame = time.time()    # the silence clock starts now, not when the process did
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
    def _writer_for(self, proc) -> _Writer:
        with self._lock:
            if self._writer is None or self._writer.proc is not proc:
                if self._writer is not None:
                    self._writer.close()
                self._writer = _Writer(proc)
            return self._writer

    def _send(self, kind: bytes, payload: bytes = b""):
        """Never blocks: a writer thread does the writing."""
        self._writer_for(self.proc).put(kind + struct.pack("<I", len(payload)) + payload)

    def play(self, samples: np.ndarray) -> int:
        """Queue 48 kHz mono audio. Returns an id reported back once it has been heard."""
        with self._done_cv:
            pid = self._next_id = (self._next_id + 1) % 2**32
            self._pending.add(pid)
        g = self.gain()
        samples = np.asarray(samples, dtype=np.float32) * np.float32(g) if g != 1.0 else samples
        self._send(b"P", struct.pack("<I", pid) + np.ascontiguousarray(samples, dtype=np.float32).tobytes())
        now = time.perf_counter()
        starts = max(now, self._ends_at)      # after what is still queued: sounds play one after another
        self._ends_at = starts + len(samples) / 48000
        if self.on_sound is not None:
            try:
                self.on_sound(samples, starts - now)
            except Exception:
                pass
        return pid

    def flush(self):
        """Stop speaking immediately and drop everything queued."""
        self._send(b"F")
        self._ends_at = 0.0
        with self._done_cv:
            self._pending.clear()

    @property
    def speaking(self) -> bool:
        return bool(self._pending)

    def drain_mic(self):
        while not self.mic.empty():
            self.mic.get_nowait()

    def close(self):
        self._closing = True
        self._stop(self.proc)
