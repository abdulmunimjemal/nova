"""How Nova speaks: replies on or off, which voice, how fast, and a test reply. Ported from Freefall's
Settings > Voice (SettingsView.swift "Spoken replies", FreefallClient/Speech.swift: enabled, voice, rate,
"Play a test reply"), adapted to Nova's own voice (Pocket TTS, on this Mac).

Freefall's on-device voice has a rate knob built in (AVSpeechUtterance.rate). Pocket TTS has none, so the
rate is applied to the generated audio with WSOLA (waveform-similarity overlap-add): the speed changes,
the pitch does not. It streams: each piece is stretched as it arrives, so the first sound is not
delayed by more than one 40 ms frame. At rate 1.0 the audio passes through untouched.
"""
from __future__ import annotations

import numpy as np

from novakit.voice.speak.pocket import VOICES
from novakit.voice.speak.resample import Resampler

TEST_REPLY = "Hi, I'm Nova. Hold the talk keys, or say Hey Nova, and tell me what to do."


def settings_of(settings) -> dict:
    try:
        v = (settings.get() or {}).get("voice") or {}
    except Exception:
        v = {}
    return {"replies": bool(v.get("replies", True)), "name": v.get("name") if v.get("name") in VOICES else None,
            "rate": float(v.get("rate") or 1.0)}


class Stretch:
    """Streaming WSOLA time-scale change at a fixed rate (>1 faster, <1 slower)."""

    def __init__(self, rate: float, sr: int = 48000, frame_ms: float = 40.0, search_ms: float = 10.0):
        self.rate = float(rate)
        self.n = int(sr * frame_ms / 1000) // 2 * 2
        self.hs = self.n // 2                        # synthesis hop: 50% overlap
        self.ha = self.hs * self.rate                # analysis hop
        self.delta = int(sr * search_ms / 1000)
        # periodic Hann: overlapping copies at hop n/2 sum to exactly 1
        self.win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(self.n) / self.n)).astype(np.float32)
        self.x = np.zeros(0, dtype=np.float32)       # input not yet discarded
        self.x0 = 0                                  # global index of x[0]
        self.y = np.zeros(self.n, dtype=np.float32)  # output being overlap-added
        self.y0 = 0                                  # global output index of y[0]
        self.k = 0                                   # output frames written
        self.natural = None                          # what would follow the last frame, for the search
        self.end = 0

    @property
    def passthrough(self) -> bool:
        return abs(self.rate - 1.0) < 1e-3

    def _best(self, target: int) -> int:
        lo = max(self.x0, target - self.delta)
        hi = target + self.delta
        if self.natural is None or hi <= lo:
            return max(lo, min(target, hi))
        seg = self.x[lo - self.x0: hi - self.x0 + self.n]
        if len(seg) < self.n + 1:
            return lo
        # cross-correlation of every candidate frame with the natural continuation
        corr = np.correlate(seg, self.natural, mode="valid")
        return lo + int(np.argmax(corr))

    def _frames(self, final: bool):
        out = []
        while True:
            target = int(round(self.k * self.ha))
            need = target + self.delta + self.n
            if final and target >= self.end:
                break
            if need > self.x0 + len(self.x):
                if not final:
                    break
                self.x = np.concatenate([self.x, np.zeros(need - self.x0 - len(self.x), dtype=np.float32)])
            pos = self._best(target)
            frame = self.x[pos - self.x0: pos - self.x0 + self.n]
            start = self.k * self.hs - self.y0
            if start + self.n > len(self.y):
                self.y = np.concatenate([self.y, np.zeros(start + self.n - len(self.y), dtype=np.float32)])
            self.y[start: start + self.n] += frame * self.win
            nat = self.x[pos - self.x0 + self.hs: pos - self.x0 + self.hs + self.n]
            self.natural = nat if len(nat) == self.n else None
            self.k += 1
            done = self.k * self.hs - self.y0                 # everything before the next frame start is final
            out.append(self.y[:done].copy())
            self.y = self.y[done:]
            self.y0 += done
            keep_from = int(round(self.k * self.ha)) - self.delta
            if keep_from > self.x0:
                cut = min(keep_from - self.x0, len(self.x))
                self.x, self.x0 = self.x[cut:], self.x0 + cut
        return out

    def feed(self, chunk: np.ndarray) -> np.ndarray:
        chunk = np.asarray(chunk, dtype=np.float32).ravel()
        if self.passthrough:
            return chunk
        self.x = np.concatenate([self.x, chunk])
        parts = self._frames(final=False)
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)

    def flush(self) -> np.ndarray:
        if self.passthrough:
            return np.zeros(0, dtype=np.float32)
        self.end = self.x0 + len(self.x)          # real input ends here; padding past it is silence
        parts = self._frames(final=True)
        tail = self.y[: max(0, self.n - self.hs)].copy()
        self.y = np.zeros(self.n, dtype=np.float32)
        return np.concatenate(parts + [tail]) if parts else tail


def stretch_stream(chunks, rate: float, sr: int = 48000):
    """Yield the chunks at `rate` (pitch unchanged). Rate 1.0 yields them untouched."""
    st = Stretch(rate, sr)
    if st.passthrough:
        yield from chunks
        return
    for c in chunks:
        out = st.feed(c)
        if len(out):
            yield out
    tail = st.flush()
    if len(tail):
        yield tail


def tone_stream(chunks, rate: float, semitones: float = 0.0, gain: float = 1.0, sr: int = 48000):
    """The chunks at `rate`, `semitones` higher (lower when negative) and `gain` louder, the length set by rate only:
    stretched by rate/p, then played p times faster (p = 2 ** (semitones / 12)), which moves the pitch by p."""
    p = 2 ** (semitones / 12)
    if abs(p - 1) < 1e-3:
        out = stretch_stream(chunks, rate, sr)
    else:
        rs = Resampler(round(sr * p), sr)
        out = (y for y in (rs.feed(c) for c in stretch_stream(chunks, rate / p, sr)) if len(y))
    for c in out:
        yield c * np.float32(gain) if gain != 1.0 else c
