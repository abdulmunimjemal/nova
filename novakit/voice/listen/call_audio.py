"""What the other people in a call say: the sound of the call's app (audio/meeting_audio), cut into spoken pieces. Nothing
here opens a microphone, and no sound is kept.

    cap = CallAudio("Microsoft Teams", on_piece=lambda audio, t0, t1: ears.transcribe(audio))
    cap.start(); ...; cap.stop()
"""
from __future__ import annotations

import select
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from novakit.core import paths

HELPER = paths.ROOT / "audio" / "meeting_audio"
RATE = 16000
FRAME = 480                       # 30 ms


class Segmenter:
    """Energy speech pieces from clean app audio: a piece starts above the threshold and ends after END_MS of
    quiet. One that reaches MAX_S is cut at the quietest point of its last CUT_S, and the rest goes on. Pieces with less than MIN_VOICED_S of actual speech are dropped (a cough, a click). The
    threshold follows the noise floor so a quiet call still cuts. on_piece(audio, t0, t1): t0 and t1 are seconds of
    sound fed so far, when the speech began and ended."""
    END_MS, MIN_VOICED_S, MAX_S, CUT_S = 500, 0.4, 12.0, 3.0

    def __init__(self, on_piece):
        self.on_piece = on_piece
        self.floor = 1e-4
        self.buf: list[np.ndarray] = []
        self.loud: list[tuple[float, bool]] = []      # of each frame in buf: how loud, and is it speech
        self.quiet_ms = 0
        self.frames = 0               # frames heard so far: the clock of the sound itself
        self._rest = np.zeros(0, dtype=np.float32)

    def feed(self, samples: np.ndarray) -> None:
        x = np.concatenate([self._rest, samples.astype(np.float32, copy=False)])
        n = len(x) // FRAME
        self._rest = x[n * FRAME:]
        for f in x[: n * FRAME].reshape(n, FRAME) if n else []:
            rms = float(np.sqrt(np.mean(f * f)) + 1e-9)
            speech = rms > max(0.006, self.floor * 4)
            self.frames += 1
            if not speech:
                self.floor = 0.98 * self.floor + 0.02 * rms
            if self.buf or speech:
                self.buf.append(f)
                self.loud.append((rms, speech))
                self.quiet_ms = 0 if speech else self.quiet_ms + 30
                if self.quiet_ms >= self.END_MS:
                    self.flush()
                elif len(self.buf) * FRAME / RATE >= self.MAX_S:
                    last = int(self.CUT_S * RATE / FRAME)
                    self._emit(len(self.buf) - last + min(range(last), key=lambda i: self.loud[i - last][0]))

    def _emit(self, n: int) -> None:
        """The first n frames as a piece; what comes after them stays."""
        piece, loud = self.buf[:n], self.loud[:n]
        start = (self.frames - len(self.buf)) * FRAME / RATE
        self.buf, self.loud = self.buf[n:], self.loud[n:]
        spoken = [i for i, (_, speech) in enumerate(loud) if speech]
        if len(spoken) * FRAME / RATE >= self.MIN_VOICED_S:
            try:
                self.on_piece(np.concatenate(piece), start, start + (spoken[-1] + 1) * FRAME / RATE)
            except Exception:
                pass

    def flush(self) -> None:
        if self.buf:
            self._emit(len(self.buf))
        self.quiet_ms = 0

    def open(self) -> tuple[np.ndarray, float] | None:
        """The piece still being said and when it began, or None."""
        buf = list(self.buf)
        return (np.concatenate(buf), (self.frames - len(buf)) * FRAME / RATE) if buf else None


