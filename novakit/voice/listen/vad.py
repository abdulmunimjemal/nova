"""End-of-speech helpers for Nova's Listener, ported from Freefall (audio/vad.py, audio/early.py).

NoiseEscape: the utterance ends after `hangover` of silence, but a steady sound below the speech level
(a fan or a hum close to the mic) is not silence to an energy gate, so on its own it would keep the
utterance open until it stops or the length cap. Once the sound after the speech has stayed at least
`escape_db` under its loudest part and within `steady_db` of one level for `escape_ms` (750 ms), the
utterance ends anyway. Speech rises and falls by more than that from syllable to syllable, so it is never
taken for that noise. After an escape the hum becomes the room level: the next request has to rise above
it, and the hum alone opens nothing (HumFloor).

soft_sound: a quiet last word ("... and close it", said lower than the rest, over a fan) is below the
voice threshold but still part of the request. Once an early transcript has started in the pause, any
sound more than 6 dB above the room, or above -52 dBFS, drops it; only quiet as low as the room keeps it.

Levels are RMS amplitudes of float32 frames (0..1), as the Listener measures them.
"""
from __future__ import annotations

from dataclasses import dataclass

from novakit.voice.listen.utterance import SILENCE_DBFS
from novakit.voice.listen.utterance import level_dbfs as db


def amp(dbfs: float) -> float:
    return 10 ** (dbfs / 20)


@dataclass
class NoiseEscape:
    escape_ms: int = 750        # steady noise this long after the speech ends the utterance (0: off)
    escape_db: float = 10.0     # at least this far below the loudest speech
    steady_db: float = 6.0      # and within this range of levels the whole time
    frame_ms: float = 32.0
    peak_db: float = -120.0
    steady_ms: float = 0.0
    lo: float = 0.0
    hi: float = 0.0

    def reset(self, peak_db: float = -120.0) -> None:
        self.peak_db, self.steady_ms, self.lo, self.hi = peak_db, 0.0, 0.0, 0.0

    def feed(self, level_db: float, voiced: bool) -> bool:
        """One frame of an open utterance. True when the steady noise has lasted escape_ms.
        Silence neither extends nor breaks the run: the hangover handles silence."""
        if voiced:
            self.peak_db = max(self.peak_db, level_db)
        if self.escape_ms <= 0 or not voiced:
            return False
        if level_db > self.peak_db - self.escape_db:
            self.steady_ms = 0.0          # speech-loud: not noise
            return False
        lo, hi = min(self.lo, level_db), max(self.hi, level_db)
        if self.steady_ms and hi - lo <= self.steady_db:
            self.lo, self.hi = lo, hi
            self.steady_ms += self.frame_ms
        else:                             # the first quiet frame, or the level moved: a new run starts here
            self.lo = self.hi = level_db
            self.steady_ms = self.frame_ms
        return self.steady_ms >= self.escape_ms


@dataclass
class HumFloor:
    """The room level after a noise escape, in dBFS (-120 = none). Freefall raises its noise floor to the
    hum; it then follows the room again (0.95 / 0.05 per frame) on frames below the voice margin."""
    margin_db: float = 12.0
    level_db: float = -120.0

    def raise_to(self, hum_db: float) -> None:
        self.level_db = max(self.level_db, hum_db)

    def threshold(self, base: float) -> float:
        """The voice threshold (RMS) with the hum taken into account."""
        if self.level_db <= -119:
            return base
        return max(base, amp(self.level_db + self.margin_db))

    def follow(self, level_db: float) -> None:
        """A frame outside speech: the floor drifts back toward the room."""
        if self.level_db <= -119:
            return
        if level_db < self.level_db + self.margin_db:
            self.level_db = 0.95 * self.level_db + 0.05 * level_db
        if self.level_db < -90:
            self.level_db = -120.0


AFTER_MARGIN_DB = 6.0                     # quiet is at most this far above the room ...
AFTER_MIN_DB = SILENCE_DBFS + 3.0         # ... or at most this loud (-52 dBFS)


def soft_sound(level: float, room: float) -> bool:
    """True when a frame after the pause is sound (a soft word, a breath into the mic), not room quiet."""
    return db(level) > max(AFTER_MIN_DB, db(max(room, 1e-6)) + AFTER_MARGIN_DB)
