"""What an utterance asks for, before anything is planned. Ported from Freefall (audio/utterance.py).

  heard_speech(audio, rate)  False for silence: nothing is transcribed for a recording (a push-to-talk
                             press with nothing said) without a single loud enough moment
  clean_transcript(text)     drops the non-speech tags speech-to-text writes for noise
                             ("[BLANK_AUDIO]", "(coughing)", "[gunshot]", "*laughs*", "♪")

Audio here is float32 in -1..1 (what the audio helper delivers), not Freefall's 16-bit PCM bytes.
"""
from __future__ import annotations

import math
import re
import unicodedata

import numpy as np

# Quieter than this in every 30 ms window: digital or near silence. Far below speech from any
# microphone (about -40 to -15 dBFS), so a quiet speaker still gets through.
SILENCE_DBFS = -55.0
_WINDOW_S = 0.03


def rms_dbfs(samples) -> float:
    """Level of float32 samples in dB relative to full scale; -120 for empty or digital silence."""
    a = np.asarray(samples, dtype=np.float32)
    if a.size == 0:
        return -120.0
    ms = float(np.mean(a.astype(np.float64) ** 2))
    if ms <= 1e-12:
        return -120.0
    return 10 * math.log10(ms)


def level_dbfs(rms: float) -> float:
    """An RMS amplitude (0..1) in dBFS."""
    return 20 * math.log10(rms) if rms > 1e-6 else -120.0


def heard_speech(audio, rate: int = 16000) -> bool:
    a = np.asarray(audio, dtype=np.float32)
    step = max(1, int(rate * _WINDOW_S))
    return any(rms_dbfs(a[i: i + step]) > SILENCE_DBFS for i in range(0, len(a), step))


# [BLANK_AUDIO], [ Silence ], (coughs), (music), *laughs*, ♪ ... ♪
_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫]+")


def clean_transcript(text: str) -> str:
    """The spoken words only; "" when the transcript holds nothing but noise tags."""
    words = _TAGS.sub(" ", text or "")
    if not any(unicodedata.category(ch)[0] in "LN" for ch in words):
        return ""
    return " ".join(words.split())
