"""Speak setup's voice samples and measure each voice's pitch, with Nova's voice on this Mac (downloaded by setup).

    .venv/bin/python scripts/voice_samples.py

Writes novakit/ui/web/voices/<voice>.m4a and prints the median pitch of each voice, for VOICE_HZ in
novakit/settings/speech.py. Run it after adding a voice.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from novakit.voice.speak import pocket  # noqa: E402

OUT = ROOT / "novakit" / "ui" / "web" / "voices"
SAMPLE = "Hi, I'm Nova. This is how I sound."
SENTENCES = ("Hi, I'm Nova. I can open your mail, set a reminder, or read what is on your screen.",
             "Tomorrow looks busy, so I moved your lunch to one o'clock and told Sam.",
             "Would you like me to keep going, or is that enough for today?")


def pitches(x: np.ndarray, sr: int) -> list[float]:
    """The pitch of each loud 40 ms window that has one, by the YIN difference function (60 to 400 Hz)."""
    n, hop, lo, hi = int(0.04 * sr), int(0.01 * sr), int(sr / 400), int(sr / 60)
    loud, out = 0.5 * np.sqrt(np.mean(x ** 2)), []
    for i in range(0, len(x) - n, hop):
        w = x[i:i + n]
        if np.sqrt(np.mean(w ** 2)) < loud:
            continue
        w = w - w.mean()
        d = np.array([np.sum((w[:-t] - w[t:]) ** 2) / (n - t) for t in range(1, hi + 1)])
        c = d * np.arange(1, hi + 1) / np.maximum(np.cumsum(d), 1e-12)
        dips = np.flatnonzero(c[lo:] < 0.15)
        if len(dips):
            t = dips[0] + lo
            while t + 1 < len(c) and c[t + 1] < c[t]:
                t += 1
            out.append(sr / (t + 1))
    return out


def main() -> None:
    voice = pocket.PocketVoice()
    OUT.mkdir(parents=True, exist_ok=True)
    for name in pocket.VOICES:
        got = [p for _take in range(2) for s in SENTENCES
               for p in pitches(voice.generate(s, name).astype(np.float64)[::2], 24000)]
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "sample.wav"
            voice.generate(SAMPLE, name, output=wav)
            subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "48000", str(wav), str(OUT / f"{name}.m4a")], check=True)
        print(f"{name}: {np.median(got):.0f} Hz")


if __name__ == "__main__":
    main()