class CallAudio:
    """Runs the helper for one app and feeds a Segmenter. on_piece(audio, t0, t1) gets wall clock times. A helper that
    stops is started again after each of RETRY_S; on_gap(t0, t1) says what was missed. One that sends nothing for
    STALL_S is started again at once.
    Problems go to on_problem(text); never raises."""
    RETRY_S = (1.0, 3.0, 10.0)
    STALL_S = 15.0
    FINAL = {2: "{app} closed.", 3: "I could not record the call audio (Screen Recording permission for Nova?).",
             4: "The call audio helper did not understand the app's name."}

    def __init__(self, app: str, on_piece, on_problem=None, helper: Path | None = None, log=print, on_gap=None):
        self.app, self.on_piece, self.on_problem, self.log, self.on_gap = app, on_piece, on_problem, log, on_gap
        self.helper = Path(helper or HELPER)
        self.seg = Segmenter(self._piece)
        self.proc = None
        self.heard_at = 0.0                # when the last sound arrived
        self._zero = None                  # wall clock of the first sample of this run
        self._stop = threading.Event()

    def _piece(self, audio, t0: float, t1: float) -> None:
        self.on_piece(audio, self._zero + t0, self._zero + t1)

    def open_piece(self) -> tuple[np.ndarray, float, float] | None:
        """What is being said now: (sound, its seconds, when it began)."""
        got = self.seg.open() if self._zero is not None else None
        return got and (got[0], len(got[0]) / RATE, self._zero + got[1])

    def start(self) -> bool:
        if not self.helper.exists():
            self._problem("The call audio helper is not built (run install.sh), so I cannot follow the call.")
            return False
        threading.Thread(target=self._run, name="call-audio", daemon=True).start()
        return True

    def _run(self) -> None:
        tries, stall = 0, self.STALL_S
        while not self._stop.is_set():
            began = time.time()
            why, kind = self._once(stall)
            if self._stop.is_set():
                return
            lost = max(self.heard_at, began)
            if lost - began > 60:                              # it ran well for a while: a new problem
                tries, stall = 0, self.STALL_S
            if kind == "stalled":                              # maybe only a quiet app: look again, less and less often
                stall = min(stall * 2, 240.0)
                self.log("  (call audio: no sound arrives. Starting it again.)")
                continue
            if kind == "final" or tries >= len(self.RETRY_S):
                return self._problem(why)
            self.log(f"  (call audio: {why} Starting it again.)")
            if self._stop.wait(self.RETRY_S[tries]):
                return
            tries += 1
            if self.on_gap:
                self.on_gap(lost, time.time())

    def _once(self, stall: float) -> tuple[str, str]:
        """One run of the helper, until it ends: (what happened, "stopped" | "stalled" | "final": no use trying again)."""
        try:
            self.proc = proc = subprocess.Popen([str(self.helper), self.app], stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        except OSError as e:
            return f"The call audio helper would not start: {e}", "stopped"
        self.seg, self._zero, rest, stalled = Segmenter(self._piece), None, b"", False
        while not self._stop.is_set():
            if not select.select([proc.stdout], [], [], stall)[0]:
                stalled = True
                proc.kill()
                break
            chunk = proc.stdout.read(RATE * 4 // 10)          # about 0.1 s
            if not chunk:
                break
            self.heard_at = time.time()
            chunk = rest + chunk
            cut = len(chunk) - len(chunk) % 4
            rest = chunk[cut:]
            zero = self.heard_at - self.seg.frames * FRAME / RATE - cut / 4 / RATE
            if self._zero is None or abs(zero - self._zero) > 1.0:      # the first sound, or the Mac slept in between
                self._zero = zero
            self.seg.feed(np.frombuffer(chunk[:cut], dtype="<f4"))
        self.seg.flush()
        code = proc.wait()
        err = (proc.stderr.read(400) or b"").decode(errors="replace").strip()
        if stalled:
            return "The call audio stopped coming.", "stalled"
        if code in self.FINAL:
            return self.FINAL[code].format(app=self.app), "final"
        return f"The call audio stopped ({err or code}).", "stopped"

    def _problem(self, text: str) -> None:
        self.log(f"  (call audio: {text})")
        if self.on_problem:
            try:
                self.on_problem(text)
            except Exception:
                pass

    def stop(self) -> None:
        self._stop.set()
        p = self.proc
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(2)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
