"""How loud Nova's voice may get: the voice.volume setting.

voice.volume (0 to 100) is the loudest Nova speaks, as a place on the Mac's own volume slider: at 40, Nova is never louder
than the Mac set to 40%. When the Mac is quieter than that, or muted, Nova follows it unchanged. So turning the Mac up
for music or a video never makes Nova shout, and turning it down still makes Nova quieter.

The Mac's slider is not even in loudness, so both places are turned into decibels with the output device's own curve
(CoreAudio's scalar to decibels conversion), and the voice is lowered by the difference. A device with no volume control of
its own (some HDMI and USB outputs play at full level) counts as full volume. Reading the volume costs microseconds: it is
read for every piece of audio, so a change on the Mac takes effect at once.
"""
from __future__ import annotations

import ctypes

FULL = 100
SPAN_DB = 64.0              # the built-in speakers' slider runs from about -64 dB to 0 dB: for a device without its own curve


def _fourcc(s: str) -> int:
    return int.from_bytes(s.encode("ascii"), "big")


class _Addr(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


_SYSTEM = 1                                   # kAudioObjectSystemObject
_DEFAULT_OUT = _fourcc("dOut")                # kAudioHardwarePropertyDefaultOutputDevice
_GLOBAL, _OUTPUT = _fourcc("glob"), _fourcc("outp")
_SCALAR, _TO_DB, _MUTE = _fourcc("volm"), _fourcc("v2db"), _fourcc("mute")

try:
    _ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    _ca.AudioObjectGetPropertyData.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Addr), ctypes.c_uint32, ctypes.c_void_p,
                                               ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    _ca.AudioObjectHasProperty.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Addr)]
    _ca.AudioObjectHasProperty.restype = ctypes.c_bool
except OSError:                               # not a Mac: no cap can be worked out, the voice plays as it is
    _ca = None


def _get(obj: int, selector: int, scope: int, ctype, value=None):
    if _ca is None:
        return None
    a = _Addr(selector, scope, 0)
    if not _ca.AudioObjectHasProperty(obj, ctypes.byref(a)):
        return None
    v = ctype() if value is None else ctype(value)
    n = ctypes.c_uint32(ctypes.sizeof(v))
    return v.value if _ca.AudioObjectGetPropertyData(obj, ctypes.byref(a), 0, None, ctypes.byref(n), ctypes.byref(v)) == 0 else None


class Output:
    """The Mac's current output device: its volume (0 to 1), mute, and its slider-to-decibels curve."""

    def device(self) -> int | None:
        return _get(_SYSTEM, _DEFAULT_OUT, _GLOBAL, ctypes.c_uint32)

    def volume(self, dev: int) -> float | None:
        return _get(dev, _SCALAR, _OUTPUT, ctypes.c_float)

    def muted(self, dev: int) -> bool:
        return bool(_get(dev, _MUTE, _OUTPUT, ctypes.c_uint32))

    def decibels(self, dev: int, scalar: float) -> float:
        db = _get(dev, _TO_DB, _OUTPUT, ctypes.c_float, scalar)
        return float(db) if db is not None else SPAN_DB * (scalar - 1.0)


def gain(cap: float, out: Output | None = None) -> float:
    """What Nova's samples are multiplied by: 1.0 when the Mac is at or below the cap (or muted, or the cap is 100),
    less when the Mac is louder than the cap, so the voice comes out as loud as the Mac set to the cap would play it."""
    try:
        cap = max(0.0, min(float(cap), FULL)) / FULL
    except (TypeError, ValueError):
        return 1.0
    if cap >= 1.0:
        return 1.0
    if cap <= 0.0:
        return 0.0
    out = out or Output()
    dev = out.device()
    if dev is None:
        return 1.0
    now = out.volume(dev)
    now = 1.0 if now is None else float(now)              # no volume control of its own: it plays at full level
    if now <= cap or out.muted(dev):
        return 1.0
    return float(10 ** ((out.decibels(dev, cap) - out.decibels(dev, now)) / 20))
