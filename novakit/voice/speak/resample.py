"""Sample-rate changes: to the 48 kHz Nova plays, piece by piece, and to the 16 kHz it hears. With numpy alone: the
compiled parts of scipy do not load on every macOS version (27.0: the voice went rough and its short lines were gone)."""
import numpy as np

OUT_RATE = 48000


def low_pass(taps: int, cutoff: float) -> np.ndarray:
    """A windowed-sinc low-pass filter; cutoff as a part of half the sample rate."""
    h = np.sinc(cutoff * (np.arange(taps) - (taps - 1) / 2)) * np.hamming(taps)
    return h / h.sum()


def to_16k(audio: np.ndarray) -> np.ndarray:
    """A whole recording from 48 kHz to the 16 kHz speech recognition takes."""
    return np.convolve(audio, low_pass(61, 1 / 3), "same")[::3].astype(np.float32)


class Resampler:
    """Streaming sample-rate change to 48 kHz. Whole-number ratios (24 kHz, 16 kHz) use a windowed-sinc
    low-pass on the zero-stuffed signal with its state kept between pieces; other rates use linear
    interpolation with the position carried over. No clicks at piece boundaries."""

    def __init__(self, src: int, dst: int = OUT_RATE):
        self.src, self.dst = int(src), int(dst)
        self.up = self.dst // self.src if self.dst % self.src == 0 else 0
        self.pos, self.prev = 0.0, None
        if self.up > 1:
            self.h = low_pass(16 * self.up + 1, 1 / self.up) * self.up
            self.before = np.zeros(len(self.h) - 1)          # the end of the last piece, for the start of the next

    def feed(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        if not len(x) or self.src == self.dst:
            return x
        if self.up > 1:
            y = np.zeros(len(self.before) + len(x) * self.up)
            y[:len(self.before)] = self.before
            y[len(self.before):: self.up] = x
            self.before = y[-len(self.before):]
            return np.convolve(y, self.h, "valid").astype(np.float32)
        buf = x if self.prev is None else np.concatenate([self.prev, x])
        step = self.src / self.dst
        last = len(buf) - 1
        if last < 1:
            self.prev = buf
            return np.zeros(0, dtype=np.float32)
        t = np.arange(self.pos, last, step)
        out = np.interp(t, np.arange(len(buf)), buf).astype(np.float32)
        nxt = (t[-1] + step) if len(t) else self.pos
        self.pos = nxt - last
        self.prev = buf[-1:]
        return out
