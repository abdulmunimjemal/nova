"""Pointer lane wire: the Dexter protocol 106 messages and the strict msgpack codec they travel in (Freefall wire.py). Pure data, no network."""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass
from typing import Any


# wire (Freefall wire.py, protocol 106)
PROTOCOL_VERSION = 106
ROW_WIDTH = 5              # x, y (0..1 of the capture), left, right, scroll
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
STEP_STATUSES = {"none", "complete", "impossible"}
MAX_ROWS = 64


class PointerError(ValueError):
    """Bad pointer config or a grounder this client cannot use. Never carries a URL with a secret."""


class WireError(ValueError):
    """The server sent something this client does not accept."""


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class ServerConfig:
    control_hz: int
    request_stride: int
    image_on_every_capture: bool
    button_threshold: float
    scroll_threshold: float
    scroll_gain: float
    combine: str
    model: str | None


@dataclass(frozen=True)
class Actions:
    session_id: str
    rows: tuple
    first_frame_id: int
    read_frame_id: int
    inference_ms: float
    step_status: str | None


# ------------------------------------------------------------------ msgpack
# The library when present, else a small strict codec for the types protocol 106 uses (the venv has none).
try:  # pragma: no cover - depends on the environment
    import msgpack as _msgpack
except ImportError:
    _msgpack = None


_UINTS = ((0xFF, 0xCC, ">B"), (0xFFFF, 0xCD, ">H"), (0xFFFFFFFF, 0xCE, ">I"), (2 ** 64 - 1, 0xCF, ">Q"))
_SINTS = ((-(2 ** 7), 0xD0, ">b"), (-(2 ** 15), 0xD1, ">h"), (-(2 ** 31), 0xD2, ">i"), (-(2 ** 63), 0xD3, ">q"))
# length headers: (fixed-form base, fixed-form limit, the 8/16/32-bit codes; None where the form does not exist)
_HEADS = {str: (0xA0, 32, (0xD9, 0xDA, 0xDB)), bytes: (None, 0, (0xC4, 0xC5, 0xC6)),
          list: (0x90, 16, (None, 0xDC, 0xDD)), dict: (0x80, 16, (None, 0xDE, 0xDF))}


_LEN_FORMS = ((0xFF, ">B"), (0xFFFF, ">H"), (0xFFFFFFFF, ">I"))
_FIXED = {0xC0: None, 0xC2: False, 0xC3: True}
_NUMBERS = {0xCC: ">B", 0xCD: ">H", 0xCE: ">I", 0xCF: ">Q", 0xD0: ">b", 0xD1: ">h", 0xD2: ">i", 0xD3: ">q",
            0xCA: ">f", 0xCB: ">d"}


_STRS, _BINS = {0xD9: ">B", 0xDA: ">H", 0xDB: ">I"}, {0xC4: ">B", 0xC5: ">H", 0xC6: ">I"}
_ARRAYS, _MAPS = {0xDC: ">H", 0xDD: ">I"}, {0xDE: ">H", 0xDF: ">I"}


def _mp_head(out: bytearray, kind: type, n: int) -> None:
    fix, fix_limit, codes = _HEADS[kind]
    if fix is not None and n < fix_limit:
        out.append(fix | n)
        return
    for code, (limit, fmt) in zip(codes, _LEN_FORMS):
        if code is not None and n <= limit:
            out.append(code)
            out += struct.pack(fmt, n)
            return
    raise ValueError("msgpack length out of range")


def _mp_pack(obj: Any, out: bytearray) -> None:
    if obj is None or isinstance(obj, bool):
        out.append({None: 0xC0, False: 0xC2, True: 0xC3}[obj])
    elif isinstance(obj, int):
        if -32 <= obj < 0x80:
            out.append(obj & 0xFF)       # positive and negative fixint
            return
        fits = (c for lim, c, _ in (_UINTS if obj >= 0 else _SINTS) if (obj <= lim if obj >= 0 else obj >= lim))
        code = next(fits, None)
        if code is None:
            raise ValueError("int out of msgpack range")
        out.append(code)
        out += struct.pack(_NUMBERS[code], obj)
    elif isinstance(obj, float):
        out.append(0xCB)
        out += struct.pack(">d", obj)
    elif isinstance(obj, str):
        b = obj.encode("utf-8")
        _mp_head(out, str, len(b))
        out += b
    elif isinstance(obj, (bytes, bytearray)):
        _mp_head(out, bytes, len(obj))
        out += bytes(obj)
    elif isinstance(obj, (list, tuple)):
        _mp_head(out, list, len(obj))
        for v in obj:
            _mp_pack(v, out)
    elif isinstance(obj, dict):
        _mp_head(out, dict, len(obj))
        for k, v in obj.items():
            _mp_pack(k, out)
            _mp_pack(v, out)
    else:
        raise TypeError(f"cannot pack {type(obj).__name__}")


class _Reader:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.i + n > len(self.d):
            raise WireError("truncated msgpack")
        b = self.d[self.i:self.i + n]
        self.i += n
        return b

    def u(self, fmt: str):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]


def _mp_str(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        raise WireError("bad utf-8 in msgpack") from None


def _mp_unpack(r: _Reader, depth: int = 0) -> Any:
    if depth > 32:
        raise WireError("msgpack nested too deep")
    c = r.take(1)[0]
    if c < 0x80:
        return c
    if c >= 0xE0:
        return c - 0x100
    if c in _FIXED:
        return _FIXED[c]
    if c in _NUMBERS:
        return r.u(_NUMBERS[c])
    if 0xA0 <= c <= 0xBF or c in _STRS:
        return _mp_str(r.take(c & 0x1F if c <= 0xBF else r.u(_STRS[c])))
    if c in _BINS:
        return r.take(r.u(_BINS[c]))
    if 0x90 <= c <= 0x9F or c in _ARRAYS:
        n = c & 0x0F if c <= 0x9F else r.u(_ARRAYS[c])
        if n > len(r.d):
            raise WireError("bad msgpack array length")
        return [_mp_unpack(r, depth + 1) for _ in range(n)]
    if 0x80 <= c <= 0x8F or c in _MAPS:
        n = c & 0x0F if c <= 0x8F else r.u(_MAPS[c])
        if n > len(r.d):
            raise WireError("bad msgpack map length")
        out = {}
        for _ in range(n):
            k = _mp_unpack(r, depth + 1)
            if not isinstance(k, str):     # strict_map_key
                raise WireError("msgpack map key is not a string")
            out[k] = _mp_unpack(r, depth + 1)
        return out
    raise WireError("unsupported msgpack type")


def packb(obj: Any) -> bytes:
    if _msgpack is not None:
        return _msgpack.packb(obj, use_bin_type=True)
    out = bytearray()
    _mp_pack(obj, out)
    return bytes(out)


def unpackb(data: bytes) -> Any:
    if _msgpack is not None:
        return _msgpack.unpackb(data, raw=False, strict_map_key=True)
    r = _Reader(data)
    v = _mp_unpack(r)
    if r.i != len(data):
        raise WireError("trailing bytes after msgpack")
    return v


def pack(kind: str, **fields: Any) -> bytes:
    """One client message."""
    return packb({"type": kind, **fields})


# ------------------------------------------------------------------ decode (strict: anything malformed raises WireError)
def _field(raw: Any, name: str, kind) -> Any:
    if not isinstance(raw, dict) or name not in raw:
        raise WireError(f"missing field {name!r}")
    value = raw[name]
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise WireError(f"field {name!r} has the wrong type")
    return value


def _int(raw: Any, name: str, low: int = -(2 ** 53), high: int = 2 ** 53) -> int:
    value = _field(raw, name, int)
    if not low <= value <= high:
        raise WireError(f"field {name!r} out of range")
    return value


def _finite(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise WireError(f"{what} must be a finite number")
    return float(value)


def _num(raw: Any, name: str) -> float:
    return _finite(_field(raw, name, (int, float)), f"field {name!r}")


def _session_id(raw: Any) -> str:
    sid = _field(raw, "session_id", str)
    if not SESSION_ID.match(sid):
        raise WireError("bad session id")
    return sid


def decode(data: Any) -> tuple[str, Any]:
    """(type, value) for one server message. Raises WireError."""
    if not isinstance(data, (bytes, bytearray)):
        raise WireError("expected a binary message")
    try:
        raw = unpackb(bytes(data))
    except WireError:
        raise
    except Exception as exc:
        raise WireError("not msgpack") from exc
    kind = _field(raw, "type", str)
    if kind == "server_config":
        version = raw.get("protocol_version")
        if version != PROTOCOL_VERSION or isinstance(version, bool):
            raise WireError(f"server speaks protocol {version!r}, this client {PROTOCOL_VERSION}")
        sched, play = _field(raw, "image_schedule", dict), _field(raw, "play", dict)
        model = raw.get("model")
        return kind, ServerConfig(
            control_hz=_int(raw, "control_hz", 1, 240),
            request_stride=_int(sched, "request_stride", 1, 1000),
            image_on_every_capture=_field(sched, "image_on_every_capture", bool),
            button_threshold=_num(play, "button_threshold"),
            scroll_threshold=_num(play, "scroll_threshold"),
            scroll_gain=_num(play, "scroll_gain"),
            combine=_field(_field(raw, "combine", dict), "name", str),
            model=model if isinstance(model, str) else None)
    if kind == "view_set":
        r = Rect(*(_int(_field(raw, "capture", dict), k, -(2 ** 20), 2 ** 20) for k in ("x", "y", "w", "h")))
        if r.w < 1 or r.h < 1:
            raise WireError("rect needs a positive size")
        return kind, r
    if kind == "view_refused":
        return kind, _field(raw, "reason", str)[:300]
    if kind in ("warmup_done", "keepalive"):
        return kind, None
    if kind in ("session_ready", "session_ended"):
        return kind, _session_id(raw)
    if kind == "obs_ack":
        return kind, (_session_id(raw), _int(raw, "frame_id"))
    if kind == "actions":
        rows = _field(raw, "rows", list)
        if not 1 <= len(rows) <= MAX_ROWS:
            raise WireError("actions need 1 to 64 rows")
        if any(not isinstance(row, list) or len(row) != ROW_WIDTH for row in rows):
            raise WireError("an action row needs 5 values")
        status = raw.get("step_status")
        if status is not None and (not isinstance(status, str) or status not in STEP_STATUSES):
            raise WireError(f"unknown step_status {status!r}")
        out = Actions(session_id=_session_id(raw), rows=tuple(tuple(_finite(v, "a row value") for v in row) for row in rows),
                      first_frame_id=_int(raw, "first_frame_id"), read_frame_id=_int(raw, "read_frame_id"),
                      inference_ms=_num(raw, "inference_ms"), step_status=status)
        if out.first_frame_id <= out.read_frame_id:
            raise WireError("first_frame_id must be after read_frame_id")
        return kind, out
    raise WireError(f"unexpected message {kind!r}")
